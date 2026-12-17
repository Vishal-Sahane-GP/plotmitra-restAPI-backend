"""How often each plan may use a feature (ported from FastAPI's core/limiter.py, the second set of limits there)"""
from django.db.models import F, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from common.exceptions import ApiError
from payments.models import UserUsage
from payments.services.tiers import get_user_tier

FREE_LIMIT = 5

# feature -> (Free, Basic, Pro); None = unlimited. Counted in user_usage.<feature>_count
LIMITS = {
    "landinfo": (FREE_LIMIT, None, None),
    "satellite": (FREE_LIMIT, None, None),
    "elevation": (FREE_LIMIT, None, None),
    "download": (FREE_LIMIT, None, None),
    "asr": (FREE_LIMIT, FREE_LIMIT, None),
    "spatial": (FREE_LIMIT, FREE_LIMIT, None),
    "layout_pdf": (FREE_LIMIT, FREE_LIMIT, None),  # Pro: 10 a day instead (layouts/views.py)
}


def use_feature(user_id: int, feature: str) -> None:
    """Counts one use; 402 when the plan's limit is already reached"""
    limit = LIMITS[feature][get_user_tier(user_id)]
    UserUsage.objects.get_or_create(user_id=user_id)

    # Check and count in one UPDATE, so requests sent at the same moment cannot slip past the limit
    column = f"{feature}_count"
    used = Coalesce(F(column), Value(0))
    rows = UserUsage.objects.annotate(used=used).filter(user_id=user_id)
    if limit is not None:
        rows = rows.filter(used__lt=limit)
    if not rows.update(**{column: used + 1, "updated_at": timezone.now()}):
        raise ApiError(402, "Free trial expired. Please upgrade to continue.")
