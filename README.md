# PlotMitra API (Django REST Framework)

Replaces the FastAPI app in `plotmitraback`: same URLs, same JSON, same databases, same login tokens.

## Run

```
python -m venv env
env\Scripts\activate
pip install -r requirements.txt
copy .env.example .env        (fill in the live server's values)
python manage.py test         (in-memory database, never the real one)
python manage.py runserver 8001
```

On the server, behind IIS (one line, in the project folder):

```
env\Scripts\waitress-serve.exe --listen=127.0.0.1:8001 --threads=16 --trusted-proxy=127.0.0.1 --trusted-proxy-headers="x-forwarded-for x-forwarded-proto" config.wsgi:application
```

Keep both `--trusted-proxy` options: without them waitress drops the visitor's address that IIS passes on, and
analytics records every visitor as 127.0.0.1.

## Folder structure

```
config/      settings, the main urls.py, wsgi
common/      shared by every app: errors, validation, plain SQL helpers, rate limit
<app>/       one folder per area, every one laid out the same way:
  urls.py      the app's routes
  views.py     endpoints only (or views/ with one file per area when it grows, as in analytics)
  services/    the logic: database work, outside services, calculations (one file per topic)
  models.py    the existing tables
  schemas.py   request and reply shapes (pydantic)
  tests/       test_<topic>.py
```

Apps: `accounts` (login, tokens, consent, account deletion), `payments` (plan tiers, usage limits,
Razorpay; `services/subscriptions.py` starts the plan and is shared by every payment provider), `userdata`
(bookmarks, location, feedback), `documents` (uploads), `land` (search, owners, ASR rates), `geo` (WMS, slope,
spatial layers), `exports` (KML/PDF), `analytics` (tracking, statistics, admin dashboard), `amenity` (survey).

Adding something new: see [docs/ADDING_A_FEATURE.md](docs/ADDING_A_FEATURE.md).

## Rules

- The tables belong to the live system: models are `managed = False`. Do not run `migrate`.
- `user_profiles` (optional Account-page details, `/api/v1/users/profile`) is created by `docs/sql/user_profiles.sql`:
  run it once on the live database before deploying.
- Errors are `{"detail": ...}`, validation errors are 422 in FastAPI's format (`common/validation.py`).
- `JWT_SECRET_KEY` must be the live value, or every user is logged out.

- `UPLOAD_DIR` must be the live server's existing `app/uploads` folder.
- Admin routes (everybody's documents) need a login with a number from `ADMIN_MOBILES`; FastAPI left them open.
- `/api/wms` passes requests to GeoServer on the same machine (`GEOSERVER_WMS_URL`, default localhost:8080).
- Analytics statistics and dashboard (users' names, numbers, locations) need an admin login; FastAPI left 15 of them open.
- `DB_TIME_ZONE` must be the live database's time zone (`SHOW timezone;`), or daily statistics shift by hours.
- Exports: drawing code in `exports/services/gut_map.py` and `exports/services/dp_report.py` is copied unchanged from FastAPI
  (keep the `fonts` folder next to them).
  The DP map also needs GeoServer's tile cache at localhost:8080 (missing tiles are drawn light grey over the photo).
- Amenity survey: own database (`DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`; empty = routes answer 503) and `AMENITY_PHOTO_DIR`, the live
  `app/uploaded_photos` folder. Reading needs a login, changing an admin; FastAPI had no login. Photos: `/photos/<id>/<name>?token=...`.
- Run one server process: the limits on login codes (`accounts/views.py`), feedback, account deletion, PDFs per day (`exports/views.py`) and the routes without login (`PublicView` in `common/rate_limit.py`) are counted in its memory.
- The DP report needs a login (FastAPI had none). Database queries are stopped after 2 minutes (`config/settings.py`).

Not yet tried against a copy of the real database. Do not switch the server over before that.
