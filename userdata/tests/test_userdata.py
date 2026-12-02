from unittest.mock import patch

from django.core.cache import cache
from django.db import connection
from django.test import TestCase

from accounts.models import User
from accounts.services.tokens import create_access_token
from userdata.models import Bookmark, Feedback

PLOT = {"label": "My plot", "gut": "260", "village": "वाघोली", "taluka": "Haveli", "district": "Pune", "lng": 73.9, "lat": 18.5}


class UserDataTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create(mobile="919876543210")
        self.other = User.objects.create(mobile="919000000000")

    def call(self, method, path, body=None, user=None):
        auth = {"Authorization": f"Bearer {create_access_token(user or self.user)}"}
        return getattr(self.client, method)(path, body, content_type="application/json", headers=auth)


class BookmarkTests(UserDataTestCase):
    URL = "/api/bookmarks"

    def test_create_list_and_no_duplicates(self):
        first = self.call("post", self.URL, PLOT)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(list(first.json()), ["id", "label", "gut", "village", "taluka", "district", "village_en",
                                              "taluka_en", "district_en", "lng", "lat", "zoom", "created_at"])
        again = self.call("post", self.URL, {**PLOT, "label": "Other name"})
        self.assertEqual(again.json(), first.json())
        self.call("post", self.URL, {**PLOT, "gut": "261"})
        self.assertEqual([b["gut"] for b in self.call("get", self.URL).json()], ["261", "260"])

    def test_plots_without_gut_are_not_duplicated(self):
        for _ in range(2):
            self.call("post", self.URL, {"label": "Point"})
        self.assertEqual(Bookmark.objects.count(), 1)

    def test_same_moment_saves_once(self):
        saved = self.call("post", self.URL, PLOT).json()
        real, calls = Bookmark.objects.filter, []

        def first_call_sees_nothing(**kwargs):
            calls.append(1)
            return real(**kwargs) if len(calls) > 1 else Bookmark.objects.none()

        with patch.object(Bookmark.objects, "filter", side_effect=first_call_sees_nothing):
            self.assertEqual(self.call("post", self.URL, PLOT).json(), saved)

    def test_rename_and_delete(self):
        url = f"{self.URL}/{self.call('post', self.URL, PLOT).json()['id']}"
        self.assertEqual(self.call("patch", url, {"label": "  New  "}).json()["label"], "New")
        self.assertEqual(self.call("patch", url, {"label": "  "}).json()["label"], "New")
        self.assertEqual(self.call("get", url).json()["label"], "New")
        self.assertEqual(self.call("delete", url).json(), {"deleted": True, "id": int(url.split("/")[-1])})
        self.assertEqual(self.call("get", url).json(), {"detail": "Bookmark not found"})

    def test_other_users_plots_are_private(self):
        url = f"{self.URL}/{self.call('post', self.URL, PLOT).json()['id']}"
        self.assertEqual(self.call("get", self.URL, user=self.other).json(), [])
        for method, body in (("get", None), ("patch", {"label": "x"}), ("delete", None)):
            self.assertEqual(self.call(method, url, body, user=self.other).status_code, 404)
        self.assertEqual(Bookmark.objects.get().label, "My plot")

    def test_errors(self):
        self.assertEqual(self.client.get(self.URL).status_code, 401)
        resp = self.call("get", self.URL + "/abc")
        self.assertEqual((resp.status_code, resp.json()), (422, {"detail": [{
            "type": "int_parsing", "loc": ["path", "bookmark_id"], "input": "abc",
            "msg": "Input should be a valid integer, unable to parse string as an integer"}]}))


class LocationTests(UserDataTestCase):
    URL = "/api/v1/users/location"

    def setUp(self):
        super().setUp()
        # SQLite has no PostGIS: stand-ins that show which value arrives where
        connection.ensure_connection()
        connection.connection.create_function("ST_MakePoint", 2, lambda x, y: f"{x} {y}")
        connection.connection.create_function("ST_SetSRID", 2, lambda point, srid: f"{srid};{point}")
        with connection.cursor() as c:
            # As on the server: a geom column (the model leaves it out) and created_at filled by the database
            c.execute("DROP TABLE user_locations")
            c.execute("CREATE TABLE user_locations (id integer PRIMARY KEY, user_id int, geom text, accuracy real,"
                      " created_at text DEFAULT CURRENT_TIMESTAMP)")

    def rows(self):
        with connection.cursor() as c:
            c.execute("SELECT user_id, geom, accuracy FROM user_locations")
            return c.fetchall()

    def test_save(self):
        resp = self.call("post", self.URL, {"latitude": 18.52, "longitude": 73.85, "accuracy": 14.2, "user_id": 99})
        self.assertEqual(resp.json(), {"success": True})
        self.assertEqual(self.rows(), [(self.user.id, "4326;73.85 18.52", 14.2)])

    def test_invalid(self):
        resp = self.call("post", self.URL, {"latitude": 95, "longitude": 73.85})
        self.assertEqual((resp.status_code, resp.json()), (400, {"detail": [
            {"field": "latitude", "message": "Input should be less than or equal to 90"},
            {"field": "accuracy", "message": "Field required"}]}))
        self.assertEqual(self.call("post", self.URL, []).status_code, 422)
        self.assertEqual(self.rows(), [])


class FeedbackTests(UserDataTestCase):
    URL = "/api/v1/feedback"

    def test_save(self):
        resp = self.call("post", self.URL, {
            "rating": "good", "feature": "App speed", "details": "  Nice  ", "mobile": "911111111111",
            "meta": {"source": "profile", "platform": "android", "submitted_at": "2026-12-02T10:00:00Z"}})
        self.assertEqual((resp.status_code, resp.json()), (201, {"ok": True}))
        row = Feedback.objects.get()
        self.assertEqual((row.user, row.mobile, row.details, row.platform),
                         (self.user, self.user.mobile, "Nice", "android"))

    def test_five_per_hour_per_user(self):
        self.assertEqual(self.call("post", self.URL, {"rating": "bad"}).status_code, 422)  # not counted
        for _ in range(5):
            self.assertEqual(self.call("post", self.URL, {"rating": "poor"}).status_code, 201)
        resp = self.call("post", self.URL, {"rating": "poor"})
        self.assertEqual((resp.status_code, resp.json()), (429, {"error": "Rate limit exceeded: 5 per 1 hour"}))
        self.assertEqual(self.call("post", self.URL, {"rating": "poor"}, user=self.other).status_code, 201)
