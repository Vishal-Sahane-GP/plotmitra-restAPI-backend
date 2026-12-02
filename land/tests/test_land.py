"""
The land tables are large PostGIS tables, so these tests replace the database answer (fetch_all) and check
what is asked and what is replied. Error texts were recorded from the live FastAPI server on 2026-12-02.
"""
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase

from accounts.models import User
from accounts.services.tokens import create_access_token
from plans.models import UserUsage


class LandTestCase(TestCase):
    def setUp(self):
        patcher = patch("land.views.fetch_all", side_effect=self.answer)
        self.fetch = patcher.start()
        self.addCleanup(patcher.stop)
        # Is the plot stored under exactly these names? (land/services/plots.py)
        patcher = patch("land.services.plots.fetch_one", return_value={"found": 1})
        self.exact = patcher.start()
        self.addCleanup(patcher.stop)
        self.rows = []
        self.user = User.objects.create(mobile="919876543210")

    def answer(self, database, sql, params=None):
        return [dict(r) for r in self.rows]

    def get(self, path, logged_in=False, **params):
        headers = {"Authorization": f"Bearer {create_access_token(self.user)}"} if logged_in else {}
        return self.client.get(path, params, headers=headers)

    def last_call(self):
        database, sql, params = self.fetch.call_args.args
        return database, " ".join(sql.split()), params


class VillageSearchTests(LandTestCase):
    URL = "/api/search/village"

    def test_reply(self):
        self.rows = [{"village": "Wagholi", "taluka": "Haveli", "district": "Pune",
                      "center": {"type": "Point", "coordinates": [73.97, 18.58]},
                      "min_lon": 73.9, "min_lat": 18.5, "max_lon": 74.0, "max_lat": 18.6, "score": 1, "match_rank": 1}]
        self.assertEqual(self.get(self.URL, q="Wagholi").json(), [{
            "name": "Wagholi", "center": [73.97, 18.58], "bounds": [[73.9, 18.5], [74.0, 18.6]],
            "properties": {"taluka": "Haveli", "district": "Pune"}}])
        database, sql, params = self.last_call()
        self.assertEqual((database, params["contains"], params["startswith"]), ("bpmc", "%Wagholi%", "Wagholi%"))
        self.assertNotIn("LOWER(district)", sql)

    def test_filters_and_typed_percent(self):
        self.rows = []
        self.get(self.URL, q="10%_x", district="Pune")
        _, sql, params = self.last_call()
        self.assertIn("LOWER(district) = LOWER(%(district)s)", sql)
        self.assertEqual(params["contains"], "%10\\%\\_x%")

    def test_errors(self):
        self.assertEqual(self.get(self.URL, q="zzzzzzq").json(), {"detail": "No villages found for 'zzzzzzq'"})
        self.assertEqual(self.get(self.URL, q="ab").json(), {"detail": [{
            "type": "string_too_short", "loc": ["query", "q"], "msg": "String should have at least 3 characters",
            "input": "ab", "ctx": {"min_length": 3}}]})
        self.assertEqual(self.get(self.URL).json(), {"detail": [
            {"type": "missing", "loc": ["query", "q"], "msg": "Field required", "input": None}]})


class LookupTests(LandTestCase):
    URL = "/api/features/lookup"

    def test_each_level(self):
        self.rows = [{"value": "Pune"}, {"value": "Akola"}]
        self.assertEqual(self.get(self.URL).json(), {"count": 2, "districts": ["Akola", "Pune"]})
        self.rows = [{"value": "Haveli"}]
        self.assertEqual(self.get(self.URL, district="Pune").json(),
                         {"district": "Pune", "count": 1, "talukas": ["Haveli"]})
        self.assertEqual(self.get(self.URL, district="Pune", taluka="Haveli", village="Wagholi").json(),
                         {"district": "Pune", "taluka": "Haveli", "village": "Wagholi", "count": 1, "guts": ["Haveli"]})
        _, sql, params = self.last_call()
        self.assertIn("TRIM(guts) AS value", sql)
        self.assertIn("TRIM(villages) = TRIM(%(village)s)", sql)

    def test_plot_shape(self):
        self.rows = [{"fid": 3, "gut": "10", "village": "Wagholi", "taluka": "Haveli", "district": "Pune",
                      "geometry": {"type": "MultiPolygon", "coordinates": []}}]
        data = self.get(self.URL, district="Pune", taluka="Haveli", village="Wagholi", gut="10").json()
        self.assertEqual(data, {"type": "FeatureCollection", "features": [{
            "type": "Feature", "geometry": {"type": "MultiPolygon", "coordinates": []},
            "properties": {"fid": 3, "gut": "10", "village": "Wagholi", "taluka": "Haveli", "district": "Pune"}}]})

    def test_plot_search_is_fast_when_the_exact_name_exists(self):
        self.rows = [{"fid": 3, "geometry": None}]
        place = {"district": "Pune", "taluka": "Haveli", "village": "Wagholi", "gut": "10"}
        self.get(self.URL, **place)
        self.assertEqual(self.exact.call_args.args[2], place)
        self.assertIn("WHERE guts = TRIM(%(gut)s) AND villages = TRIM(%(village)s)", self.last_call()[1])
        self.exact.return_value = None  # stored with spaces around a name: the slow search still finds it
        self.assertEqual(self.get(self.URL, **place).status_code, 200)
        self.assertIn("WHERE TRIM(guts) = TRIM(%(gut)s) AND TRIM(villages)", self.last_call()[1])

    def test_a_gap_stops_at_the_last_level_before_it(self):
        """FastAPI also ignored village when taluka was missing"""
        self.rows = [{"value": "Haveli"}]
        self.assertIn("talukas", self.get(self.URL, district="Pune", village="Wagholi").json())

    def test_not_found(self):
        self.rows = []
        self.assertEqual(self.get(self.URL).json(), {"detail": "No districts found in the table."})
        self.assertEqual(self.get(self.URL, district="X", taluka="Y").json(),
                         {"detail": "No villages found for district='X', taluka='Y'."})
        self.assertEqual(self.get(self.URL, district="X", taluka="Y", village="Z", gut="1").json(),
                         {"detail": "No geometry found for district='X', taluka='Y', village='Z', gut='1'."})


