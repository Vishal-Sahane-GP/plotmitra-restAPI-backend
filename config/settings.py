"""
Django settings for the PlotMitra API (replaces the FastAPI app in plotmitraback).

Uses the same .env names and the same PostgreSQL databases. The tables already exist and belong to
the live system: every model is managed = False, so Django never creates or alters them.
"""
import os
from pathlib import Path
from urllib.parse import unquote, urlsplit

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def required(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise ImproperlyConfigured(f"{name} is not set in .env")
    return value


def database(name: str) -> dict:
    """postgresql+asyncpg://user:password@host:port/db (the FastAPI format) -> Django settings"""
    url = urlsplit(required(name))
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": unquote(url.path.lstrip("/")),
        "USER": unquote(url.username or ""),
        "PASSWORD": unquote(url.password or ""),
        "HOST": url.hostname or "",
        "PORT": url.port or 5432,
        "CONN_MAX_AGE": 60,
        "CONN_HEALTH_CHECKS": True,
        # A query is stopped after 2 minutes, so slow searches cannot pile up
        "OPTIONS": {"options": "-c statement_timeout=120000"},
    }


# ── App ───────────────────────────────────────────────────────────────────────
# JWT_SECRET_KEY must be the live server's value, otherwise every user is logged out
JWT_SECRET_KEY = required("JWT_SECRET_KEY")
SECRET_KEY = os.getenv("SECRET_KEY") or JWT_SECRET_KEY
DEBUG = os.getenv("DJANGO_DEBUG", "false").lower() == "true"
ALLOWED_HOSTS = [h.strip() for h in os.getenv("ALLOWED_HOSTS", "*").split(",")]

INSTALLED_APPS = ["corsheaders", "rest_framework", "accounts", "payments", "userdata", "documents", "land", "geo", "analytics", "exports", "amenity", "layouts"]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
APPEND_SLASH = False  # the API paths have no trailing slash

# ── Databases (same three as FastAPI) ─────────────────────────────────────────
DATABASES = {
    "default": database("DATABASE_URL"),
    "bpmc": database("DATABASE_URL_bpmc"),
    "asr": database("DATABASE_URL_asr"),
    "overlays": database("DATABASE_URL_overlays"),
}
# RERA projects (schema "rera", loaded from the MahaRERA Excel files). Without it only /api/layouts/nearby is off (503).
if os.getenv("DATABASE_URL_maharera"):
    DATABASES["maharera"] = database("DATABASE_URL_maharera")
# # The separate database of the amenity survey. Without these settings only /api/amenity/ is off (503).
# if os.getenv("DB_HOST") and os.getenv("DB_PASSWORD"):
#     DATABASES["amenity"] = {
#         "ENGINE": "django.db.backends.postgresql",
#         "NAME": required("DB_NAME"),
#         "USER": required("DB_USER"),
#         "PASSWORD": os.getenv("DB_PASSWORD"),
#         "HOST": os.getenv("DB_HOST"),
#         "PORT": int(os.getenv("DB_PORT") or 5432),
#         "OPTIONS": {"connect_timeout": 10},
#     }

# Counts for the limits (common/rate_limit.py), in this process's memory. The default keeps only 300 entries:
# a flood of requests would push real counts out.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "OPTIONS": {"MAX_ENTRIES": 100_000}}}

DEFAULT_AUTO_FIELD = "django.db.models.AutoField"
USE_TZ = True
TIME_ZONE = "UTC"

# ── API ───────────────────────────────────────────────────────────────────────
REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["common.renderers.ApiJSONRenderer"],
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": [],
    "EXCEPTION_HANDLER": "common.exceptions.exception_handler",
    "UNAUTHENTICATED_USER": None,
    "UNAUTHENTICATED_TOKEN": None,
}

# ── CORS (same list as FastAPI main.py) ───────────────────────────────────────
CORS_ALLOWED_ORIGINS = [
    "http://localhost:3000",
    "http://localhost:5173",
    "http://192.168.1.5:3000",
    "https://plotmitra.geopulsea.com",
    "https://tiles.geopulsea.com",
    "https://plotmitraa.com",
    "https://www.plotmitraa.com",
    "https://plotmitra.com",
    "https://www.plotmitra.com",
    "https://drone.geopulsea.com",
    "capacitor://localhost",
    "http://localhost",
    "https://localhost",
    "http://103.195.203.111:85",
]
CORS_ALLOW_CREDENTIALS = True

# ── Login tokens ──────────────────────────────────────────────────────────────
JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "1440"))
REFRESH_TOKEN_EXPIRE_DAYS = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "30"))

# ── OTP (MSG91) ───────────────────────────────────────────────────────────────
MSG91_AUTH_KEY = required("MSG91_AUTH_KEY")
MSG91_TEMPLATE_ID = required("MSG91_TEMPLATE_ID")
MSG91_SENDER_ID = os.getenv("MSG91_SENDER_ID", "SENDER")
# Numbers (comma-separated) that log in with a fixed OTP and get no SMS (app store reviewers). Empty = off.
TEST_MOBILE = [m.strip() for m in os.getenv("TEST_MOBILE", "").split(",") if m.strip()]
TEST_OTP = os.getenv("TEST_OTP", "")

# ── Payments (Razorpay) ───────────────────────────────────────────────────────
RAZORPAY_KEY_ID = required("RAZORPAY_KEY_ID")
RAZORPAY_KEY_SECRET = required("RAZORPAY_KEY_SECRET")
RAZORPAY_WEBHOOK_SECRET = required("RAZORPAY_WEBHOOK_SECRET")

# ── Uploaded files ────────────────────────────────────────────────────────────
# Must be the live server's existing app/uploads folder, so documents already uploaded stay available
UPLOAD_DIR = Path(os.getenv("UPLOAD_DIR") or BASE_DIR / "uploads")

# The live server's existing app/uploaded_photos folder (amenity survey)
AMENITY_PHOTO_DIR = Path(os.getenv("AMENITY_PHOTO_DIR") or BASE_DIR / "uploaded_photos")

# RERA project PDFs: <dir>/<registration no>/Layout Approval/<file>.pdf. Private: only
# GET /api/layouts/<project id>/documents (login, limited downloads) serves them; on the live server keep it
# outside the code and outside the IIS site folder
LAYOUT_PDF_DIR = Path(os.getenv("LAYOUT_PDF_DIR") or BASE_DIR / "layouts" / "pdf")

# ── Map services ──────────────────────────────────────────────────────────────
# GeoServer on the same machine (not reachable from outside); /api/wms passes requests on to it
GEOSERVER_WMS_URL = os.getenv("GEOSERVER_WMS_URL") or "http://localhost:8080/geoserver/dp/wms"
ELEVATION_API_URL = "https://api.opentopodata.org/v1/srtm30m"

# ── Analytics ────────────────────────────────────────────────────────────────
# The live PostgreSQL server's time zone (SHOW timezone;). The old server counted days in it.
DB_TIME_ZONE = os.getenv("DB_TIME_ZONE") or "UTC"

# ── Admins ────────────────────────────────────────────────────────────────────
# Mobile numbers that may open the admin routes; they log in with OTP like everybody else
ADMIN_MOBILES = {
    m if len(m) > 10 else f"91{m}" for m in (x.strip() for x in os.getenv("ADMIN_MOBILES", "").split(",")) if m
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
