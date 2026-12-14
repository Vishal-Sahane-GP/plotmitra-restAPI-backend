"""
Optional profile details (Account page: email, profession, company) in the user_profiles table.
A user has no row until they save something; saving all-empty details removes the row again.
Nothing else reads this table: login, /auth/me (users.email), consent and payments are unaffected.
"""
from django.utils import timezone

from accounts.models import UserProfile
from accounts.schemas import ProfileIn

FIELDS = ("email", "profession", "company")


def profile_reply(profile: UserProfile | None) -> dict:
    return {f: getattr(profile, f) if profile else None for f in FIELDS}


def get_profile(user_id: int) -> dict:
    return profile_reply(UserProfile.objects.filter(user_id=user_id).first())


def save_profile(user_id: int, body: ProfileIn) -> dict:
    """Creates or updates the user's row; all three empty = no row. Call inside a transaction."""
    values = {f: getattr(body, f) for f in FIELDS}
    if not any(values.values()):
        UserProfile.objects.filter(user_id=user_id).delete()
        return profile_reply(None)
    profile, _ = UserProfile.objects.update_or_create(
        user_id=user_id, defaults={**values, "updated_at": timezone.now()})
    return profile_reply(profile)
