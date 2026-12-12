from django.urls import path

from land import views

urlpatterns = [
    path("land/owners", views.Owners.as_view()),
    path("land/owners/count", views.OwnerCount.as_view()),
    path("api/search/village", views.SearchVillage.as_view()),
    path("api/search/gut", views.SearchGut.as_view()),
    path("api/features/lookup", views.Lookup.as_view()),
    path("api/asr/rates", views.AsrRates.as_view()),
    path("api/asr/years", views.AsrYears.as_view()),
    path("api/asr/districts", views.AsrDistricts.as_view()),
    path("api/asr/talukas", views.AsrTalukas.as_view()),
    path("api/asr/villages", views.AsrVillages.as_view()),
    path("api/asr/gut-numbers", views.AsrGutNumbers.as_view()),
    path("api/asr/rates-by-gut", views.AsrRatesByGut.as_view()),
]
