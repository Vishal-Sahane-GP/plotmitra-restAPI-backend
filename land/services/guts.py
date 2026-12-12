"""
Gut numbers of one village for the app's search. Read-only.

The app sends the village, taluka and district as villagesmh names (English). all_features stores its own
names, which can be spelled differently, so the plots are found by the village's shape, not by name:
plots inside the village box (GIST index on all_features.geom) whose inside point lies in the village.
"""
from django.db import connections, transaction

from common.db import escape_like, fetch_all

MAX_RESULTS = 50

SQL = """
    WITH village AS (
        SELECT geom FROM public.villagesmh
        WHERE LOWER(TRIM(village))  = LOWER(%(village)s)
          AND LOWER(TRIM(taluka))   = LOWER(%(taluka)s)
          AND LOWER(TRIM(district)) = LOWER(%(district)s)
    ),
    pieces AS (
        SELECT TRIM(f.guts) AS gut, f.geom
        FROM public.all_features f, village v
        WHERE f.geom && v.geom
          AND TRIM(f.guts) LIKE %(prefix)s
          AND TRIM(f.guts) <> ''
          AND ST_Intersects(v.geom, ST_PointOnSurface(f.geom))
    ),
    largest AS (
        -- A gut can have several pieces: its point comes from the biggest one
        SELECT DISTINCT ON (gut) gut, ST_PointOnSurface(geom) AS point
        FROM pieces ORDER BY gut, ST_Area(geom) DESC
    ),
    box AS (
        SELECT gut, ST_Extent(geom) AS extent FROM pieces GROUP BY gut
    )
    SELECT l.gut, ST_Y(l.point) AS lat, ST_X(l.point) AS lng,
           ST_XMin(b.extent) AS min_lon, ST_YMin(b.extent) AS min_lat,
           ST_XMax(b.extent) AS max_lon, ST_YMax(b.extent) AS max_lat
    FROM largest l JOIN box b USING (gut)
    ORDER BY NULLIF(SUBSTRING(l.gut FROM '^[0-9]+'), '')::bigint NULLS LAST, l.gut
    LIMIT %(limit)s
"""


def _rows(params: dict) -> list[dict]:
    """At most 5 seconds on the live database (503 "took too long" above that, through the exception handler)"""
    with transaction.atomic(using="bpmc"):
        with connections["bpmc"].cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout = '5s'")
        return fetch_all("bpmc", SQL, params)


def search(village: str, taluka: str, district: str, q: str) -> list[dict]:
    """[{"gut", "lat", "lng", "bounds"}], sorted by number; [] when the village or the gut is not found"""
    rows = _rows({
        "village": village, "taluka": taluka, "district": district,
        "prefix": f"{escape_like(q)}%", "limit": MAX_RESULTS,
    })
    return [{
        "gut": r["gut"],
        "lat": r["lat"],
        "lng": r["lng"],
        "bounds": [[r["min_lon"], r["min_lat"]], [r["max_lon"], r["max_lat"]]],
    } for r in rows]
