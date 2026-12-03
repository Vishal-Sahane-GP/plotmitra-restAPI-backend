"""Simple per-key limits (login codes, feedback, account deletion, routes without login). Kept in this server process's memory: run one process."""
import ipaddress

from django.core.cache import cache
from rest_framework.views import APIView

from common.exceptions import ApiError


def over_limit(key: str, limit: int, seconds: int) -> bool:
    """Counts one hit in a window that starts with the first one"""
    cache.add(key, 0, seconds)
    try:
        return cache.incr(key) > limit
    except ValueError:  # the window ended between the two calls
        cache.set(key, 1, seconds)
        return False


def sender_ip(request) -> str | None:
    """
    The address to count requests by. Waitress (--trusted-proxy) takes it from what IIS added, not from what the
    sender wrote in X-Forwarded-For. None when only this machine's own address is known: everybody would share it.
    """
    try:
        address = ipaddress.ip_address(request.META.get("REMOTE_ADDR", ""))
    except ValueError:
        return None
    return None if address.is_loopback else str(address)


class PublicView(APIView):
    """
    For routes without login: at most `per_minute` requests from one internet address (or `per_hour`, when
    a view sets it), 429 above that.
    Views with the same `limit_name` are counted together. Not too low: phone networks share one address
    between many people.
    """

    limit_name: str
    per_minute = 60
    per_hour: int | None = None  # used instead of per_minute

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        ip = sender_ip(request)
        limit, seconds, wait = (self.per_hour, 3600, "an hour") if self.per_hour else (self.per_minute, 60, "a minute")
        if ip and over_limit(f"{self.limit_name}-ip:{ip}", limit, seconds):
            raise ApiError(429, f"Too many requests. Please wait {wait} and try again.", {"Retry-After": str(seconds)})
