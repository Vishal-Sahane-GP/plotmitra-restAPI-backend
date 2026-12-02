from django.db import models
from django.utils import timezone

from accounts.models import User
from plans.models import Plan


class PaymentTransaction(models.Model):
    """Existing `payment_transactions` table. status: created -> paid (app) -> completed (webhook)"""

    user = models.ForeignKey(User, on_delete=models.DO_NOTHING, db_column="user_id", related_name="payments")
    plan = models.ForeignKey(Plan, on_delete=models.DO_NOTHING, db_column="plan_id", null=True)
    razorpay_order_id = models.CharField(max_length=100, unique=True)
    razorpay_payment_id = models.CharField(max_length=100, null=True)
    razorpay_signature = models.CharField(max_length=255, null=True)
    amount = models.FloatField()  # INR
    currency = models.CharField(max_length=10, default="INR", null=True)
    purpose = models.CharField(max_length=100, null=True)
    status = models.CharField(max_length=20, default="created", null=True)
    failure_reason = models.CharField(max_length=255, null=True)
    remark = models.TextField(null=True)
    refund_id = models.CharField(max_length=100, null=True)
    refund_status = models.CharField(max_length=20, null=True)
    created_at = models.DateTimeField(default=timezone.now, null=True)
    updated_at = models.DateTimeField(auto_now=True, null=True)

    class Meta:
        managed = False
        db_table = "payment_transactions"
