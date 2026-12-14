from django.db import models
from django.utils import timezone


class User(models.Model):
    """Existing `users` table (login by mobile + OTP; not Django's own user system)"""

    mobile = models.CharField(max_length=15, unique=True)  # "91XXXXXXXXXX"
    is_active = models.BooleanField(default=True, null=True)
    is_verified = models.BooleanField(default=False)
    name = models.CharField(max_length=100, null=True, blank=True)
    email = models.CharField(max_length=255, null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        managed = False
        db_table = "users"

    def __str__(self):
        return f"User {self.id}"


class UserConsent(models.Model):
    """
    Existing `user_consents` table. Append-only: a new row per change, the newest row is the current answer.
    Kept when the account is deleted (the users row is only anonymized).
    """

    user = models.ForeignKey(User, on_delete=models.DO_NOTHING, db_column="user_id", related_name="consents")
    terms_accepted = models.BooleanField()       # 18+, Terms, Privacy
    disclaimer_accepted = models.BooleanField()  # information is approximate
    marketing_opt_in = models.BooleanField(default=False)
    version = models.CharField(max_length=20)    # wording that was accepted
    platform = models.CharField(max_length=20, null=True)  # 'android' | 'ios' | 'web'
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "user_consents"


class UserProfile(models.Model):
    """
    `user_profiles` table (docs/sql/user_profiles.sql): optional details the user adds on the Account page.
    At most one row per user, and only once they save something. The users table is not changed.
    """

    user = models.OneToOneField(User, on_delete=models.DO_NOTHING, db_column="user_id", related_name="profile")
    email = models.CharField(max_length=255, null=True, blank=True)
    profession = models.CharField(max_length=50, null=True, blank=True)
    company = models.CharField(max_length=150, null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        managed = False
        db_table = "user_profiles"
