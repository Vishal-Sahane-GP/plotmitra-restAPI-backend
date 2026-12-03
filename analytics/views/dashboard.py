"""
The admin analytics dashboard (FastAPI's routes/analytics_dashboard.py). These answers contain users'
names, mobile numbers and locations, so all of them need an admin login (FastAPI left them open).
"""
from datetime import date, datetime, time, timedelta, timezone

from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import User
from accounts.services.tokens import require_admin
from analytics.schemas import (
    DaysQuery,
    EventDaysQuery,
    LocationsQuery,
    PeriodQuery,
    PointsQuery,
    RetentionQuery,
    UserIdPath,
    UserLocationsQuery,
)
from analytics.services.sql import IST, local, rows, value
from common.exceptions import ApiError
from common.validation import parse_path, parse_query


def today_utc() -> date:
    return datetime.now(timezone.utc).date()


def days_ago(n: int) -> date:
    return today_utc() - timedelta(days=n)


def parse_date(text: str | None, fallback: date) -> date:
    try:
        return datetime.strptime(text, "%Y-%m-%d").date() if text else fallback
    except ValueError:
        raise ApiError(400, f"Invalid date '{text}', expected YYYY-MM-DD")


def period(query: PeriodQuery) -> tuple[date, date, datetime, datetime]:
    """Default: the 30 days up to today (UTC days, from 00:00 of the first to the end of the last)"""
    to_day = parse_date(query.to_date, today_utc())
    from_day = parse_date(query.from_date, to_day - timedelta(days=30))
    return (from_day, to_day, datetime.combine(from_day, time.min, tzinfo=timezone.utc),
            datetime.combine(to_day, time.max, tzinfo=timezone.utc))


def every_day(days: int, counted: dict, empty) -> list[dict]:
    """One entry per day up to today, also for days without data"""
    result = []
    for i in range(days):
        day = str(days_ago(days - 1 - i))
        found = counted.get(day, empty)
        result.append({"date": day, **found} if isinstance(found, dict) else {"date": day, "count": found})
    return result


class UserStats(APIView):
    def get(self, request):
        require_admin(request)
        from_day, to_day, start, end = period(parse_query(request, PeriodQuery))
        daily, by_date = [], {}
        for r in rows(f"""
            SELECT DATE({local("e.created_at")}) AS date, e.event_type, COUNT(e.id) AS count,
                   COUNT(DISTINCT v.ip_address) AS unique_users
            FROM events e JOIN visits v ON e.visit_id = v.id
            WHERE e.created_at BETWEEN %(start)s AND %(end)s
            GROUP BY 1, 2 ORDER BY 1
        """, start=start, end=end):
            day = str(r["date"])
            if day not in by_date:
                by_date[day] = {"date": day, "total_events": 0, "unique_users": r["unique_users"], "breakdown": []}
                daily.append(by_date[day])
            by_date[day]["breakdown"].append({"event_type": r["event_type"], "count": r["count"]})
            by_date[day]["total_events"] += r["count"]
        return Response({
            "total_users": User.objects.count(),
            "period": {"from": from_day.isoformat(), "to": to_day.isoformat()},
            "daily_stats": daily,
        })


class UserActivity(APIView):
    def get(self, request, mobile):
        require_admin(request)
        query = parse_query(request, PeriodQuery)
        user = User.objects.filter(mobile=mobile if mobile.startswith("91") else f"91{mobile}").first()
        if not user:
            raise ApiError(404, "User not found")
        from_day, to_day, start, end = period(query)
        events = rows("""
            SELECT e.created_at, e.event_type, e.event_category, e.event_name, e.event_data
            FROM events e JOIN visits v ON e.visit_id = v.id
            WHERE v.user_id = %(user_id)s AND e.created_at BETWEEN %(start)s AND %(end)s
            ORDER BY e.created_at DESC
        """, user_id=user.id, start=start, end=end)
        return Response({
            "user": {"id": user.id, "mobile": user.mobile, "name": user.name, "email": user.email},
            "period": {"from": from_day.isoformat(), "to": to_day.isoformat()},
            "total_events": len(events),
            "events": [{
                "timestamp": e["created_at"].isoformat(),
                "type": e["event_type"],
                "category": e["event_category"],
                "name": e["event_name"],
                "details": e["event_data"],
            } for e in events],
        })


