import uuid

from django.db import models
from django.utils.timezone import now

from accounts.models import User


def new_session_id() -> str:
    return str(uuid.uuid4())


class Visit(models.Model):
    """Existing `visits` table: one row per app/map session. (Its PostGIS `location` column is written with SQL.)"""

    session_id = models.CharField(max_length=36, unique=True, default=new_session_id)
    user = models.ForeignKey(User, on_delete=models.DO_NOTHING, db_column="user_id", null=True, related_name="visits")
    ip_address = models.CharField(max_length=45, null=True)
    user_agent = models.TextField(null=True)
    browser = models.CharField(max_length=100, null=True)
    device = models.CharField(max_length=50, null=True)
    os = models.CharField(max_length=50, null=True)
    country = models.CharField(max_length=100, null=True)
    region = models.CharField(max_length=100, null=True)
    city = models.CharField(max_length=100, null=True)
    referrer = models.TextField(null=True)
    entry_url = models.TextField(null=True)
    screen_width = models.IntegerField(null=True)
    screen_height = models.IntegerField(null=True)
    language = models.CharField(max_length=10, null=True)
    timezone = models.CharField(max_length=50, null=True)
    created_at = models.DateTimeField(default=now)
    last_activity = models.DateTimeField(default=now)
    session_duration = models.IntegerField(default=0)

    class Meta:
        managed = False
        db_table = "visits"


class Event(models.Model):
    """Existing `events` table: things done in a session (layer switched on, search, ...)"""

    visit = models.ForeignKey(Visit, on_delete=models.DO_NOTHING, db_column="visit_id", related_name="events")
    event_type = models.CharField(max_length=50, null=True)
    event_category = models.CharField(max_length=50, null=True)
    event_name = models.CharField(max_length=100, null=True)
    # Only written through the model; read with SQL (the column is `json`, which Django's JSONField cannot read back)
    event_data = models.JSONField(null=True)
    zoom_level = models.FloatField(null=True)
    created_at = models.DateTimeField(default=now)

    class Meta:
        managed = False
        db_table = "events"
