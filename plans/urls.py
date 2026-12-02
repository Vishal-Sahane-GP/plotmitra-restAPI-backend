from django.urls import path

from plans import views

urlpatterns = [
    path("free", views.TestFree.as_view()),
    path("basic", views.TestBasic.as_view()),
    path("pro", views.TestPro.as_view()),
]
