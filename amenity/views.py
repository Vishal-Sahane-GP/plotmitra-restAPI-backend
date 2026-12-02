"""
Amenity space survey: /api/amenity/... (FastAPI's routes/amenity_space.py). It has its own database
(DB_HOST ... in .env), not PlotMitra's. FastAPI asked for no login anywhere; here reading and sending the
survey need a login, and adding or changing records and the check/debug routes need an admin.
"""
import json
import logging
import mimetypes
import uuid
from datetime import datetime, timezone

from django.db import DatabaseError, OperationalError
from django.http import FileResponse
from django.utils.connection import ConnectionDoesNotExist
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView
from shapely.geometry import shape

from accounts.services.tokens import get_current_user, get_current_user_for_image, require_admin
from amenity.schemas import FeatureForm, SampleQuery, SurveySubmission
from amenity.services import photos
from common.db import fetch_all
from common.exceptions import ApiError
from common.validation import parse_body, parse_form_model, parse_query

logger = logging.getLogger(__name__)

TABLE = 'public."Amenity_Space"'
SRID = 32643  # the table's coordinates; the API uses longitude/latitude (4326)

ACTUAL_USES = ["Garden / Open Space", "Playground", "Community Hall", "Sports Ground", "Parking",
               "Encroached / Illegal Construction", "Vacant / Unused", "Other"]

# Survey answers are only kept in memory, as in FastAPI: they are gone after a restart
submissions: list[dict] = []

LON_LAT = f"ST_Transform(ST_SetSRID(geom, {SRID}), 4326)"
CENTROID = f"ST_Y(ST_Centroid({LON_LAT})) AS centroid_lat, ST_X(ST_Centroid({LON_LAT})) AS centroid_lng"
FEATURES = f"""
    SELECT id::text AS id, "VillageNam" AS village_name, "V_name" AS v_name, survey_no, cts_no,
           "Area_Sqm" AS area_sqm, area_sqmtr, zone_name, "Category" AS category, use_remark, zone, ward, ward_name,
           status, owner_name, reg_name, reg_no, remarks, entry_date, handover_d, "Special_Am" AS special_am,
           "Karyapatri" AS karyapatri, ST_AsGeoJSON({LON_LAT})::json AS geometry, {CENTROID}
    FROM {TABLE}
"""


def run(sql: str, **params) -> list[dict]:
    try:
        return fetch_all("amenity", sql, params)
    except (ConnectionDoesNotExist, OperationalError):
        logger.exception("Amenity database")
        raise ApiError(503, "DB connection failed")


def text(value) -> str:
    return (value or "").strip()


def number(value) -> float | None:
    return float(value) if value else None


def to_feature(row: dict) -> dict:
    survey, cts = text(row["survey_no"]), text(row["cts_no"])
    plain = ("zone_name", "category", "use_remark", "zone", "ward", "ward_name", "status", "owner_name", "reg_name",
             "reg_no", "remarks", "special_am", "karyapatri")
    return {
        "type": "Feature", "id": row["id"], "geometry": row["geometry"],
        "properties": {
            "id": row["id"],
            "village_name": (row["village_name"] or row["v_name"] or "—").strip(),
            "v_name": text(row["v_name"]),
            "survey_no": survey,
            "cts_no": cts,
            "address": f"Survey No. {survey}" if survey else f"CTS {cts}" if cts else f"ID {row['id']}",
            "area_sqm": str(row["area_sqm"] or row["area_sqmtr"] or ""),
            **{name: row[name] or "" for name in plain},
            "entry_date": str(row["entry_date"] or ""),
            "handover_d": str(row["handover_d"] or ""),
            "centroid_lat": number(row["centroid_lat"]),
            "centroid_lng": number(row["centroid_lng"]),
        },
    }


# ── check and debug (admin) ───────────────────────────────────────────────────

