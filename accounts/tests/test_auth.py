"""
Run: python manage.py test
The expected error bodies were recorded from the live FastAPI server on 2026-12-02.
"""
from datetime import timedelta
from unittest.mock import MagicMock, patch

import requests
from django.conf import settings
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from jose import jwt

from accounts.models import User
from accounts.services.tokens import create_access_token, create_refresh_token
from plans.models import Feature, Plan, Subscription

AUTH = "/api/v1/auth/"
MOBILE = "9876543210"
STORED = "919876543210"


def msg91_reply(data):
    return MagicMock(json=lambda: data, raise_for_status=lambda: None)


class ApiTestCase(TestCase):
    def setUp(self):
        cache.clear()  # the limits on login codes
        # No test may ever reach the real MSG91
        patcher = patch("accounts.services.otp.requests.request", return_value=msg91_reply({"type": "success"}))
        self.msg91 = patcher.start()
        self.addCleanup(patcher.stop)
        self.free = Plan.objects.create(name="Free", price=0, tier_level=0)
        self.pro = Plan.objects.create(name="Pro", price=999, tier_level=2)

    def post(self, path, body):
        return self.client.post(AUTH + path, body, content_type="application/json")

    def get(self, path, token=None):
        return self.client.get(path, headers={"Authorization": f"Bearer {token}"} if token else {})


class LiveErrorFormatTests(ApiTestCase):
    def check(self, resp, status, body):
        self.assertEqual(resp.status_code, status)
        self.assertEqual(resp.json(), body)

    def test_not_logged_in(self):
        resp = self.get(AUTH + "me")
        self.check(resp, 401, {"detail": "Not authenticated"})
        self.assertEqual(resp.headers["WWW-Authenticate"], "Bearer")

    def test_bad_tokens(self):
        self.check(self.get(AUTH + "me", "bad"), 401, {"detail": "Invalid or expired token"})
        self.check(self.post("refresh", {"refresh_token": "bad"}), 401, {"detail": "Invalid or expired token"})

    def test_invalid_mobile(self):
        self.check(self.post("send-otp", {"mobile": "123"}), 422, {"detail": [{
            "type": "value_error", "loc": ["body", "mobile"],
            "msg": "Value error, Enter a valid 10-digit Indian mobile number.", "input": "123", "ctx": {"error": {}},
        }]})
        self.msg91.assert_not_called()

    def test_missing_field(self):
        self.check(self.post("send-otp", {}), 422, {"detail": [
            {"type": "missing", "loc": ["body", "mobile"], "msg": "Field required", "input": {}}]})

    def test_body_is_not_an_object(self):
        self.check(self.post("send-otp", []), 422, {"detail": [
            {"type": "model_attributes_type", "loc": ["body"], "input": [],
             "msg": "Input should be a valid dictionary or object to extract fields from"}]})

    def test_invalid_json(self):
        self.check(self.post("verify-otp", "not json"), 422, {"detail": [
            {"type": "json_invalid", "loc": ["body", 0], "msg": "JSON decode error", "input": {},
             "ctx": {"error": "Expecting value"}}]})

    def test_wrong_method_and_unknown_path(self):
        self.check(self.get(AUTH + "send-otp"), 405, {"detail": "Method Not Allowed"})
        self.check(self.get("/api/v1/nope"), 404, {"detail": "Not Found"})


