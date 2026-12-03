"""The survey's database is replaced (amenity.views.fetch_all); photos are really written, to a temporary folder"""
import json
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DataError
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart

from accounts.models import User
from accounts.services.tokens import create_access_token
from amenity import views
from amenity.services import photos
from common.exceptions import DATABASE_DOWN, INVALID_VALUES

A = "/api/amenity/"
ADMIN = "919111111111"
POLYGON = {"type": "Polygon", "coordinates": [[[73.9, 18.5], [73.902, 18.5], [73.902, 18.502], [73.9, 18.502], [73.9, 18.5]]]}
FORM = {"village_name": "Baner", "address": "S.No 12", "area_sqm": "100.5", "developed": "yes", "actual_use": "Parking",
        "reservation": "no", "polygon": json.dumps(POLYGON)}
ROW = {"id": "12", "name": "Baner", "village_name": None, "v_name": " Baner ", "village_nam": None, "survey_no": None, "cts_no": " 5 ", "area_sqm": None,
       "area_sqmtr": Decimal("10.50"), "entry_date": date(2026, 1, 2), "handover_d": None, "geometry": POLYGON,
       "centroid_lat": 18.5, "centroid_lng": 73.9, "photo_paths": None, "reservation_type": None, "reservation_area": None,
       **dict.fromkeys(("zone_name", "category", "use_remark", "zone", "ward", "ward_name", "status", "owner_name",
                        "reg_name", "reg_no", "remarks", "special_am", "karyapatri"))}


