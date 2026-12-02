from django.urls import path

from amenity import views

A = "api/amenity/"
urlpatterns = [
    path(A + "health/db", views.DbHealth.as_view()),
    path(A + "debug/village-raw-values", views.DebugVillageValues.as_view()),
    path(A + "debug/feature/<str:feature_id>", views.DebugFeature.as_view()),
    path(A + "debug/village-sample/<str:village_name>", views.DebugVillageSample.as_view()),
    path(A + "features/geojson", views.FeaturesGeojson.as_view()),
    path(A + "features/<str:feature_id>/geojson", views.FeatureGeojson.as_view()),
    path(A + "features/<str:feature_id>", views.FeatureDetail.as_view()),
    path(A + "features", views.Features.as_view()),
    path(A + "villages", views.Villages.as_view()),
    path(A + "villages/<str:village_name>/addresses", views.VillageAddresses.as_view()),
    path(A + "actual-uses", views.ActualUses.as_view()),
    path(A + "submit", views.Submit.as_view()),
    path(A + "submissions", views.Submissions.as_view()),
    path(A + "photos/<str:feature_id>/<str:filename>", views.Photo.as_view()),
    path("photos/<str:feature_id>/<str:filename>", views.Photo.as_view(as_attachment=False)),
]
