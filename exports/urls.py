from django.urls import path

from exports import views

urlpatterns = [
    path("kml/generate", views.KmlGenerate.as_view()),
    path("pdf/generate", views.PdfGenerate.as_view()),
    path("pdf/kml", views.PublicGutKml.as_view()),
    path("dppdf/generate", views.DpPdfGenerate.as_view()),
]
