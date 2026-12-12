"""
Village search, district/taluka/village/gut lists, plot owners and land rates
(FastAPI's village.py, dropdowns.py, ownerdetails.py, asr_rates.py)
"""
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.services.tokens import get_current_user
from accounts.services.users import get_user
from common.db import escape_like, fetch_all
from common.exceptions import ApiError
from common.rate_limit import PublicView, over_limit
from common.validation import parse_query
from land.schemas import (
    DistrictsQuery,
    GutSearchQuery,
    LookupQuery,
    OwnersQuery,
    RateLookupResponse,
    RatesQuery,
    TalukasQuery,
    VillagesQuery,
    VillageSearchQuery,
    VillageYearQuery,
)
from land.services import asr, guts
from land.services.plots import same_plot
from payments.services.limits import use_feature


class SearchVillage(PublicView):
    limit_name = "village-search"
    per_hour = 60

    def get(self, request):
        query = parse_query(request, VillageSearchQuery)
        rows = fetch_all("bpmc", f"""
            SELECT village, taluka, district,
                   ST_AsGeoJSON(ST_Centroid(geom))::json AS center,
                   ST_XMin(geom) AS min_lon, ST_YMin(geom) AS min_lat,
                   ST_XMax(geom) AS max_lon, ST_YMax(geom) AS max_lat,
                   similarity(village, %(q)s) AS score,
                   CASE WHEN LOWER(village) = LOWER(%(q)s)   THEN 1
                        WHEN village ILIKE %(startswith)s    THEN 2
                        WHEN village ILIKE %(contains)s      THEN 3
                        ELSE 4 END AS match_rank
            FROM public.villagesmh
            WHERE (village ILIKE %(contains)s OR similarity(village, %(q)s) > 0.3)
              {"AND LOWER(district) = LOWER(%(district)s)" if query.district else ""}
              {"AND LOWER(taluka) = LOWER(%(taluka)s)" if query.taluka else ""}
            ORDER BY match_rank, score DESC, village
            LIMIT 20
        """, {
            "q": query.q,
            "startswith": f"{escape_like(query.q)}%",
            "contains": f"%{escape_like(query.q)}%",
            "district": query.district,
            "taluka": query.taluka,
        })
        if not rows:
            raise ApiError(404, f"No villages found for '{query.q}'")
        return Response([{
            "name": r["village"],
            "center": r["center"]["coordinates"],
            "bounds": [[r["min_lon"], r["min_lat"]], [r["max_lon"], r["max_lat"]]],
            "properties": {"taluka": r["taluka"], "district": r["district"]},
        } for r in rows])


class SearchGut(APIView):
    """
    The app's gut search after a village is picked: logged-in users only, at most 120 a minute each.
    Not a plan feature: opening the plot's Land Insights already counts (land/owners).
    """

    per_minute = 120

    def get(self, request):
        current_user = get_current_user(request)
        if over_limit(f"gut-search-user:{current_user['mobile']}", self.per_minute, 60):
            raise ApiError(429, "Too many requests. Please wait a minute and try again.", {"Retry-After": "60"})
        query = parse_query(request, GutSearchQuery)
        return Response(guts.search(query.village, query.taluka, query.district, query.q))


class Lookup(PublicView):
    """
    Nothing sent -> districts; district -> talukas; + taluka -> villages; + village -> gut numbers;
    + gut -> the plot's shape
    """

    limit_name = "plot-lookup"

    # parameter, column, name of the list in the reply
    LEVELS = (
        ("district", "districts", "districts"),
        ("taluka", "talukas", "talukas"),
        ("village", "villages", "villages"),
        ("gut", "guts", "guts"),
    )

    def get(self, request):
        sent = parse_query(request, LookupQuery).model_dump()
        # How many levels are filled, from the top without a gap
        depth = next((i for i, (name, _, _) in enumerate(self.LEVELS) if not sent[name]), len(self.LEVELS))
        chosen = {name: sent[name] for name, _, _ in self.LEVELS[:depth]}
        where = "".join(f" AND TRIM({column}) = TRIM(%({name})s)" for name, column, _ in self.LEVELS[:depth])
        described = ", ".join(f"{name}='{value}'" for name, value in chosen.items())
        if depth == len(self.LEVELS):
            return self.plot(chosen, described)

        _, column, plural = self.LEVELS[depth]
        rows = fetch_all("bpmc", f"""
            SELECT DISTINCT TRIM({column}) AS value FROM public.all_features
            WHERE {column} IS NOT NULL AND TRIM({column}) <> ''{where}
        """, chosen)
        if not rows:
            raise ApiError(404, f"No {plural} found for {described}." if chosen else "No districts found in the table.")
        values = sorted(r["value"] for r in rows)
        return Response({**chosen, "count": len(values), plural: values})

    def plot(self, chosen, described):
        rows = fetch_all("bpmc", f"""
            SELECT fid, TRIM(guts) AS gut, TRIM(villages) AS village, TRIM(talukas) AS taluka,
                   TRIM(districts) AS district, ST_AsGeoJSON(geom)::json AS geometry
            FROM public.all_features
            WHERE {same_plot(**chosen)}
        """, chosen)
        if not rows:
            raise ApiError(404, f"No geometry found for {described}.")
        return Response({"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": row.pop("geometry"), "properties": row} for row in rows
        ]})


