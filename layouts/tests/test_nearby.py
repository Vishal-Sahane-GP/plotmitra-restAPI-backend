"""The maharera database is replaced (layouts.services.nearby.fetch_all); plans are real test rows"""
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import User
from accounts.services.tokens import create_access_token
from common.exceptions import DATABASE_DOWN
from django.utils.connection import ConnectionDoesNotExist
from payments.models import Plan, Subscription

URL = "/api/layouts/nearby"
BODY = {"geometry": {"type": "Point", "coordinates": [73.6810, 18.5110]}, "radius_m": 1000}
ROW = {
    "name": "Shree Ganesh Nagar", "registration_no": "P52100012345", "status": "New Project",
    "registration_date": date(2019, 5, 2), "land_area_sqm": Decimal("42000.00"),
    "permissible_fsi_sqm": Decimal("50400.50"),
    "boundary_east": " 12 M Wide ROAD ", "boundary_west": "Plot No 4", "boundary_north": None,
    "boundary_south": "Gat no 12 and DP road",
    "ulb_other_name": None, "ulb_type": "PMRDA", "project_type": "Plotted", "distance_m": 219.6, "bearing": 44.0, "units": 48, "total": 1,
    "geometry": '{"type":"Point","coordinates":[73.6830,18.5125]}',
}


class NearbyTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(mobile="919876543210")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.pdfs = Path(temp.name)
        settings = override_settings(LAYOUT_PDF_DIR=self.pdfs)
        settings.enable()
        self.addCleanup(settings.disable)
        self.db = patch("layouts.services.nearby.fetch_all", side_effect=lambda *a: [dict(ROW)]).start()
        self.addCleanup(patch.stopall)

    def make_pro(self):
        plan = Plan.objects.create(name="Pro", price=999, tier_level=2)
        Subscription.objects.create(user=self.user, plan=plan, status="active",
                                    expires_at=timezone.now() + timedelta(days=30))

    def post(self, body, user=True):
        headers = {"Authorization": f"Bearer {create_access_token(self.user)}"} if user else {}
        return self.client.post(URL, body, content_type="application/json", headers=headers)

    def test_needs_login(self):
        self.assertEqual(self.post(BODY, user=False).status_code, 401)

    def test_needs_pro(self):
        answer = self.post(BODY)
        self.assertEqual(answer.status_code, 403)
        self.assertEqual(answer.json(), {"detail": "Requires Pro plan."})
        self.db.assert_not_called()

    def test_reply(self):
        self.make_pro()
        answer = self.post(BODY)
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json(), {"radius_m": 1000, "layouts_found": 1, "layouts": [{
            "name": "Shree Ganesh Nagar", "lp_number": "P52100012345", "distance_m": 220, "direction": "NE",
            "status": "New Project", "project_type": "Plotted", "year_label": "2019", "plots": 48, "area_ha": 4.2,
            "permissible_fsi_sqm": 50400.5, "authority": "PMRDA",
            "roads": [{"direction": "S", "text": "Gat no 12 and DP road"}, {"direction": "E", "text": "12 M Wide ROAD"}],
            "documents": [],
            "geometry": {"type": "Point", "coordinates": [73.683, 18.5125]},
        }]})
        params = self.db.call_args.args[2]
        self.assertEqual((params["lon"], params["lat"], params["radius"]), (73.681, 18.511, 1000))

    def test_documents(self):
        self.make_pro()
        folder = self.pdfs / "P52100012345" / "Layout Approval"
        folder.mkdir(parents=True)
        (folder / "LAY OUT PLAN.PDF").write_bytes(b"%PDF-1")
        (folder / "notes.txt").write_bytes(b"not a pdf")
        (self.pdfs / "P52100012345" / "Building Plan Approval").mkdir()
        (self.pdfs / "P52100012345" / "Building Plan Approval" / "A.pdf").write_bytes(b"%PDF-2")
        self.assertEqual(self.post(BODY).json()["layouts"][0]["documents"], [
            {"name": "LAY OUT PLAN.PDF", "size_bytes": 6,
             "url": "/api/layouts/P52100012345/documents/LAY%20OUT%20PLAN.PDF"},
        ])

    def test_documents_older_registration_number(self):
        self.make_pro()
        for number in ("P52100012345/../x", "PR-123/2017", None):
            self.db.side_effect = lambda *a, n=number: [{**ROW, "registration_no": n}]
            answer = self.post(BODY)
            self.assertEqual(answer.status_code, 200, number)
            self.assertEqual(answer.json()["layouts"][0]["documents"], [], number)

    def test_empty_values(self):
        self.make_pro()
        empty = {**ROW, "registration_date": None, "land_area_sqm": None, "permissible_fsi_sqm": Decimal("0.00"),
                 "units": None, "bearing": None, "ulb_type": None, "ulb_other_name": "Gram Panchayat",
                 "project_type": None,
                 "boundary_east": None, "boundary_west": "", "boundary_north": "Plot 3", "boundary_south": None}
        self.db.side_effect = lambda *a: [empty]
        layout = self.post(BODY).json()["layouts"][0]
        self.assertEqual((layout["year_label"], layout["plots"], layout["area_ha"], layout["direction"],
                          layout["permissible_fsi_sqm"], layout["authority"], layout["roads"], layout["project_type"]),
                         (None, None, None, None, None, "Gram Panchayat", [], None))

    def test_nothing_found(self):
        self.make_pro()
        self.db.side_effect = lambda *a: []
        self.assertEqual(self.post({**BODY, "radius_m": 50}).json(), {"radius_m": 50, "layouts_found": 0, "layouts": []})

    def test_default_radius(self):
        self.make_pro()
        self.assertEqual(self.post({"geometry": BODY["geometry"]}).json()["radius_m"], 1000)

    def test_bad_requests(self):
        self.make_pro()
        for body in ({"geometry": {"type": "Polygon", "coordinates": [73.68, 18.51]}},
                     {"geometry": {"type": "Point", "coordinates": [18.51, 200]}},
                     {"geometry": {"type": "Point", "coordinates": [73.68]}},
                     {**BODY, "radius_m": 0}, {**BODY, "radius_m": 50_000}, {}):
            self.assertEqual(self.post(body).status_code, 422, body)
        self.db.assert_not_called()

    def test_database_not_configured(self):
        self.make_pro()
        self.db.side_effect = ConnectionDoesNotExist("maharera")
        answer = self.post(BODY)
        self.assertEqual(answer.status_code, 503)
        self.assertEqual(answer.json(), {"detail": DATABASE_DOWN})

    def test_direction(self):
        from layouts.services.nearby import direction
        for bearing, expected in ((0, "N"), (22, "N"), (23, "NE"), (90, "E"), (180, "S"), (270, "W"), (350, "N")):
            self.assertEqual(direction(bearing), expected)

    def test_road_words(self):
        from layouts.services.nearby import ROAD
        for text in ("12 M wide road", "DP-Road", "9 MTR RD", "Sevaram Lalwani Rd.", "old shirapur rasta",
                     "Guru Govind Singh Marg", "Shivaji Path", "6 M Wide Pathway", "3 METER WIDE PATH WAY",
                     "Mumbai Goa Highway", "NH 48", "NH-66 market shed", "SH60", "24 M wide MDR-40"):
            self.assertTrue(ROAD.search(text), text)
        for text in ("Plot No 3rd", "Sardar Patil plots", "Gat no 109", "Shree Nagar", "open space", "NHAI land",
                     "By Marginal Space", "Pathak Niwas", "Margao House"):
            self.assertFalse(ROAD.search(text), text)
