import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from accounts.models import User
from accounts.services.tokens import create_access_token
from documents import views
from documents.models import PropertyDocument, UploadedFile

DOCS = "/api/property-documents/"
FORM = {"district": "Pune", "taluka": "Haveli", "village": "Wagholi", "email": "a@b.in"}


def pdf(name="plan.pdf", content=b"%PDF-1"):
    return SimpleUploadedFile(name, content, content_type="application/pdf")


class DocumentTestCase(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name) / "uploads"
        settings = override_settings(UPLOAD_DIR=self.dir, ADMIN_MOBILES={"919111111111"})
        settings.enable()
        self.addCleanup(settings.disable)
        self.user = User.objects.create(mobile="919876543210")
        self.other = User.objects.create(mobile="919000000000")
        self.admin = User.objects.create(mobile="919111111111")

    def headers(self, user=None):
        return {"Authorization": f"Bearer {create_access_token(user or self.user)}"}

    def get(self, path, user=None, **params):
        return self.client.get(path, params, headers=self.headers(user))

    def post(self, path, data, user=None):
        return self.client.post(path, data, headers=self.headers(user))  # multipart

    def on_disk(self):
        return sorted(p.name for p in self.dir.glob("*")) if self.dir.exists() else []


class FileUploadTests(DocumentTestCase):
    def test_upload_and_list(self):
        resp = self.post("/api/files/upload", {"files": [pdf(), pdf("map.DWG")]})
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertEqual(list(data[0]), ["id", "filename", "original_filename", "file_type", "created_at", "uploaded_by"])
        self.assertEqual([(d["original_filename"], d["file_type"], d["uploaded_by"]) for d in data],
                         [("plan.pdf", "pdf", "9876543210"), ("map.DWG", "cad", "9876543210")])
        self.assertEqual(self.on_disk(), sorted(d["filename"] for d in data))
        self.assertRegex(data[0]["filename"], r"^9876543210_[0-9a-f]{6}_plan\.pdf$")

        UploadedFile.objects.create(filename="old", original_filename="old", file_type="pdf", mime_type="x",
                                    file_size=1, uploaded_by="919876543210")
        mine = self.get("/api/files/my-uploads", limit=2).json()
        self.assertEqual({k: mine[k] for k in ("total", "page", "limit", "total_pages")},
                         {"total": 3, "page": 1, "limit": 2, "total_pages": 2})
        self.assertEqual([f["uploaded_by"] for f in self.get("/api/files/my-uploads", page=2, limit=2).json()["files"]],
                         ["9876543210"])
        self.assertEqual(self.get("/api/files/my-uploads", self.other).json(),
                         {"total": 0, "page": 1, "limit": 10, "total_pages": 0, "files": []})

    def test_one_bad_file_saves_nothing(self):
        resp = self.post("/api/files/upload", {"files": [pdf(), pdf("virus.exe")]})
        self.assertEqual((resp.status_code, resp.json()), (400, {
            "detail": "File 'virus.exe' not allowed. Allowed: .pdf, .dwg, .dxf, .cad"}))
        with patch("documents.services.storage.MAX_SIZE", 3):
            self.assertIn("too large", self.post("/api/files/upload", {"files": [pdf()]}).json()["detail"])
        self.assertEqual((self.on_disk(), UploadedFile.objects.count()), ([], 0))

    def test_name_cannot_leave_the_folder(self):
        for name in ("../../evil.pdf", "..\\..\\evil.pdf"):
            file = pdf()
            file._name = name  # what a hand-made request could contain
            path = views.storage.save(file, "9876543210")
            self.assertEqual(path.resolve().parent, self.dir.resolve())

    def test_long_name_fits_the_database(self):
        data = self.post("/api/files/upload", {"files": [pdf("म" * 200 + ".pdf")]}).json()
        self.assertTrue(data[0]["filename"].endswith(".pdf"))
        self.assertLess(len(data[0]["filename"]), 255)

    def test_errors(self):
        self.assertEqual(self.client.post("/api/files/upload").status_code, 401)
        self.assertEqual(self.post("/api/files/upload", {}).json(), {"detail": [
            {"type": "missing", "loc": ["body", "files"], "msg": "Field required", "input": None}]})
        self.assertEqual(self.get("/api/files/my-uploads", page="x").json()["detail"][0]["loc"], ["query", "page"])


