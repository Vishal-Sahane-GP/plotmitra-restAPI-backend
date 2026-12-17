"""
RERA projects near a point, from the separate maharera database (schema "rera", created by schema.sql
and filled by the Excel importer). The source has no LP numbers, layout boundaries or road data (only boundary text), so a
"layout" is a RERA project: lp_number is its RERA registration number and geometry is its point.
"""
import json
import logging
import re

from django.db import OperationalError
from django.utils.connection import ConnectionDoesNotExist

from common.db import fetch_all
from common.exceptions import DATABASE_DOWN, ApiError
from layouts.services.documents import documents_of

logger = logging.getLogger(__name__)

MAX_RESULTS = 100  # the nearest ones; layouts_found still counts all within the radius

# ST_DWithin on geom::geography uses the project_geog_idx index; distances are in metres
NEARBY_SQL = """
    WITH here AS (SELECT ST_SetSRID(ST_MakePoint(%(lon)s, %(lat)s), 4326)::geography AS pt)
    SELECT p.name, p.registration_no, s.name AS status, p.registration_date, p.land_area_sqm,
           p.permissible_fsi_sqm, p.boundary_east, p.boundary_west, p.boundary_north, p.boundary_south,
           p.ulb_other_name, u.name AS ulb_type, t.name AS project_type,
           ST_AsGeoJSON(p.geom) AS geometry,
           ST_Distance(p.geom::geography, here.pt) AS distance_m,
           degrees(ST_Azimuth(here.pt, p.geom::geography)) AS bearing,
           (SELECT sum(bu.unit_count) FROM rera.building b
              JOIN rera.building_unit bu ON bu.building_id = b.id WHERE b.project_id = p.id) AS units,
           count(*) OVER () AS total
    FROM rera.project p
    CROSS JOIN here
    JOIN rera.project_status s ON s.id = p.status_id
    LEFT JOIN rera.project_type t ON t.id = p.project_type_id
    LEFT JOIN rera.ulb_type u ON u.id = p.ulb_type_id
    WHERE p.geom IS NOT NULL
      AND ST_DWithin(p.geom::geography, here.pt, %(radius)s)
    ORDER BY distance_m
    LIMIT %(limit)s
"""

COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
# Boundary text that names a road: road, Rd, rasta, marg, path / pathway, highway, NH 48 / SH-60 / MDR-40.
# \b keeps "3rd", "Sardar" and "Marginal space" out; "road" stays a plain substring to catch "Roadside", "DP-road".
ROAD = re.compile(r"road|\brd\b|\bra+sta\b|\bmarg\b|\bpath ?way\b|\bpath\b|highway|\b[ns]\.?\s?h\.?\s?-?\s?\d+|\bmdr\b", re.IGNORECASE)
SIDES = {"north": "N", "south": "S", "east": "E", "west": "W"}  # boundary_<side> column -> direction


def find_rows(lon: float, lat: float, radius_m: int) -> list[dict]:
    try:
        return fetch_all("maharera", NEARBY_SQL, {"lon": lon, "lat": lat, "radius": radius_m, "limit": MAX_RESULTS})
    except (ConnectionDoesNotExist, OperationalError):
        logger.exception("maharera database")
        raise ApiError(503, DATABASE_DOWN)


def direction(bearing: float | None) -> str | None:
    """Compass direction from the searched point to the project; None when they are the same point"""
    return None if bearing is None else COMPASS[round(bearing / 45) % 8]


def permissible_fsi(row: dict) -> float | None:
    """Built-up area the approved plan allows, in sq m; RERA stores 0 when the promoter left it blank"""
    fsi = row["permissible_fsi_sqm"]
    return round(float(fsi), 2) if fsi else None


def roads(row: dict) -> list[dict]:
    """The project's boundaries (free text from RERA) that mention a road, e.g. E: 12 m wide road"""
    found = []
    for side, short in SIDES.items():
        text = (row[f"boundary_{side}"] or "").strip()
        if ROAD.search(text):
            found.append({"direction": short, "text": text})
    return found


def geojson(value: str | dict | None) -> dict | None:
    """ST_AsGeoJSON gives text; some drivers already decode it"""
    return json.loads(value) if isinstance(value, str) else value


def to_layout(row: dict) -> dict:
    area = row["land_area_sqm"]
    registered = row["registration_date"]
    return {
        "name": row["name"],
        "lp_number": row["registration_no"],
        "distance_m": round(row["distance_m"]),
        "direction": direction(row["bearing"]),
        "status": row["status"],
        "project_type": row["project_type"],
        "year_label": str(registered.year) if registered else None,
        "plots": int(row["units"]) if row["units"] is not None else None,
        "area_ha": round(float(area) / 10_000, 2) if area is not None else None,
        "permissible_fsi_sqm": permissible_fsi(row),
        "authority": row["ulb_other_name"] or row["ulb_type"],
        "roads": roads(row),
        "documents": documents_of(row["registration_no"]),  # layout PDFs, served by GET <url> (Pro)
        "geometry": geojson(row["geometry"]),  # the project's point; no layout boundary is stored
    }


def nearby(lon: float, lat: float, radius_m: int) -> dict:
    rows = find_rows(lon, lat, radius_m)
    return {
        "radius_m": radius_m,
        "layouts_found": rows[0]["total"] if rows else 0,
        "layouts": [to_layout(r) for r in rows],
    }
