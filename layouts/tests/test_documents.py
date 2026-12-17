"""Project layout PDFs from a temporary LAYOUT_PDF_DIR; plans are real test rows"""
import tempfile
from datetime import timedelta
from pathlib import Path

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import User
from accounts.services.tokens import create_access_token
from payments.models import Plan, Subscription, UserUsage

PROJECT = "P49500000001"
URL = f"/api/layouts/{PROJECT}/documents"


class DocumentTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(mobile="919876543210")
        cache.clear()  # the Pro daily count lives in the cache
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        files = {
            "Layout Approval/LAY OUT PLAN.PDF": b"%PDF-layout",
            "Building Plan Approval/B Type.pdf": b"%PDF-b",
            "Building Plan Approval/A Type.pdf": b"%PDF-a",
            "Registration Certificate/99158.pdf": b"%PDF-rc",
            "duplicates.json": b"{}",
            "Layout Approval/notes.txt": b"not a pdf",
            "Layout Approval/Old/revised.pdf": b"%PDF-rev",
        }
        for name, data in files.items():
            path = self.root / PROJECT / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        (self.root / "P49500000002").mkdir()
        (self.root / "P49500000002" / "secret.pdf").write_bytes(b"%PDF-other")
        (self.root / "outside.pdf").write_bytes(b"%PDF-outside")
        settings = override_settings(LAYOUT_PDF_DIR=self.root)
        settings.enable()
        self.addCleanup(settings.disable)

    def make_pro(self):
        plan = Plan.objects.create(name="Pro", price=999, tier_level=2)
        Subscription.objects.create(user=self.user, plan=plan, status="active",
                                    expires_at=timezone.now() + timedelta(days=30))

    def get(self, url, user=True):
        headers = {"Authorization": f"Bearer {create_access_token(self.user)}"} if user else {}
        return self.client.get(url, headers=headers)

    def test_needs_login(self):
        self.assertEqual(self.get(URL, user=False).status_code, 401)
        self.assertEqual(self.get(f"{URL}/LAY%20OUT%20PLAN.PDF", user=False).status_code, 401)

    def download(self, name="LAY%20OUT%20PLAN.PDF"):
        answer = self.get(f"{URL}/{name}")
        if answer.status_code == 200:
            answer.close()  # Windows cannot delete the temporary folder while the file is open
        return answer

    def test_free_user_lists(self):
        self.assertEqual(self.get(URL).json()["documents_found"], 2)

    def test_free_user_5_in_total(self):
        for _ in range(5):
            self.assertEqual(self.download().status_code, 200)
        answer = self.download()
        self.assertEqual(answer.status_code, 402)
        self.assertEqual(answer.json(), {"detail": "Free trial expired. Please upgrade to continue."})
        self.assertEqual(UserUsage.objects.get(user=self.user).layout_pdf_count, 5)
        cache.clear()  # not a daily limit: a new day (or a restart) changes nothing
        self.assertEqual(self.download().status_code, 402)

    def test_free_user_listing_and_missing_files_not_counted(self):
        self.get(URL)
        self.assertEqual(self.download("missing.pdf").status_code, 404)
        self.assertEqual(self.download("..%2Foutside.pdf").status_code, 404)
        self.assertFalse(UserUsage.objects.filter(user=self.user, layout_pdf_count__gt=0).exists())

    def test_pro_user_10_a_day(self):
        self.make_pro()
        for _ in range(10):
            self.assertEqual(self.download().status_code, 200)
        answer = self.download()
        self.assertEqual(answer.status_code, 429)
        self.assertEqual(answer.json(), {"detail": "You have reached today's limit of 10 layout PDF downloads. "
                                                   "Please try again tomorrow."})
        self.assertFalse(UserUsage.objects.filter(user=self.user, layout_pdf_count__gt=0).exists())
        cache.clear()  # the next day
        self.assertEqual(self.download().status_code, 200)

    def test_free_user_who_upgrades(self):
        for _ in range(5):
            self.download()
        self.assertEqual(self.download().status_code, 402)
        self.make_pro()
        self.assertEqual(self.download().status_code, 200)

    def test_list(self):
        self.make_pro()
        answer = self.get(URL)
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json(), {"project_id": PROJECT, "folder": "Layout Approval", "documents_found": 2,
                                         "files": [
            {"name": "LAY OUT PLAN.PDF", "size_bytes": 11, "url": f"{URL}/LAY%20OUT%20PLAN.PDF"},
            {"name": "revised.pdf", "size_bytes": 8, "url": f"{URL}/Old/revised.pdf"},
        ]})

    def test_list_unknown_project(self):
        self.make_pro()
        self.assertEqual(self.get("/api/layouts/P99999999999/documents").json(),
                         {"project_id": "P99999999999", "folder": "Layout Approval", "documents_found": 0, "files": []})

    def test_bad_project_id(self):
        self.make_pro()
        for project in ("p49500000001", "P4950", "..", "P49500000001x"):
            self.assertEqual(self.get(f"/api/layouts/{project}/documents").status_code, 400, project)

    def test_download(self):
        self.make_pro()
        answer = self.get(f"{URL}/LAY%20OUT%20PLAN.PDF")
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer["Content-Type"], "application/pdf")
        self.assertTrue(answer["Content-Disposition"].startswith("inline"))
        self.assertEqual(b"".join(answer.streaming_content), b"%PDF-layout")
        answer.close()  # Windows cannot delete the temporary folder while the file is open
        answer = self.get(f"{URL}/LAY%20OUT%20PLAN.PDF?action=download")
        self.assertTrue(answer["Content-Disposition"].startswith("attachment"))
        answer.close()

    def test_only_layout_approval_pdfs(self):
        self.make_pro()
        answer = self.get(f"{URL}/Old/revised.pdf")
        self.assertEqual(answer.status_code, 200)
        answer.close()
        for path in ("notes.txt", "missing.pdf", "Old", "../duplicates.json",
                     "../Building%20Plan%20Approval/A%20Type.pdf", "..%2FBuilding%20Plan%20Approval%2FA%20Type.pdf",
                     "../Registration%20Certificate/99158.pdf", "../../P49500000002/secret.pdf",
                     "../../../outside.pdf", "%2E%2E/%2E%2E/%2E%2E/outside.pdf"):
            self.assertEqual(self.get(f"{URL}/{path}").status_code, 404, path)
