"""
Recording what users do in the app (visit, event, heartbeat) and the statistics on it
(FastAPI's routes/analytics.py, the active half of the file)
"""
import logging
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone

from django.db.models import Value
from django.db.models.functions import Greatest
from django.utils import timezone as dj_timezone
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.services.tokens import get_current_user, require_admin
from analytics.models import Event, Visit
from analytics.schemas import (
    AnalyticsStats,
    DailyUsersQuery,
    DailyUsersRangeQuery,
    EventCreate,
    EventResponse,
    LiveStats,
    OverviewQuery,
    SessionHeartbeat,
    VisitCreate,
    VisitResponse,
)
from analytics.services import tracking
from analytics.services.sql import IST, ist_text, local, rows, value
from common.exceptions import ApiError, unauthorized, unexpected
from common.validation import parse_body, parse_query

logger = logging.getLogger(__name__)


def token_user_id(request) -> int:
    user_id = get_current_user(request)["payload"].get("user_id")
    if not user_id:
        raise unauthorized("Invalid token - no user_id")
    return user_id


def own_visit(session_id: str, user_id: int) -> Visit:
    visit = Visit.objects.filter(session_id=session_id).first()
    if not visit:
        raise ApiError(404, "Session not found")
    if visit.user_id != user_id:
        raise ApiError(403, "Unauthorized - visit does not belong to user")
    return visit


# ── recording (the apps call these, logged in) ────────────────────────────────

class TrackVisit(APIView):
    """Called when the app/map opens; the reply's session_id is sent with later events"""

    def post(self, request):
        current_user = get_current_user(request)
        body = parse_body(request, VisitCreate)
        user_id = current_user["payload"].get("user_id")
        if not user_id:
            raise unauthorized("Invalid token - no user_id")

        ip = tracking.client_ip(request)
        user_agent = body.user_agent or request.headers.get("User-Agent")
        visit = Visit.objects.create(
            ip_address=ip,
            user_agent=user_agent,
            **tracking.describe_user_agent(user_agent or ""),
            referrer=body.referrer,
            entry_url=body.entry_url,
            screen_width=body.screen_width,
            screen_height=body.screen_height,
            language=body.language,
            timezone=body.timezone,
            user_id=user_id,
        )
        tracking.fill_in_place_later(visit.id, ip)
        return Response(VisitResponse(
            session_id=visit.session_id, ip_address=ip, country=visit.country, city=visit.city,
            created_at=visit.created_at, user_id=visit.user_id,
        ).model_dump(mode="json"), status=201)


class TrackEvent(APIView):
    def post(self, request):
        get_current_user(request)
        body = parse_body(request, EventCreate)
        visit = own_visit(body.session_id, token_user_id(request))

        event = Event.objects.create(
            visit=visit,
            event_type=body.event_type,
            event_category=body.event_category,
            event_name=body.event_name,
            event_data=body.event_data,
            zoom_level=body.zoom_level,
        )
        if body.latitude and body.longitude:
            tracking.set_location("events", event.id, body.latitude, body.longitude)
        Visit.objects.filter(id=visit.id).update(last_activity=dj_timezone.now())
        return Response(EventResponse(
            id=event.id, event_type=event.event_type, event_name=event.event_name, created_at=event.created_at,
        ).model_dump(mode="json"), status=201)


class TrackHeartbeat(APIView):
    """How long the session has lasted so far (sent every so often while the app is open).
    Keeps the larger duration, so a late or out-of-order heartbeat can't make a session shorter."""

    def post(self, request):
        get_current_user(request)
        body = parse_body(request, SessionHeartbeat)
        visit = own_visit(body.session_id, token_user_id(request))
        Visit.objects.filter(id=visit.id).update(
            last_activity=dj_timezone.now(),
            session_duration=Greatest("session_duration", Value(body.duration)),
        )
        return Response({"status": "updated", "session_id": body.session_id})


# ── statistics ────────────────────────────────────────────────────────────────