class DbHealth(APIView):
    def get(self, request):
        require_admin(request)
        try:
            count = run(f"SELECT COUNT(*) AS count FROM {TABLE}")[0]["count"]
        except (ApiError, DatabaseError) as e:
            return Response({"status": "error", "detail": str(e)})
        return Response({"status": "ok", "table": TABLE, "feature_count": count})


class DebugVillageValues(APIView):
    def get(self, request):
        require_admin(request)
        rows = run(f"""
            SELECT TRIM("VillageNam") AS village_nam, TRIM("V_name") AS v_name, COUNT(*) AS record_count
            FROM {TABLE}
            GROUP BY TRIM("VillageNam"), TRIM("V_name")
            ORDER BY village_nam NULLS LAST, v_name NULLS LAST
        """)
        return Response({"total_combinations": len(rows), "values": rows})


class DebugFeature(APIView):
    def get(self, request, feature_id):
        require_admin(request)
        rows = run(f"""
            SELECT id::text AS id, "VillageNam" AS village_nam, "V_name" AS v_name,
                   survey_no, cts_no, ward_name, zone_name, "Category" AS category, reg_name
            FROM {TABLE} WHERE id::text = %(id)s
        """, id=feature_id)
        if not rows:
            raise ApiError(404, f"Feature {feature_id} not found")
        return Response(rows[0])


class DebugVillageSample(APIView):
    def get(self, request, village_name):
        require_admin(request)
        rows = run(f"""
            SELECT id::text AS id, "VillageNam" AS village_nam, "V_name" AS v_name, survey_no, ward_name, reg_name
            FROM {TABLE}
            WHERE TRIM("VillageNam") = %(village)s OR TRIM("V_name") = %(village)s
            ORDER BY id LIMIT %(limit)s
        """, village=village_name, limit=parse_query(request, SampleQuery).limit)
        return Response({"village_queried": village_name, "matched": len(rows), "rows": rows})


# ── reading (login) ───────────────────────────────────────────────────────────

class FeaturesGeojson(APIView):
    def get(self, request):
        get_current_user(request)
        rows = run(FEATURES + 'WHERE geom IS NOT NULL ORDER BY "VillageNam", survey_no')
        features = [to_feature(r) for r in rows if r["geometry"]]
        return Response({"type": "FeatureCollection", "count": len(features), "features": features})


class FeatureGeojson(APIView):
    def get(self, request, feature_id):
        get_current_user(request)
        rows = run(FEATURES + "WHERE id::text = %(id)s AND geom IS NOT NULL", id=feature_id)
        if not rows:
            raise ApiError(404, f"Feature '{feature_id}' not found")
        if not rows[0]["geometry"]:
            raise ApiError(422, "Feature has no geometry")
        return Response({"type": "FeatureCollection", "count": 1, "features": [to_feature(rows[0])]})


class Villages(APIView):
    def get(self, request):
        get_current_user(request)
        name = """COALESCE(NULLIF(TRIM("VillageNam"), ''), NULLIF(TRIM("V_name"), ''))"""
        rows = run(f"SELECT DISTINCT {name} AS name FROM {TABLE} WHERE {name} IS NOT NULL ORDER BY 1")
        return Response({"count": len(rows), "villages": [{"id": r["name"], "name": r["name"]} for r in rows]})


