"""
SQL helpers for the statistics. The old server counted "days" in the database's own time zone
(DATE(created_at)); Django always talks to the database in UTC, so the days are taken in
DB_TIME_ZONE (.env) explicitly: local("created_at") gives the same days as before.
"""
from datetime import timedelta, timezone

from django.conf import settings

from common.db import fetch_all

IST = timezone(timedelta(hours=5, minutes=30))  # India has no daylight saving time


def local(column: str) -> str:
    return f"({column} AT TIME ZONE %(db_tz)s)"


def rows(sql: str, **params) -> list[dict]:
    return fetch_all("default", sql, {"db_tz": settings.DB_TIME_ZONE, **params})


def value(sql: str, **params):
    """The first column of the first row (for COUNT, SUM, ...)"""
    return next(iter(rows(sql, **params)[0].values()))


def ist_text(moment) -> str | None:
    return moment.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S") if moment else None
