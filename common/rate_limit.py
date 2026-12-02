"""Simple per-key limits (login codes, feedback, account deletion). Kept in this server process's memory: run one process."""
import ipaddress

from django.core.cache import cache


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