class LoginTests(ApiTestCase):
    def test_send_otp(self):
        resp = self.post("send-otp", {"mobile": "98765 43210"})
        self.assertEqual(resp.json(), {"message": "OTP sent successfully."})
        self.assertEqual(self.msg91.call_args.kwargs["json"]["mobile"], STORED)

    def test_new_user_gets_free_plan(self):
        resp = self.post("verify-otp", {"mobile": MOBILE, "otp": "1111"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(set(data), {"access_token", "refresh_token", "token_type", "is_new_user"})
        self.assertEqual((data["token_type"], data["is_new_user"]), ("bearer", True))
        user = User.objects.get(mobile=STORED)
        self.assertTrue(user.is_verified)
        self.assertEqual(Subscription.objects.get(user=user).plan, self.free)

        again = self.post("verify-otp", {"mobile": MOBILE, "otp": "1111"}).json()
        self.assertFalse(again["is_new_user"])
        self.assertEqual(Subscription.objects.count(), 1)

    def test_wrong_otp(self):
        self.msg91.return_value = msg91_reply({"type": "error", "message": "OTP not match"})
        resp = self.post("verify-otp", {"mobile": MOBILE, "otp": "0000"})
        self.assertEqual((resp.status_code, resp.json()), (400, {"detail": "Invalid or expired OTP."}))
        self.assertFalse(User.objects.exists())

    def test_test_number_needs_its_own_otp_and_no_sms(self):
        self.assertEqual(self.post("send-otp", {"mobile": settings.TEST_MOBILE}).status_code, 200)
        self.assertEqual(
            self.post("verify-otp", {"mobile": settings.TEST_MOBILE, "otp": settings.TEST_OTP}).status_code, 200)
        self.msg91.assert_not_called()
        self.msg91.return_value = msg91_reply({"type": "error"})
        self.assertEqual(self.post("verify-otp", {"mobile": settings.TEST_MOBILE, "otp": "0000"}).status_code, 400)

    def test_msg91_down_does_not_leak_the_key(self):
        self.msg91.side_effect = requests.ConnectionError("https://api.msg91.com?authkey=SECRET")
        resp = self.post("verify-otp", {"mobile": MOBILE, "otp": "1111"})
        self.assertEqual(resp.status_code, 503)
        self.assertNotIn("SECRET", resp.content.decode())

    def test_resend(self):
        self.assertEqual(self.post("resend-otp", {"mobile": MOBILE}).json(), {"message": "OTP resent successfully."})
        self.assertEqual(self.msg91.call_args.kwargs["params"]["retrytype"], "text")


class LoginLimitTests(ApiTestCase):
    TEXT = "Too many attempts. Please try again after 1 hour."

    def send(self, path, body, ip="127.0.0.1"):
        return self.client.post(AUTH + path, body, content_type="application/json", REMOTE_ADDR=ip)

    def test_codes_per_number(self):
        for i in range(10):  # first and resent codes count together, however the number is written
            path, mobile = ("resend-otp", "+91 " + MOBILE) if i % 2 else ("send-otp", MOBILE)
            self.assertEqual(self.send(path, {"mobile": mobile}).status_code, 200)
        for path in ("send-otp", "resend-otp"):
            resp = self.send(path, {"mobile": MOBILE})
            self.assertEqual((resp.status_code, resp.json()), (429, {"detail": self.TEXT, "message": self.TEXT}))
        self.assertEqual(self.msg91.call_count, 10)
        self.assertEqual(self.send("send-otp", {"mobile": "9876543211"}).status_code, 200)

    def test_guesses_per_number(self):
        self.msg91.return_value = msg91_reply({"type": "error"})
        for prefix in ("", "91", "+91", "0", " ") * 2:
            self.assertEqual(self.send("verify-otp", {"mobile": prefix + MOBILE, "otp": "0000"}).status_code, 400)
        self.msg91.return_value = msg91_reply({"type": "success"})
        self.assertEqual(self.send("verify-otp", {"mobile": MOBILE, "otp": "1111"}).status_code, 429)
        self.assertEqual(self.msg91.call_count, 10)

    def test_right_code_starts_the_count_again(self):
        for _ in range(25):
            self.assertEqual(self.send("verify-otp", {"mobile": MOBILE, "otp": "1111"}).status_code, 200)

    def test_per_address(self):
        statuses = [self.send("send-otp", {"mobile": str(9000000000 + i)}, "49.36.1.2").status_code for i in range(101)]
        self.assertEqual(statuses, [200] * 100 + [429])
        self.assertEqual(self.send("send-otp", {"mobile": "9000000500"}, "49.36.1.3").status_code, 200)

    def test_own_address_is_not_counted(self):
        """Without waitress's --trusted-proxy everybody has 127.0.0.1; nobody may be locked out by that"""
        self.assertEqual({self.send("send-otp", {"mobile": str(9000000000 + i)}).status_code for i in range(101)}, {200})


class TokenAndProfileTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create(mobile=STORED, is_verified=True)

    def test_accepts_a_token_made_by_fastapi(self):
        """Same claims and secret as core/security.py: logged-in users must stay logged in"""
        now = timezone.now()
        token = jwt.encode({"sub": STORED, "type": "access", "iat": now, "exp": now + timedelta(days=1),
                            "user_id": self.user.id}, settings.JWT_SECRET_KEY, algorithm="HS256")
        self.assertEqual(self.get(AUTH + "me", token).status_code, 200)

    def test_refresh(self):
        data = self.post("refresh", {"refresh_token": create_refresh_token(self.user)}).json()
        claims = jwt.decode(data["access_token"], settings.JWT_SECRET_KEY, algorithms=["HS256"])
        self.assertEqual((claims["sub"], claims["type"], claims["user_id"]), (STORED, "access", self.user.id))

    def test_tokens_cannot_be_swapped(self):
        resp = self.get(AUTH + "me", create_refresh_token(self.user))
        self.assertEqual((resp.status_code, resp.json()), (401, {"detail": "Invalid token type"}))
        resp = self.post("refresh", {"refresh_token": create_access_token(self.user)})
        self.assertEqual((resp.status_code, resp.json()),
                         (401, {"detail": "Invalid token type. Provide a refresh token."}))

    def test_deleted_user(self):
        access, refresh = create_access_token(self.user), create_refresh_token(self.user)
        self.user.delete()
        # the token's user is checked on every request now (live since 029450d)
        self.assertEqual(self.get(AUTH + "me", access).json(), {"detail": "Session is no longer valid. Please log in again."})
        self.assertEqual(self.post("refresh", {"refresh_token": refresh}).status_code, 401)

    def test_me_free(self):
        Subscription.objects.create(user=self.user, plan=self.free)
        data = self.get(AUTH + "me", create_access_token(self.user)).json()
        self.assertEqual(list(data), ["id", "mobile", "name", "email", "is_active", "is_verified",
                                      "created_at", "tier", "plan_name", "expires_at"])
        self.assertEqual((data["tier"], data["plan_name"], data["expires_at"]), (0, "Free", None))
        self.assertTrue(data["created_at"].endswith("+00:00"))

    def test_me_pro_and_expired(self):
        token = create_access_token(self.user)
        sub = Subscription.objects.create(user=self.user, plan=self.pro, expires_at=timezone.now() + timedelta(days=5))
        self.assertEqual(self.get(AUTH + "me", token).json()["plan_name"], "Pro")
        Subscription.objects.filter(id=sub.id).update(expires_at=timezone.now() - timedelta(days=1))
        self.assertEqual(self.get(AUTH + "me", token).json()["plan_name"], "Free")

    def test_plan_check(self):
        token = create_access_token(self.user)
        self.assertEqual(self.get("/api/v1/test/pro", token).json(), {"detail": "Feature not configured."})
        Feature.objects.create(key="owner_info", min_tier_level=2)
        resp = self.get("/api/v1/test/pro", token)
        self.assertEqual((resp.status_code, resp.json()), (403, {"detail": "Requires Pro plan."}))
        Subscription.objects.create(user=self.user, plan=self.pro, expires_at=timezone.now() + timedelta(days=5))
        self.assertEqual(self.get("/api/v1/test/pro", token).status_code, 200)
