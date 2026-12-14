"""Optional profile details (/api/v1/users/profile, table user_profiles). Never the real database."""
import json

from django.core.cache import cache
from django.test import TestCase

from accounts.models import User, UserProfile
from accounts.services.tokens import create_access_token

URL = "/api/v1/users/profile"
EMPTY = {"email": None, "profession": None, "company": None}


class ProfileTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create(mobile="919876543210", email="old@example.com")

    def auth(self, user=None):
        return {"HTTP_AUTHORIZATION": f"Bearer {create_access_token(user or self.user)}"}

    def put(self, body, user=None):
        return self.client.put(URL, json.dumps(body), content_type="application/json", **self.auth(user))

    def test_no_row_gives_empty_details(self):
        res = self.client.get(URL, **self.auth())
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), EMPTY)
        self.assertFalse(UserProfile.objects.exists())

    def test_put_creates_then_updates_one_row(self):
        res = self.put({"email": " a@b.com ", "profession": "Broker / Agent", "company": "Acme"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"email": "a@b.com", "profession": "Broker / Agent", "company": "Acme"})
        res = self.put({"email": "c@d.in", "profession": "", "company": "Acme"})
        self.assertEqual(res.json(), {"email": "c@d.in", "profession": None, "company": "Acme"})
        self.assertEqual(UserProfile.objects.filter(user=self.user).count(), 1)
        self.assertEqual(self.client.get(URL, **self.auth()).json()["email"], "c@d.in")

    def test_clearing_everything_removes_the_row(self):
        self.put({"email": "a@b.com"})
        res = self.put({"email": "", "profession": None, "company": "  "})
        self.assertEqual(res.json(), EMPTY)
        self.assertFalse(UserProfile.objects.exists())

    def test_bad_input_is_422(self):
        self.assertEqual(self.put({"email": "not-an-email"}).status_code, 422)
        self.assertEqual(self.put({"profession": "Pilot"}).status_code, 422)
        self.assertEqual(self.put({"company": "x" * 151}).status_code, 422)
        self.assertFalse(UserProfile.objects.exists())

    def test_login_needed(self):
        self.assertEqual(self.client.get(URL).status_code, 401)
        self.assertEqual(self.client.put(URL, "{}", content_type="application/json").status_code, 401)

    def test_token_of_deleted_account_cannot_write(self):
        token = self.auth()
        User.objects.filter(id=self.user.id).update(mobile=f"del_{self.user.id}", is_active=False)
        res = self.client.put(URL, json.dumps({"email": "a@b.com"}), content_type="application/json", **token)
        self.assertEqual(res.status_code, 401)
        self.assertFalse(UserProfile.objects.exists())

    def test_users_table_and_me_unchanged(self):
        self.put({"email": "new@example.com", "profession": "Buyer"})
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "old@example.com")
        me = self.client.get("/api/v1/auth/me", **self.auth())
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["email"], "old@example.com")

    def test_account_deletion_removes_the_profile(self):
        user = User.objects.create(mobile="919999999999")   # TEST_MOBILE: OTP 1234 in settings_test
        self.put({"email": "a@b.com", "company": "Acme"}, user)
        self.put({"email": "keep@b.com"})                     # another user's row stays
        res = self.client.delete("/api/v1/auth/account", json.dumps({"otp": "1234"}),
                                 content_type="application/json", **self.auth(user))
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(UserProfile.objects.filter(user_id=user.id).exists())
        self.assertTrue(UserProfile.objects.filter(user=self.user).exists())