class VillageAddresses(APIView):
    def get(self, request, village_name):
        get_current_user(request)
        rows = run(f"""
            SELECT id::text AS id, "VillageNam" AS village_nam, "V_name" AS v_name, survey_no, cts_no,
                   "Area_Sqm" AS area_sqm, area_sqmtr, zone_name, "Category" AS category, use_remark, status,
                   ward_name, zone, remarks, owner_name, reg_name, reg_no, entry_date, handover_d,
                   photo_paths, reservation_type, reservation_area, {CENTROID}
            FROM {TABLE}
            WHERE (TRIM("VillageNam") = %(village)s OR TRIM("V_name") = %(village)s) AND geom IS NOT NULL
            ORDER BY survey_no NULLS LAST, cts_no NULLS LAST
        """, village=village_name)
        if not rows:
            raise ApiError(404, f"No records for village '{village_name}'.")
        return Response({"village": village_name, "count": len(rows), "addresses": [self.address(r) for r in rows]})

    def address(self, r: dict) -> dict:
        survey, cts = text(r["survey_no"]), text(r["cts_no"])
        label = " / ".join([f"Survey No. {survey}"] * bool(survey) + [f"CTS {cts}"] * bool(cts))
        plain = ("zone_name", "category", "use_remark", "status", "ward_name", "zone", "remarks", "owner_name",
                 "reg_name", "reg_no", "reservation_type")
        return {
            "id": r["id"],
            "label": label or f"ID {r['id']}",
            "village_nam": text(r["village_nam"]),
            "v_name": text(r["v_name"]),
            "survey_no": survey,
            "cts_no": cts,
            "area_sqm": str(r["area_sqm"] or r["area_sqmtr"] or ""),
            **{name: r[name] or "" for name in plain},
            "entry_date": str(r["entry_date"] or ""),
            "handover_d": str(r["handover_d"] or ""),
            "reservation_area": str(r["reservation_area"] or ""),
            "centroid_lat": number(r["centroid_lat"]),
            "centroid_lng": number(r["centroid_lng"]),
            "photo_paths": [p for p in r["photo_paths"] or [] if photos.recorded_exists(p)],
        }


class ActualUses(APIView):
    def get(self, request):
        get_current_user(request)
        return Response({"actual_uses": ACTUAL_USES})


class Photo(APIView):
    """Also at /photos/<id>/<name>. The login may be in the address (?token=...), for <img>."""

    as_attachment = True

    def get(self, request, feature_id, filename):
        get_current_user_for_image(request)
        path = photos.find(f"{feature_id}/{filename}")
        if not path:
            raise ApiError(404, f"Photo '{filename}' not found for feature '{feature_id}'.")
        kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        # Old uploads were not checked: anything that is not a picture is only ever downloaded, never opened as a page
        picture = kind.startswith("image/") and kind != "image/svg+xml"
        return FileResponse(open(path, "rb"), as_attachment=self.as_attachment or not picture, filename=path.name,
                            content_type=kind)


# ── survey ────────────────────────────────────────────────────────────────────

class Submit(APIView):
    def post(self, request):
        get_current_user(request)
        data = parse_body(request, SurveySubmission)
        if data.actual_use not in ACTUAL_USES:
            raise ApiError(422, f"Invalid actual_use. Must be one of: {ACTUAL_USES}")
        record = {
            "submission_id": str(uuid.uuid4()),
            "submitted_at": datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
            **data.model_dump(),
        }
        submissions.append(record)
        return Response({"message": "Survey submitted successfully", "submission_id": record["submission_id"]}, status=201)


class Submissions(APIView):
    def get(self, request):
        require_admin(request)
        return Response({"total": len(submissions), "submissions": submissions})


# ── adding and changing (admin) ───────────────────────────────────────────────

SHAPE = f"ST_Transform(ST_SetSRID(ST_GeomFromGeoJSON(%(polygon)s), 4326), {SRID})"


def feature_values(form: FeatureForm) -> dict:
    """The columns for the form; 422 when the polygon or reservation is wrong"""
    try:
        polygon = json.loads(form.polygon)
        if polygon.get("type") != "Polygon":
            raise ValueError("Polygon type must be 'Polygon'")
        centroid = shape(polygon).centroid
        latitude, longitude = centroid.y, centroid.x
    except Exception as e:
        raise ApiError(422, f"Invalid polygon: {e}")

    reserved = form.reservation == "yes"
    for name in ("reservation_type", "reservation_area"):
        if reserved and not getattr(form, name):
            raise ApiError(422, f"{name} required when reservation='yes'")
    try:
        area = float(form.reservation_area) if reserved else None
    except ValueError:
        raise ApiError(422, "reservation_area must be a number")
    return {
        "village": form.village_name,
        "survey_no": form.address,  # the whole address as typed
        "area_sqm": form.area_sqm,
        "use_remark": form.use_remark,
        "status": "Developed" if form.developed == "yes" else "Undeveloped",
        "remarks": form.actual_use,
        "handover_date": form.handover_date,
        "polygon": json.dumps(polygon),
        "latitude": latitude,
        "longitude": longitude,
        "category": form.category,
        "reservation_type": form.reservation_type if reserved else None,
        "reservation_area": area,
    }


