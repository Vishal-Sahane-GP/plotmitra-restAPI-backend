"""
The drawing code runs for real here (PDFs and KMLs are built); the database answers and the map tiles
from the internet are replaced.
"""
import glob
import json
import os
import tempfile
from unittest.mock import patch
from urllib.parse import quote

from django.test import TestCase
from PIL import Image

from accounts.models import User
from accounts.services.tokens import create_access_token
from exports.services.queries import as_row
from plans.models import UserUsage

SQUARE = {"type": "Polygon", "coordinates": [[[73.90, 18.50], [73.901, 18.50], [73.901, 18.501], [73.90, 18.501], [73.90, 18.50]]]}
PLACE = {"gut_number": "33", "village": "वाघोली", "taluka": "हवेली", "district": "पुणे"}


def gut_row(**extra):
    return as_row({"fid": 7, "guts": "33", "villages": "वाघोली", "talukas": "हवेली", "districts": "पुणे",
                   "geojson": json.dumps(SQUARE), **extra})


def pdf_row():
    return gut_row(perimeter_m=420.0, area_sqm=11000.0, centroid_lon=73.9005, centroid_lat=18.5005,
                   label_lon=73.9005, label_lat=18.5005)


def neighbour_row(dp=False):
    """Columns in the order of the SQL (the DP drawing code reads some by position)"""
    edge = {"type": "LineString", "coordinates": [[73.901, 18.50], [73.901, 18.501]]}
    row = {"fid": 8, "guts": "34", "villages": "वाघोली", "talukas": "हवेली", "districts": "पुणे", "geojson": json.dumps(edge)}
    if dp:
        return as_row({**row, "label_geojson": json.dumps({"type": "Point", "coordinates": [73.9012, 18.5005]})})
    return as_row({**row, "label_lon": 73.9012, "label_lat": 18.5005})


class ExportTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create(mobile="919876543210")
        self.auth = {"Authorization": f"Bearer {create_access_token(self.user)}"}
        self.temp_before = set(glob.glob(os.path.join(tempfile.gettempdir(), "gut_*.pdf")))

    def post(self, path, body, logged_in=True):
        return self.client.post(path, body, content_type="application/json", headers=self.auth if logged_in else {})

    def assert_file(self, resp, kind, filename):
        self.assertEqual(resp.status_code, 200, resp.content[:300])
        self.assertEqual(resp["Content-Disposition"], f"attachment; filename*=utf-8''{quote(filename)}")
        self.assertTrue(resp.content.startswith(kind))


class KmlTests(ExportTestCase):
    def setUp(self):
        super().setUp()
        self.exact = patch("land.services.plots.fetch_one", return_value={"found": 1}).start()
        self.addCleanup(patch.stopall)

    @patch("exports.services.queries.fetch_all")
    def test_kml(self, db):
        db.return_value = [gut_row()._asdict()]
        resp = self.post("/api/kml/generate", PLACE)
        self.assert_file(resp, b"<?xml", "gut_33_वाघोली_हवेली.kml")
        self.assertEqual(resp["Content-Type"], "application/vnd.google-earth.kml+xml")
        text = resp.content.decode("utf-8")
        self.assertIn("<name>Gut 33 | वाघोली | हवेली | पुणे</name>", text)
        self.assertIn("73.9,18.5,0.0 73.901,18.5,0.0", text)
        self.assertEqual(UserUsage.objects.get().download_count, 1)
        self.assertIn(" guts = TRIM(%(gut)s)", db.call_args.args[1])
        self.exact.return_value = None
        self.post("/api/kml/generate", PLACE)
        self.assertIn("TRIM(guts) = TRIM(%(gut)s)", db.call_args.args[1])

    @patch("exports.services.queries.fetch_all", return_value=[])
    def test_errors(self, db):
        self.assertEqual(self.post("/api/kml/generate", PLACE, logged_in=False).json(), {"detail": "Not authenticated"})
        self.assertEqual(self.post("/api/kml/generate", {}).json()["detail"][0]["loc"], ["body", "gut_number"])
        self.assertEqual(self.post("/api/kml/generate", PLACE).json(),
                         {"detail": "No gut found: gut=33, village=वाघोली, taluka=हवेली, district=पुणे"})
        UserUsage.objects.update(download_count=5)
        self.assertEqual(self.post("/api/kml/generate", PLACE).status_code, 402)


