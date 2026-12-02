"""Razorpay: creating orders and checking signatures (ported from FastAPI's routes/payment.py)"""
import hashlib
import hmac

import requests
from django.conf import settings

from common.exceptions import ApiError

ORDERS_URL = "https://api.razorpay.com/v1/orders"


def create_razorpay_order(price: float) -> str:
    """Creates the order and returns its id"""
    try:
        resp = requests.post(
            ORDERS_URL,
            auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
            # round, not int: 19.99 * 100 is 1998.99… and int() would charge one paisa less
            json={"amount": round(price * 100), "currency": "INR", "payment_capture": 1},
            timeout=15,
        )
        data = resp.json()
    except requests.RequestException as exc:
        raise ApiError(500, f"Order creation failed: {type(exc).__name__}")
    if not resp.ok:
        raise ApiError(500, f"Order creation failed: {data.get('error', {}).get('description', resp.status_code)}")
    return data["id"]


def signature_is_valid(secret: str, message: bytes, signature: str) -> bool:
    expected = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode())
