"""Starting the paid plan a payment bought. Shared by every payment provider (Razorpay now)."""
from datetime import timedelta

from django.utils import timezone

from payments.models import PaymentTransaction
from plans.models import Subscription


def activate_subscription(txn: PaymentTransaction) -> None:
    """
    Starts the plan this payment bought, once. Call with the payment row locked (select_for_update).

    The app (verify-payment) and Razorpay (webhook) both report every payment, and the app's request
    can be sent again at any time. FastAPI started a new full period on every call, so one payment
    could be renewed forever.
    """
    if not txn.plan or Subscription.objects.filter(payment_transaction_id=txn.id).exists():
        return

    now = timezone.now()
    Subscription.objects.filter(
        user_id=txn.user_id, status="active", payment_transaction_id__isnull=False
    ).update(status="expired")
    days = txn.plan.duration_days
    Subscription.objects.create(
        user_id=txn.user_id,
        plan=txn.plan,
        payment_transaction_id=txn.id,
        status="active",
        starts_at=now,
        expires_at=now + timedelta(days=days) if days and days > 0 else None,
    )
