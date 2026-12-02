"""
Database reads for the exports (from FastAPI's exportkml.py, exportpdf.py and exportdp.py).
Rows come back as objects with attributes (row.geojson, row.guts, ...), as the copied drawing code expects.
"""
import json
import logging
from collections import namedtuple

from common.db import fetch_all, fetch_one
from common.exceptions import ApiError
from geo.schemas import LayerResult
from geo.services import spatial
from land.services import asr
from land.services.plots import same_plot

logger = logging.getLogger(__name__)


def as_row(values: dict):
    """By name (row.geojson) and by position (row[5]), as SQLAlchemy's rows allowed; the drawing code uses both"""
    return namedtuple("Row", values)(**values)


def _rows(sql: str, params: dict) -> list:
    return [as_row(row) for row in fetch_all("bpmc", sql, params)]


def _plot(gut, village, taluka, district, **extra) -> dict:
    return {"gut": gut, "village": village, "taluka": taluka, "district": district, **extra}


# ── Gut map PDF and KML: spaces around the names do not matter ────────────────

def kml_gut(gut, village, taluka, district) -> list:
    return _rows(f"""
        SELECT fid, guts, villages, talukas, districts, ST_AsGeoJSON(geom) AS geojson
        FROM public.all_features WHERE {same_plot(gut, village, taluka, district)}
    """, _plot(gut, village, taluka, district))


def pdf_gut(gut, village, taluka, district) -> list:
    return _rows(f"""
        SELECT fid, guts, villages, talukas, districts,
               ST_AsGeoJSON(geom) AS geojson,
               ST_Perimeter(geom::geography) AS perimeter_m,
               ST_Area(geom::geography) AS area_sqm,
               ST_X(ST_Centroid(geom)) AS centroid_lon,
               ST_Y(ST_Centroid(geom)) AS centroid_lat,
               -- a point surely inside the plot for its label (a centroid can fall outside L shapes)
               ST_X(ST_PointOnSurface(geom)) AS label_lon,
               ST_Y(ST_PointOnSurface(geom)) AS label_lat
        FROM public.all_features WHERE {same_plot(gut, village, taluka, district)}
    """, _plot(gut, village, taluka, district))


def pdf_neighbours(gut, village, taluka, district, buffer_metres) -> list:
    """Boundaries of the plots that touch the gut (within buffer_metres), with a label point inside each"""
    return _rows(f"""
        WITH target AS (
            SELECT geom FROM public.all_features WHERE {same_plot(gut, village, taluka, district)}
        ),
        target_buffer AS (
            SELECT ST_Buffer(ST_Boundary(geom), %(buf)s / 111320.0) AS buf_geom,
                   ST_Buffer(ST_Boundary(geom), (%(buf)s * 4) / 111320.0) AS label_buf_geom
            FROM target
        ),
        neighbours AS (
            SELECT b.fid, b.guts, b.villages, b.talukas, b.districts,
                   ST_Boundary(b.geom) AS edge_geom,
                   COALESCE(
                       ST_PointOnSurface(ST_Intersection(b.geom, tb.label_buf_geom)),
                       ST_PointOnSurface(ST_Intersection(b.geom, tb.buf_geom)),
                       ST_PointOnSurface(b.geom)
                   ) AS label_pt
            FROM target_buffer tb
            JOIN public.all_features b
              ON ST_DWithin(b.geom, tb.buf_geom, 0)
             AND NOT (TRIM(b.guts) = TRIM(%(gut)s) AND TRIM(b.villages) = TRIM(%(village)s)
                      AND TRIM(b.talukas) = TRIM(%(taluka)s) AND TRIM(b.districts) = TRIM(%(district)s))
        )
        SELECT fid, guts, villages, talukas, districts, ST_AsGeoJSON(edge_geom) AS geojson,
               ST_X(label_pt) AS label_lon, ST_Y(label_pt) AS label_lat
        FROM neighbours
        WHERE edge_geom IS NOT NULL AND NOT ST_IsEmpty(edge_geom) AND ST_Length(edge_geom::geography) > 0.1
    """, _plot(gut, village, taluka, district, buf=buffer_metres))