class Summary(APIView):
    def get(self, request):
        require_admin(request)
        today = today_utc()
        on_day = lambda table, column="created_at": f"SELECT COUNT(*) FROM {table} WHERE DATE({local(column)}) = %(d)s"
        new_today = value(on_day("users"), d=today)
        new_yesterday = value(on_day("users"), d=today - timedelta(days=1))
        return Response({
            "total_users": value("SELECT COUNT(*) FROM users"),
            "new_today": new_today,
            "new_yesterday": new_yesterday,
            "today_delta_pct": round((new_today - new_yesterday) / new_yesterday * 100, 1) if new_yesterday else None,
            "new_week": value(f"SELECT COUNT(*) FROM users WHERE {local('created_at')} >= %(d)s",
                              d=today - timedelta(days=7)),
            "events_today": value(on_day("events"), d=today),
            "paid_users": value("""
                SELECT COUNT(*) FROM subscriptions WHERE status = 'active' AND (expires_at IS NULL OR expires_at > now())
            """),
            "landinfo_today": value(f"""
                SELECT COALESCE(SUM(landinfo_count), 0) FROM user_usage WHERE DATE({local("updated_at")}) = %(d)s
            """, d=today),
            "sessions_today": value(f"""
                SELECT COUNT(DISTINCT session_id) FROM visits WHERE DATE({local("created_at")}) = %(d)s
            """, d=today),
        })


class Registrations(APIView):
    def get(self, request):
        require_admin(request)
        days = parse_query(request, DaysQuery).days
        counted = {str(r["day"]): r["count"] for r in rows(f"""
            SELECT DATE({local("created_at")}) AS day, COUNT(*) AS count FROM users
            WHERE DATE({local("created_at")}) >= %(since)s GROUP BY 1 ORDER BY 1
        """, since=days_ago(days - 1))}
        return Response({"days": days, "data": every_day(days, counted, 0)})


class Events(APIView):
    def get(self, request):
        require_admin(request)
        days = parse_query(request, EventDaysQuery).days
        since = days_ago(days - 1)

        def grouped(column: str, extra: str = "") -> list[dict]:
            return rows(f"""
                SELECT {column} AS value, COUNT(*) AS count FROM events
                WHERE DATE({local("created_at")}) >= %(since)s AND {column} IS NOT NULL
                GROUP BY 1 ORDER BY 2 DESC {extra}
            """, since=since)

        counted = {str(r["day"]): r["count"] for r in rows(f"""
            SELECT DATE({local("created_at")}) AS day, COUNT(*) AS count FROM events
            WHERE DATE({local("created_at")}) >= %(since)s GROUP BY 1 ORDER BY 1
        """, since=since)}
        return Response({
            "days": days,
            "by_category": [{"category": r["value"], "count": r["count"]} for r in grouped("event_category")],
            "by_type": [{"type": r["value"], "count": r["count"]} for r in grouped("event_type")],
            "top_names": [{"name": r["value"], "count": r["count"]} for r in grouped("event_name", "LIMIT 10")],
            "daywise": every_day(days, counted, 0),
        })


class Sessions(APIView):
    def get(self, request):
        require_admin(request)
        days = parse_query(request, DaysQuery).days
        counted = {str(r["day"]): {
            "sessions": r["sessions"],
            "unique_users": r["unique_users"],
            "avg_duration_sec": round(r["avg_duration_sec"] or 0, 1),
        } for r in rows(f"""
            SELECT DATE({local("created_at")}) AS day, COUNT(DISTINCT session_id) AS sessions,
                   COUNT(DISTINCT user_id) AS unique_users, AVG(session_duration) AS avg_duration_sec
            FROM visits WHERE DATE({local("created_at")}) >= %(since)s GROUP BY 1 ORDER BY 1
        """, since=days_ago(days - 1))}
        return Response({"days": days, "data": every_day(days, counted, {"sessions": 0, "unique_users": 0,
                                                                         "avg_duration_sec": 0})})