def write(action: str, sql: str, **params) -> str:
    """Runs an INSERT or UPDATE and returns the record's id"""
    try:
        rows = run(sql, **params)
    except DatabaseError as e:
        raise ApiError(500, f"DB {action} failed: {e}")
    if not rows:
        raise ApiError(404, f"Feature '{params.get('id')}' not found.")
    return rows[0]["id"]


def save_photos(feature_id: str, files: list) -> list[str]:
    paths = photos.save(feature_id, files)
    if paths:
        # As in FastAPI the new photos replace the recorded list; older files stay on disk
        write("update", f"UPDATE {TABLE} SET photo_paths = %(paths)s WHERE id::text = %(id)s RETURNING id::text AS id",
              paths=paths, id=feature_id)
    return paths


class Features(APIView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        require_admin(request)
        values = feature_values(parse_form_model(request, FeatureForm))
        files = request.FILES.getlist("photos")
        photos.check(files)
        feature_id = write("insert", f"""
            INSERT INTO {TABLE} (
                "VillageNam", survey_no, cts_no, "Area_Sqm", use_remark, status, remarks, entry_date, handover_d, geom,
                latitude, longitude, "Category", reservation_type, reservation_area
            ) VALUES (
                %(village)s, %(survey_no)s, NULL, %(area_sqm)s, %(use_remark)s, %(status)s, %(remarks)s, NOW()::date,
                %(handover_date)s::date, {SHAPE}, %(latitude)s, %(longitude)s, %(category)s,
                %(reservation_type)s, %(reservation_area)s
            )
            RETURNING id::text AS id
        """, **values)
        paths = save_photos(feature_id, files)
        return Response({"message": "Feature added successfully.", "id": feature_id, "submission_id": feature_id,
                         "photos_saved": len(paths), "photo_paths": paths}, status=201)


class FeatureDetail(APIView):
    parser_classes = [MultiPartParser, FormParser]

    def get(self, request, feature_id):
        get_current_user(request)
        rows = run(FEATURES + "WHERE id::text = %(id)s", id=feature_id)
        if not rows:
            raise ApiError(404, "Feature not found")
        return Response(to_feature(rows[0]))

    def put(self, request, feature_id):
        require_admin(request)
        form = parse_form_model(request, FeatureForm)
        if not run(f"SELECT id::text AS id FROM {TABLE} WHERE id::text = %(id)s", id=feature_id):
            raise ApiError(404, f"Feature '{feature_id}' not found.")
        values = feature_values(form)
        files = request.FILES.getlist("photos")
        photos.check(files)
        feature_id = write("update", f"""
            UPDATE {TABLE} SET
                "VillageNam" = %(village)s, survey_no = %(survey_no)s, "Area_Sqm" = %(area_sqm)s,
                use_remark = %(use_remark)s, status = %(status)s, remarks = %(remarks)s,
                handover_d = %(handover_date)s::date, geom = {SHAPE}, latitude = %(latitude)s,
                longitude = %(longitude)s, "Category" = %(category)s,
                reservation_type = %(reservation_type)s, reservation_area = %(reservation_area)s
            WHERE id::text = %(id)s
            RETURNING id::text AS id
        """, **values, id=feature_id)
        paths = save_photos(feature_id, files)
        return Response({"message": "Feature updated successfully.", "id": feature_id,
                         "photos_saved": len(paths), "photo_paths": paths})