# ── DP report: names compared exactly, as before ─────────────────────────────

SAME_PLOT_EXACT = "guts = %(gut)s AND villages = %(village)s AND talukas = %(taluka)s AND districts = %(district)s"


def dp_gut(gut, village, taluka, district) -> list:
    return _rows(f"""
        SELECT fid, guts, villages, talukas, districts, ST_AsGeoJSON(geom) AS geojson
        FROM public.all_features WHERE {SAME_PLOT_EXACT}
    """, _plot(gut, village, taluka, district))


def dp_neighbours(gut, village, taluka, district, buffer_metres) -> list:
    return _rows(f"""
        WITH target AS (
            SELECT geom FROM public.all_features WHERE {SAME_PLOT_EXACT}
        ),
        target_buffer AS (
            SELECT ST_Buffer(ST_Boundary(geom), %(buf)s / 111320.0) AS buf_geom FROM target
        ),
        neighbours AS (
            SELECT b.fid, b.guts, b.villages, b.talukas, b.districts,
                   ST_CollectionExtract(ST_Intersection(ST_Boundary(b.geom), tb.buf_geom), 2) AS edge_geom,
                   ST_PointOnSurface(ST_Intersection(b.geom, tb.buf_geom)) AS label_point
            FROM target_buffer tb
            JOIN public.all_features b
              ON ST_DWithin(b.geom, tb.buf_geom, 0)
             AND NOT (b.guts = %(gut)s AND b.villages = %(village)s AND b.talukas = %(taluka)s
                      AND b.districts = %(district)s)
        )
        SELECT fid, guts, villages, talukas, districts,
               ST_AsGeoJSON(edge_geom) AS geojson, ST_AsGeoJSON(label_point) AS label_geojson
        FROM neighbours
        WHERE edge_geom IS NOT NULL AND NOT ST_IsEmpty(edge_geom) AND ST_Length(edge_geom::geography) > 0.1
    """, _plot(gut, village, taluka, district, buf=buffer_metres))


def english_names(fid) -> dict | None:
    """The village/taluka/district in English (villagesmh) for the land-rate lookup"""
    return fetch_one("bpmc", """
        SELECT v.village AS village_en, v.taluka AS taluka_en, v.district AS district_en
        FROM public.all_features g
        JOIN public.villagesmh v ON ST_Contains(v.geom, ST_Centroid(g.geom))
        WHERE g.fid = %(fid)s
        LIMIT 1
    """, {"fid": fid})


def land_rates(district, taluka, village, survey_no) -> dict | None:
    """The latest year's rates for the report; None when the place is not in the rate tables"""
    try:
        year = asr.latest_year()
        try:
            found_taluka, found_village = asr.find_taluka_and_village(district, taluka, village, year)
        except ApiError as e:
            logger.warning(f"ASR: {e.detail}")
            return None
        survey_ids = asr.survey_number_ids(found_village.id, survey_no)
        return {
            "year": year,
            "village_matched": found_village.name,
            "taluka_matched": found_taluka.name,
            "match_type": "exact" if survey_ids else "village_fallback",
            "rural_rates": asr.rural_rates(found_village.id),
            "urban_rates": asr.urban_rates(found_village.id, survey_ids),
        }
    except Exception as e:
        logger.error(f"ASR rate fetch error: {e}", exc_info=True)
        return None


def restriction_layers(target_row) -> list[LayerResult]:
    """The same check as /api/spatial/intersect for the gut; only layers it touches"""
    if not target_row.geojson:
        return []  # (FastAPI's queries failed then, which also gave no layers)
    geometry = json.loads(target_row.geojson)
    results = [spatial.intersect_layer(layer, geometry, 4326) for layer in spatial.SPATIAL_LAYERS]
    return [LayerResult(**r) for r in results if r["count"] > 0]
