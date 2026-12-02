"""
GeoServer, opentopodata.org and the bpmc map tables are replaced here: the tests check what is asked
and what is replied. Error texts as the live FastAPI server gives them.
"""
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import MagicMock, patch

import requests
from django.test import TestCase

from accounts.models import User
from accounts.services.tokens import create_access_token, create_refresh_token
from geo.views import evenly_spaced
from plans.models import UserUsage

TRIANGLE = {"type": "Polygon", "coordinates": [[[73.9, 18.5], [73.91, 18.5], [73.9, 18.51], [73.9, 18.5]]]}


class GeoTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create(mobile="919876543210")
        self.auth = {"Authorization": f"Bearer {create_access_token(self.user)}"}

    def post(self, path, body, logged_in=True):
        return self.client.post(path, body, content_type="application/json", headers=self.auth if logged_in else {})


class WmsTests(GeoTestCase):
    URL = "/api/wms"

    def setUp(self):
        super().setUp()
        self.geoserver = patch("geo.views.requests.get").start()
        self.addCleanup(patch.stopall)
        self.geoserver.return_value = MagicMock(content=b"PNG", status_code=200, headers={"content-type": "image/png"})

    def test_token_in_header_or_address(self):
        token = self.auth["Authorization"].split()[1]
        for resp in (self.client.get(self.URL, {"layers": "dp:DP"}, headers=self.auth),
                     self.client.get(self.URL, {"layers": "dp:DP", "token": token})):
            self.assertEqual((resp.status_code, resp.content, resp["Content-Type"]), (200, b"PNG", "image/png"))
        # the token is not passed on
        self.assertEqual(self.geoserver.call_args.kwargs["params"], {"layers": "dp:DP"})

    def test_geoserver_answer_passed_on(self):
        self.geoserver.return_value = MagicMock(content=b"<xml/>", status_code=400, headers={"content-type": "text/xml"})
        resp = self.client.get(self.URL, headers=self.auth)
        self.assertEqual((resp.status_code, resp["Content-Type"]), (400, "text/xml"))

    def test_errors(self):
        self.assertEqual(self.client.get(self.URL).json(), {"detail": "Not authenticated"})
        self.assertEqual(self.client.get(self.URL, {"token": "x"}).json(), {"detail": "Invalid or expired token"})
        refresh = create_refresh_token(self.user)
        self.assertEqual(self.client.get(self.URL, {"token": refresh}).json(), {"detail": "Invalid token type"})
        self.geoserver.side_effect = requests.ConnectionError("refused")
        resp = self.client.get(self.URL, headers=self.auth)
        self.assertEqual((resp.status_code, resp.json()), (502, {"detail": "GeoServer unreachable: refused"}))


class SlopeTests(GeoTestCase):
    URL = "/api/slope-analysis/profile"
    AB = {"lat1": 18.5, "lng1": 73.9, "lat2": 18.6, "lng2": 74.0, "points": 3}

    def setUp(self):
        super().setUp()
        self.api = patch("geo.views.requests.get").start()
        self.addCleanup(patch.stopall)
        self.api.return_value.json.return_value = {"results": [
            {"location": {"lat": 18.5, "lng": 73.9}, "elevation": 560.0},
            {"location": {"lat": 18.55, "lng": 73.95}, "elevation": 600.5},
            {"location": {"lat": 18.6, "lng": 74.0}, "elevation": 580.0},
        ]}

    def test_reply_and_counted(self):
        data = self.client.get(self.URL, self.AB, headers=self.auth).json()
        self.assertEqual((data["min_elevation"], data["max_elevation"]), (560.0, 600.5))
        self.assertAlmostEqual(data["total_distance"], 15322.29, delta=0.01)
        self.assertEqual([p["distance"] for p in data["points"]],
                         [0, data["total_distance"] / 2, data["total_distance"]])
        self.assertTrue(self.api.call_args.args[0].endswith("?locations=18.5,73.9|18.55,73.95|18.6,74.0"))
        self.assertEqual(UserUsage.objects.get().elevation_count, 1)

    def test_use_is_dated(self):
        """The admin summary's "landinfo today" looks at updated_at"""
        long_ago = datetime(2026, 1, 1, tzinfo=timezone.utc)
        UserUsage.objects.create(user_id=self.user.id, updated_at=long_ago)
        self.client.get(self.URL, self.AB, headers=self.auth)
        self.assertGreater(UserUsage.objects.get().updated_at, long_ago)

    def test_same_points_as_numpy(self):
        """Recorded from numpy.linspace, which FastAPI used (numpy is not needed here)"""
        self.assertEqual([f"{v}" for v in evenly_spaced(73.123456, 73.987654, 7)], [
            "73.123456", "73.26748900000001", "73.411522", "73.555555", "73.699588", "73.84362100000001", "73.987654"])
        twenty = [f"{v}" for v in evenly_spaced(18.5, 18.6, 20)]
        self.assertEqual(twenty[:4] + twenty[-2:], [
            "18.5", "18.50526315789474", "18.510526315789473", "18.51578947368421", "18.594736842105263", "18.6"])
        self.assertEqual(twenty[15], "18.578947368421055")
        self.assertEqual(evenly_spaced(5.0, 5.0, 4), [5.0] * 4)
        self.assertEqual(evenly_spaced(1.0, 2.0, 1), [1.0])

    def test_errors(self):
        self.assertEqual(self.client.get(self.URL, self.AB).json(), {"detail": "Not authenticated"})
        self.assertEqual(self.client.get(self.URL, {**self.AB, "lat1": "x"}, headers=self.auth).json(), {"detail": [{
            "type": "float_parsing", "loc": ["query", "lat1"],
            "msg": "Input should be a valid number, unable to parse string as a number", "input": "x"}]})
        for points in (1, 101):
            resp = self.client.get(self.URL, {**self.AB, "points": points}, headers=self.auth)
            self.assertEqual((resp.status_code, resp.json()["detail"][0]["loc"]), (422, ["query", "points"]))
        UserUsage.objects.create(user_id=self.user.id, elevation_count=5)
        self.assertEqual(self.client.get(self.URL, self.AB, headers=self.auth).status_code, 402)


