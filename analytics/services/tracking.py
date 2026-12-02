"""Helpers for recording visits (FastAPI's services/utils.py)"""
import logging
import threading

import requests
from django.db import connection, connections
from user_agents import parse

from analytics.models import Visit

logger = logging.getLogger(__name__)


def client_ip(request) -> str:
    """The user's address; behind IIS it is in X-Forwarded-For"""
    forwarded_for = request.headers.get("X-Forwarded-For")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    return request.headers.get("X-Real-IP") or request.META.get("REMOTE_ADDR") or "unknown"


def describe_user_agent(user_agent: str) -> dict:
    try:
        ua = parse(user_agent)
        return {
            "browser": f"{ua.browser.family} {ua.browser.version_string}",
            "device": ua.device.family if ua.is_mobile or ua.is_tablet else "Desktop",
            "os": f"{ua.os.family} {ua.os.version_string}",
        }
    except Exception as e:
        logger.error(f"Error parsing user agent: {e}")
        return {"browser": "Unknown", "device": "Unknown", "os": "Unknown"}


def set_location(table: str, row_id: int, lat: float, lng: float) -> None:
    """The PostGIS `location` column of a visit or event"""
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {table} SET location = ST_GeomFromText(%s, 4326) WHERE id = %s",
                       [f"POINT({lng} {lat})", row_id])


def place_of_ip(ip: str) -> dict:
    """Country/region/city from ip-api.com (free); all None when unknown"""
    if ip in ("127.0.0.1", "localhost", "::1"):
        return {"country": "Local", "region": "Development", "city": "localhost", "latitude": None, "longitude": None}
    try:
        answer = requests.get(f"http://ip-api.com/json/{ip}",
                              params={"fields": "status,country,regionName,city,lat,lon"}, timeout=5)
        if answer.status_code == 200:
            data = answer.json()
            if data.get("status") == "success":
                return {"country": data.get("country"), "region": data.get("regionName"), "city": data.get("city"),
                        "latitude": data.get("lat"), "longitude": data.get("lon")}
    except Exception as e:
        logger.error(f"Error fetching location for IP {ip}: {e}")
    return {"country": None, "region": None, "city": None, "latitude": None, "longitude": None}


def _fill_in_place(visit_id: int, ip: str) -> None:
    try:
        place = place_of_ip(ip)
        Visit.objects.filter(id=visit_id).update(country=place["country"], region=place["region"], city=place["city"])
        if place["latitude"] and place["longitude"]:
            set_location("visits", visit_id, place["latitude"], place["longitude"])
    except Exception as e:
        logger.error(f"Error updating visit location: {e}")
    finally:
        connections.close_all()  # this thread's own database connection


def fill_in_place_later(visit_id: int, ip: str) -> None:
    """After the reply, as FastAPI's background task did, so the app does not wait for ip-api.com"""
    threading.Thread(target=_fill_in_place, args=(visit_id, ip), daemon=True).start()
