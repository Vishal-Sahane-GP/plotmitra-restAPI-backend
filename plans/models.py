from django.db import models
from django.utils import timezone

from accounts.models import User


class Plan(models.Model):
    """Existing `plans` table. tier_level: 0 Free, 1 Basic, 2 Pro"""

    name = models.CharField(max_length=100)
    description = models.TextField(null=True, blank=True)
    price = models.FloatField()
    currency = models.CharField(max_length=10, default="INR", null=True)
    duration_days = models.IntegerField(default=30, null=True)
    tier_level = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True, null=True)

    class Meta:
        managed = False
        db_table = "plans"


class Feature(models.Model):
    """Existing `features` table: the lowest plan that may use a feature"""

    key = models.CharField(max_length=100, unique=True)
    label = models.CharField(max_length=150, null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    min_tier_level = models.IntegerField(default=0)

    class Meta:
        managed = False
        db_table = "features"


class Subscription(models.Model):
    """Existing `subscriptions` table"""

    user = models.ForeignKey(User, on_delete=models.DO_NOTHING, db_column="user_id", related_name="subscriptions")
    plan = models.ForeignKey(Plan, on_delete=models.DO_NOTHING, db_column="plan_id", related_name="subscriptions")
    payment_transaction_id = models.IntegerField(null=True, blank=True)
    status = models.CharField(max_length=20, default="active", null=True)
    starts_at = models.DateTimeField(default=timezone.now, null=True)
    expires_at = models.DateTimeField(null=True)  # empty for the free plan
    created_at = models.DateTimeField(default=timezone.now, null=True)
    updated_at = models.DateTimeField(default=timezone.now, null=True)

    class Meta:
        managed = False
        db_table = "subscriptions"


class UserUsage(models.Model):
    """Existing `user_usage` table: how often a user used each limited feature (plans/services/limits.py)"""

    user = models.OneToOneField(User, on_delete=models.DO_NOTHING, db_column="user_id", related_name="usage")
    landinfo_count = models.IntegerField(default=0, null=True)
    satellite_count = models.IntegerField(default=0, null=True)
    elevation_count = models.IntegerField(default=0, null=True)
    download_count = models.IntegerField(default=0, null=True)
    asr_count = models.IntegerField(default=0, null=True)
    spatial_count = models.IntegerField(default=0, null=True)
    created_at = models.DateTimeField(default=timezone.now, null=True)
    updated_at = models.DateTimeField(default=timezone.now, null=True)

    class Meta:
        managed = False
        db_table = "user_usage"
