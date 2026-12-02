"""Ready reckoner (ASR) land rates: finding the taluka and village, and their rates (FastAPI's routes/asr_rates.py)"""
import re
from typing import NamedTuple

from common.db import fetch_all, fetch_one
from common.exceptions import ApiError

DB = "asr"

TALUKAS_OF_DISTRICT = """
    FROM taluka x
    JOIN district d  ON d.id  = x.district_id
    JOIN asr_year ay ON ay.id = d.asr_year_id
    WHERE LOWER(d.name) = LOWER(%(district)s) AND ay.year = %(year)s
"""
VILLAGES_OF_TALUKA = "FROM village x WHERE x.taluka_id = %(taluka_id)s"


class Match(NamedTuple):
    id: int
    name: str
    type: str  # exact, startswith, contains, word_fuzzy or fuzzy


def find_by_name(scope: str, name: str, params: dict) -> Match | None:
    """
    The map and the rate tables spell names differently, so: the same name, else a name that starts
    with it, contains it, has a similar word, or is similar as a whole. First hit wins.
    """
    params = {**params, "name": name}
    for match_type, condition in (
        ("exact", "LOWER(x.name) = %(name)s"),
        ("startswith", "LOWER(x.name) LIKE %(name)s || '%%'"),
        ("contains", "LOWER(x.name) LIKE '%%' || %(name)s || '%%'"),
    ):
        row = fetch_one(DB, f"SELECT x.id, x.name {scope} AND {condition} ORDER BY x.id LIMIT 1", params)
        if row:
            return Match(row["id"], row["name"], match_type)

    row = fetch_one(DB, f"""
        SELECT id, name, MAX(similarity(word, %(name)s)) AS score
        FROM (SELECT x.id, x.name, unnest(regexp_split_to_array(LOWER(x.name), '[^a-z]+')) AS word {scope}) words
        WHERE LENGTH(word) > 2
        GROUP BY id, name
        ORDER BY score DESC, id
        LIMIT 1
    """, params)
    if row and row["score"] > 0.5:
        return Match(row["id"], row["name"], "word_fuzzy")

    row = fetch_one(DB, f"""
        SELECT x.id, x.name, similarity(LOWER(x.name), %(name)s) AS score {scope}
        ORDER BY score DESC, x.id
        LIMIT 1
    """, params)
    if row and row["score"] > 0.15:
        return Match(row["id"], row["name"], "fuzzy")
    return None


def find_taluka_and_village(district: str, taluka: str, village: str, year: str | None) -> tuple[Match, Match]:
    # "mulshi-puad" -> "mulshi"
    short = taluka.strip().lower().split("-")[0].strip()
    found_taluka = find_by_name(TALUKAS_OF_DISTRICT, short, {"district": district, "year": year})
    if not found_taluka:
        raise ApiError(404, f"Taluka '{taluka}' not found in {district} for {year}")
    found_village = find_by_name(VILLAGES_OF_TALUKA, village.strip().lower(), {"taluka_id": found_taluka.id})
    if not found_village:
        raise ApiError(404, f"Village '{village}' not found in {found_taluka.name}, {district} for {year}")
    return found_taluka, found_village


def latest_year() -> str:
    row = fetch_one(DB, "SELECT year FROM asr_year ORDER BY year DESC LIMIT 1")
    return row["year"] if row else "2026-2027"


def survey_number_ids(village_id: int, survey_no: str | None) -> list[int]:
    """Rows of the village that contain this survey number; empty when it is not listed"""
    if not survey_no:
        return []
    rows = fetch_all(DB, """
        SELECT id FROM survey_number WHERE village_id = %(village_id)s AND %(survey_no)s = ANY(survey_nos)
    """, {"village_id": village_id, "survey_no": re.sub(r"\s+", "", survey_no).upper()})
    return [row["id"] for row in rows]


def rural_rates(village_id: int) -> list[dict]:
    return fetch_all(DB, """
        SELECT assessment_type, assessment_range, rate, unit FROM rural_rate WHERE village_id = %(village_id)s
    """, {"village_id": village_id})


def urban_rates(village_id: int, survey_ids: list[int]) -> list[dict]:
    """Only these survey numbers, or the whole village when there are none"""
    return fetch_all(DB, f"""
        SELECT us.subdivision_name AS subdivision, us.survey_no_key AS survey_key,
               ur.open_land, ur.residential, ur.office, ur.shop, ur.industrial, ur.unit
        FROM urban_subdivision us
        JOIN urban_rate ur ON ur.urban_subdivision_id = us.id
        WHERE us.village_id = %(village_id)s
          {"AND us.survey_number_id = ANY(%(survey_ids)s)" if survey_ids else ""}
        ORDER BY us.survey_no_key
    """, {"village_id": village_id, "survey_ids": survey_ids})


def infrastructure_rates(village_id: int, survey_ids: list[int]) -> list[dict]:
    return fetch_all(DB, f"""
        SELECT il.name AS location, ins.division_no, ins.subdivision_name AS subdivision, ins.rate, ins.unit
        FROM inf_subdivision ins
        JOIN inf_location il ON il.id = ins.inf_location_id
        WHERE il.village_id = %(village_id)s
          {"AND ins.survey_number_id = ANY(%(survey_ids)s)" if survey_ids else ""}
    """, {"village_id": village_id, "survey_ids": survey_ids})


def rates_by_gut(village_id: int) -> list[dict]:
    """One entry per gut number; a gut number can be in several subdivisions, so each has lists"""
    guts: dict[str, dict] = {}

    def add(kind: str, rows: list[dict], has_rate) -> None:
        for row in rows:
            gut_no = row.pop("gut_no")
            entry = guts.setdefault(gut_no, {"gut_no": gut_no, "urban": [], "inf": []})
            if has_rate(row):
                entry[kind].append(row)

    add("urban", fetch_all(DB, """
        SELECT gut.gut_no, sn.survey_key, ur.open_land, ur.residential, ur.office, ur.shop, ur.industrial, ur.unit
        FROM survey_number sn
        CROSS JOIN LATERAL unnest(sn.survey_nos) AS gut(gut_no)
        LEFT JOIN urban_subdivision us ON us.survey_number_id = sn.id
        LEFT JOIN urban_rate ur ON ur.urban_subdivision_id = us.id
        WHERE sn.village_id = %(village_id)s
        ORDER BY gut.gut_no
    """, {"village_id": village_id}), lambda r: r["open_land"] is not None or r["residential"] is not None)
    add("inf", fetch_all(DB, """
        SELECT gut.gut_no, sn.survey_key, il.name AS location, ins.division_no, ins.rate, ins.unit
        FROM survey_number sn
        CROSS JOIN LATERAL unnest(sn.survey_nos) AS gut(gut_no)
        LEFT JOIN inf_subdivision ins ON ins.survey_number_id = sn.id
        LEFT JOIN inf_location il ON il.id = ins.inf_location_id
        WHERE sn.village_id = %(village_id)s
        ORDER BY gut.gut_no
    """, {"village_id": village_id}), lambda r: r["rate"] is not None)
    return sorted(guts.values(), key=lambda g: g["gut_no"])