class Owners(APIView):
    def get(self, request):
        current_user = get_current_user(request)
        query = parse_query(request, OwnersQuery)
        use_feature(get_user(current_user).id, "landinfo")
        # (FastAPI also counted the whole plot table on every request, only to print it)
        rows = fetch_all("default", """
            SELECT COALESCE(o.name, 'No Owner') AS owner_name, p.khata_no, p.area, p.pot_kharaba, p.surveyno AS hissa
            FROM plot p
            JOIN gut        g  ON g.id  = p.gut_id
            JOIN village    v  ON v.id  = g.village_id
            JOIN taluka     t  ON t.id  = v.taluka_id
            JOIN district   d  ON d.id  = t.district_id
            LEFT JOIN plot_owner po ON po.plot_id = p.id
            LEFT JOIN owner      o  ON o.id       = po.owner_id
            WHERE d.name ILIKE %(district)s
              AND t.name ILIKE %(taluka)s
              AND v.name ILIKE %(village)s
              AND g.gut_number = %(gut)s
            ORDER BY p.khata_no, o.name
        """, {
            # Escaped: "%" as a name would otherwise return the owners of every village
            "district": escape_like(query.district_name),
            "taluka": escape_like(query.taluka_name),
            "village": escape_like(query.village_name),
            "gut": query.gut_number,
        })
        if not rows:
            raise ApiError(404, f"No records found for district='{query.district_name}', taluka='{query.taluka_name}', "
                                f"village='{query.village_name}', gut='{query.gut_number}'")
        return Response({
            "district": query.district_name,
            "taluka": query.taluka_name,
            "village": query.village_name,
            "gut": query.gut_number,
            "count": len(rows),
            "owners": rows,
        })


class OwnerCount(APIView):
    """
    How many owners a plot has, for the app's closed "Who owns it?" card (Land Insights). Only the number, no
    names, so it is not a plan feature and does not count (use_feature); opening the owners list (land/owners)
    still does. Logged-in users only, at most 120 a minute each.
    Counts the same rows the owners list shows, without its "No Owner" rows (plots with no owner).
    """

    per_minute = 120

    def get(self, request):
        current_user = get_current_user(request)
        if over_limit(f"owner-count-user:{current_user['mobile']}", self.per_minute, 60):
            raise ApiError(429, "Too many requests. Please wait a minute and try again.", {"Retry-After": "60"})
        query = parse_query(request, OwnersQuery)
        # Same joins and filters as Owners; COUNT(o.name) skips the plots with no owner ("No Owner" there)
        rows = fetch_all("default", """
            SELECT COUNT(o.name) AS owner_count
            FROM plot p
            JOIN gut        g  ON g.id  = p.gut_id
            JOIN village    v  ON v.id  = g.village_id
            JOIN taluka     t  ON t.id  = v.taluka_id
            JOIN district   d  ON d.id  = t.district_id
            LEFT JOIN plot_owner po ON po.plot_id = p.id
            LEFT JOIN owner      o  ON o.id       = po.owner_id
            WHERE d.name ILIKE %(district)s
              AND t.name ILIKE %(taluka)s
              AND v.name ILIKE %(village)s
              AND g.gut_number = %(gut)s
        """, {
            # Escaped: "%" as a name would otherwise count the owners of every village
            "district": escape_like(query.district_name),
            "taluka": escape_like(query.taluka_name),
            "village": escape_like(query.village_name),
            "gut": query.gut_number,
        })
        return Response({
            "district": query.district_name,
            "taluka": query.taluka_name,
            "village": query.village_name,
            "gut": query.gut_number,
            "owner_count": rows[0]["owner_count"] if rows else 0,
        })


