"""Settings for `manage.py test`: in-memory SQLite and dummy keys, never the real databases or MSG91."""
import os

for _name in ("DATABASE_URL", "DATABASE_URL_bpmc", "DATABASE_URL_asr"):
    os.environ[_name] = "postgresql://unused:unused@localhost/unused"
os.environ.update(
    JWT_SECRET_KEY="test-secret-key-that-is-long-enough-for-hs256",
    MSG91_AUTH_KEY="test",
    MSG91_TEMPLATE_ID="test",
    TEST_MOBILE="919999999999",
    TEST_OTP="1234",
    RAZORPAY_KEY_ID="rzp_test_dummy",
    RAZORPAY_KEY_SECRET="dummy-secret",
    RAZORPAY_WEBHOOK_SECRET="dummy-webhook-secret",
)

from config.settings import *  # noqa: E402,F401,F403

DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
TEST_RUNNER = "common.test_runner.UnmanagedTablesRunner"
