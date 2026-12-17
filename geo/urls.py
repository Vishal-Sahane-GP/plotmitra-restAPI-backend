from django.urls import path

from geo import views

urlpatterns = [
    path("wms", views.Wms.as_view()),
    path("slope-analysis/profile", views.SlopeProfile.as_view()),
    path("spatial/intersect", views.SpatialIntersect.as_view()),
    path("spatial/layers", views.SpatialLayers.as_view()),
    path("spatial-dp/intersect", views.DpIntersect.as_view()),
    path("spatial-dp/layers", views.DpLayers.as_view()),
    path("layouts/nearby", views.NearbyLayouts.as_view()),
]