class StatsOverview(APIView):
    """The last N days: admins only (FastAPI allowed any logged-in user)"""

    def get(self, request):
        require_admin(request)
        cutoff = datetime.now(timezone.utc) - timedelta(days=parse_query(request, OverviewQuery).days)
        totals = rows("""
            SELECT COUNT(id) AS visits, COUNT(DISTINCT ip_address) AS visitors, AVG(session_duration) AS duration
            FROM visits WHERE created_at >= %(cutoff)s
        """, cutoff=cutoff)[0]
        events_of = """
            SELECT e.event_name AS name, COUNT(e.id) AS count FROM events e JOIN visits v ON v.id = e.visit_id
            WHERE v.created_at >= %(cutoff)s AND e.event_type = %(type)s
            GROUP BY e.event_name ORDER BY count DESC LIMIT 10
        """
        return Response(AnalyticsStats(
            total_visits=totals["visits"] or 0,
            unique_visitors=totals["visitors"] or 0,
            total_events=value("""
                SELECT COUNT(e.id) FROM events e JOIN visits v ON v.id = e.visit_id WHERE v.created_at >= %(cutoff)s
            """, cutoff=cutoff) or 0,
            avg_session_duration=float(totals["duration"] or 0),
            top_countries=rows("""
                SELECT country, COUNT(id) AS count FROM visits
                WHERE created_at >= %(cutoff)s AND country IS NOT NULL
                GROUP BY country ORDER BY count DESC LIMIT 10
            """, cutoff=cutoff),
            top_cities=rows("""
                SELECT city, country, COUNT(id) AS count FROM visits
                WHERE created_at >= %(cutoff)s AND city IS NOT NULL
                GROUP BY city, country ORDER BY count DESC LIMIT 10
            """, cutoff=cutoff),
            popular_layers=[{"layer": r["name"], "count": r["count"]}
                            for r in rows(events_of, cutoff=cutoff, type="layer_toggle")],
            popular_searches=[{"query": r["name"], "count": r["count"]}
                              for r in rows(events_of, cutoff=cutoff, type="search")],
            visits_by_hour=[{"hour": int(r["hour"]), "count": r["count"]} for r in rows(f"""
                SELECT EXTRACT(HOUR FROM {local("created_at")}) AS hour, COUNT(id) AS count FROM visits
                WHERE created_at >= %(cutoff)s GROUP BY 1 ORDER BY 1
            """, cutoff=cutoff)],
            visits_trend=[{"date": str(r["date"]), "visits": r["visits"]} for r in rows(f"""
                SELECT DATE({local("created_at")}) AS date, COUNT(id) AS visits FROM visits
                WHERE created_at >= %(cutoff)s GROUP BY 1 ORDER BY 1
            """, cutoff=cutoff)],
        ).model_dump(mode="json"))


class StatsLive(APIView):
    """Sessions and users active in the last 5 minutes"""

    def get(self, request):
        require_admin(request)
        now = datetime.now(timezone.utc)
        recent = now - timedelta(minutes=5)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)
        active = rows("""
            SELECT u.id, u.name, u.mobile, MAX(e.created_at) AS last_event_time, COUNT(e.id) AS event_count
            FROM users u
            JOIN visits v ON v.user_id = u.id
            JOIN events e ON e.visit_id = v.id
            WHERE e.created_at >= %(recent)s
            GROUP BY u.id, u.name, u.mobile
            ORDER BY last_event_time DESC
        """, recent=recent)
        return Response(LiveStats(
            active_sessions=value("SELECT COUNT(DISTINCT visit_id) FROM events WHERE created_at >= %(recent)s",
                                  recent=recent) or 0,
            visits_today=value("SELECT COUNT(id) FROM visits WHERE created_at >= %(today)s", today=today) or 0,
            events_today=value("SELECT COUNT(id) FROM events WHERE created_at >= %(today)s", today=today) or 0,
            top_active_regions=[],
            active_users=[{
                "user_id": r["id"],
                "name": r["name"] or "Unknown",
                "mobile": r["mobile"] or "N/A",
                "last_seen": ist_text(r["last_event_time"]),
                "request_count": r["event_count"],
            } for r in active],
        ).model_dump(mode="json"))


def users_of_visits(start, end, per_day: bool, limit: int | None = None) -> list[dict]:
    """Users with a visit between start and end, with their visit and event counts"""
    day = f"DATE({local('v.created_at')})"
    return rows(f"""
        SELECT {day + " AS visit_date," if per_day else ""}
               u.id AS user_id, u.name AS user_name, u.mobile,
               COUNT(DISTINCT v.id) AS visit_count, COUNT(e.id) AS event_count,
               MIN(v.created_at) AS first_visit, MAX(v.created_at) AS last_visit
        FROM visits v
        JOIN users u ON v.user_id = u.id
        LEFT JOIN events e ON e.visit_id = v.id
        WHERE v.created_at >= %(start)s AND v.created_at <= %(end)s
        GROUP BY {day + "," if per_day else ""} u.id, u.name, u.mobile
        ORDER BY {day + " DESC, u.id" if per_day else "last_visit DESC"}
        {"LIMIT %(limit)s" if limit else ""}
    """, start=start, end=end, limit=limit)


def user_entry(r: dict) -> dict:
    return {
        "user_id": r["user_id"],
        "user_name": r["user_name"] or "Unknown",
        "mobile": r["mobile"] or "N/A",
        "visit_count": r["visit_count"],
        "event_count": r["event_count"],
        "first_visit": ist_text(r["first_visit"]),
        "last_visit": ist_text(r["last_visit"]),
    }


def count_in_range(start, end) -> tuple[int, int]:
    """Visits, and events of those visits, between start and end"""
    visits = value("SELECT COUNT(id) FROM visits WHERE created_at >= %(start)s AND created_at <= %(end)s",
                   start=start, end=end) or 0
    events = value("""
        SELECT COUNT(e.id) FROM events e JOIN visits v ON v.id = e.visit_id
        WHERE v.created_at >= %(start)s AND v.created_at <= %(end)s
    """, start=start, end=end) or 0
    return visits, events


