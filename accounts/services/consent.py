"""
Consent to the Terms, the disclaimer and offers (FastAPI's core/consent.py). A user is asked once:
once accepted, it stays accepted.
"""
from accounts.models import UserConsent
from accounts.schemas import ConsentIn
from common.exceptions import ApiError

# Stored with each acceptance as a record of the wording shown. Changing it does NOT ask users again.
CONSENT_VERSION = "2026-12-01"


def latest_consent(user_id: int) -> UserConsent | None:
    """Rows are only written after both required boxes are accepted"""
    return UserConsent.objects.filter(user_id=user_id).order_by("-id").first()


def require_mandatory_boxes(consent: ConsentIn) -> None:
    if not (consent.terms_accepted and consent.disclaimer_accepted):
        raise ApiError(400, "You must accept the Terms & Conditions and the disclaimer.")


def new_consent(user_id: int, consent: ConsentIn) -> UserConsent:
    return UserConsent(
        user_id=user_id,
        terms_accepted=consent.terms_accepted,
        disclaimer_accepted=consent.disclaimer_accepted,
        marketing_opt_in=bool(consent.marketing_opt_in),
        version=CONSENT_VERSION,
        platform=consent.platform,
    )


def marketing_change(latest: UserConsent, opt_in: bool, platform: str | None = None) -> UserConsent:
    """Copies the accepted version, so this never counts as accepting new wording"""
    return UserConsent(
        user_id=latest.user_id,
        terms_accepted=latest.terms_accepted,
        disclaimer_accepted=latest.disclaimer_accepted,
        marketing_opt_in=opt_in,
        version=latest.version,
        platform=platform,
    )