class PropertyDocumentTests(DocumentTestCase):
    def upload(self, user=None, **extra):
        return self.post(DOCS + "upload", {**FORM, **extra}, user)

    def test_upload(self):
        resp = self.upload(file_7_12=pdf("712.pdf"), remark="")
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertRegex(data["gid"], r"^P\d{6}-001$")
        self.assertEqual((data["uploaded_by"], data["remark"], data["file_mojni"]), ("9876543210", None, None))
        self.assertTrue(Path(data["file_7_12"]).is_file())
        self.assertEqual(PropertyDocument.objects.get().uploaded_by, "919876543210")
        self.assertTrue(self.upload().json()["gid"].endswith("-002"))

    def test_number_taken_at_the_same_moment(self):
        taken = self.upload().json()["gid"]
        with patch("documents.views.next_gid", side_effect=[taken, "P000000-009"]):
            self.assertEqual(self.upload().json()["gid"], "P000000-009")

    def test_failed_save_leaves_no_file(self):
        self.client.raise_request_exception = False
        with patch("documents.views.create_document", side_effect=RuntimeError):
            self.assertEqual(self.upload(file_7_12=pdf()).status_code, 500)
        self.assertEqual(self.on_disk(), [])

    def test_upload_errors(self):
        resp = self.post(DOCS + "upload", {**FORM, "village": ""})
        self.assertEqual((resp.status_code, resp.json()), (422, {"detail": [
            {"type": "missing", "loc": ["body", "village"], "msg": "Field required", "input": None}]}))
        self.assertEqual(self.upload(file_mojni=pdf("a.exe")).json()["detail"],
                         "Mojni file type not allowed. Allowed: .pdf, .dwg, .dxf, .cad")

    def test_my_properties(self):
        self.upload()
        self.upload(self.other)
        data = self.get(DOCS + "my-properties", limit=5).json()
        self.assertEqual(list(data["data"]), ["total", "page", "limit", "total_pages", "properties"])
        self.assertEqual((data["success"], data["data"]["total"]), (True, 1))
        self.assertEqual(data["data"]["properties"][0]["uploaded_by"], "919876543210")

    def test_dashboard_is_for_admins(self):
        self.upload()
        self.upload(self.other)
        self.assertEqual(self.client.get(DOCS + "Dashboard").status_code, 401)
        self.assertEqual(self.get(DOCS + "Dashboard").status_code, 403)
        self.assertEqual(self.get(DOCS + "Dashboard", self.admin).json()["data"]["total_applications"], 2)
        one = self.get(DOCS + "Dashboard", self.admin, mobile="9000000000").json()["data"]
        self.assertEqual([a["uploaded_by"] for a in one["applications"]], ["919000000000"])
        self.assertEqual(one["filters_applied"], {"from_date": None, "to_date": None, "mobile": "9000000000"})

    def test_dashboard_dates_are_indian_days(self):
        self.upload()
        # 2 December, 00:30 in India = 1 December, 19:00 UTC
        PropertyDocument.objects.update(created_at=datetime(2026, 12, 1, 19, tzinfo=timezone.utc))

        def total(**dates):
            return self.get(DOCS + "Dashboard", self.admin, **dates).json()["data"]["total_applications"]

        self.assertEqual((total(from_date="2026-12-02", to_date="2026-12-02"), total(to_date="2026-12-01"),
                          total(from_date="2026-12-03")), (1, 0, 0))
        self.assertEqual(self.get(DOCS + "Dashboard", self.admin, to_date="soon").status_code, 400)

    def test_download_owner_and_admin_only(self):
        url = f"{DOCS}download/{self.upload(file_7_12=pdf()).json()['gid']}/file/"
        self.assertEqual(self.client.get(url + "7-12").status_code, 401)
        self.assertEqual(self.get(url + "7-12", self.other).status_code, 404)
        for user in (self.user, self.admin):
            resp = self.get(url + "7-12", user)
            self.assertEqual((resp.status_code, resp["Content-Type"], b"".join(resp.streaming_content)),
                             (200, "application/pdf", b"%PDF-1"))
            resp.close()
        resp = self.get(url + "7-12", action="download")
        self.assertTrue(resp["Content-Disposition"].startswith("attachment"))
        resp.close()
        self.assertEqual(self.get(url + "mojni").json(), {"detail": "mojni file not uploaded for this property"})
        self.assertEqual(self.get(url + "other").status_code, 400)

    def test_download_old_windows_path(self):
        """Paths saved by FastAPI, e.g. from another folder on the server"""
        gid = self.upload(file_7_12=pdf()).json()["gid"]
        name = self.on_disk()[0]
        for recorded in (rf"D:\old\app\uploads\{name}", rf"uploads\{name}", f"uploads/{name}"):
            PropertyDocument.objects.update(file_7_12=recorded)
            resp = self.get(f"{DOCS}download/{gid}/file/7-12")
            self.assertEqual(resp.status_code, 200)
            resp.close()
        PropertyDocument.objects.update(file_7_12=r"uploads\gone.pdf")
        self.assertEqual(self.get(f"{DOCS}download/{gid}/file/7-12").json(), {"detail": "File not found on server"})
