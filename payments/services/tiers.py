"""Which plan a user has and what it allows (ported from FastAPI's core/subscription.py)"""
from django.utils import timezone

from accounts.services.tokens import get_current_user
from common.exceptions import ApiError
from payments.models import Feature, Subscription

TIER_NAMES = {0: "Free", 1: "Basic", 2: "Pro"}


def active_subscription(user_id: int | None) -> Subscription | None:
    """The highest running paid plan; None = Free"""
    return (
        Subscription.objects.select_related("plan")
        .filter(user_id=user_id, status="active", expires_at__gt=timezone.now())
        .order_by("-plan__tier_level")
        .first()
    )


def get_user_tier(user_id: int | None) -> int:
    sub = active_subscription(user_id)
    return sub.plan.tier_level if sub else 0


def require_feature(request, feature_key: str) -> dict:
    """The logged-in user, or 403 when their plan is too low for the feature"""
    current_user = get_current_user(request)
    feature = Feature.objects.filter(key=feature_key).first()
    if not feature:
        raise ApiError(404, "Feature not configured.")
    if get_user_tier(current_user["payload"].get("user_id")) < feature.min_tier_level:
        raise ApiError(403, f"Requires {TIER_NAMES[feature.min_tier_level]} plan.")
    return current_user
