"""Saved plots, user location and feedback (ported from FastAPI's bookmarks.py, user_location.py, feedback.py)"""
import logging

from django.db import IntegrityError, ProgrammingError, connection, transaction
from pydantic import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.services.tokens import get_current_user
from accounts.services.users import get_user
from common.exceptions import ApiError
from common.rate_limit import over_limit
from common.validation import parse_body, parse_json, parse_path
from userdata.models import Bookmark, Feedback, ReportEntry
from userdata.schemas import (
    BookmarkCreate,
    BookmarkPath,
    BookmarkRename,
    BookmarkResponse,
    FeedbackIn,
    FeedbackReportIn,
    LocationUpdate,
)

logger = logging.getLogger(__name__)


# ── Saved plots ───────────────────────────────────────────────────────────────

def bookmark_json(bookmark: Bookmark) -> dict:
    return BookmarkResponse.model_validate(bookmark).model_dump(mode="json")


def own_bookmark(current_user: dict, bookmark_id: int) -> Bookmark:
    bookmark = Bookmark.objects.filter(id=bookmark_id, user=get_user(current_user)).first()
    if not bookmark:
        raise ApiError(404, "Bookmark not found")
    return bookmark


class Bookmarks(APIView):
    def get(self, request):
        user = get_user(get_current_user(request))
        return Response([bookmark_json(b) for b in Bookmark.objects.filter(user=user).order_by("-created_at")])

    def post(self, request):
        """Saving the same plot again returns the one already saved"""
        current_user = get_current_user(request)
        body = parse_body(request, BookmarkCreate)
        plot = {"user": get_user(current_user), "gut": body.gut, "village": body.village,
                "taluka": body.taluka, "district": body.district}
        bookmark = Bookmark.objects.filter(**plot).first()
        if not bookmark:
            try:
                with transaction.atomic():
                    bookmark = Bookmark.objects.create(user=plot["user"], **body.model_dump())
            except IntegrityError:  # saved by another request in the same moment
                bookmark = Bookmark.objects.filter(**plot).first()
                if not bookmark:
                    raise
        return Response(bookmark_json(bookmark))


class BookmarkDetail(APIView):
    def get(self, request, bookmark_id):
        current_user = get_current_user(request)
        return Response(bookmark_json(own_bookmark(current_user, parse_path(BookmarkPath, bookmark_id=bookmark_id).bookmark_id)))

    def patch(self, request, bookmark_id):
        current_user = get_current_user(request)
        bookmark_id = parse_path(BookmarkPath, bookmark_id=bookmark_id).bookmark_id
        label = parse_body(request, BookmarkRename).label.strip()
        bookmark = own_bookmark(current_user, bookmark_id)
        if label:
            bookmark.label = label
            bookmark.save(update_fields=["label"])
        return Response(bookmark_json(bookmark))

    def delete(self, request, bookmark_id):
        current_user = get_current_user(request)
        bookmark_id = parse_path(BookmarkPath, bookmark_id=bookmark_id).bookmark_id
        own_bookmark(current_user, bookmark_id).delete()
        return Response({"deleted": True, "id": bookmark_id})


# ── User location ─────────────────────────────────────────────────────────────

class Location(APIView):
    def post(self, request):
        current_user = get_current_user(request)
        body = parse_json(request)
        if not isinstance(body, dict):
            raise ApiError(422, [{"type": "dict_type", "loc": ["body"], "msg": "Input should be a valid dictionary", "input": body}])
        try:
            data = LocationUpdate.model_validate(body)
        except ValidationError as e:  # this route answers 400, not 422
            raise ApiError(400, [
                {"field": ".".join(str(p) for p in err["loc"]), "message": err["msg"]} for err in e.errors()
            ])
        user = get_user(current_user)
        with connection.cursor() as cursor:
            # ST_MakePoint takes x = longitude, y = latitude; created_at is filled by the database
            cursor.execute(
                "INSERT INTO user_locations (user_id, geom, accuracy)"
                " VALUES (%s, ST_SetSRID(ST_MakePoint(%s, %s), 4326), %s)",
                [user.id, data.longitude, data.latitude, data.accuracy],
            )
        return Response({"success": True})


# ── Feedback ──────────────────────────────────────────────────────────────────

FEEDBACK_PER_HOUR = 5


class CreateFeedback(APIView):
    def post(self, request):
        current_user = get_current_user(request)
        body = parse_body(request, FeedbackIn)
        mobile = current_user["mobile"]
        if over_limit(f"feedback:{mobile}", FEEDBACK_PER_HOUR, 3600):
            return Response({"error": f"Rate limit exceeded: {FEEDBACK_PER_HOUR} per 1 hour"}, status=429)
        meta = body.meta
        Feedback.objects.create(
            user=get_user(current_user),
            mobile=mobile,
            rating=body.rating,
            feature=body.feature,
            details=(body.details or "").strip() or None,
            source=meta.source,
            platform=meta.platform,
            app_version=meta.app_version,
            user_agent=meta.user_agent,
            screen=meta.screen,
            language=meta.language,
            client_submitted_at=meta.submitted_at,
        )
        return Response({"ok": True}, status=201)


class FeedbackReport(APIView):
    """POST v1/feedback/report: problem reports, wrong land details and ideas from the app's Help & feedback.

    Body: {"type": "problem" | "data" | "idea", "topic": str | null, "details": str (1-500), "meta": {...}}
    Reply: 201 {"ok": true}

    Saved in the new `feedback_reports` table (docs/sql/feedback_reports.sql). Until that table exists on the
    database the report is accepted but not kept (logged), so the app works before and after it is created.
    The existing `feedback` table and POST v1/feedback stay as they are.
    """

    def post(self, request):
        current_user = get_current_user(request)
        body = parse_body(request, FeedbackReportIn)
        mobile = current_user["mobile"]
        if over_limit(f"feedback-report:{mobile}", FEEDBACK_PER_HOUR, 3600):
            return Response({"error": f"Rate limit exceeded: {FEEDBACK_PER_HOUR} per 1 hour"}, status=429)
        details = body.details.strip()
        if not details:
            raise ApiError(422, "details must not be empty")
        meta = body.meta
        try:
            # Own savepoint: a missing table must not break the rest of the request
            with transaction.atomic():
                ReportEntry.objects.create(
                    user=get_user(current_user),
                    mobile=mobile,
                    type=body.type,
                    topic=(body.topic or "").strip() or None,
                    details=details,
                    source=meta.source,
                    platform=meta.platform,
                    app_version=meta.app_version,
                    user_agent=meta.user_agent,
                    screen=meta.screen,
                    language=meta.language,
                    client_submitted_at=meta.submitted_at,
                )
        except ProgrammingError:
            # feedback_reports not created yet (docs/sql/feedback_reports.sql)
            logger.warning("feedback_reports table missing: report from %s not saved", mobile)
        return Response({"ok": True}, status=201)
