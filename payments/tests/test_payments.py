import hashlib
import hmac
import json
from datetime import timedelta
from unittest.mock import MagicMock, patch

import requests
from django.conf import settings
from django.test import TestCase
from django.utils import timezone

from accounts.models import User
from accounts.services.tokens import create_access_token
from payments.models import PaymentTransaction
from plans.models import Plan, Subscription, UserUsage

PAY = "/api/v1/payments/"


def sign(secret, message):
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


class PaymentTestCase(TestCase):
    def setUp(self):
        # No test may ever reach the real Razorpay
        patcher = patch("payments.services.razorpay.requests.post",
                        return_value=MagicMock(ok=True, json=lambda: {"id": "order_1"}))
        self.razorpay = patcher.start()
        self.addCleanup(patcher.stop)
        self.user = User.objects.create(mobile="919876543210")
        self.auth = {"Authorization": f"Bearer {create_access_token(self.user)}"}
        self.basic = Plan.objects.create(name="Basic", price=19.99, tier_level=1, duration_days=30)
        self.pro = Plan.objects.create(name="Pro", price=999, tier_level=2, duration_days=365)

    def post(self, path, body):
        return self.client.post(path, body, content_type="application/json", headers=self.auth)

    def payment(self, order="order_1", plan=None, **kwargs):
        plan = plan or self.pro
        return PaymentTransaction.objects.create(
            user=self.user, plan=plan, razorpay_order_id=order, amount=plan.price, **kwargs)

    def verify(self, order="order_1", signature=None):
        signature = signature or sign(settings.RAZORPAY_KEY_SECRET, f"{order}|pay_1".encode())
        return self.post(PAY + "verify-payment", {
            "razorpay_order_id": order, "razorpay_payment_id": "pay_1", "razorpay_signature": signature})

    def webhook(self, order="order_1", event="payment.captured", signature=None, client=None):
        raw = json.dumps({"event": event, "payload": {"payment": {"entity": {"order_id": order}}}}).encode()
        signature = signature or sign(settings.RAZORPAY_WEBHOOK_SECRET, raw)
        return (client or self.client).post(
            PAY + "webhook", raw, content_type="application/json", headers={"X-Razorpay-Signature": signature})


class OrderTests(PaymentTestCase):
    def test_create_order_uses_database_price(self):
        resp = self.post(PAY + "create-order", {"plan_id": self.basic.id, "amount": 1, "purpose": "subscription"})
        self.assertEqual(resp.json(), {
            "order_id": "order_1", "amount": 19.99, "currency": "INR", "key_id": settings.RAZORPAY_KEY_ID})
        self.assertEqual(self.razorpay.call_args.kwargs["json"]["amount"], 1999)
        txn = PaymentTransaction.objects.get()
        self.assertEqual((txn.user, txn.plan, txn.status, txn.purpose), (self.user, self.basic, "created", "subscription"))

    def test_create_order_errors(self):
        self.assertEqual(self.post(PAY + "create-order", {"plan_id": 99}).json(), {"detail": "Plan not found."})
        self.assertEqual(self.client.post(PAY + "create-order", {}, content_type="application/json").status_code, 401)
        self.razorpay.return_value = MagicMock(ok=False, json=lambda: {"error": {"description": "Auth failed"}})
        resp = self.post(PAY + "create-order", {"plan_id": self.pro.id})
        self.assertEqual((resp.status_code, resp.json()), (500, {"detail": "Order creation failed: Auth failed"}))
        self.razorpay.side_effect = requests.Timeout()
        self.assertEqual(self.post(PAY + "create-order", {"plan_id": self.pro.id}).status_code, 500)
        self.assertFalse(PaymentTransaction.objects.exists())

    def test_plans(self):
        Plan.objects.create(name="Old", price=1, tier_level=0, is_active=False)
        self.assertEqual([p["name"] for p in self.client.get(PAY + "plans").json()], ["Basic", "Pro"])

    def test_history_is_own_only(self):
        self.payment()
        other = User.objects.create(mobile="919000000000")
        PaymentTransaction.objects.create(user=other, razorpay_order_id="order_x", amount=1)
        data = self.client.get(PAY + "history", headers=self.auth).json()
        self.assertEqual([p["razorpay_order_id"] for p in data], ["order_1"])
        self.assertTrue(data[0]["created_at"].endswith("Z"))  # as pydantic sent it


