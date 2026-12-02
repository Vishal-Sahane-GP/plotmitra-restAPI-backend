"""
Login tokens, identical to FastAPI's core/security.py (same secret, algorithm and claims), so users
who are logged in stay logged in when the server switches.
"""
from datetime import datetime, timedelta, timezone

from django.conf import settings
from jose import JWTError, jwt

from accounts.models import User
from common.exceptions import ApiError, unauthorized


def _encode(subject: str, kind: str, lifetime: timedelta, extra: dict) -> str:
    now = datetime.now(timezone.utc)
    payload = {"sub": subject, "type": kind, "iat": now, "exp": now + lifetime, **extra}
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_access_token(user) -> str:
    # user_id is needed by the plan checks
    return _encode(user.mobile, "access", timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES), {"user_id": user.id})


def create_refresh_token(user) -> str:
    return _encode(user.mobile, "refresh", timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS), {"user_id": user.id})


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    except JWTError:
        raise unauthorized("Invalid or expired token", bearer=True)


def validate_token_user(payload: dict) -> tuple[int, str]:
    """
    (user_id, mobile) when the token belongs to an existing, active account. Number AND id must match:
    a deleted account's number can register again, and its old tokens must not open the new account.
    """
    mobile, user_id = payload.get("sub"), payload.get("user_id")
    if mobile and type(user_id) is int:
        row = User.objects.filter(id=user_id, mobile=mobile).values_list("is_active").first()
        if row is not None and row[0] is not False:  # an empty is_active counts as active, as in FastAPI
            return user_id, mobile
    raise unauthorized("Session is no longer valid. Please log in again.", bearer=True)


def get_current_user(request) -> dict:
    """The logged-in user from the Authorization header: {"mobile", "payload"}. 401 when not logged in."""
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise unauthorized("Not authenticated", bearer=True)
    return _user_of(token)


def _user_of(token: str) -> dict:
    payload = decode_token(token)
    if payload.get("type") != "access":
        raise unauthorized("Invalid token type")
    if not payload.get("sub"):
        raise unauthorized("Token subject missing")
    validate_token_user(payload)
    return {"mobile": payload["sub"], "payload": payload}


def get_current_user_for_image(request) -> dict:
    """Like get_current_user, but the token may also be in the address (?token=...): images are loaded without headers"""
    header = request.headers.get("Authorization", "")
    token = header.split(" ", 1)[1] if header.lower().startswith("bearer ") else request.query_params.get("token")
    if not token:
        raise unauthorized("Not authenticated")
    return _user_of(token)


def is_admin(current_user: dict) -> bool:
    return current_user["mobile"] in settings.ADMIN_MOBILES


def require_admin(request) -> dict:
    """The logged-in user, or 403 when their number is not in ADMIN_MOBILES"""
    current_user = get_current_user(request)
    if not is_admin(current_user):
        raise ApiError(403, "Admin access required.")
    return current_user