# ── /api/asr/... ──────────────────────────────────────────────────────────────

class AsrView(PublicView):
    """All land rate routes share one count"""

    limit_name = "asr"


class AsrRates(AsrView):
    def get(self, request):
        query = parse_query(request, RatesQuery)
        taluka, village = asr.find_taluka_and_village(query.district, query.taluka, query.village, query.year)
        survey_ids = asr.survey_number_ids(village.id, query.survey_no)
        return Response(RateLookupResponse(
            year=query.year,
            district=query.district,
            taluka=query.taluka,
            taluka_matched=taluka.name,
            taluka_match_type=taluka.type,
            village=query.village,
            village_matched=village.name,
            village_match_type=village.type,
            survey_no=query.survey_no if survey_ids else None,
            match_type="exact" if survey_ids else "village_fallback",
            urban_rates=asr.urban_rates(village.id, survey_ids),
            rural_rates=asr.rural_rates(village.id),
            inf_rates=asr.infrastructure_rates(village.id, survey_ids),
        ).model_dump(mode="json"))


class AsrYears(AsrView):
    def get(self, request):
        return Response({"years": [r["year"] for r in fetch_all("asr", "SELECT year FROM asr_year ORDER BY year DESC")]})


class AsrDistricts(AsrView):
    def get(self, request):
        year = parse_query(request, DistrictsQuery).year
        rows = fetch_all("asr", f"""
            SELECT DISTINCT d.name FROM district d
            {"JOIN asr_year ay ON ay.id = d.asr_year_id WHERE ay.year = %(year)s" if year else ""}
            ORDER BY d.name
        """, {"year": year})
        return Response({"districts": [r["name"] for r in rows]})


class AsrTalukas(AsrView):
    def get(self, request):
        query = parse_query(request, TalukasQuery)
        rows = fetch_all("asr", f"SELECT x.name {asr.TALUKAS_OF_DISTRICT} ORDER BY x.name", query.model_dump())
        return Response({"talukas": [r["name"] for r in rows]})


class AsrVillages(AsrView):
    def get(self, request):
        query = parse_query(request, VillagesQuery)
        rows = fetch_all("asr", """
            SELECT v.name FROM village v
            JOIN taluka   t  ON t.id  = v.taluka_id
            JOIN district d  ON d.id  = t.district_id
            JOIN asr_year ay ON ay.id = d.asr_year_id
            WHERE LOWER(t.name) = LOWER(%(taluka)s) AND LOWER(d.name) = LOWER(%(district)s) AND ay.year = %(year)s
            ORDER BY v.name
        """, {"taluka": query.taluka, "district": query.district, "year": query.year or asr.latest_year()})
        return Response({"villages": [r["name"] for r in rows]})


class AsrGutNumbers(AsrView):
    def get(self, request):
        query = parse_query(request, VillageYearQuery)
        taluka, village = asr.find_taluka_and_village(query.district, query.taluka, query.village, query.year)
        rows = fetch_all("asr", """
            SELECT survey_key, survey_nos_raw, survey_nos FROM survey_number
            WHERE village_id = %(village_id)s ORDER BY survey_key
        """, {"village_id": village.id})
        return Response({
            "village": village.name,
            "village_match_type": village.type,
            "taluka": taluka.name,
            "taluka_match_type": taluka.type,
            "year": query.year,
            "gut_numbers": sorted({gut for r in rows for gut in r["survey_nos"] or []}),
            "subdivisions": rows,
        })


class AsrRatesByGut(AsrView):
    def get(self, request):
        query = parse_query(request, VillageYearQuery)
        taluka, village = asr.find_taluka_and_village(query.district, query.taluka, query.village, query.year)
        guts = asr.rates_by_gut(village.id)
        return Response({
            "year": query.year,
            "district": query.district,
            "taluka": query.taluka,
            "taluka_matched": taluka.name,
            "village": query.village,
            "village_matched": village.name,
            "gut_count": len(guts),
            "gut_numbers": guts,
        })
