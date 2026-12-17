"""
All API routes. Paths are exactly those of the FastAPI app (IIS adds one more /api in front, so
/api/v1/... here is https://plotmitra.geopulsea.com/api/api/v1/... for the apps).
"""
from django.urls import include, path

from accounts import views as accounts_views
from common import views
from payments import views as payments_views

urlpatterns = [
    path("", views.Root.as_view()),
    path("health", views.Health.as_view()),
    path("", include("land.urls")),
    path("api/v1/auth/", include("accounts.urls")),
    path("api/v1/users/consent", accounts_views.Consent.as_view()),
    path("api/v1/users/profile", accounts_views.Profile.as_view()),
    path("api/v1/payments/", include("payments.urls")),
    path("api/", include("userdata.urls")),
    path("api/", include("documents.urls")),
    path("api/", include("geo.urls")),
    path("api/", include("layouts.urls")),
    path("api/analytics/", include("analytics.urls")),
    path("api/", include("exports.urls")),
    path("", include("amenity.urls")),
    path("api/v1/test/free", payments_views.TestFree.as_view()),
    path("api/v1/test/basic", payments_views.TestBasic.as_view()),
    path("api/v1/test/pro", payments_views.TestPro.as_view()),
    path("api/satellite/check-access", payments_views.SatelliteAccess.as_view()),
]

handler400 = "common.views.bad_request"
handler404 = "common.views.not_found"
handler500 = "common.views.server_error"