class PdfTests(ExportTestCase):
    def setUp(self):
        super().setUp()
        self.target = patch("exports.services.queries.pdf_gut", return_value=[pdf_row()]).start()
        self.edges = patch("exports.services.queries.pdf_neighbours", return_value=[neighbour_row()]).start()
        self.addCleanup(patch.stopall)

    def test_pdf_without_photo(self):
        with patch("exports.services.gut_map.build_pdf", wraps=__import__("exports.services.gut_map").services.gut_map.build_pdf) as build:
            resp = self.post("/api/pdf/generate", {**PLACE, "use_basemap": False, "edge_buffer": 10})
        self.assert_file(resp, b"%PDF", "gut_33_वाघोली_हवेली.pdf")
        self.assertGreater(len(resp.content), 5000)
        self.edges.assert_called_once_with("33", "वाघोली", "हवेली", "पुणे", 10.0)
        self.assertEqual(build.call_args.kwargs["kml_url"],
                         "http://testserver/api/pdf/kml?gut=33&village=%E0%A4%B5%E0%A4%BE%E0%A4%98%E0%A5%8B%E0%A4%B2%E0%A5%80"
                         "&taluka=%E0%A4%B9%E0%A4%B5%E0%A5%87%E0%A4%B2%E0%A5%80&district=%E0%A4%AA%E0%A5%81%E0%A4%A3%E0%A5%87")
        # the temporary PDF is removed (FastAPI left them all behind)
        self.assertEqual(set(glob.glob(os.path.join(tempfile.gettempdir(), "gut_*.pdf"))), self.temp_before)

    def test_pdf_with_photo(self):
        tile = Image.new("RGB", (256, 256), (40, 90, 40))
        with patch("exports.services.gut_map._fetch_one_tile", side_effect=lambda job: (job[1], job[2], tile)):
            resp = self.post("/api/pdf/generate", PLACE)
        self.assert_file(resp, b"%PDF", "gut_33_वाघोली_हवेली.pdf")

    def test_errors(self):
        self.target.return_value = []
        self.assertEqual(self.post("/api/pdf/generate", PLACE).status_code, 404)
        self.target.side_effect = RuntimeError("connection lost")
        self.assertEqual(self.post("/api/pdf/generate", PLACE).json(), {"detail": "DB error (target): connection lost"})
        self.assertEqual(self.post("/api/pdf/generate", PLACE, logged_in=False).status_code, 401)


class PublicKmlTests(ExportTestCase):
    def test_kml_without_login(self):
        with patch("exports.services.queries.pdf_gut", return_value=[pdf_row()]):
            resp = self.client.get("/api/pdf/kml", {"gut": "33", "village": "v", "taluka": "t", "district": "d"})
        self.assertEqual((resp.status_code, resp["Content-Disposition"]), (200, 'attachment; filename="gut_33.kml"'))
        self.assertIn(b"<name>Gut 33</name>", resp.content)
        with patch("exports.services.queries.pdf_gut", return_value=[]):
            self.assertEqual(self.client.get("/api/pdf/kml", {"gut": "1", "village": "v", "taluka": "t", "district": "d"})
                             .json(), {"detail": "Gut not found"})
        self.assertEqual(len(self.client.get("/api/pdf/kml").json()["detail"]), 4)


class DpPdfTests(ExportTestCase):
    def setUp(self):
        super().setUp()
        patch("exports.services.queries.dp_gut", return_value=[gut_row()]).start()
        patch("exports.services.queries.dp_neighbours", return_value=[neighbour_row(dp=True)]).start()
        patch("exports.services.queries.english_names", return_value={"village_en": "Wagholi", "taluka_en": "Haveli",
                                                             "district_en": "Pune"}).start()
        self.rates = patch("exports.services.queries.land_rates", return_value={
            "year": "2026-2027", "village_matched": "Wagholi", "taluka_matched": "Haveli", "match_type": "exact",
            "rural_rates": [{"assessment_type": "जिरायत", "assessment_range": None, "rate": 1250000, "unit": "हेक्टर"}],
            "urban_rates": []}).start()
        patch("exports.services.queries.restriction_layers", return_value=[]).start()
        self.map = patch("exports.services.dp_report.generate_cartopy_map_with_buffer",
                         return_value=Image.new("RGB", (710, 710), (200, 200, 200))).start()
        self.addCleanup(patch.stopall)

    def test_needs_login(self):
        resp = self.post("/api/dppdf/generate", PLACE, logged_in=False)
        self.assertEqual((resp.status_code, resp.json()), (401, {"detail": "Not authenticated"}))
        self.map.assert_not_called()

    def test_edge_buffer_limit(self):
        for path in ("/api/dppdf/generate", "/api/pdf/generate"):
            for value in (501, -1):
                resp = self.post(path, {**PLACE, "edge_buffer": value})
                self.assertEqual((resp.status_code, resp.json()["detail"][0]["loc"]), (422, ["body", "edge_buffer"]))

    def test_report(self):
        resp = self.post("/api/dppdf/generate", {**PLACE, "edge_buffer": 20})
        self.assert_file(resp, b"%PDF", "gut_33_वाघोली_हवेली.pdf")
        self.rates.assert_called_once_with("Pune", "Haveli", "Wagholi", "33")
        self.assertEqual(self.map.call_args.args[3:7], (73.90 - 0.0009, 18.50 - 0.0009, 73.901 + 0.0009, 18.501 + 0.0009))
        self.assertEqual(UserUsage.objects.count(), 0)  # not counted, as on the live server

    def test_failure(self):
        self.map.side_effect = RuntimeError("tile server down")
        resp = self.post("/api/dppdf/generate", PLACE)
        self.assertEqual((resp.status_code, resp.json()), (500, {"detail": "tile server down"}))

    def test_not_found(self):
        with patch("exports.services.queries.dp_gut", return_value=[]):
            self.assertEqual(self.post("/api/dppdf/generate", PLACE).json(), {"detail": "Gut not found: 33"})
