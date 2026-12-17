"""
Account deletion (DELETE /api/v1/auth/account), ported from FastAPI's routes/account.py.

Payments, subscriptions and consent records are kept. Their user_id is a required link, so the users
row stays too, with every personal field cleared.
"""
import logging

from django.db import ProgrammingError, transaction
from django.db.models import Q
from django.utils import timezone

from accounts.models import User, UserProfile
from accounts.services.consent import latest_consent, marketing_change
from analytics.models import Event, Visit
from common.exceptions import ApiError, unauthorized
from documents.models import PropertyDocument, UploadedFile
from documents.services.storage import stored_file
from payments.models import Subscription, UserUsage
from userdata.models import Bookmark, Feedback, ReportEntry, UserLocation

logger = logging.getLogger(__name__)


def active_user(current_user: dict, lock: bool = False) -> User:
    rows = User.objects.select_for_update() if lock else User.objects
    user = rows.filter(mobile=current_user["mobile"]).first()
    if user is None or user.is_active is False:
        raise ApiError(404, "User not found.")
    # A token from a deleted account must not delete a newer account on the same number
    token_user_id = current_user["payload"].get("user_id")
    if token_user_id is not None and token_user_id != user.id:
        raise unauthorized("Please log in again.")
    return user


def mobile_variants(mobile: str) -> list[str]:
    """uploaded_files.uploaded_by and feedback.mobile may be stored with or without the 91"""
    return [mobile, mobile[2:]] if len(mobile) == 12 and mobile.startswith("91") else [mobile]


def erase_user_data(user: User) -> list[str]:
    """Deletes or anonymizes everything of this user; returns the stored file paths. Call inside a transaction."""
    user_id, variants = user.id, mobile_variants(user.mobile)
    uploads = UploadedFile.objects.filter(Q(user_id=user_id) | Q(uploaded_by__in=variants))
    documents = PropertyDocument.objects.filter(uploaded_by=user.mobile)

    # Collect the paths before the rows are gone
    paths = {p for p in uploads.values_list("file_path", flat=True) if p}
    for row in documents.values_list("file_7_12", "file_mojni", "file_architecture"):
        paths.update(p for p in row if p)

    # Consent stays as proof, but offers end with the account
    consent = latest_consent(user_id)
    if consent and consent.marketing_opt_in:
        marketing_change(consent, False).save()

    # Events before visits, documents before users.mobile changes (links between the tables)
    Event.objects.filter(visit__user_id=user_id).delete()
    Visit.objects.filter(user_id=user_id).delete()
    Feedback.objects.filter(Q(user_id=user_id) | Q(mobile__in=variants)).delete()
    erase_reports(user_id, variants)
    Bookmark.objects.filter(user_id=user_id).delete()
    UserProfile.objects.filter(user_id=user_id).delete()
    UserLocation.objects.filter(user_id=user_id).delete()
    UserUsage.objects.filter(user_id=user_id).delete()
    uploads.delete()
    documents.delete()
    Subscription.objects.filter(user_id=user_id, status="active").update(status="cancelled", updated_at=timezone.now())
    User.objects.filter(id=user_id).update(mobile=f"del_{user_id}", name=None, email=None,
                                           is_active=False, is_verified=False, updated_at=timezone.now())
    return sorted(paths)


def erase_reports(user_id: int, variants: list[str]) -> None:
    """Help & feedback reports (feedback_reports). Own savepoint: before docs/sql/feedback_reports.sql
    has run the table is missing, and that must not stop the account from being deleted."""
    try:
        with transaction.atomic():
            ReportEntry.objects.filter(Q(user_id=user_id) | Q(mobile__in=variants)).delete()
    except ProgrammingError:
        logger.warning("Account %s: feedback_reports table missing, nothing to erase", user_id)


def remove_files(paths: list[str], user_id: int) -> None:
    """After the commit, so a failure is logged for manual cleanup, never raised. Only inside UPLOAD_DIR."""
    for recorded in paths:
        try:
            path = stored_file(recorded)
            if path is None:
                logger.error("Account %s: file not found: %s", user_id, recorded)
                continue
            path.unlink()
        except (OSError, ValueError):
            logger.exception("Account %s: could not delete file: %s", user_id, recorded)