class Usage(APIView):
    FEATURES = ("landinfo", "satellite", "elevation", "download", "asr", "spatial")

    def get(self, request):
        require_admin(request)
        totals = rows(f"SELECT {', '.join(f'COALESCE(SUM({f}_count), 0) AS {f}' for f in self.FEATURES)} FROM user_usage")[0]
        top = rows(f"""
            SELECT u.mobile, u.name, {", ".join(f"uu.{f}_count AS {f}" for f in self.FEATURES)},
                   ({" + ".join(f"uu.{f}_count" for f in self.FEATURES)}) AS total
            FROM user_usage uu JOIN users u ON u.id = uu.user_id
            ORDER BY total DESC LIMIT 10
        """)
        rename = lambda r: {("downloads" if k == "download" else k): v for k, v in r.items()}
        return Response({"totals": rename(totals), "top_users": [rename(r) for r in top]})


class Subscriptions(APIView):
    def get(self, request):
        require_admin(request)
        plans = rows("""
            SELECT p.name AS plan, COUNT(*) AS total,
                   COUNT(*) FILTER (WHERE s.status = 'active' AND (s.expires_at IS NULL OR s.expires_at > now())) AS active,
                   COUNT(*) FILTER (WHERE s.expires_at BETWEEN now() AND now() + INTERVAL '7 days') AS expiring_7d,
                   COUNT(*) FILTER (WHERE s.status = 'expired' OR s.expires_at < now()) AS expired
            FROM subscriptions s JOIN plans p ON p.id = s.plan_id
            GROUP BY p.name ORDER BY active DESC
        """)
        return Response({"plans": plans, "free_users": value("""
            SELECT COUNT(*) FROM users u WHERE NOT EXISTS (SELECT 1 FROM subscriptions s WHERE s.user_id = u.id)
        """)})


class Retention(APIView):
    """Of the users who registered on a day, how many came back the next day"""

    def get(self, request):
        require_admin(request)
        days = parse_query(request, RetentionQuery).days
        data = []
        for r in rows(f"""
            SELECT DATE({local("u.created_at")}) AS reg_day, COUNT(DISTINCT u.id) AS registered,
                   COUNT(DISTINCT v.user_id) AS returned
            FROM users u
            LEFT JOIN visits v ON v.user_id = u.id
                 AND DATE({local("v.created_at")}) = DATE({local("u.created_at")}) + INTERVAL '1 day'
            WHERE DATE({local("u.created_at")}) >= %(since)s
            GROUP BY 1 ORDER BY 1
        """, since=days_ago(days - 1)):
            data.append({
                "date": str(r["reg_day"]),
                "registered": r["registered"],
                "returned": r["returned"],
                "retention_pct": round(r["returned"] / r["registered"] * 100, 1) if r["registered"] > 0 else 0,
            })
        return Response({"days": days, "data": data})


# ── user locations (sent by the app to /api/v1/users/location) ────────────────

def indian_days(query: PeriodQuery) -> tuple[date, date, datetime, datetime]:
    """Calendar days in India, both included; default the last 7 days"""
    to_day = parse_date(query.to_date, datetime.now(IST).date())
    from_day = parse_date(query.from_date, to_day - timedelta(days=6))
    if from_day > to_day:
        raise ApiError(400, "from_date must be on or before to_date")
    return (from_day, to_day, datetime.combine(from_day, time.min, tzinfo=IST),
            datetime.combine(to_day + timedelta(days=1), time.min, tzinfo=IST))


def minutes(text: str | None, fallback: int) -> int:
    """'HH:MM' -> minutes since midnight; 24:00 is the end of the day"""
    if not text:
        return fallback
    try:
        h, m = (int(x) for x in text.split(":"))
    except ValueError:
        raise ApiError(400, f"Invalid time '{text}', expected HH:MM")
    if not 0 <= h * 60 + m <= 1440:
        raise ApiError(400, f"Invalid time '{text}'")
    return h * 60 + m


def time_of_day(query: LocationsQuery) -> tuple[str, dict]:
    """Only points between from_time and to_time (Indian time) on each day; 22:00 -> 06:00 goes past midnight"""
    start, end = minutes(query.from_time, 0), minutes(query.to_time, 1440)
    if start == 0 and end == 1440:
        return "", {}
    of_day = ("(EXTRACT(HOUR FROM created_at AT TIME ZONE 'Asia/Kolkata')::int * 60"
              " + EXTRACT(MINUTE FROM created_at AT TIME ZONE 'Asia/Kolkata')::int)")
    joined = "AND" if start <= end else "OR"
    return f" AND ({of_day} >= %(from_min)s {joined} {of_day} < %(to_min)s)", {"from_min": start, "to_min": end}


