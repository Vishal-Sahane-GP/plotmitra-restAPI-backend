"""Consent, account deletion, and the check that a token's user still exists and is active"""
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings

from accounts.models import User, UserConsent
from accounts.services.tokens import _encode, create_access_token, create_refresh_token
from analytics.models import Event, Visit
from documents.models import PropertyDocument, UploadedFile
from payments.models import PaymentTransaction
from plans.models import Plan, Subscription, UserUsage
from userdata.models import Bookmark, Feedback, UserLocation

ACCOUNT = "/api/v1/auth/account"
CONSENT = "/api/v1/users/consent"
SESSION_ENDED = {"detail": "Session is no longer valid. Please log in again."}
MOBILE = "919876543210"


class AccountTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create(mobile=MOBILE, name="Asha", email="asha@example.com", is_verified=True)
        self.other = User.objects.create(mobile="919000000000", name="Ravi")

    def call(self, method, path, body=None, token=None):
        headers = {"Authorization": f"Bearer {token or create_access_token(self.user)}"}
        return getattr(self.client, method)(path, body, content_type="application/json", headers=headers)


class SessionTests(AccountTestCase):
    def refresh(self, token):
        return self.client.post("/api/v1/auth/refresh", {"refresh_token": token}, content_type="application/json")

    def test_inactive_user_is_logged_out_everywhere(self):
        access, refresh = create_access_token(self.user), create_refresh_token(self.user)
        self.assertEqual(self.refresh(refresh).status_code, 200)
        User.objects.filter(id=self.user.id).update(is_active=False)
        resp = self.call("get", CONSENT, token=access)
        self.assertEqual((resp.status_code, resp.json(), resp["WWW-Authenticate"]), (401, SESSION_ENDED, "Bearer"))
        self.assertEqual(self.client.get("/api/wms", {"token": access}).json(), SESSION_ENDED)
        self.assertEqual(self.refresh(refresh).json(), SESSION_ENDED)
        with patch("accounts.services.otp.verify_otp", return_value=True):
            resp = self.client.post("/api/v1/auth/verify-otp", {"mobile": MOBILE, "otp": "1234"},
                                    content_type="application/json")
        self.assertEqual((resp.status_code, resp.json()), (403, {"detail": "This account is inactive."}))

    def test_number_and_id_must_belong_together(self):
        """A deleted account's number can register again; its old tokens must not open the new account"""
        for extra in ({}, {"user_id": self.other.id}, {"user_id": str(self.user.id)}):
            token = _encode(MOBILE, "access", timedelta(minutes=5), extra)
            self.assertEqual(self.call("get", CONSENT, token=token).json(), SESSION_ENDED, extra)
        old_refresh = _encode(MOBILE, "refresh", timedelta(days=1), {})
        self.assertEqual(self.refresh(old_refresh).json(), SESSION_ENDED)


class ConsentTests(AccountTestCase):
    BOTH = {"terms_accepted": True, "disclaimer_accepted": True}

    def test_asked_once_then_only_offers_change(self):
        self.assertEqual(self.call("get", CONSENT).json(), {"accepted": False, "marketing_opt_in": False})
        resp = self.call("post", CONSENT, {**self.BOTH, "marketing_opt_in": True, "platform": "android"})
        self.assertEqual((resp.status_code, resp.json()), (200, {"accepted": True, "marketing_opt_in": True}))

        # Left out: the earlier choice stays, and nothing is written
        self.assertEqual(self.call("post", CONSENT, self.BOTH).json()["marketing_opt_in"], True)
        self.assertEqual(UserConsent.objects.count(), 1)

        UserConsent.objects.update(version="older wording")
        self.call("post", CONSENT, {**self.BOTH, "marketing_opt_in": False, "platform": "web"})
        newest = UserConsent.objects.order_by("-id").first()
        self.assertEqual((UserConsent.objects.count(), newest.version, newest.platform, newest.marketing_opt_in),
                         (2, "older wording", "web", False))
        self.assertEqual(self.call("get", CONSENT).json(), {"accepted": True, "marketing_opt_in": False})
        self.assertEqual(self.call("get", CONSENT, token=create_access_token(self.other)).json()["accepted"], False)

    def test_errors(self):
        resp = self.call("post", CONSENT, {**self.BOTH, "disclaimer_accepted": False})
        self.assertEqual((resp.status_code, resp.json()),
                         (400, {"detail": "You must accept the Terms & Conditions and the disclaimer."}))
        self.assertEqual(self.call("post", CONSENT, {**self.BOTH, "terms_accepted": "yes"}).json(), {"detail": [{
            "type": "bool_type", "loc": ["body", "terms_accepted"], "msg": "Input should be a valid boolean",
            "input": "yes"}]})
        self.assertEqual(self.client.get(CONSENT).json(), {"detail": "Not authenticated"})
        self.assertEqual(UserConsent.objects.count(), 0)


