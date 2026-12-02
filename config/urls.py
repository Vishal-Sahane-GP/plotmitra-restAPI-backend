"""
All API routes. Paths are exactly those of the FastAPI app (IIS adds one more /api in front, so
/api/v1/... here is https://plotmitra.geopulsea.com/api/api/v1/... for the apps).
"""
from django.urls import include, path

from accounts import views as accounts_views
from common import views
from plans.views import SatelliteAccess

urlpatterns = [
    path("", views.Root.as_view()),
    path("health", views.Health.as_view()),
    path("", include("land.urls")),
    path("api/v1/auth/", include("accounts.urls")),
    path("api/v1/users/consent", accounts_views.Consent.as_view()),
    path("api/v1/payments/", include("payments.urls")),
    path("api/", include("userdata.urls")),
    path("api/", include("documents.urls")),
    path("api/", include("geo.urls")),
    path("api/analytics/", include("analytics.urls")),
    path("api/", include("exports.urls")),
    path("", include("amenity.urls")),
    path("api/v1/test/", include("plans.urls")),
    path("api/satellite/check-access", SatelliteAccess.as_view()),
]

handler404 = "common.views.not_found"
handler500 = "common.views.server_error"
