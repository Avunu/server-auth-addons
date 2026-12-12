# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
import configparser
import json
from unittest import mock

import requests

from odoo.tests import tagged

from odoo.addons.auth_passkey._vendor.webauthn.helpers.exceptions import (
    InvalidAuthenticationResponse,
)
from odoo.addons.server_environment.models import server_env_mixin

from ..controllers import main as controller_main
from .common import (
    CHALLENGE_MODEL,
    PASSKEY_MODEL,
    PHONE,
    VERIFICATION_SID,
    TwilioVerifyHttpCase,
    fake_response,
)

OTHER_PHONE = "+33698765432"
PORTAL_PHONE = "+33611223344"
ARCHIVED_PHONE = "+33622334455"
PASSKEY_PHONE = "+33633445566"
JSON_HEADERS = {"Content-Type": "application/json"}
PASSWORD = "a-long-test-password-1"


@tagged("post_install", "-at_install")
class TestRoutes(TwilioVerifyHttpCase):
    def setUp(self):
        super().setUp()
        self.user = self._make_user("routes.user@example.com")
        self.post_mock = self.twilio_post(
            return_value=fake_response(201, {"sid": VERIFICATION_SID})
        )

    def _rows(self, user, state="queued"):
        self.env.cr.execute(
            "SELECT count(*) FROM auth_twilio_verify_challenge "
            "WHERE user_id = %s AND state = %s",
            (user.id, state),
        )
        return self.env.cr.fetchone()[0]

    def _run_cron_send(self):
        """Send the queued code (201 with a SID), then have the check approve it."""
        self.env[CHALLENGE_MODEL]._cron_send()
        self.post_mock.return_value = fake_response(200, {"status": "approved"})

    def session_uid(self):
        response = self.url_open(
            "/web/session/get_session_info",
            data=json.dumps({"jsonrpc": "2.0", "method": "call", "params": {}}),
            headers=JSON_HEADERS,
        )
        body = response.json()
        # Odoo answers a session that is not signed in with an error, not a uid.
        if "result" not in body:
            return None
        return body["result"].get("uid")

    def test_login_page_contains_webotp_contract(self):
        text = self.url_open("/web/login").text
        for marker in (
            'id="o_twilio_verify"',
            'id="o_twilio_verify_csrf"',
            'id="o_twilio_verify_start"',
            'id="o_twilio_verify_phone_step"',
            'id="o_twilio_verify_phone"',
            'id="o_twilio_verify_send"',
            'id="o_twilio_verify_code_step"',
            'id="o_twilio_verify_code"',
            'id="o_twilio_verify_submit"',
            'id="o_twilio_verify_resend"',
            'id="o_twilio_verify_back"',
            'id="o_twilio_verify_message"',
            'role="status"',
            'autocomplete="one-time-code"',
            'data-request-url="/web/login/twilio_verify/request"',
            'data-check-url="/web/login/twilio_verify/check"',
            'id="o_twilio_verify_passkey_step"',
            'id="o_twilio_verify_passkey"',
            'id="o_twilio_verify_passkey_back"',
            'data-passkey-start-url="/web/login/twilio_verify/passkey/start"',
            'data-passkey-check-url="/web/login/twilio_verify/passkey/check"',
            "oe_login_form",
            'name="password"',
        ):
            self.assertIn(marker, text)

    def test_password_login_unchanged(self):
        response = self.post_form(
            "/web/login", login=self.user.login, password="wrong-password"
        )
        self.assertIn("Wrong login/password", response.text)

    def test_login_post_type_twilio_verify_denied(self):
        response = self.post_form(
            "/web/login", login=self.user.login, type="twilio_verify"
        )
        self.assertIn("Wrong login/password", response.text)
        self.post_mock.assert_not_called()

    def test_request_identical_for_known_and_unknown(self):
        known = self.request_code(PHONE)
        unknown = self.request_code(OTHER_PHONE)
        self.assertEqual(known.status_code, 200)
        self.assertEqual(known.json(), unknown.json())
        self.post_mock.assert_not_called()
        self.assertEqual(self._rows(self.user), 1)

    def test_request_ambiguous_and_archived_send_nothing(self):
        twin = self._make_user("routes.twin@example.com")
        archived = self._make_user(
            "routes.archived@example.com", mobile="06 22 33 44 55", active=False
        )
        self.assertEqual(self.request_code(PHONE).status_code, 200)
        self.assertEqual(self.request_code(ARCHIVED_PHONE).status_code, 200)
        self.assertEqual(self._rows(self.user) + self._rows(twin), 0)
        self.assertEqual(self._rows(archived), 0)
        self.post_mock.assert_not_called()

    def test_request_sends_code_to_passkey_user(self):
        passkey = self._make_user("routes.passkey@example.com", mobile="06 33 44 55 66")
        self._make_passkey(passkey)
        self.assertEqual(self.request_code(PASSKEY_PHONE).status_code, 200)
        self.assertEqual(self._rows(passkey), 1)

    def _passkey_user(self, identifier="route-key"):
        user = self._make_user("routes.passkey@example.com", mobile="06 33 44 55 66")
        self._make_passkey(user, identifier=identifier)
        return user

    def _code_accepted_for_passkey_user(self):
        """Request and check a code for the passkey user, leaving the step pending."""
        self.passkey_user = self._passkey_user()
        self.request_code(PASSKEY_PHONE)
        self._run_cron_send()
        return self.check_code(PASSKEY_PHONE, "123456")

    def _passkey_check(self, identifier="route-key", **extra):
        return self.post_form(
            "/web/login/twilio_verify/passkey/check",
            webauthn_response=json.dumps({"id": identifier}),
            **extra,
        )

    def test_passkey_user_code_gives_passkey_step_not_session(self):
        response = self._code_accepted_for_passkey_user()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "passkey")
        self.assertNotIn("redirect", response.json())
        self.assertIsNone(self.session_uid())

    def test_passkey_user_wrong_code_still_refused(self):
        self._passkey_user()
        self.request_code(PASSKEY_PHONE)
        self._run_cron_send()
        self.post_mock.return_value = fake_response(200, {"status": "pending"})
        response = self.check_code(PASSKEY_PHONE, "123456")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"], "invalid_code")
        self.assertIsNone(self.session_uid())

    def test_passkey_start_needs_an_accepted_code(self):
        self._passkey_user()
        response = self.post_form("/web/login/twilio_verify/passkey/start")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"], "passkey_expired")

    def test_passkey_start_issues_challenge_after_code(self):
        self._code_accepted_for_passkey_user()
        response = self.post_form("/web/login/twilio_verify/passkey/start")
        self.assertEqual(response.status_code, 200)
        self.assertIn("challenge", response.json())

    def test_passkey_check_signs_in_after_code(self):
        self._code_accepted_for_passkey_user()
        with mock.patch.object(
            type(self.env[PASSKEY_MODEL]), "_verify_auth", return_value=2
        ):
            response = self._passkey_check()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "redirect": "/odoo"})
        self.assertEqual(self.session_uid(), self.passkey_user.id)

    def test_passkey_check_bad_signature_is_401_and_not_signed_in(self):
        self._code_accepted_for_passkey_user()
        with mock.patch.object(
            type(self.env[PASSKEY_MODEL]),
            "_verify_auth",
            side_effect=InvalidAuthenticationResponse("bad signature"),
        ):
            response = self._passkey_check()
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"], "passkey_invalid")
        self.assertIsNone(self.session_uid())

    def test_passkey_check_another_users_passkey_is_401(self):
        other = self._make_user("routes.other@example.com", mobile="06 98 76 54 33")
        self._make_passkey(other, identifier="someone-else")
        self._code_accepted_for_passkey_user()
        with mock.patch.object(
            type(self.env[PASSKEY_MODEL]), "_verify_auth", return_value=1
        ) as verify:
            response = self._passkey_check(identifier="someone-else")
        self.assertEqual(response.status_code, 401)
        verify.assert_not_called()
        self.assertIsNone(self.session_uid())

    def test_passkey_window_is_five_minutes(self):
        # The spec fixes the window. Pinned as a literal, not read from the constant.
        self.assertEqual(controller_main.PASSKEY_PENDING_SECONDS, 300)

    def test_passkey_check_inside_window_signs_in(self):
        self._code_accepted_for_passkey_user()
        later = controller_main._now() + 299
        with (
            mock.patch.object(controller_main, "_now", return_value=later),
            mock.patch.object(
                type(self.env[PASSKEY_MODEL]), "_verify_auth", return_value=2
            ),
        ):
            response = self._passkey_check()
        self.assertEqual(response.status_code, 200)

    def test_passkey_check_without_start_is_401_not_cooldown(self):
        # No challenge was issued, so the verifier refuses. It must not be a 429.
        self._code_accepted_for_passkey_user()
        response = self._passkey_check()
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"], "passkey_invalid")
        self.assertIsNone(self.session_uid())

    def test_passkey_check_after_expiry_is_401(self):
        self._code_accepted_for_passkey_user()
        later = controller_main._now() + 301
        with (
            mock.patch.object(controller_main, "_now", return_value=later),
            mock.patch.object(
                type(self.env[PASSKEY_MODEL]), "_verify_auth", return_value=1
            ),
        ):
            response = self._passkey_check()
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"], "passkey_expired")
        self.assertIsNone(self.session_uid())

    def test_passkey_pending_is_single_use(self):
        self._code_accepted_for_passkey_user()
        with mock.patch.object(
            type(self.env[PASSKEY_MODEL]), "_verify_auth", return_value=2
        ):
            self.assertEqual(self._passkey_check().status_code, 200)
            second = self._passkey_check()
        self.assertEqual(second.status_code, 401)
        self.assertEqual(second.json()["error"], "passkey_expired")

    def test_password_sign_in_ends_pending_passkey_step(self):
        # A password sign-in in the same browser session must not let the passkey
        # step switch the session to the user whose code was accepted earlier.
        self._code_accepted_for_passkey_user()
        self.user.sudo().password = PASSWORD
        self.post_form("/web/login", login=self.user.login, password=PASSWORD)
        self.assertEqual(self.session_uid(), self.user.id)
        with mock.patch.object(
            type(self.env[PASSKEY_MODEL]), "_verify_auth", return_value=2
        ) as verify:
            response = self._passkey_check()
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"], "passkey_expired")
        verify.assert_not_called()
        self.assertEqual(self.session_uid(), self.user.id)

    def test_cooldown_answers_passkey_number_like_any_other(self):
        # During a failed-login cooldown, a passkey number must answer as an
        # unknown or ordinary number does: 429 cooldown, not 401 invalid_code.
        self._passkey_user()
        self.request_code(PASSKEY_PHONE)
        self._run_cron_send()
        # Core logs each refused attempt at WARNING. assertLogs keeps those lines out
        # of the shared log, which the test gate reads for errors.
        with (
            self.assertLogs("odoo.addons.base.models.res_users", level="WARNING"),
            mock.patch.object(
                type(self.env["res.users"]), "_on_login_cooldown", return_value=True
            ),
        ):
            passkey = self.check_code(PASSKEY_PHONE, "123456")
            unknown = self.check_code(OTHER_PHONE, "123456")
        for response in (passkey, unknown):
            self.assertEqual(response.status_code, 429)
            self.assertEqual(response.json()["error"], "cooldown")

    def test_passkey_check_without_response_is_400(self):
        self._code_accepted_for_passkey_user()
        response = self.post_form("/web/login/twilio_verify/passkey/check")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "invalid_passkey")

    def test_request_no_sms_for_portal_user(self):
        portal = self._make_user(
            "routes.portal@example.com", mobile="06 11 22 33 44", portal=True
        )
        response = self.request_code(PORTAL_PHONE)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self._rows(portal), 0)
        self.post_mock.assert_not_called()

    def test_request_invalid_phone_400(self):
        response = self.request_code("0612345678")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "invalid_phone")

    def test_request_rate_limit_identical_for_unknown(self):
        for phone in (PHONE, OTHER_PHONE):
            with self.subTest(phone=phone):
                statuses = [self.request_code(phone).status_code for _ in range(4)]
                self.assertEqual(statuses, [200, 200, 200, 429])
        response = self.request_code(OTHER_PHONE)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.json()["error"], "rate_limited")
        self.assertEqual(response.headers.get("Retry-After"), "600")

    def test_ip_limit_429_not_padded(self):
        with (
            mock.patch.object(controller_main, "MIN_RESPONSE_SECONDS", 1.0),
            mock.patch("time.sleep") as sleep,
        ):
            for index in range(10):
                self.request_code(f"+3369800{index:04d}")
            sleep.reset_mock()
            response = self.request_code("+33698009999")
        self.assertEqual(response.status_code, 429)
        sleep.assert_not_called()

    def test_request_not_configured_503(self):
        with mock.patch.object(
            server_env_mixin, "serv_config", configparser.ConfigParser()
        ):
            response = self.request_code(PHONE)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"], "unavailable")

    def test_request_requires_csrf(self):
        # Odoo logs the rejected token at WARNING; the request itself is refused.
        with self.assertLogs("odoo.http", level="WARNING"):
            response = self.url_open(
                "/web/login/twilio_verify/request", data={"phone": PHONE}
            )
        self.assertEqual(response.status_code, 400)
        self.post_mock.assert_not_called()

    def test_check_wrong_code_401_identical_for_unknown(self):
        self._pending_challenge(self.user)
        self.post_mock.return_value = fake_response(200, {"status": "pending"})
        known = self.check_code(PHONE, "000000")
        unknown = self.check_code(OTHER_PHONE, "000000")
        self.assertEqual(known.status_code, 401)
        self.assertEqual(unknown.status_code, 401)
        self.assertEqual(known.json(), unknown.json())

    def test_check_success_signs_in(self):
        self.request_code(PHONE)
        self._run_cron_send()
        response = self.check_code(PHONE, "123456")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "redirect": "/odoo"})
        self.assertEqual(self.session_uid(), self.user.id)

    def test_check_mfa_partial_redirects_to_totp(self):
        self.request_code(PHONE)
        self._run_cron_send()
        with mock.patch.object(
            type(self.user), "_mfa_url", return_value="/web/login/totp"
        ):
            response = self.check_code(PHONE, "123456")
        self.assertEqual(
            response.json(), {"status": "ok", "redirect": "/web/login/totp"}
        )
        self.assertFalse(self.session_uid())

    def test_check_open_redirect_rejected(self):
        self.post_mock.return_value = fake_response(200, {"status": "approved"})
        for redirect in ("https://evil.example/", "/\\evil.example"):
            with self.subTest(redirect=redirect):
                self._pending_challenge(self.user)
                response = self.check_code(PHONE, "123456", redirect=redirect)
                self.assertEqual(response.json()["redirect"], "/odoo")

    def test_check_replay_after_success_401(self):
        self.request_code(PHONE)
        self._run_cron_send()
        self.assertEqual(self.check_code(PHONE, "123456").status_code, 200)
        self.assertEqual(self.check_code(PHONE, "123456").status_code, 401)

    def test_check_500_from_twilio_is_401(self):
        self._pending_challenge(self.user)
        self.post_mock.side_effect = requests.ConnectionError()
        response = self.check_code(PHONE, "123456")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"], "invalid_code")

    def test_check_three_wrong_then_401(self):
        self._pending_challenge(self.user)
        self.post_mock.return_value = fake_response(200, {"status": "pending"})
        statuses = [self.check_code(PHONE, "000000").status_code for _ in range(4)]
        self.assertEqual(statuses, [401, 401, 401, 401])
        # The per-code cap (3 Twilio checks, then none) is asserted on the unit level in
        # test_credentials.test_three_wrong_codes_then_refused_without_twilio. An HTTP
        # request rolls back its counter write in a test transaction, so the call count
        # cannot be read here. The spec leaves commit behaviour to a non-test database.

    def test_check_invalid_code_format_400(self):
        response = self.check_code(PHONE, "12345")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "invalid_code_format")
        self.post_mock.assert_not_called()

    def test_check_invalid_phone_400(self):
        response = self.check_code("0612345678", "123456")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "invalid_phone")

    def test_check_not_configured_503(self):
        with mock.patch.object(
            server_env_mixin, "serv_config", configparser.ConfigParser()
        ):
            response = self.check_code(PHONE, "123456")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"], "unavailable")

    def test_check_ip_limit_429(self):
        # Distinct numbers, so only the per-address limit (30 per window) can refuse.
        statuses = [
            self.check_code(f"+3369800{index:04d}", "000000").status_code
            for index in range(31)
        ]
        self.assertEqual(statuses[:30], [401] * 30)
        self.assertEqual(statuses[30], 429)
        self.post_mock.assert_not_called()

    def test_check_phone_limit_429(self):
        statuses = [self.check_code(PHONE, "000000").status_code for _ in range(11)]
        self.assertEqual(statuses[:10], [401] * 10)
        self.assertEqual(statuses[10], 429)
        self.assertEqual(
            self.check_code(PHONE, "000000").json()["error"], "rate_limited"
        )
