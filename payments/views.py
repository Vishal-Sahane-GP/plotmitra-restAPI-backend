"""
/api/v1/payments/... (ported from FastAPI's routes/payment.py), and the plan checks: /api/v1/test/...
(FastAPI's main.py) and the satellite tool's usage limit
"""
import json

from django.conf import settings
from django.db import transaction
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.services.tokens import get_current_user
from accounts.services.users import get_user
from common.exceptions import ApiError
from common.validation import parse_body
from payments.models import PaymentTransaction, Plan
from payments.schemas import CreateOrderRequest, PaymentTransactionResponse, VerifyPaymentRequest
from payments.services.limits import use_feature
from payments.services.razorpay import create_razorpay_order, signature_is_valid
from payments.services.subscriptions import activate_subscription
from payments.services.tiers import require_feature


def lock_payment(order_id: str | None) -> PaymentTransaction | None:
    """The payment row, locked until the transaction ends: app and webhook often arrive together"""
    return PaymentTransaction.objects.select_for_update().filter(razorpay_order_id=order_id).first()


class CreateOrder(APIView):
    def post(self, request):
        current_user = get_current_user(request)
        body = parse_body(request, CreateOrderRequest)
        user = get_user(current_user)
        # The price always comes from the database, never from the app
        plan = Plan.objects.filter(id=body.plan_id, is_active=True).first()
        if not plan:
            raise ApiError(404, "Plan not found.")

        order_id = create_razorpay_order(plan.price)
        PaymentTransaction.objects.create(
            user=user,
            plan=plan,
            razorpay_order_id=order_id,
            amount=plan.price,
            currency="INR",
            purpose=body.purpose,
            remark=body.remark,
            status="created",
        )
        return Response({
            "order_id": order_id,
            "amount": plan.price,
            "currency": "INR",
            "key_id": settings.RAZORPAY_KEY_ID,
        })


class VerifyPayment(APIView):
    def post(self, request):
        get_current_user(request)
        body = parse_body(request, VerifyPaymentRequest)
        with transaction.atomic():
            txn = lock_payment(body.razorpay_order_id)
            if not txn:
                raise ApiError(404, "Transaction not found.")
            signed = f"{body.razorpay_order_id}|{body.razorpay_payment_id}".encode()
            if not signature_is_valid(settings.RAZORPAY_KEY_SECRET, signed, body.razorpay_signature):
                raise ApiError(400, "Invalid payment signature.")

            txn.razorpay_payment_id = body.razorpay_payment_id
            txn.razorpay_signature = body.razorpay_signature
            if txn.status != "completed":
                txn.status = "paid"
            txn.save(update_fields=["razorpay_payment_id", "razorpay_signature", "status", "updated_at"])
            activate_subscription(txn)
        return Response({"message": "Payment verified successfully.", "payment_id": txn.id, "status": txn.status})


class Plans(APIView):
    def get(self, request):
        fields = ("id", "name", "description", "price", "currency", "duration_days", "tier_level", "is_active")
        return Response(list(Plan.objects.filter(is_active=True).order_by("tier_level", "id").values(*fields)))


class Webhook(APIView):
    """
    Called by Razorpay. Status and plan are saved together; if that fails the answer is 500 and
    Razorpay sends the event again. (FastAPI answered "ok" on errors, so such a payment was lost.)
    """

    def post(self, request):
        raw = request._request.body
        signature = request.headers.get("X-Razorpay-Signature")
        if not signature:
            raise ApiError(400, "Missing webhook signature.")
        if not signature_is_valid(settings.RAZORPAY_WEBHOOK_SECRET, raw, signature):
            raise ApiError(400, "Invalid webhook signature.")

        event = json.loads(raw)
        if event.get("event") != "payment.captured":
            return Response({"status": "ok"})

        with transaction.atomic():
            txn = lock_payment(event["payload"]["payment"]["entity"].get("order_id"))
            if not txn:
                return Response({"status": "order_not_found"})
            if txn.status == "completed":
                return Response({"status": "already_processed"})
            txn.status = "completed"
            txn.save(update_fields=["status", "updated_at"])
            activate_subscription(txn)
        return Response({"status": "ok"})


class History(APIView):
    def get(self, request):
        user = get_user(get_current_user(request))
        payments = PaymentTransaction.objects.filter(user=user).order_by("-created_at")
        return Response([PaymentTransactionResponse.model_validate(p).model_dump(mode="json") for p in payments])


class SatelliteAccess(APIView):
    def post(self, request):
        use_feature(get_user(get_current_user(request)).id, "satellite")
        return Response({"access": True})


class TestFree(APIView):
    def get(self, request):
        return Response({"tier": "free", "user": get_current_user(request)})


class TestBasic(APIView):
    def get(self, request):
        require_feature(request, "plot_search")
        return Response({"tier": "basic", "message": "You have Basic access!"})


class TestPro(APIView):
    def get(self, request):
        require_feature(request, "owner_info")
        return Response({"tier": "pro", "message": "You have Pro access!"})