class OwnersTests(LandTestCase):
    URL = "/land/owners"
    PLOT = {"district_name": "पुणे", "taluka_name": "हवेली", "village_name": "वाघोली", "gut_number": "33"}

    def test_reply_and_counted(self):
        self.rows = [{"owner_name": "गणेश पाटील", "khata_no": "12", "area": Decimal("1.2500"),
                      "pot_kharaba": 0.1, "hissa": "33/1"}]
        self.assertEqual(self.get(self.URL, True, **self.PLOT).json(), {
            "district": "पुणे", "taluka": "हवेली", "village": "वाघोली", "gut": "33", "count": 1,
            "owners": [{"owner_name": "गणेश पाटील", "khata_no": "12", "area": 1.25, "pot_kharaba": 0.1, "hissa": "33/1"}]})
        self.assertEqual(UserUsage.objects.get().landinfo_count, 1)
        self.assertEqual(self.last_call()[0], "default")

    def test_percent_does_not_match_every_village(self):
        self.rows = []
        self.get(self.URL, True, **{**self.PLOT, "village_name": "%"})
        self.assertEqual(self.last_call()[2]["village"], "\\%")

    def test_errors(self):
        self.assertEqual(self.get(self.URL, **self.PLOT).json(), {"detail": "Not authenticated"})
        self.assertEqual(self.get(self.URL, True).status_code, 422)
        self.rows = []
        self.assertEqual(self.get(self.URL, True, **self.PLOT).status_code, 404)
        UserUsage.objects.update(landinfo_count=5)
        self.assertEqual(self.get(self.URL, True, **self.PLOT).status_code, 402)


class AsrTests(TestCase):
    """The rate tables: database answers replaced in land.asr"""

    def setUp(self):
        self.one = patch("land.services.asr.fetch_one", side_effect=self.fetch_one).start()
        self.all = patch("land.services.asr.fetch_all", side_effect=self.fetch_all).start()
        self.addCleanup(patch.stopall)
        self.names = {"taluka": [(1, "Haveli")], "village": [(7, "Awhalwadi (Wagholi Khalil)")]}

    def fetch_one(self, database, sql, params=None):
        kind = "taluka" if "FROM taluka" in sql else "village" if "FROM village" in sql else None
        if kind is None:
            return {"year": "2026-2027"}
        if "LIKE '%%' ||" not in sql:  # only the "contains" step finds the village here
            return None if kind == "village" else {"id": 1, "name": "Haveli"}
        return {"id": 7, "name": "Awhalwadi (Wagholi Khalil)"}

    def fetch_all(self, database, sql, params=None):
        if "FROM survey_number WHERE" in sql:
            return []
        if "rural_rate" in sql:
            return [{"assessment_type": "जिरायत", "assessment_range": None, "rate": Decimal("1250000.00"), "unit": "हेक्टर"}]
        if "inf_subdivision" in sql:
            return [{"location": "डोंगरपड", "division_no": "1/1.0", "subdivision": "1-डोंगरपड",
                     "rate": Decimal("16564500.00"), "unit": "हेक्टर"}]
        return []

    def test_rates(self):
        data = self.client.get("/api/asr/rates", {"district": "Pune", "taluka": "haveli", "village": "wagholi",
                                                  "year": "2026-2027"}).json()
        self.assertEqual({k: data[k] for k in ("taluka_matched", "taluka_match_type", "village_matched",
                                               "village_match_type", "survey_no", "match_type", "urban_rates")},
                         {"taluka_matched": "Haveli", "taluka_match_type": "exact",
                          "village_matched": "Awhalwadi (Wagholi Khalil)", "village_match_type": "contains",
                          "survey_no": None, "match_type": "village_fallback", "urban_rates": []})
        self.assertEqual(data["inf_rates"][0]["rate"], 16564500.0)
        self.assertEqual(data["rural_rates"][0]["rate"], 1250000.0)

    def test_without_year_as_live(self):
        self.one.side_effect = lambda *a, **k: None
        resp = self.client.get("/api/asr/rates", {"district": "Pune", "taluka": "haveli", "village": "wagholi"})
        self.assertEqual((resp.status_code, resp.json()), (404, {"detail": "Taluka 'haveli' not found in Pune for None"}))