class DailyActiveUsers(APIView):
    """Users who opened the app on one day (a UTC day, as before). Problems are answered with 200 + "error", as before."""

    def get(self, request):
        require_admin(request)
        query = parse_query(request, DailyUsersQuery)
        try:
            limit = min(max(query.limit, 1), 500)
            today = datetime.now(timezone.utc).date()
            if query.date:
                try:
                    day = datetime.strptime(query.date, "%Y-%m-%d").date()
                except ValueError:
                    return Response({"error": "Invalid date format. Use YYYY-MM-DD", "example": "2025-06-20"})
            else:
                day = today
            if day > today:
                return Response({"error": "Cannot query future dates", "provided_date": str(day), "today": str(today)})

            start = datetime.combine(day, time.min, tzinfo=timezone.utc)
            end = datetime.combine(day, time.max, tzinfo=timezone.utc)
            visits, events = count_in_range(start, end)
            users = [user_entry(r) for r in users_of_visits(start, end, per_day=False, limit=limit)]
            return Response({
                "date": str(day),
                "total_unique_users": len(users),
                "total_visits_on_date": visits,
                "total_events_on_date": events,
                "limit_requested": limit,
                "users": users,
            })
        except Exception as e:
            logger.exception("Error in daily active users")
            return Response({"error": unexpected(e)[1], "message": "Failed to fetch daily active users"})


class DailyActiveUsersRange(APIView):
    """
    Users per day for up to 91 Indian days. (On the old server this route always failed with
    500, because its debug printing of emoji crashed on the Windows console.)
    """

    def get(self, request):
        require_admin(request)
        query = parse_query(request, DailyUsersRangeQuery)
        try:
            return Response(self.answer(query))
        except Exception as e:
            logger.exception("Error in daily range query")
            return Response({"error": unexpected(e)[1], "message": "Failed to fetch daily active users range"})

    def answer(self, query: DailyUsersRangeQuery) -> dict:
        limit = min(max(query.limit, 1), 500)
        example = "from_date=2026-06-10&to_date=2026-06-20"
        if not query.from_date or not query.to_date:
            return {"error": "from_date and to_date are required", "format": "YYYY-MM-DD", "example": example}
        try:
            first = datetime.strptime(query.from_date.strip(), "%Y-%m-%d").date()
            last = datetime.strptime(query.to_date.strip(), "%Y-%m-%d").date()
        except ValueError:
            return {"error": "Invalid date format", "required_format": "YYYY-MM-DD", "example": example}
        if first > last:
            return {"error": "from_date must be before or equal to to_date",
                    "provided": f"{query.from_date} to {query.to_date}"}
        today = datetime.now(IST).date()
        if first > today:
            return {"error": "Cannot query future dates", "from_date": str(first), "today_ist": str(today)}
        if (last - first).days > 90:
            return {"error": "Date range too large. Maximum 90 days allowed",
                    "requested_days": (last - first).days + 1, "max_days": 90}
        last = min(last, today)

        start = datetime.combine(first, time.min, tzinfo=IST).astimezone(timezone.utc)
        end = datetime.combine(last, time.max, tzinfo=IST).astimezone(timezone.utc)
        heading = {"date_range": f"{query.from_date} to {query.to_date}", "total_days": (last - first).days + 1}

        visits, events = count_in_range(start, end)
        if visits == 0:
            span = rows("SELECT MIN(created_at) AS first, MAX(created_at) AS last FROM visits")[0]
            return {**heading, "total_visits_in_range": 0, "message": "No visits found in this date range",
                    "available_data_range_ist": {
                        "from": str(span["first"].astimezone(IST).date()) if span["first"] else "No data",
                        "to": str(span["last"].astimezone(IST).date()) if span["last"] else "No data",
                    }, "daily_breakdown": []}
        with_user = value("""
            SELECT COUNT(id) FROM visits WHERE created_at >= %(start)s AND created_at <= %(end)s AND user_id IS NOT NULL
        """, start=start, end=end) or 0
        if with_user == 0:
            return {**heading, "total_visits_in_range": visits,
                    "message": "Visits exist but none have user_id assigned",
                    "debug_info": "Make sure your /track/visit endpoint assigns user_id from token",
                    "daily_breakdown": []}

        by_date = defaultdict(list)
        for r in users_of_visits(start, end, per_day=True):
            by_date[str(r["visit_date"])].append(user_entry(r))
        breakdown = [{"date": d, "total_unique_users": len(by_date[d][:limit]), "users": by_date[d][:limit]}
                     for d in sorted(by_date, reverse=True)]
        return {
            "date_range": heading["date_range"],
            "timezone": "IST (Asia/Kolkata)",
            "total_days": heading["total_days"],
            "total_unique_users": len({u["user_id"] for users in by_date.values() for u in users}),
            "total_visits_in_range": visits,
            "total_events_in_range": events,
            "limit_per_day": limit,
            "days_with_data": len(breakdown),
            "daily_breakdown": breakdown,
        }
