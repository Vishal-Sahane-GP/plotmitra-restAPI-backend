"""MSG91 OTP API (v5), ported from FastAPI's services/msg91.py"""
import logging
import re

import requests
from django.conf import settings

from common.exceptions import ApiError

logger = logging.getLogger(__name__)

BASE_URL = "https://api.msg91.com/api/v5/"
TIMEOUT = 10


def normalize_mobile(mobile: str) -> str:
    """Strip spaces/dashes, prepend 91 to a bare 10-digit Indian number"""
    mobile = re.sub(r"[\s\-]", "", mobile)
    return f"91{mobile}" if re.fullmatch(r"[6-9]\d{9}", mobile) else mobile


def _call(method: str, path: str, **kwargs) -> dict:
    try:
        resp = requests.request(method, BASE_URL + path, timeout=TIMEOUT, **kwargs)
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as exc:
        # Type only: the full text contains the URL, and the URL contains the MSG91 key
        logger.error("MSG91 unreachable: %s", type(exc).__name__)
        raise ApiError(503, "The OTP service is not available right now. Please try again in a few minutes.")


def _raise_if_error(data: dict) -> None:
    if data.get("type") == "error":
        raise ApiError(400, data.get("message", "MSG91 returned an error"))


def _is_test_mobile(mobile: str) -> bool:
    return bool(settings.TEST_OTP) and mobile in settings.TEST_MOBILE


def send_otp(mobile: str) -> None:
    mobile = normalize_mobile(mobile)
    if _is_test_mobile(mobile):
        return
    _raise_if_error(_call("POST", "otp", json={
        "authkey": settings.MSG91_AUTH_KEY,
        "template_id": settings.MSG91_TEMPLATE_ID,
        "sender": settings.MSG91_SENDER_ID,
        "mobile": mobile,
    }))


def verify_otp(mobile: str, otp: str) -> bool:
    mobile = normalize_mobile(mobile)
    if _is_test_mobile(mobile) and otp == settings.TEST_OTP:
        return True
    data = _call("GET", "otp/verify", params={"authkey": settings.MSG91_AUTH_KEY, "mobile": mobile, "otp": otp})
    return data.get("type") == "success"


def resend_otp(mobile: str, retry_type: str) -> None:
    """retry_type: "text" or "voice" """
    mobile = normalize_mobile(mobile)
    if _is_test_mobile(mobile):
        return
    _raise_if_error(_call("GET", "otp/retry", params={
        "authkey": settings.MSG91_AUTH_KEY,
        "mobile": mobile,
        "retrytype": retry_type,
    }))