class ActivationTests(PaymentTestCase):
    def test_verify_starts_the_plan(self):
        txn = self.payment()
        self.assertEqual(self.verify().json(), {
            "message": "Payment verified successfully.", "payment_id": txn.id, "status": "paid"})
        sub = Subscription.objects.get()
        self.assertEqual((sub.user, sub.plan, sub.status, sub.payment_transaction_id),
                         (self.user, self.pro, "active", txn.id))
        self.assertAlmostEqual(sub.expires_at, timezone.now() + timedelta(days=365), delta=timedelta(minutes=1))

    def test_one_payment_cannot_be_used_again(self):
        self.payment()
        self.verify()
        ended = timezone.now() - timedelta(days=1)
        Subscription.objects.update(expires_at=ended)
        self.assertEqual(self.verify().status_code, 200)
        self.webhook()
        self.assertEqual(Subscription.objects.get().expires_at, ended)

    def test_webhook_then_app(self):
        self.payment()
        self.assertEqual(self.webhook().json(), {"status": "ok"})
        self.assertEqual(self.webhook().json(), {"status": "already_processed"})
        self.assertEqual(self.verify().json()["status"], "completed")
        self.assertEqual(Subscription.objects.count(), 1)

    def test_new_plan_ends_the_old_paid_one_but_not_the_free_one(self):
        free = Subscription.objects.create(user=self.user, plan=self.basic)
        self.payment("order_1", self.basic)
        self.verify("order_1")
        self.payment("order_2", self.pro)
        self.verify("order_2")
        active = Subscription.objects.filter(status="active")
        self.assertEqual({s.plan.name for s in active.exclude(id=free.id)}, {"Pro"})
        self.assertTrue(active.filter(id=free.id).exists())

    def test_wrong_signatures(self):
        self.payment()
        for bad in ("0" * 64, "é"):
            self.assertEqual(self.verify(signature=bad).json(), {"detail": "Invalid payment signature."})
        self.assertEqual(self.webhook(signature="bad").json(), {"detail": "Invalid webhook signature."})
        resp = self.client.post(PAY + "webhook", "{}", content_type="application/json")
        self.assertEqual((resp.status_code, resp.json()), (400, {"detail": "Missing webhook signature."}))
        self.assertFalse(Subscription.objects.exists())
        self.assertEqual(PaymentTransaction.objects.get().status, "created")

    def test_unknown_order_and_other_events(self):
        self.assertEqual(self.verify("order_x").status_code, 404)
        self.assertEqual(self.webhook("order_x").json(), {"status": "order_not_found"})
        self.payment()
        self.assertEqual(self.webhook(event="payment.failed").json(), {"status": "ok"})
        self.assertFalse(Subscription.objects.exists())

    def test_failed_webhook_is_retried(self):
        self.payment()
        client = self.client_class(raise_request_exception=False)
        with patch("payments.services.subscriptions.Subscription.objects.create", side_effect=RuntimeError):
            self.assertEqual(self.webhook(client=client).status_code, 500)
        self.assertEqual(PaymentTransaction.objects.get().status, "created")
        self.assertEqual(self.webhook().json(), {"status": "ok"})
        self.assertEqual(Subscription.objects.count(), 1)


class UsageLimitTests(PaymentTestCase):
    URL = "/api/satellite/check-access"

    def test_free_user_gets_five(self):
        for _ in range(5):
            self.assertEqual(self.post(self.URL, {}).json(), {"access": True})
        resp = self.post(self.URL, {})
        self.assertEqual((resp.status_code, resp.json()),
                         (402, {"detail": "Free trial expired. Please upgrade to continue."}))
        self.assertEqual(UserUsage.objects.get().satellite_count, 5)

    def test_paid_user_is_unlimited_but_counted(self):
        self.payment()
        self.verify()
        UserUsage.objects.create(user=self.user, satellite_count=50)
        self.assertEqual(self.post(self.URL, {}).status_code, 200)
        self.assertEqual(UserUsage.objects.get().satellite_count, 51)

    def test_empty_counter_and_login(self):
        UserUsage.objects.create(user=self.user, satellite_count=None)
        self.assertEqual(self.post(self.URL, {}).status_code, 200)
        self.assertEqual(UserUsage.objects.get().satellite_count, 1)
        self.assertEqual(self.client.post(self.URL).status_code, 401)
