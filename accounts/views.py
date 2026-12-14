"""
Login, profile, consent and account deletion (ported from FastAPI's routes/auth.py, consent.py, account.py).
/api/v1/auth/... and /api/v1/users/consent
"""
import logging
import re

from django.core.cache import cache
from django.db import transaction
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import User
from accounts.schemas import (
    ConsentIn,
    DeleteAccountRequest,
    RefreshTokenRequest,
    ResendOTPRequest,
    SendOTPRequest,
    VerifyOTPRequest,
)
from accounts.services import otp
from accounts.services.consent import latest_consent, marketing_change, new_consent, require_mandatory_boxes
from accounts.services.deletion import active_user, erase_user_data, remove_files
from accounts.services.tokens import (
    create_access_token,
    create_refresh_token,
    decode_token,
    get_current_user,
    validate_token_user,
)
from accounts.services.users import get_or_create_user, get_user
from accounts.schemas import ProfileIn
from accounts.services.profile import get_profile, save_profile
from common.exceptions import ApiError, unauthorized
from common.rate_limit import over_limit, sender_ip
from common.validation import parse_body
from payments.services.tiers import TIER_NAMES, active_subscription

logger = logging.getLogger(__name__)

DELETES_PER_HOUR = 5
PROFILE_SAVES_PER_HOUR = 30
CODES_PER_HOUR = 10    # SMS sent to one number (first and resent)
GUESSES_PER_HOUR = 10  # tries for one number; a right code starts the count again
# Of each, from one internet address. High, because phone networks share one address between many people
PER_ADDRESS_PER_HOUR = 100


# ── Login ─────────────────────────────────────────────────────────────────────

def token_response(user: User, is_new_user: bool = False) -> Response:
    return Response({
        "access_token": create_access_token(user),
        "refresh_token": create_refresh_token(user),
        "token_type": "bearer",
        "is_new_user": is_new_user,
    })


def limit_key(action: str, mobile: str) -> str:
    """The last 10 digits, so that +91, 0 or spaces in front do not give extra tries"""
    return f"{action}:{re.sub('[^0-9]', '', mobile)[-10:]}"


def too_many(request, action: str, mobile: str, limit: int) -> Response | None:
    """Counts one request; the 429 reply when the address or the number is over its limit"""
    ip = sender_ip(request)
    if ((ip and over_limit(f"{action}-ip:{ip}", PER_ADDRESS_PER_HOUR, 3600))
            or over_limit(limit_key(action, mobile), limit, 3600)):
        text = "Too many attempts. Please try again after 1 hour."
        return Response({"detail": text, "message": text}, status=429)  # the apps show detail, the website message
    return None


class SendOTP(APIView):
    def post(self, request):
        mobile = parse_body(request, SendOTPRequest).mobile
        if limited := too_many(request, "otp-send", mobile, CODES_PER_HOUR):
            return limited
        otp.send_otp(mobile)
        return Response({"message": "OTP sent successfully."})


class VerifyOTP(APIView):
    def post(self, request):
        body = parse_body(request, VerifyOTPRequest)
        if limited := too_many(request, "otp-guess", body.mobile, GUESSES_PER_HOUR):
            return limited
        if not otp.verify_otp(body.mobile, body.otp):
            raise ApiError(400, "Invalid or expired OTP.")
        cache.delete(limit_key("otp-guess", body.mobile))
        user, is_new = get_or_create_user(body.mobile)
        if user.is_active is False:
            raise ApiError(403, "This account is inactive.")
        return token_response(user, is_new)


class ResendOTP(APIView):
    def post(self, request):
        body = parse_body(request, ResendOTPRequest)
        if limited := too_many(request, "otp-send", body.mobile, CODES_PER_HOUR):
            return limited
        otp.resend_otp(body.mobile, body.retry_type)
        return Response({"message": "OTP resent successfully."})


class Refresh(APIView):
    def post(self, request):
        payload = decode_token(parse_body(request, RefreshTokenRequest).refresh_token)
        if payload.get("type") != "refresh":
            raise unauthorized("Invalid token type. Provide a refresh token.")
        if not payload.get("sub"):
            raise unauthorized("Invalid token payload.")
        # Refresh tokens from before the user's id was put in them are refused: log in again
        user_id, _ = validate_token_user(payload)
        return token_response(User.objects.get(id=user_id))


