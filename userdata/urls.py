from django.urls import path

from userdata import views

urlpatterns = [
    path("bookmarks", views.Bookmarks.as_view()),
    path("bookmarks/<str:bookmark_id>", views.BookmarkDetail.as_view()),
    path("v1/users/location", views.Location.as_view()),
    path("v1/feedback", views.CreateFeedback.as_view()),
    path("v1/feedback/report", views.FeedbackReport.as_view()),
]
