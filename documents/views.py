"""File uploads and property documents (ported from FastAPI's routes/files.py and routes/property_documents.py)"""
import mimetypes
from contextlib import contextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.db import IntegrityError, transaction
from django.http import FileResponse
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.services.tokens import get_current_user, is_admin, require_admin
from common.exceptions import ApiError
from common.validation import missing, parse_form, parse_query
from documents.models import PropertyDocument, UploadedFile
from documents.schemas import DashboardQuery, FileInfo, PageQuery, PropertyDocumentResponse
from documents.services import storage

INDIA = ZoneInfo("Asia/Kolkata")


def without_91(mobile: str | None) -> str | None:
    return mobile[2:] if mobile and mobile.startswith("91") else mobile


def to_json(schema, row, **changes) -> dict:
    return {**schema.model_validate(row).model_dump(mode="json"), **changes}


def paginate(rows, page: int, limit: int, default_limit: int, max_limit: int):
    """(rows of this page, {total, page, limit, total_pages})"""
    page = max(page, 1)
    limit = min(limit if limit >= 1 else default_limit, max_limit)
    total = rows.count()
    start = (page - 1) * limit
    return rows[start:start + limit], {
        "total": total, "page": page, "limit": limit, "total_pages": (total + limit - 1) // limit,
    }


@contextmanager
def saved_files():
    """Collects the files written to disk; removes them again when the request fails"""
    paths = []
    try:
        yield paths
    except BaseException:
        for path in paths:
            path.unlink(missing_ok=True)
        raise


# ── /api/files ────────────────────────────────────────────────────────────────

class UploadFiles(APIView):
    def post(self, request):
        mobile = without_91(get_current_user(request)["mobile"])
        files = request._request.FILES.getlist("files")
        if not files:
            raise ApiError(422, [missing("body", "files")])
        for file in files:
            if storage.extension(file.name) not in storage.ALLOWED_EXTENSIONS:
                raise ApiError(400, f"File '{file.name}' not allowed. Allowed: {', '.join(storage.ALLOWED_EXTENSIONS)}")
            storage.check_size(file)

        rows = []
        with saved_files() as paths, transaction.atomic():
            for file in files:
                path = storage.save(file, mobile)
                paths.append(path)
                rows.append(UploadedFile.objects.create(
                    filename=path.name,
                    original_filename=file.name[:255],
                    file_type="pdf" if storage.extension(file.name) == ".pdf" else "cad",
                    mime_type=(file.content_type or "application/octet-stream")[:100],
                    file_size=file.size,
                    file_path=str(path),
                    uploaded_by=mobile,
                ))
        return Response([to_json(FileInfo, row) for row in rows], status=201)


class TestUpload(APIView):
    def get(self, request):
        return Response({"message": "File upload endpoint is working!"})


class MyUploads(APIView):
    def get(self, request):
        mobile = get_current_user(request)["mobile"]
        query = parse_query(request, PageQuery)
        rows = UploadedFile.objects.filter(uploaded_by__in=[mobile, without_91(mobile)]).order_by("id")
        rows, info = paginate(rows, query.page, query.limit, 10, 50)
        return Response({**info, "files": [to_json(FileInfo, r, uploaded_by=without_91(r.uploaded_by)) for r in rows]})


# ── /api/property-documents ───────────────────────────────────────────────────

# form field -> name in error messages
DOCUMENT_FIELDS = {"file_7_12": "7/12", "file_mojni": "Mojni", "file_architecture": "Architecture"}
# {file_type} in the download URL -> column
DOWNLOAD_TYPES = {"7-12": "file_7_12", "mojni": "file_mojni", "architecture": "file_architecture"}


def next_gid() -> str:
    """P<yymmdd>-<number of the day>"""
    prefix = f"P{datetime.now(INDIA):%y%m%d}-"
    last = PropertyDocument.objects.filter(gid__startswith=prefix).order_by("-id").first()
    return f"{prefix}{int(last.gid.split('-')[-1]) + 1 if last else 1:03d}"


