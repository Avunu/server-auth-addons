# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
import uuid
from unittest import mock

import requests

from odoo.exceptions import AccessDenied
from odoo.tests import tagged

from odoo.addons.base.models.res_users import Users as BaseResUsers

from .common import PHONE, VERIFICATION_SID, TwilioVerifyCase, fake_response


@tagged("post_install", "-at_install")
class TestCredentials(TwilioVerifyCase):
    def setUp(self):
        super().setUp()
        self.user = self._make_user("credentials.user@example.com")
        self.challenge = self._pending_challenge(self.user)

    def _check(self, credential, env=None):
        user_agent_env = {"interactive": True} if env is None else env
        return self.user.with_user(self.user)._check_credentials(
            credential, user_agent_env
        )

    def _denied(self, credential, env=None):
        """Expect AccessDenied without Odoo's assertRaises savepoint.

        assertRaises rolls back to a savepoint when the exception is raised,
        which would undo the counts and states the module writes before it
        denies. In production those writes commit on their own cursor.
        """
        try:
            self._check(credential, env)
        except AccessDenied:
            return
        self.fail("AccessDenied was not raised")

    def _credential(self, code="123456", phone=PHONE):
        return {"type": "twilio_verify", "login": "", "phone": phone, "code": code}

    def _status(self, status):
        return self.twilio_post(return_value=fake_response(200, {"status": status}))

    def test_password_credentials_unchanged(self):
        post = self._status("approved")
        with self.assertRaises(AccessDenied):
            self._check({"type": "password", "password": "wrong-password"})
        post.assert_not_called()

    def test_password_credentials_delegate_to_super(self):
        post = self._status("approved")
        credential = {"type": "password", "password": "correct-password"}
        with mock.patch.object(
            BaseResUsers, "_check_credentials", return_value=None
        ) as base:
            self._check(credential)
        base.assert_called_once_with(credential, {"interactive": True})
        post.assert_not_called()

    def test_login_without_phone_denied_before_lookup(self):
        post = self._status("approved")
        credential = {
            "type": "twilio_verify",
            "login": self.user.login,
            "code": "123456",
        }
        with self.assertRaises(AccessDenied):
            self.env["res.users"]._login(
                self.env.cr.dbname, credential, {"interactive": True}
            )
        post.assert_not_called()
        self.assertEqual(self._state_of(self.challenge)[1], 0)

    def test_check_without_phone_denied_by_guard(self):
        post = self._status("approved")
        credential = {
            "type": "twilio_verify",
            "login": self.user.login,
            "code": "123456",
        }
        with self.assertRaises(AccessDenied):
            self.user.with_user(self.user)._check_credentials(
                credential, {"interactive": True}
            )
        post.assert_not_called()
        self.assertEqual(self._state_of(self.challenge)[1], 0)

    def test_check_refuses_non_interactive(self):
        post = self._status("approved")
        # {} is the JSON-RPC and XML-RPC shape, where the key is absent.
        for env in ({"interactive": False}, {}):
            with self.subTest(env=env), self.assertRaises(AccessDenied):
                self._check(self._credential(), env=env)
        post.assert_not_called()
        self.assertEqual(self._state_of(self.challenge)[1], 0)

    def test_passkey_query_blocks_real_user(self):
        if "auth.passkey.key" not in self.env.registry:
            self.skipTest("auth_passkey is not installed")
        self.assertFalse(self.user._twilio_verify_blocked())
        key = (
            self.env["auth.passkey.key"]
            .sudo()
            .create({"name": "Test key", "credential_identifier": uuid.uuid4().hex})
        )
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE auth_passkey_key SET create_uid = %s WHERE id = %s",
            (self.user.id, key.id),
        )
        self.assertTrue(self.user._twilio_verify_blocked())

    def test_check_phone_mismatch_denied(self):
        post = self._status("approved")
        with self.assertRaises(AccessDenied):
            self._check(self._credential(phone="+33698765432"))
        post.assert_not_called()

    def test_check_returns_mfa_default_never_skip(self):
        self._status("approved")
        auth_info = self._check(self._credential())
        self.assertEqual(
            auth_info,
            {"uid": self.user.id, "auth_method": "twilio_verify", "mfa": "default"},
        )

    def test_check_pending_is_denied(self):
        post = self._status("pending")
        with self.assertRaises(AccessDenied):
            self._check(self._credential())
        self.assertEqual(self._state_of(self.challenge)[0], "pending")
        self.assertEqual(post.call_count, 1)

    def test_check_not_found_changes_no_state(self):
        self.twilio_post(return_value=fake_response(404, {"code": 20404}))
        with self.assertRaises(AccessDenied):
            self._check(self._credential())
        self.assertEqual(self._state_of(self.challenge)[0], "pending")

    def test_check_max_attempts_marks_failed(self):
        self._status("max_attempts_reached")
        self._denied(self._credential())
        self.assertEqual(self._state_of(self.challenge)[0], "failed")

    def test_check_terminal_status_marks_failed(self):
        for status in ("canceled", "deleted", "failed", "expired"):
            with self.subTest(status=status):
                challenge = self._pending_challenge(self.user)
                self._status(status)
                self._denied(self._credential())
                self.assertEqual(self._state_of(challenge)[0], "failed")

    def test_check_without_pending_code_makes_no_twilio_call(self):
        other = self._make_user(
            "credentials.other@example.com", mobile="06 98 76 54 32"
        )
        post = self._status("approved")
        with self.assertRaises(AccessDenied):
            other.with_user(other)._check_credentials(
                {"type": "twilio_verify", "phone": "+33698765432", "code": "123456"},
                {"interactive": True},
            )
        post.assert_not_called()

    def test_check_cap_three_checks_no_fourth_call(self):
        self.challenge.sudo().write({"checks_count": 3})
        post = self._status("approved")
        with self.assertRaises(AccessDenied):
            self._check(self._credential())
        post.assert_not_called()

    def test_three_wrong_codes_then_refused_without_twilio(self):
        post = self._status("pending")
        for _ in range(3):
            self._denied(self._credential(code="000000"))
        self._denied(self._credential(code="000000"))
        self.assertEqual(post.call_count, 3)
        state, checks = self._state_of(self.challenge)
        self.assertEqual((state, checks), ("pending", 3))

    def test_check_transport_error_denied(self):
        self.twilio_post(side_effect=requests.Timeout())
        self._denied(self._credential())
        state, checks = self._state_of(self.challenge)
        self.assertEqual(state, "pending")
        self.assertEqual(checks, 1)

    def test_approved_marks_approved_and_replay_denied(self):
        post = self._status("approved")
        self._check(self._credential())
        self.assertEqual(self._state_of(self.challenge)[0], "approved")
        with self.assertRaises(AccessDenied):
            self._check(self._credential())
        self.assertEqual(post.call_count, 1)

    def test_passkey_blocked_before_claim(self):
        post = self._status("approved")
        blocked = mock.patch.object(
            type(self.user), "_twilio_verify_blocked", return_value=True
        )
        with blocked, self.assertRaises(AccessDenied):
            self._check(self._credential())
        post.assert_not_called()
        self.assertEqual(self._state_of(self.challenge)[1], 0)

    def test_check_uses_verification_sid(self):
        post = self._status("approved")
        self._check(self._credential())
        data = post.call_args.kwargs["data"]
        self.assertEqual(data["VerificationSid"], VERIFICATION_SID)
        self.assertNotIn("To", data)
