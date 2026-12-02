"""Plain SQL for the land data: large existing tables with PostGIS and text-similarity queries"""
from django.db import connections


def fetch_all(database: str, sql: str, params: dict | None = None) -> list[dict]:
    """
    Rows as dicts. database: "default", "bpmc" (plots, villages) or "asr" (land rates).
    Parameters are written %(name)s; a % that belongs to the SQL is written %%.
    """
    with connections[database].cursor() as cursor:
        cursor.execute(sql, params or {})
        columns = [c[0] for c in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]


def fetch_one(database: str, sql: str, params: dict | None = None) -> dict | None:
    rows = fetch_all(database, sql, params)
    return rows[0] if rows else None


def escape_like(value: str) -> str:
    """So that % and _ typed by a user are ordinary characters in LIKE / ILIKE"""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