class SpatialTests(GeoTestCase):
    def setUp(self):
        super().setUp()
        self.db = patch("geo.services.spatial.fetch_all", side_effect=self.answer).start()
        self.addCleanup(patch.stopall)

    def answer(self, database, sql, params=None):
        self.assertEqual(database, "bpmc")
        if '"todzones"' in sql:
            return [{"remark": "TOD", "stationnam": "Vanaz", "city": "Pune"}]
        if '"Hill_Station"' in sql:
            return [{"Name": "Lonavala", "Type": "Hill", "Area_In_Ha": Decimal("12.50")}]
        if '"restrictions"' in sql:
            raise Exception('relation "restrictions" does not exist')
        if '"DP"' in sql:
            return [{"landuse": "Residential"}, {"landuse": "Public"}, {"landuse": "Residential"}]
        if '"plu1"' in sql:
            return [{"broad_lu": "Residential Zone"}]
        if '"DPROADS"' in sql:
            return [{"found": True}]
        return []

    def test_intersect(self):
        resp = self.post("/api/spatial/intersect", {"geometry": TRIANGLE})
        self.assertEqual(resp.json(), {"geometry_type": "Polygon", "layers_checked": 7, "layers_matched": 2, "results": [
            {"layer": "TOD Zones", "table": "todzones", "count": 1,
             "features": [{"remark": "TOD", "stationnam": "Vanaz", "city": "Pune"}]},
            {"layer": "Hill Station", "table": "Hill_Station", "count": 1,
             "features": [{"Name": "Lonavala", "Type": "Hill", "Area_In_Ha": "12.50"}]},
        ]})
        sql, params = self.db.call_args_list[0].args[1:]
        self.assertIn('ST_Intersects("geom", ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(%(geojson)s), %(srid)s), '
                      '32643))', " ".join(sql.split()))  # todzones is not in 4326
        self.assertEqual(params["srid"], 4326)
        self.assertIn("%(srid)s), 4326))", self.db.call_args_list[1].args[1])
        self.assertEqual(UserUsage.objects.get().spatial_count, 1)

    def test_chosen_layers(self):
        data = self.post("/api/spatial/intersect", {"geometry": TRIANGLE, "layers": ["river", "TOD ZONES"]}).json()
        self.assertEqual((data["layers_checked"], data["layers_matched"]), (2, 1))

    def test_dp(self):
        resp = self.post("/api/spatial-dp/intersect", {"geometry": TRIANGLE, "srid": 32643})
        self.assertEqual(resp.json(), {"geometry_type": "Polygon", "landuse": {"zone": "Public, Residential, Residential Zone"},
                                       "dproads": {"zone": "Yes"}})
        self.db.side_effect = lambda *a: [{"found": False}] if '"DPROADS"' in a[1] else []
        self.assertEqual(self.post("/api/spatial-dp/intersect", {"geometry": TRIANGLE}).json(), {"geometry_type": "Polygon"})

    def test_layer_lists(self):
        data = self.client.get("/api/spatial/layers", headers=self.auth).json()
        self.assertEqual((data["total"], data["layers"][0]),
                         (7, {"name": "TOD Zones", "table": "todzones", "attributes": ["remark", "stationnam", "city"]}))
        data = self.client.get("/api/spatial-dp/layers", headers=self.auth).json()
        self.assertEqual(data["layers"][2], {"name": "DP Roads", "table": "DPROADS", "mode": "exists",
                                             "attributes": [], "short_key": "dproads"})
        self.assertEqual(self.client.get("/api/spatial-dp/layers").status_code, 401)

    def test_errors(self):
        for url in ("/api/spatial/intersect", "/api/spatial-dp/intersect"):
            self.assertEqual(self.post(url, {"geometry": TRIANGLE}, logged_in=False).json(), {"detail": "Not authenticated"})
            self.assertEqual(self.post(url, {}).json(), {"detail": [
                {"type": "missing", "loc": ["body", "geometry"], "msg": "Field required", "input": {}}]})
            self.assertEqual(self.post(url, {"geometry": {"type": "Point"}}).json(),
                             {"detail": "Invalid GeoJSON. Must have 'type' and 'coordinates'."})
            resp = self.post(url, {"geometry": TRIANGLE, "layers": ["nothing"]})
            self.assertEqual(resp.status_code, 400)
            self.assertTrue(resp.json()["detail"].startswith("No matching layers. Available: ['"))
        UserUsage.objects.update(spatial_count=5)
        self.assertEqual(self.post("/api/spatial/intersect", {"geometry": TRIANGLE}).status_code, 402)
