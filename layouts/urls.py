from django.urls import path

from layouts import views

urlpatterns = [
    path("layouts/nearby", views.Nearby.as_view()),
    path("layouts/<str:project_id>/documents", views.Documents.as_view()),
    path("layouts/<str:project_id>/documents/<path:file_path>", views.Document.as_view()),
]
