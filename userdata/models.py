from django.db import models
from django.utils import timezone

from accounts.models import User


class Bookmark(models.Model):
    """Existing `bookmarks` table (saved plots); one row per user and plot"""

    user = models.ForeignKey(User, on_delete=models.DO_NOTHING, db_column="user_id", related_name="bookmarks")
    label = models.CharField(max_length=200)
    gut = models.CharField(max_length=100, null=True)
    village = models.CharField(max_length=200, null=True)
    taluka = models.CharField(max_length=200, null=True)
    district = models.CharField(max_length=200, null=True)
    village_en = models.CharField(max_length=200, null=True)
    taluka_en = models.CharField(max_length=200, null=True)
    district_en = models.CharField(max_length=200, null=True)
    lng = models.FloatField(null=True)
    lat = models.FloatField(null=True)
    zoom = models.FloatField(null=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "bookmarks"
        unique_together = ("user", "gut", "village", "taluka", "district")


class Feedback(models.Model):
    """Existing `feedback` table"""

    user = models.ForeignKey(User, on_delete=models.DO_NOTHING, db_column="user_id", null=True, related_name="feedback")
    mobile = models.CharField(max_length=15, null=True)
    rating = models.CharField(max_length=10)
    feature = models.CharField(max_length=50, null=True)
    details = models.TextField(null=True)
    source = models.CharField(max_length=10, null=True)
    platform = models.CharField(max_length=20, null=True)
    app_version = models.CharField(max_length=20, null=True)
    user_agent = models.TextField(null=True)
    screen = models.CharField(max_length=20, null=True)
    language = models.CharField(max_length=20, null=True)
    client_submitted_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "feedback"


class ReportEntry(models.Model):
    """New `feedback_reports` table (docs/sql/feedback_reports.sql): problem reports, wrong land details
    and ideas from the app's Help & feedback. Ratings stay in `feedback`."""

    user = models.ForeignKey(User, on_delete=models.DO_NOTHING, db_column="user_id", null=True, related_name="feedback_reports")
    mobile = models.CharField(max_length=15, null=True)
    type = models.CharField(max_length=10)
    topic = models.CharField(max_length=50, null=True)
    details = models.TextField()
    source = models.CharField(max_length=10, null=True)
    platform = models.CharField(max_length=20, null=True)
    app_version = models.CharField(max_length=20, null=True)
    user_agent = models.TextField(null=True)
    screen = models.CharField(max_length=20, null=True)
    language = models.CharField(max_length=20, null=True)
    client_submitted_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "feedback_reports"


class UserLocation(models.Model):
    """Existing `user_locations` table (written with SQL in views.Location; its PostGIS `geom` column is left out here)"""

    user = models.ForeignKey(User, on_delete=models.DO_NOTHING, db_column="user_id", related_name="locations")
    accuracy = models.FloatField(null=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "user_locations"
