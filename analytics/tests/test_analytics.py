"""
Recording routes run against the test database; the statistics are PostgreSQL SQL, so there the database
answer is replaced (analytics.services.sql.fetch_all) and the tests check what is asked and what is replied.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings

from accounts.models import User
from accounts.services.tokens import _encode, create_access_token
from analytics.models import Event, Visit
from analytics.services import tracking

ADMIN = "919111111111"
UTC = timezone.utc


@override_settings(ADMIN_MOBILES={ADMIN})
class AnalyticsTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create(mobile="919876543210")
        self.admin = User.objects.create(mobile=ADMIN)

    def headers(self, user):
        return {"Authorization": f"Bearer {create_access_token(user)}"} if user else {}

    def post(self, path, body, user=None, **headers):
        return self.client.post(path, body, content_type="application/json",
                                headers={**self.headers(user or self.user), **headers})

    def get(self, path, user=None, **params):
        return self.client.get(path, params, headers=self.headers(user or self.admin))


class TrackingTests(AnalyticsTestCase):
    CHROME = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36"

    def setUp(self):
        super().setUp()
        self.later = patch("analytics.services.tracking.fill_in_place_later").start()
        self.located = patch("analytics.services.tracking.set_location").start()
        self.addCleanup(patch.stopall)

    def start_visit(self, user=None):
        return self.post("/api/analytics/track/visit", {"entry_url": "app://map", "user_agent": self.CHROME,
                                                        "screen_width": 412}, user, **{"X-Forwarded-For": "49.36.1.2, 10.0.0.1"})

    def test_visit(self):
        resp = self.start_visit()
        data = resp.json()
        self.assertEqual(resp.status_code, 201)
        self.assertEqual({k: data[k] for k in ("ip_address", "country", "city", "user_id")},
                         {"ip_address": "49.36.1.2", "country": None, "city": None, "user_id": self.user.id})
        visit = Visit.objects.get()
        self.assertEqual((visit.session_id, visit.device, visit.screen_width), (data["session_id"], "Pixel 8", 412))
        self.assertTrue(visit.browser.startswith("Chrome Mobile 126"))
        self.later.assert_called_once_with(visit.id, "49.36.1.2")

    def test_event_and_heartbeat(self):
        session = self.start_visit().json()["session_id"]
        resp = self.post("/api/analytics/track/event", {
            "session_id": session, "event_type": "search", "event_category": "feature", "event_name": "Wagholi",
            "event_data": {"q": "Wagholi"}, "latitude": 18.58, "longitude": 73.97})
        self.assertEqual(resp.status_code, 201)
        self.assertEqual({k: resp.json()[k] for k in ("event_type", "event_name")},
                         {"event_type": "search", "event_name": "Wagholi"})
        self.assertEqual(Event.objects.get().event_data, {"q": "Wagholi"})
        self.located.assert_called_once_with("events", resp.json()["id"], 18.58, 73.97)

        resp = self.post("/api/analytics/track/heartbeat", {"session_id": session, "duration": 95})
        self.assertEqual(resp.json(), {"status": "updated", "session_id": session})
        self.assertEqual(Visit.objects.get().session_duration, 95)

    def test_errors(self):
        session = self.start_visit().json()["session_id"]
        event = {"session_id": session, "event_type": "zoom", "event_category": "map", "event_name": "z"}
        other = User.objects.create(mobile="919000000000")
        self.assertEqual(self.post("/api/analytics/track/event", event, other).json(),
                         {"detail": "Unauthorized - visit does not belong to user"})
        self.assertEqual(self.post("/api/analytics/track/heartbeat", {"session_id": "x", "duration": 1}).json(),
                         {"detail": "Session not found"})
        self.assertEqual(self.post("/api/analytics/track/event", {**event, "latitude": 100}).json()["detail"][0]["type"],
                         "less_than_equal")
        self.assertEqual(self.client.post("/api/analytics/track/visit", {}, content_type="application/json").json(),
                         {"detail": "Not authenticated"})
        no_id = _encode(self.user.mobile, "access", timedelta(minutes=5), {})
        resp = self.client.post("/api/analytics/track/visit", {"entry_url": "x"}, content_type="application/json",
                                headers={"Authorization": f"Bearer {no_id}"})
        # refused by the login check itself now (tokens without a user id are no longer valid anywhere)
        self.assertEqual((resp.status_code, resp.json()), (401, {"detail": "Session is no longer valid. Please log in again."}))
        self.assertEqual(self.post("/api/analytics/track/visit", {}).json(), {"detail": [
            {"type": "missing", "loc": ["body", "entry_url"], "msg": "Field required", "input": {}}]})

    def test_place_of_ip(self):
        self.assertEqual(tracking.place_of_ip("127.0.0.1")["country"], "Local")
        with patch("analytics.services.tracking.requests.get") as api:
            api.return_value.status_code = 200
            api.return_value.json.return_value = {"status": "success", "country": "India", "regionName": "Maharashtra",
                                                  "city": "Pune", "lat": 18.5, "lon": 73.8}
            self.assertEqual(tracking.place_of_ip("49.36.1.2"), {"country": "India", "region": "Maharashtra",
                                                                 "city": "Pune", "latitude": 18.5, "longitude": 73.8})


class FakeDatabase(AnalyticsTestCase):
    """Answers chosen by a piece of the SQL"""

    def setUp(self):
        super().setUp()
        self.answers = {}
        self.db = patch("analytics.services.sql.fetch_all", side_effect=self.answer).start()
        self.addCleanup(patch.stopall)

    def answer(self, database, sql, params=None):
        flat = " ".join(sql.split())
        for piece, rows in self.answers.items():
            if piece in flat:
                return [dict(r) for r in rows]
        return [{"count": 0}] if flat.startswith(("SELECT COUNT(", "SELECT COALESCE(")) else []

    def sql_with(self, piece):
        return next((" ".join(c.args[1].split()), c.args[2]) for c in self.db.call_args_list if piece in " ".join(c.args[1].split()))


class StatsTests(FakeDatabase):
    def test_overview_for_logged_in_users(self):
        self.answers = {
            "COUNT(DISTINCT ip_address)": [{"visits": 10, "visitors": 4, "duration": Decimal("61.5000")}],
            "GROUP BY country": [{"country": "India", "count": 9}],
            "EXTRACT(HOUR": [{"hour": Decimal("9"), "count": 3}],
            "AS visits FROM visits": [{"date": date(2026, 12, 1), "visits": 10}],
        }
        data = self.get("/api/analytics/stats/overview", self.user, days=7).json()
        self.assertEqual((data["total_visits"], data["unique_visitors"], data["avg_session_duration"]), (10, 4, 61.5))
        self.assertEqual((data["top_countries"], data["visits_by_hour"], data["visits_trend"]),
                         ([{"country": "India", "count": 9}], [{"hour": 9, "count": 3}], [{"date": "2026-12-01", "visits": 10}]))
        sql, params = self.sql_with("EXTRACT(HOUR")
        self.assertIn("created_at AT TIME ZONE %(db_tz)s", sql)
        self.assertEqual(params["db_tz"], "UTC")

    def test_live(self):
        self.answers = {"GROUP BY u.id": [{"id": 4, "name": None, "mobile": "919876543210", "event_count": 3,
                                           "last_event_time": datetime(2026, 12, 2, 6, 0, tzinfo=UTC)}]}
        data = self.get("/api/analytics/stats/live").json()
        self.assertEqual(data["active_users"], [{"user_id": 4, "name": "Unknown", "mobile": "919876543210",
                                                 "last_seen": "2026-12-02 11:30:00", "request_count": 3}])

    def test_daily_active_users(self):
        self.assertEqual(self.get("/api/analytics/stats/daily-active-users", date="2-12-2026").json(),
                         {"error": "Invalid date format. Use YYYY-MM-DD", "example": "2025-06-20"})
        self.assertEqual(self.get("/api/analytics/stats/daily-active-users", date="2999-01-01").json()["error"],
                         "Cannot query future dates")
        self.answers = {"ORDER BY last_visit DESC": [{
            "user_id": 4, "user_name": "Asha", "mobile": "919876543210", "visit_count": 2, "event_count": 5,
            "first_visit": datetime(2026, 12, 1, 4, 0, tzinfo=UTC), "last_visit": datetime(2026, 12, 1, 5, 0, tzinfo=UTC)}]}
        data = self.get("/api/analytics/stats/daily-active-users", date="2026-12-01", limit=9999).json()
        self.assertEqual((data["limit_requested"], data["users"][0]["first_visit"]), (500, "2026-12-01 09:30:00"))
        self.assertEqual(self.sql_with("ORDER BY last_visit DESC")[1]["start"], datetime(2026, 12, 1, tzinfo=UTC))

    def test_daily_active_users_range(self):
        url = "/api/analytics/stats/daily-active-users-range"
        self.assertEqual(self.get(url, from_date="2026-12-02", to_date="2026-12-01").json()["error"],
                         "from_date must be before or equal to to_date")
        self.assertEqual(self.get(url, from_date="2026-01-01", to_date="2026-12-01").json()["requested_days"], 335)
        self.answers = {"user_id IS NOT NULL": [{"count": 3}], "COUNT(id) FROM visits": [{"count": 3}],
                        "AS visit_date": [
            {"visit_date": date(2026, 12, 1), "user_id": 4, "user_name": "Asha", "mobile": "91", "visit_count": 1,
             "event_count": 0, "first_visit": None, "last_visit": None},
            {"visit_date": date(2026, 11, 30), "user_id": 4, "user_name": "Asha", "mobile": "91", "visit_count": 2,
             "event_count": 0, "first_visit": None, "last_visit": None}]}
        data = self.get(url, from_date="2026-11-30", to_date="2026-12-01").json()
        self.assertEqual((data["total_unique_users"], data["days_with_data"], data["daily_breakdown"][0]["date"]),
                         (1, 2, "2026-12-01"))
        self.assertEqual(self.sql_with("AS visit_date")[1]["start"], datetime(2026, 11, 29, 18, 30, tzinfo=UTC))


class DashboardTests(FakeDatabase):
    ADMIN_ONLY = ["stats/live", "stats/daily-active-users", "stats/daily-active-users-range", "dashboard/user-stats",
                  "user/9876543210", "summary", "registrations", "events", "sessions", "usage", "subscriptions",
                  "retention", "locations", "locations/points", "locations/4"]

    def test_admins_only(self):
        for route in self.ADMIN_ONLY:
            url = f"/api/analytics/{route}"
            self.assertEqual(self.client.get(url).json(), {"detail": "Not authenticated"}, url)
            self.assertEqual(self.get(url, self.user).json(), {"detail": "Admin access required."}, url)

    def test_summary(self):
        self.answers = {"COUNT(*) FROM users WHERE DATE": [{"count": 3}], "COUNT(*) FROM users": [{"count": 50}]}
        data = self.get("/api/analytics/summary").json()
        self.assertEqual((data["total_users"], data["new_today"], data["today_delta_pct"]), (50, 3, 0.0))
        self.answers = {"COUNT(*) FROM users WHERE DATE": [{"count": 0}]}
        self.assertIsNone(self.get("/api/analytics/summary").json()["today_delta_pct"])

    def test_every_day_listed(self):
        today = datetime.now(UTC).date()
        self.answers = {"FROM users WHERE": [{"day": today, "count": 2}]}
        data = self.get("/api/analytics/registrations", days=3).json()
        self.assertEqual(data["data"], [{"date": str(today - timedelta(days=2)), "count": 0},
                                        {"date": str(today - timedelta(days=1)), "count": 0},
                                        {"date": str(today), "count": 2}])
        self.answers = {"FROM visits WHERE": [{"day": today, "sessions": 2, "unique_users": 1,
                                               "avg_duration_sec": Decimal("30.3333333333333333")}]}
        data = self.get("/api/analytics/sessions", days=2).json()["data"]
        self.assertEqual(data, [{"date": str(today - timedelta(days=1)), "sessions": 0, "unique_users": 0, "avg_duration_sec": 0},
                                {"date": str(today), "sessions": 2, "unique_users": 1, "avg_duration_sec": 30.3}])
        self.assertEqual(self.get("/api/analytics/registrations", days=91).json()["detail"][0]["type"], "less_than_equal")

    def test_usage_and_retention(self):
        self.answers = {
            "JOIN users u": [{"mobile": "91", "name": None, "landinfo": 1, "satellite": 0, "elevation": 0, "download": 2,
                              "asr": 0, "spatial": 0, "total": 3}],
            "FROM user_usage": [{"landinfo": 5, "satellite": 1, "elevation": 0, "download": 2, "asr": 3, "spatial": 4}],
        }
        data = self.get("/api/analytics/usage").json()
        self.assertEqual(list(data["totals"]), ["landinfo", "satellite", "elevation", "downloads", "asr", "spatial"])
        self.assertEqual(data["top_users"][0]["downloads"], 2)
        self.answers = {"reg_day": [{"reg_day": date(2026, 12, 1), "registered": 3, "returned": 1}]}
        self.assertEqual(self.get("/api/analytics/retention").json()["data"],
                         [{"date": "2026-12-01", "registered": 3, "returned": 1, "retention_pct": 33.3}])

    def test_user_activity(self):
        self.answers = {"e.event_data": [{"created_at": datetime(2026, 12, 1, 5, tzinfo=UTC), "event_type": "search",
                                          "event_category": "feature", "event_name": "x", "event_data": {"q": 1}}]}
        data = self.get("/api/analytics/user/9876543210", from_date="2026-11-01", to_date="2026-12-01").json()
        self.assertEqual((data["user"]["id"], data["period"], data["events"][0]["timestamp"]),
                         (self.user.id, {"from": "2026-11-01", "to": "2026-12-01"}, "2026-12-01T05:00:00+00:00"))
        self.assertEqual(self.get("/api/analytics/user/9000000000").json(), {"detail": "User not found"})

    def test_locations(self):
        self.answers = {"DISTINCT ON": [{"user_id": 4, "name": "A", "mobile": "91", "latitude": 18.5, "longitude": 73.9,
                                         "accuracy": 5.0, "last_seen": datetime(2026, 12, 1, tzinfo=UTC), "points": 7}]}
        data = self.get("/api/analytics/locations", from_date="2026-12-01", to_date="2026-12-01",
                        from_time="22:00", to_time="06:00").json()
        self.assertEqual((data["total_points"], data["users"][0]["last_seen"]), (7, "2026-12-01T00:00:00+00:00"))
        sql, params = self.sql_with("DISTINCT ON")
        self.assertIn(">= %(from_min)s OR", sql)
        self.assertEqual((params["from_min"], params["to_min"], params["start"]),
                         (1320, 360, datetime(2026, 11, 30, 18, 30, tzinfo=UTC)))
        self.assertEqual(self.get("/api/analytics/locations", from_time="7pm").json(),
                         {"detail": "Invalid time '7pm', expected HH:MM"})
        self.assertEqual(self.get("/api/analytics/locations", from_date="2026-12-02", to_date="2026-12-01").json(),
                         {"detail": "from_date must be on or before to_date"})

    def test_points_and_one_user(self):
        moment = datetime(2026, 12, 1, tzinfo=UTC)
        self.answers = {"FROM user_locations l": [{"user_id": 4, "name": "A", "mobile": "91", "latitude": 1.0,
                                                   "longitude": 2.0, "accuracy": None, "created_at": moment}] * 3}
        data = self.get("/api/analytics/locations/points", limit=2, mobile="+91 98").json()
        self.assertEqual((data["truncated"], len(data["points"]), data["points"][0]),
                         (True, 2, [4, 1.0, 2.0, None, 1796083200000]))
        self.assertEqual(self.sql_with("FROM user_locations l")[1]["mobile"], "%9198%")
        self.answers = {"WHERE user_id = %(uid)s": [{"latitude": 1.0, "longitude": 2.0, "accuracy": 3.0, "created_at": moment}]}
        self.assertEqual(self.get("/api/analytics/locations/4").json()["points"],
                         [{"latitude": 1.0, "longitude": 2.0, "accuracy": 3.0, "timestamp": "2026-12-01T00:00:00+00:00"}])
        self.assertEqual(self.get("/api/analytics/locations/abc").json()["detail"][0]["loc"], ["path", "user_id"])