def create_document(**fields) -> PropertyDocument:
    """Two uploads at the same moment can get the same number; the later one takes the next"""
    for attempt in range(5):
        try:
            with transaction.atomic():
                return PropertyDocument.objects.create(gid=next_gid(), **fields)
        except IntegrityError:
            if attempt == 4:
                raise


class UploadPropertyDocuments(APIView):
    def post(self, request):
        mobile = get_current_user(request)["mobile"]
        form = parse_form(request, ("district", "taluka", "village", "email"), ("remark",))
        files = {name: request._request.FILES[name] for name in DOCUMENT_FIELDS if name in request._request.FILES}
        for name, file in files.items():
            if storage.extension(file.name) not in storage.ALLOWED_EXTENSIONS:
                raise ApiError(400, f"{DOCUMENT_FIELDS[name]} file type not allowed."
                                    f" Allowed: {', '.join(storage.ALLOWED_EXTENSIONS)}")
            storage.check_size(file)

        with saved_files() as paths:
            columns = {}
            for name, file in files.items():
                paths.append(storage.save(file, without_91(mobile)))
                columns[name] = str(paths[-1])
            document = create_document(uploaded_by=mobile, **form, **columns)
        return Response(to_json(PropertyDocumentResponse, document, uploaded_by=without_91(mobile)), status=201)


class MyProperties(APIView):
    def get(self, request):
        mobile = get_current_user(request)["mobile"]
        query = parse_query(request, PageQuery)
        rows = PropertyDocument.objects.filter(uploaded_by=mobile).order_by("-created_at")
        rows, info = paginate(rows, query.page, query.limit, 10, 50)
        return Response({"success": True, "data": {
            **info, "properties": [to_json(PropertyDocumentResponse, r) for r in rows]}})


def start_of_day(name: str, value: str) -> datetime:
    try:
        return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=INDIA)
    except ValueError:
        raise ApiError(400, f"{name} must be a date like 2026-12-31")


class Dashboard(APIView):
    """Everybody's documents: admins only (FastAPI showed this without login)"""

    def get(self, request):
        require_admin(request)
        query = parse_query(request, DashboardQuery)
        rows = PropertyDocument.objects.order_by("-created_at")
        if query.from_date:
            rows = rows.filter(created_at__gte=start_of_day("from_date", query.from_date))
        if query.to_date:  # up to the end of that day
            rows = rows.filter(created_at__lt=start_of_day("to_date", query.to_date) + timedelta(days=1))
        if query.mobile:
            rows = rows.filter(uploaded_by=query.mobile if query.mobile.startswith("91") else f"91{query.mobile}")
        rows, info = paginate(rows, query.page, query.limit, 20, 100)
        return Response({"success": True, "data": {
            "total_applications": info["total"],
            "page": info["page"],
            "limit": info["limit"],
            "total_pages": info["total_pages"],
            "filters_applied": {"from_date": query.from_date, "to_date": query.to_date, "mobile": query.mobile},
            "applications": [to_json(PropertyDocumentResponse, r) for r in rows],
        }})


class DownloadPropertyFile(APIView):
    """The owner's or an admin's access to one file (FastAPI gave it to anyone who guessed the number)"""

    def get(self, request, gid, file_type):
        current_user = get_current_user(request)
        document = PropertyDocument.objects.filter(gid=gid).first()
        # Somebody else's document looks the same as one that does not exist
        if not document or not (document.uploaded_by == current_user["mobile"] or is_admin(current_user)):
            raise ApiError(404, f"Property with GID {gid} not found")
        if file_type not in DOWNLOAD_TYPES:
            raise ApiError(400, "Invalid file type. Must be '7-12', 'mojni', or 'architecture'")
        recorded = getattr(document, DOWNLOAD_TYPES[file_type])
        if not recorded:
            raise ApiError(404, f"{file_type} file not uploaded for this property")
        path = storage.stored_file(recorded)
        if not path:
            raise ApiError(404, "File not found on server")
        return FileResponse(
            open(path, "rb"),
            as_attachment=request.query_params.get("action", "view") == "download",
            filename=path.name,
            content_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream",
        )
