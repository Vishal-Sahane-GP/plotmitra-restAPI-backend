from django.urls import path

from accounts import views

urlpatterns = [
    path("send-otp", views.SendOTP.as_view()),
    path("verify-otp", views.VerifyOTP.as_view()),
    path("resend-otp", views.ResendOTP.as_view()),
    path("refresh", views.Refresh.as_view()),
    path("me", views.Me.as_view()),
    path("account", views.DeleteAccount.as_view()),
]
