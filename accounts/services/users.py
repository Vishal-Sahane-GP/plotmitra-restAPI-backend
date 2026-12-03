"""Finding and creating user rows"""
from django.db import transaction

from accounts.models import User
from accounts.services.otp import normalize_mobile
from common.exceptions import ApiError
from payments.models import Plan, Subscription


def get_user(current_user: dict) -> User:
    """The database row of the logged-in user (by the mobile in the token); 404 if it no longer exists"""
    user = User.objects.filter(mobile=current_user["mobile"]).first()
    if not user:
        raise ApiError(404, "User not found.")
    return user


def get_or_create_user(mobile: str) -> tuple[User, bool]:
    """A new number also gets the free plan (tier 0), with no end date"""
    with transaction.atomic():
        user, created = User.objects.get_or_create(
            mobile=normalize_mobile(mobile), defaults={"is_verified": True}
        )
        if created:
            plan = Plan.objects.filter(tier_level=0, is_active=True).first()
            if plan:
                Subscription.objects.create(user=user, plan=plan, status="active", expires_at=None)
    return user, created