class AmenityTestCase(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.photos = self.root / "uploaded_photos"
        self.photos.mkdir()
        settings = override_settings(AMENITY_PHOTO_DIR=self.photos, ADMIN_MOBILES={ADMIN})
        settings.enable()
        self.addCleanup(settings.disable)
        self.db = patch("amenity.views.fetch_all", side_effect=lambda *a: [dict(r) for r in self.rows]).start()
        self.addCleanup(patch.stopall)
        self.rows = [ROW]
        self.user = User.objects.create(mobile="919876543210")
        self.admin = User.objects.create(mobile=ADMIN)

    def headers(self, user):
        return {"Authorization": f"Bearer {create_access_token(user)}"} if user else {}

    def get(self, path, user, **params):
        return self.client.get(path, params, headers=self.headers(user))

    def send(self, method, path, form, user, *files):
        body = encode_multipart(BOUNDARY, {**form, "photos": list(files)} if files else form)
        return self.client.generic(method, path, body, MULTIPART_CONTENT, headers=self.headers(user))


class LoginTests(AmenityTestCase):
    def test_who_may_do_what(self):
        for path in ("features/geojson", "features/12", "features/12/geojson", "villages", "villages/Baner/addresses", "actual-uses"):
            self.assertEqual(self.get(A + path, None).status_code, 401, path)
            self.assertEqual(self.get(A + path, self.user).status_code, 200, path)
        for path in ("health/db", "debug/village-raw-values", "debug/feature/12", "debug/village-sample/Baner", "submissions"):
            self.assertEqual(self.get(A + path, None).status_code, 401, path)
            self.assertEqual(self.get(A + path, self.user).status_code, 403, path)
        self.db.reset_mock()
        for method, path in (("POST", "features"), ("PUT", "features/12")):
            self.assertEqual(self.send(method, A + path, FORM, None).status_code, 401)
            self.assertEqual(self.send(method, A + path, FORM, self.user).status_code, 403)
        self.db.assert_not_called()


class ReadingTests(AmenityTestCase):
    def test_feature(self):
        data = self.get(A + "features/12", self.user).json()
        self.assertEqual((data["id"], data["geometry"]), ("12", POLYGON))
        p = data["properties"]
        self.assertEqual((p["village_name"], p["address"], p["area_sqm"], p["entry_date"], p["handover_d"], p["owner_name"]),
                         ("Baner", "CTS 5", "10.50", "2026-01-02", "", ""))
        self.assertEqual(self.db.call_args.args[0], "amenity")
        self.rows = []
        self.assertEqual(self.get(A + "features/12", self.user).json(), {"detail": "Feature not found"})
        self.assertEqual(self.get(A + "features/12/geojson", self.user).json(), {"detail": "Feature '12' not found"})

    def test_addresses_list_only_photos_that_exist(self):
        (self.photos / "12").mkdir()
        (self.photos / "12" / "a.jpg").write_bytes(b"x")
        (self.root / "secret.txt").write_text("x")
        self.rows = [{**ROW, "photo_paths": ["uploaded_photos\\12\\a.jpg", "uploaded_photos/12/gone.jpg", "uploaded_photos/../secret.txt"]}]
        address = self.get(A + "villages/Baner/addresses", self.user).json()["addresses"][0]
        self.assertEqual((address["label"], address["photo_paths"]), ("CTS 5", ["uploaded_photos\\12\\a.jpg"]))

    def test_database_not_configured(self):
        patch.stopall()
        resp = self.get(A + "villages", self.user)
        self.assertEqual((resp.status_code, resp.json()), (503, {"detail": DATABASE_DOWN}))
        self.assertEqual(self.get(A + "health/db", self.admin).json()["status"], "error")

    def test_survey(self):
        views.submissions.clear()
        body = {"feature_id": "12", "village_name": "Baner", "is_area_correct": True, "is_developed": False, "actual_use": "Parking"}
        post = lambda b: self.client.post(A + "submit", b, content_type="application/json", headers=self.headers(self.user))
        self.assertEqual(post(body).status_code, 201)
        self.assertEqual(post({**body, "actual_use": "x"}).status_code, 422)
        data = self.get(A + "submissions", self.admin).json()
        self.assertEqual((data["total"], data["submissions"][0]["feature_id"]), (1, "12"))


class WritingTests(AmenityTestCase):
    def test_add_with_photo(self):
        resp = self.send("POST", A + "features", {**FORM, "reservation": "yes", "reservation_type": "Park", "reservation_area": "7"},
                         self.admin, SimpleUploadedFile("my photo.jpg", b"jpg"))
        path = str(Path("uploaded_photos") / "12" / "my_photo.jpg")
        self.assertEqual((resp.status_code, resp.json()), (201, {
            "message": "Feature added successfully.", "id": "12", "submission_id": "12", "photos_saved": 1, "photo_paths": [path]}))
        self.assertEqual((self.photos / "12" / "my_photo.jpg").read_bytes(), b"jpg")
        (_, insert, values), (_, update, saved) = (c.args for c in self.db.call_args_list)
        self.assertIn("INSERT INTO", insert)
        self.assertEqual((values["survey_no"], values["status"], values["remarks"], values["reservation_area"], values["handover_date"]),
                         ("S.No 12", "Developed", "Parking", 7.0, None))
        self.assertAlmostEqual(values["latitude"], 18.501)
        self.assertEqual((saved["paths"], saved["id"]), ([path], "12"))

    def test_change(self):
        resp = self.send("PUT", A + "features/12", FORM, self.admin)
        self.assertEqual((resp.status_code, resp.json()["message"]), (200, "Feature updated successfully."))
        self.assertIn("UPDATE", self.db.call_args.args[1])
        self.rows = []
        self.assertEqual(self.send("PUT", A + "features/12", FORM, self.admin).json(), {"detail": "Feature '12' not found."})

    def test_wrong_forms_write_nothing(self):
        for change, detail in (
            ({"polygon": "x"}, "Invalid polygon"), ({"polygon": '{"type": "Point"}'}, "Invalid polygon: Polygon type must be 'Polygon'"),
            ({"polygon": '{"type": "Polygon", "coordinates": "x"}'}, "Invalid polygon"),
            ({"reservation": "yes"}, "reservation_type required"), ({"reservation": "yes", "reservation_type": "P", "reservation_area": "x"}, "reservation_area must"),
        ):
            resp = self.send("POST", A + "features", {**FORM, **change}, self.admin)
            self.assertEqual(resp.status_code, 422)
            self.assertTrue(resp.json()["detail"].startswith(detail), resp.json())
        errors = self.send("POST", A + "features", {"area_sqm": "x"}, self.admin).json()["detail"]
        self.assertEqual([e["type"] for e in errors], ["missing", "missing", "float_parsing", "missing", "missing", "missing", "missing"])
        self.assertEqual(self.client.post(A + "features", {}, content_type="application/json", headers=self.headers(self.admin)).status_code, 422)
        self.assertEqual(self.send("POST", A + "features", FORM, self.admin, SimpleUploadedFile("main.py", b"x")).status_code, 400)
        self.db.assert_not_called()

    def test_database_error(self):
        self.db.side_effect = DataError("bad date")
        resp = self.send("POST", A + "features", FORM, self.admin)
        self.assertEqual((resp.status_code, resp.json()), (400, {"detail": INVALID_VALUES}))


class PhotoTests(AmenityTestCase):
    def setUp(self):
        super().setUp()
        (self.photos / "12").mkdir()
        (self.photos / "12" / "a.jpg").write_bytes(b"jpg")
        (self.photos / "12" / "old.html").write_text("<script>")
        (self.root / "secret.txt").write_text("secret")
        (self.photos / "top.jpg").write_bytes(b"x")

    def test_shown_with_login_in_header_or_address(self):
        for path in (A + "photos/12/a.jpg", "/photos/12/a.jpg"):
            self.assertEqual(self.client.get(path).status_code, 401)
            for resp in (self.get(path, self.user), self.client.get(path, {"token": create_access_token(self.user)})):
                self.assertEqual((b"".join(resp.streaming_content), resp["Content-Type"]), (b"jpg", "image/jpeg"))
        page = self.get("/photos/12/old.html", self.user)
        self.assertTrue(page["Content-Disposition"].startswith("attachment"))
        page.close()

    def test_nothing_outside_the_folder(self):
        for path in ("photos/../secret.txt", "photos/%2e%2e/secret.txt", "photos/12/..%5C..%5Csecret.txt", "photos/..%5C/secret.txt", "photos/12/gone.jpg"):
            self.assertEqual(self.get(A + path, self.user).status_code, 404, path)


class SafeNameTests(SimpleTestCase):
    def test_hostile_upload_names(self):
        for name, expected in (("..\\..\\main.jpg", "main.jpg"), ("../../etc/x.jpg", "x.jpg"), ("C:\\app\\a b.jpg", "a_b.jpg"),
                               ("main.py:x.jpg", "main.py_x.jpg"), ("/abs/y.png", "y.png")):
            self.assertEqual(photos.safe_name(name), expected)