class Me(APIView):
    def get(self, request):
        user = get_user(get_current_user(request))
        sub = active_subscription(user.id)
        tier = sub.plan.tier_level if sub else 0
        return Response({
            "id": user.id,
            "mobile": user.mobile,
            "name": user.name,
            "email": user.email,
            "is_active": user.is_active,
            "is_verified": user.is_verified,
            "created_at": user.created_at,
            "tier": tier,
            "plan_name": TIER_NAMES[tier],
            "expires_at": sub.expires_at if sub else None,
        })


# ── Consent (GET + POST /api/v1/users/consent) ────────────────────────────────

def consent_reply(accepted: bool, marketing_opt_in: bool) -> Response:
    return Response({"accepted": accepted, "marketing_opt_in": marketing_opt_in})


class Consent(APIView):
    def get(self, request):
        """Has the user accepted? (the apps ask after login and when opened)"""
        consent = latest_consent(get_current_user(request)["payload"]["user_id"])
        return consent_reply(consent is not None, consent.marketing_opt_in if consent else False)

    def post(self, request):
        """Accept (asked once); afterwards only changes the offers choice"""
        current_user = get_current_user(request)
        body = parse_body(request, ConsentIn)
        require_mandatory_boxes(body)
        with transaction.atomic():
            # Locks the user row, so double taps and account deletion cannot interleave
            user_id = (User.objects.select_for_update()
                       .filter(id=current_user["payload"]["user_id"], mobile=current_user["mobile"])
                       .values_list("id", flat=True).first())
            if user_id is None:
                raise unauthorized("Session is no longer valid. Please log in again.")
            consent = latest_consent(user_id)
            marketing = consent.marketing_opt_in if consent else False
            if body.marketing_opt_in is not None:  # left out: keep the earlier choice
                marketing = body.marketing_opt_in
            if consent is None:
                new_consent(user_id, body).save()
            elif consent.marketing_opt_in != marketing:
                marketing_change(consent, marketing, body.platform).save()
        return consent_reply(True, marketing)


# ── Account deletion (DELETE /api/v1/auth/account) ────────────────────────────

class DeleteAccount(APIView):
    """The app first calls /auth/send-otp for the user's own number, then this with the OTP"""

    def delete(self, request):
        current_user = get_current_user(request)
        body = parse_body(request, DeleteAccountRequest)
        if over_limit(f"delete-account:{current_user['mobile']}", DELETES_PER_HOUR, 3600):
            return Response({"error": f"Rate limit exceeded: {DELETES_PER_HOUR} per 1 hour"}, status=429)

        user = active_user(current_user)
        # The OTP is always checked against the token's number, never one from the body
        if not otp.verify_otp(user.mobile, body.otp):
            raise ApiError(400, "Invalid or expired OTP.")

        try:
            with transaction.atomic():
                # The lock blocks a second delete, and new rows pointing at this user
                user = active_user(current_user, lock=True)
                paths = erase_user_data(user)
        except ApiError:
            raise
        except Exception:
            logger.exception("Account %s: deletion failed, rolled back", user.id)
            raise ApiError(500, "Could not delete the account. Nothing was deleted.")

        remove_files(paths, user.id)
        return Response({"message": "Account deleted successfully."})


# ── Optional profile details (GET / PUT /api/v1/users/profile) ─────────────────

class Profile(APIView):
    """Email, profession and company from the Account page, in user_profiles (may have no row)"""

    def get(self, request):
        return Response(get_profile(get_current_user(request)["payload"]["user_id"]))

    def put(self, request):
        current_user = get_current_user(request)
        body = parse_body(request, ProfileIn)
        if over_limit(f"profile:{current_user['mobile']}", PROFILE_SAVES_PER_HOUR, 3600):
            raise ApiError(429, "Too many changes. Please try again later.")
        with transaction.atomic():
            # Same check as consent: locks the user row, so a token from a deleted account cannot write
            user_id = (User.objects.select_for_update()
                       .filter(id=current_user["payload"]["user_id"], mobile=current_user["mobile"])
                       .values_list("id", flat=True).first())
            if user_id is None:
                raise unauthorized("Session is no longer valid. Please log in again.")
            reply = save_profile(user_id, body)
        return Response(reply)