def period_reply(from_day: date, to_day: date) -> dict:
    return {"from": from_day.isoformat(), "to": to_day.isoformat()}


class Locations(APIView):
    """Each user's latest position in the period"""

    def get(self, request):
        require_admin(request)
        query = parse_query(request, LocationsQuery)
        from_day, to_day, start, end = indian_days(query)
        time_sql, time_params = time_of_day(query)
        users = [{**r, "last_seen": r["last_seen"].isoformat()} for r in rows(f"""
            WITH ranged AS (
                SELECT * FROM user_locations WHERE created_at >= %(start)s AND created_at < %(end)s{time_sql}
            ),
            latest AS (
                SELECT DISTINCT ON (user_id) user_id, geom, accuracy, created_at
                FROM ranged ORDER BY user_id, created_at DESC
            ),
            counts AS (SELECT user_id, COUNT(*) AS points FROM ranged GROUP BY user_id)
            SELECT l.user_id, u.name, u.mobile, ST_Y(l.geom) AS latitude, ST_X(l.geom) AS longitude,
                   l.accuracy, l.created_at AS last_seen, c.points
            FROM latest l
            JOIN users  u ON u.id = l.user_id
            JOIN counts c ON c.user_id = l.user_id
            ORDER BY l.created_at DESC
        """, start=start, end=end, **time_params)]
        return Response({
            "period": period_reply(from_day, to_day),
            "total_users": len(users),
            "total_points": sum(u["points"] for u in users),
            "users": users,
        })


class LocationPoints(APIView):
    """Every position in the period, oldest first, as [user_id, latitude, longitude, accuracy, epoch_ms]"""

    def get(self, request):
        require_admin(request)
        query = parse_query(request, PointsQuery)
        from_day, to_day, start, end = indian_days(query)
        digits = "".join(ch for ch in (query.mobile or "") if ch.isdigit())
        found = rows(f"""
            SELECT l.user_id, u.name, u.mobile, ST_Y(l.geom) AS latitude, ST_X(l.geom) AS longitude,
                   l.accuracy, l.created_at
            FROM user_locations l JOIN users u ON u.id = l.user_id
            WHERE l.created_at >= %(start)s AND l.created_at < %(end)s{" AND u.mobile LIKE %(mobile)s" if digits else ""}
            ORDER BY l.created_at
            LIMIT %(limit)s
        """, start=start, end=end, limit=query.limit + 1, mobile=f"%{digits}%")
        users, points = {}, []
        for r in found[:query.limit]:
            users.setdefault(r["user_id"], {"name": r["name"], "mobile": r["mobile"]})
            points.append([r["user_id"], r["latitude"], r["longitude"], r["accuracy"],
                           int(r["created_at"].timestamp() * 1000)])
        return Response({
            "period": period_reply(from_day, to_day),
            "range_ms": [int(start.timestamp() * 1000), int(end.timestamp() * 1000)],
            "truncated": len(found) > query.limit,
            "users": users,
            "points": points,
        })


class UserLocations(APIView):
    """One user's positions, newest first"""

    def get(self, request, user_id):
        require_admin(request)
        user_id = parse_path(UserIdPath, user_id=user_id).user_id
        query = parse_query(request, UserLocationsQuery)
        from_day, to_day, start, end = indian_days(query)
        time_sql, time_params = time_of_day(query)
        return Response({
            "user_id": user_id,
            "period": period_reply(from_day, to_day),
            "points": [{"latitude": r["latitude"], "longitude": r["longitude"], "accuracy": r["accuracy"],
                        "timestamp": r["created_at"].isoformat()} for r in rows(f"""
                SELECT ST_Y(geom) AS latitude, ST_X(geom) AS longitude, accuracy, created_at
                FROM user_locations
                WHERE user_id = %(uid)s AND created_at >= %(start)s AND created_at < %(end)s{time_sql}
                ORDER BY created_at DESC
                LIMIT %(limit)s
            """, uid=user_id, start=start, end=end, limit=query.limit, **time_params)],
        })
