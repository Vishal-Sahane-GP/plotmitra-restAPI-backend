from django.urls import path

from payments import views

urlpatterns = [
    path("create-order", views.CreateOrder.as_view()),
    path("verify-payment", views.VerifyPayment.as_view()),
    path("plans", views.Plans.as_view()),
    path("webhook", views.Webhook.as_view()),
    path("history", views.History.as_view()),
]
