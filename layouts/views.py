"""
RERA layouts (projects):
POST /api/layouts/nearby                         projects near a point (Pro)
GET  /api/layouts/<project id>/documents         the project's layout PDFs (any logged-in user)
GET  /api/layouts/<project id>/documents/<file>  one of them (?action=download to save it):
                                                 Pro 10 a day, Free and Basic 5 in total
"""
from datetime import datetime, timedelta, timezone

from django.http import FileResponse
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.services.tokens import get_current_user
from accounts.services.users import get_user
from common.exceptions import ApiError
from common.rate_limit import over_limit
from common.validation import parse_body
from layouts.schemas import NearbyRequest
from layouts.services import documents, nearby
from payments.services.limits import use_feature
from payments.services.tiers import get_user_tier

PRO = 2
PRO_PDFS_PER_DAY = 10
INDIA = timezone(timedelta(hours=5, minutes=30))


def require_pro(current_user: dict) -> None:
    if get_user_tier(get_user(current_user).id) < PRO:
        raise ApiError(403, "Requires Pro plan.")


def count_download(current_user: dict) -> None:
    """
    Pro: 10 a day (429 above), counted in memory like the export PDFs; the day changes at midnight in India.
    Free and Basic: 5 in total (402 above), kept in user_usage.layout_pdf_count.
    """
    user_id = get_user(current_user).id
    if get_user_tier(user_id) >= PRO:
        if over_limit(f"layout-pdf:{current_user['mobile']}:{datetime.now(INDIA).date()}", PRO_PDFS_PER_DAY, 24 * 3600):
            raise ApiError(429, f"You have reached today's limit of {PRO_PDFS_PER_DAY} layout PDF downloads. "
                                "Please try again tomorrow.")
    else:
        use_feature(user_id, "layout_pdf")


class Nearby(APIView):
    def post(self, request):
        current_user = get_current_user(request)
        body = parse_body(request, NearbyRequest)
        require_pro(current_user)
        lon, lat = body.geometry.coordinates
        return Response(nearby.nearby(lon, lat, body.radius_m))


class Documents(APIView):
    def get(self, request, project_id):
        get_current_user(request)
        return Response(documents.list_documents(project_id))


class Document(APIView):
    def get(self, request, project_id, file_path):
        current_user = get_current_user(request)
        path = documents.find_document(project_id, file_path)  # a missing file is not counted
        count_download(current_user)
        return FileResponse(
            open(path, "rb"),
            as_attachment=request.query_params.get("action", "view") == "download",
            filename=path.name,
            content_type="application/pdf",
        )