class DeleteAccountTests(AccountTestCase):
    def setUp(self):
        super().setUp()
        self.otp = patch("accounts.services.otp.verify_otp", return_value=True).start()
        self.addCleanup(patch.stopall)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.uploads = Path(folder.name) / "uploads"
        self.uploads.mkdir()
        settings = override_settings(UPLOAD_DIR=self.uploads)
        settings.enable()
        self.addCleanup(settings.disable)

    def delete(self, otp="1234", **kwargs):
        return self.call("delete", ACCOUNT, {"otp": otp}, **kwargs)

    def fill(self, user):
        """One row in every table, and two files on disk; returns the files"""
        files = [self.uploads / f"{user.mobile}_{name}" for name in ("plan.pdf", "712.pdf")]
        for file in files:
            file.write_bytes(b"x")
        visit = Visit.objects.create(user=user)
        Event.objects.create(visit=visit, event_type="search")
        Feedback.objects.create(user=user, mobile=user.mobile, rating="good")
        Bookmark.objects.create(user=user, label="Plot")
        UserLocation.objects.create(user=user)
        UserUsage.objects.create(user_id=user.id)
        UploadedFile.objects.create(filename="a", original_filename="a", file_type="pdf", mime_type="application/pdf",
                                    file_size=1, file_path=f"uploads/{files[0].name}", uploaded_by=user.mobile[2:])
        PropertyDocument.objects.create(gid=f"P-{user.id}", district="d", taluka="t", village="v", email="e",
                                        file_7_12=str(files[1]), uploaded_by=user.mobile)
        plan = Plan.objects.create(name="Pro", price=999, tier_level=2)
        payment = PaymentTransaction.objects.create(user_id=user.id, plan_id=plan.id, amount=999, status="completed",
                                                    razorpay_order_id=f"order_{user.id}")
        Subscription.objects.create(user=user, plan=plan, status="active", payment_transaction_id=payment.id)
        UserConsent.objects.create(user=user, terms_accepted=True, disclaimer_accepted=True, marketing_opt_in=True,
                                   version="2026-12-01")
        return files

    PERSONAL = (Visit, Event, Feedback, Bookmark, UserLocation, UserUsage, UploadedFile, PropertyDocument)

    def test_everything_personal_is_gone(self):
        files, other_files = self.fill(self.user), self.fill(self.other)
        old_token, changed_before = create_access_token(self.user), self.user.updated_at
        resp = self.delete()
        self.assertEqual((resp.status_code, resp.json()), (200, {"message": "Account deleted successfully."}))
        self.otp.assert_called_once_with(MOBILE, "1234")

        self.user.refresh_from_db()
        self.assertEqual((self.user.mobile, self.user.name, self.user.email, self.user.is_active, self.user.is_verified),
                         (f"del_{self.user.id}", None, None, False, False))
        self.assertGreater(self.user.updated_at, changed_before)
        # Only the other user's row is left in each table, and only their files
        for model in self.PERSONAL:
            self.assertEqual(model.objects.count(), 1, model.__name__)
        self.assertEqual([f.exists() for f in files + other_files], [False, False, True, True])

        # Kept: payments, the subscription (cancelled) and consent (offers off)
        self.assertEqual(PaymentTransaction.objects.filter(user_id=self.user.id).count(), 1)
        self.assertEqual(Subscription.objects.get(user=self.user).status, "cancelled")
        self.assertEqual(Subscription.objects.get(user=self.other).status, "active")
        self.assertEqual(list(self.user.consents.order_by("id").values_list("marketing_opt_in", flat=True)), [True, False])

        # The number can register again, and the old login does not open the new account
        resp = self.client.post("/api/v1/auth/verify-otp", {"mobile": MOBILE, "otp": "1234"},
                                content_type="application/json")
        self.assertEqual((resp.status_code, resp.json()["is_new_user"]), (200, True))
        self.assertEqual(self.delete(token=old_token).json(), SESSION_ENDED)

    def test_wrong_otp_deletes_nothing(self):
        self.fill(self.user)
        self.otp.return_value = False
        resp = self.delete()
        self.assertEqual((resp.status_code, resp.json()), (400, {"detail": "Invalid or expired OTP."}))
        self.user.refresh_from_db()
        self.assertEqual((self.user.mobile, Bookmark.objects.count()), (MOBILE, 1))

    def test_failure_halfway_undoes_everything(self):
        files = self.fill(self.user)
        with patch("accounts.services.deletion.Subscription.objects.filter", side_effect=RuntimeError("database down")):
            resp = self.delete()
        self.assertEqual((resp.status_code, resp.json()),
                         (500, {"detail": "Could not delete the account. Nothing was deleted."}))
        self.user.refresh_from_db()
        self.assertEqual(self.user.mobile, MOBILE)
        for model in self.PERSONAL:
            self.assertEqual(model.objects.count(), 1, model.__name__)
        self.assertTrue(all(f.exists() for f in files))

    def test_files_outside_the_upload_folder_are_never_deleted(self):
        outside = self.uploads.parent / "main.py"
        outside.write_text("code")
        PropertyDocument.objects.create(gid="P-1", district="d", taluka="t", village="v", email="e",
                                        file_7_12=str(outside), file_mojni="uploads/../main.py", uploaded_by=MOBILE)
        self.assertEqual(self.delete().status_code, 200)
        self.assertTrue(outside.exists())

    def test_limits_and_validation(self):
        self.assertEqual(self.client.delete(ACCOUNT, {"otp": "1234"}, content_type="application/json").json(),
                         {"detail": "Not authenticated"})
        self.assertEqual(self.delete(otp="12ab").json()["detail"][0]["type"], "string_pattern_mismatch")
        self.otp.return_value = False
        self.assertEqual([self.delete().status_code for _ in range(6)], [400] * 5 + [429])
        self.assertEqual(self.delete().json(), {"error": "Rate limit exceeded: 5 per 1 hour"})
