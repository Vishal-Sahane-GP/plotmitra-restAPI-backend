"""
Downloads for a gut: KML, map PDF, DP report PDF, and the public KML behind the PDF's QR code
(FastAPI's exportkml.py, exportpdf.py, exportdp.py)
"""
import json
import logging
import os
import threading
import time
from urllib.parse import quote, urlencode

from django.http import HttpResponse
from rest_framework.views import APIView

from accounts.services.tokens import get_current_user
from accounts.services.users import get_user
from common.exceptions import ApiError
from common.validation import parse_body, parse_query
from exports.schemas import DpPdfRequest, GutKmlQuery, KmlRequest, PdfRequest
from exports.services import dp_report, gut_map, queries
from exports.services.kml import build_kml
from payments.services.limits import use_feature

logger = logging.getLogger(__name__)

KML_TYPE = "application/vnd.google-earth.kml+xml"

# matplotlib (DP map) is not safe to use from two threads at once; FastAPI ran one at a time too
DP_MAP_LOCK = threading.Lock()


def download(content: bytes, media_type: str, filename: str) -> HttpResponse:
    """A file to save, with the same Content-Disposition FastAPI's FileResponse sent (Marathi names as filename*)"""
    response = HttpResponse(content, content_type=media_type)
    quoted = quote(filename)
    response["Content-Disposition"] = (f"attachment; filename*=utf-8''{quoted}" if quoted != filename
                                       else f'attachment; filename="{filename}"')
    return response


def read_and_delete(path: str) -> bytes:
    """The drawing code writes the PDF to a temporary file; FastAPI never deleted those"""
    try:
        with open(path, "rb") as f:
            return f.read()
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def not_found(req: KmlRequest) -> ApiError:
    return ApiError(404, f"No gut found: gut={req.gut_number}, village={req.village}, "
                         f"taluka={req.taluka}, district={req.district}")


class KmlGenerate(APIView):
    def post(self, request):
        current_user = get_current_user(request)
        req = parse_body(request, KmlRequest)
        use_feature(get_user(current_user).id, "download")
        try:
            rows = queries.kml_gut(req.gut_number, req.village, req.taluka, req.district)
        except Exception as e:
            raise ApiError(500, f"DB error: {e}")
        if not rows:
            raise not_found(req)
        try:
            content = build_kml(rows)
        except Exception as e:
            raise ApiError(500, f"KML build error: {e}")
        return download(content, KML_TYPE, f"gut_{req.gut_number}_{req.village}_{req.taluka}.kml")


class PdfGenerate(APIView):
    """The gut on a satellite photo with its neighbours' boundaries, size, and a QR code to Google Earth"""

    def post(self, request):
        current_user = get_current_user(request)
        req = parse_body(request, PdfRequest)
        started = time.perf_counter()
        use_feature(get_user(current_user).id, "download")
        place = (req.gut_number, req.village, req.taluka, req.district)
        try:
            target_rows = queries.pdf_gut(*place)
        except Exception as e:
            raise ApiError(500, f"DB error (target): {e}")
        if not target_rows:
            raise not_found(req)
        try:
            edge_rows = queries.pdf_neighbours(*place, req.edge_buffer)
        except Exception as e:
            raise ApiError(500, f"DB error (edges): {e}")

        # The QR code opens this gut's boundary in Google Earth (the public /api/pdf/kml below)
        kml_params = urlencode({"gut": req.gut_number, "village": req.village, "taluka": req.taluka,
                                "district": req.district})
        kml_url = f"{request.build_absolute_uri('/').rstrip('/')}/api/pdf/kml?{kml_params}"
        try:
            path = gut_map.build_pdf(target_rows, edge_rows, *place, req.edge_buffer,
                                     use_basemap=req.use_basemap, kml_url=kml_url)
        except Exception as e:
            raise ApiError(500, f"PDF build error: {e}")
        logger.info(f"[pdf] gut {req.gut_number}: {time.perf_counter() - started:.2f}s")
        return download(read_and_delete(path), "application/pdf",
                        f"gut_{req.gut_number}_{req.village}_{req.taluka}.pdf")


class PublicGutKml(APIView):
    """
    No login: Google Earth opens this address itself (from the PDF's QR code) and cannot log in.
    Gives only the gut's boundary and number.
    """

    def get(self, request):
        query = parse_query(request, GutKmlQuery)
        try:
            rows = queries.pdf_gut(query.gut, query.village, query.taluka, query.district)
        except Exception as e:
            raise ApiError(500, f"DB error: {e}")
        if not rows or not rows[0].geojson:
            raise ApiError(404, "Gut not found")
        content = gut_map._build_gut_kml(query.gut, query.village, query.taluka, query.district,
                                         json.loads(rows[0].geojson))
        response = HttpResponse(content, content_type=KML_TYPE)
        response["Content-Disposition"] = f'attachment; filename="gut_{query.gut}.kml"'
        return response


class DpPdfGenerate(APIView):
    """
    The development plan report: map with DP layers, zones the gut is in, and land rates.
    Needs a login (FastAPI did not ask for one; the apps and the website send it). Not counted as a download, as before.
    """

    def post(self, request):
        get_current_user(request)
        req = parse_body(request, DpPdfRequest)
        place = (req.gut_number, req.village, req.taluka, req.district)
        try:
            target_rows = queries.dp_gut(*place)
            if not target_rows:
                raise ApiError(404, f"Gut not found: {req.gut_number}")
            path = self.build(req, place, target_rows)
        except ApiError:
            raise
        except Exception as e:
            logger.exception(f"DP PDF failed for gut {req.gut_number}")
            raise ApiError(500, str(e))
        return download(read_and_delete(path), "application/pdf",
                        f"gut_{req.gut_number}_{req.village}_{req.taluka}.pdf")

    def build(self, req: DpPdfRequest, place: tuple, target_rows: list) -> str:
        english = queries.english_names(target_rows[0].fid)
        if not english:
            logger.warning(f"No English village match found for gut {req.gut_number} "
                           f"({req.village}, {req.taluka}, {req.district})")
        started = time.time()
        layers = queries.restriction_layers(target_rows[0])
        logger.info(f"Spatial intersect check: {time.time() - started:.2f}s ({len(layers)} matches)")
        edge_rows = queries.dp_neighbours(*place, req.edge_buffer)

        lons, lats = [], []
        for row in target_rows:
            if row.geojson:
                for outer, _ in dp_report.extract_rings(json.loads(row.geojson)):
                    lons += [c[0] for c in outer]
                    lats += [c[1] for c in outer]
        padding = 0.0009
        with DP_MAP_LOCK:
            map_image = dp_report.generate_cartopy_map_with_buffer(
                target_rows, edge_rows, None,
                min(lons) - padding, min(lats) - padding, max(lons) + padding, max(lats) + padding,
                req.gut_number, req.village, req.edge_buffer,
            )
        rates = queries.land_rates(english["district_en"], english["taluka_en"], english["village_en"],
                                   req.gut_number) if english else None
        return dp_report.generate_pdf_with_cartopy_map(
            req.gut_number, req.village, req.taluka, req.district, req.edge_buffer, map_image,
            asr_data=rates, spatial_matches=layers,
        )
