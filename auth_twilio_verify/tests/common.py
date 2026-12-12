# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
import configparser
import re
import uuid
from contextlib import contextmanager
from datetime import timedelta
from unittest import mock

from odoo import fields
from odoo.tests import HttpCase, TransactionCase

from odoo.addons.server_environment.models import server_env_mixin

from ..controllers import main as controller_main

ACCOUNT_SID = "AC" + "a" * 32
SERVICE_SID = "VA" + "b" * 32
TEMPLATE_SID = "HJ" + "c" * 32
VERIFICATION_SID = "VE" + "d" * 32
TOKEN = "test-token"
SERVER_ENV_CONFIG = f"[auth_twilio_verify_settings]\nauth_token={TOKEN}\n"
PHONE = "+33612345678"
MOBILE = "06 12 34 56 78"
TWILIO_POST = "odoo.addons.auth_twilio_verify.tools.twilio_verify.requests.post"
LIVE_CALL_ERROR = "live Twilio call"
SETTINGS_MODEL = "auth_twilio_verify.settings"
CHALLENGE_MODEL = "auth_twilio_verify.challenge"
RATE_LIMIT_MODEL = "auth_twilio_verify.rate_limit"
PASSKEY_MODEL = "auth.passkey.key"
PASSKEY_PUBLIC_KEY = "cHVibGljLWtleS1mb3ItdGVzdHM"


def token_config(token=TOKEN):
    """A server environment parser that holds only the Auth Token."""
    parser = configparser.ConfigParser()
    parser.read_string(f"[auth_twilio_verify_settings]\nauth_token = {token}\n")
    return parser


def fake_response(status_code, body=None):
    response = mock.Mock(status_code=status_code)
    if body is None:
        response.json.side_effect = ValueError("no JSON body")
    else:
        response.json.return_value = body
    return response


class TwilioVerifyMixin:
    """Shared setup for every test in this addon.

    Live Twilio calls fail the test. The response padding is off. The settings
    carry an account and a service, and the Auth Token comes from the server
    environment parser.
    """

    def setUp(self):
        super().setUp()
        self._start_patch(
            mock.patch("requests.post", side_effect=AssertionError(LIVE_CALL_ERROR))
        )
        self._start_patch(
            mock.patch("requests.request", side_effect=AssertionError(LIVE_CALL_ERROR))
        )
        self._start_patch(mock.patch.object(controller_main, "MIN_RESPONSE_SECONDS", 0))
        self._start_patch(
            mock.patch.object(server_env_mixin, "serv_config", token_config())
        )
        self.settings = self.env[SETTINGS_MODEL]._get_singleton()
        self.settings.write(
            {"account_sid": ACCOUNT_SID, "verify_service_sid": SERVICE_SID}
        )
        # Core Odoo counts failed logins per address in process memory, and that count
        # is not rolled back between tests, so one test's failures would put the next
        # one on cooldown. 0 is the documented switch for that cooldown. These tests
        # exercise the module's own limits, which stay on.
        self.env["ir.config_parameter"].sudo().set_param(
            "base.login_cooldown_after", "0"
        )

    def _start_patch(self, patcher):
        started = patcher.start()
        self.addCleanup(patcher.stop)
        return started

    def twilio_post(self, **kwargs):
        """Patch the one place the module calls Twilio. Returns the mock."""
        return self._start_patch(mock.patch(TWILIO_POST, **kwargs))

    def _make_user(self, login, mobile=MOBILE, portal=False, active=True):
        group = "base.group_portal" if portal else "base.group_user"
        # auth_signup would mail a reset link, which an archived user cannot get.
        return (
            self.env["res.users"]
            .with_context(no_reset_password=True)
            .create(
                {
                    "name": login,
                    "login": login,
                    "email": login,
                    "mobile": mobile,
                    "country_id": self.env.ref("base.fr").id,
                    "groups_id": [(6, 0, [self.env.ref(group).id])],
                    "active": active,
                }
            )
        )

    def _pending_challenge(self, user, checks=0, expires_in=600, sid=VERIFICATION_SID):
        return (
            self.env[CHALLENGE_MODEL]
            .sudo()
            .create(
                {
                    "user_id": user.id,
                    "state": "pending",
                    "twilio_sid": sid,
                    "expires_at": fields.Datetime.now() + timedelta(seconds=expires_in),
                    "checks_count": checks,
                }
            )
        )

    def _make_passkey(self, user, identifier=None, sign_count=0):
        """Create a passkey owned by ``user``.

        The ORM only sets ``create_uid`` to the creating user, so the owner is written
        with SQL, as core's own tests do.
        """
        identifier = identifier or uuid.uuid4().hex
        key = (
            self.env[PASSKEY_MODEL]
            .sudo()
            .create({"name": "Test key", "credential_identifier": identifier})
        )
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE auth_passkey_key SET create_uid = %s, public_key = %s, "
            "sign_count = %s WHERE id = %s",
            (user.id, PASSKEY_PUBLIC_KEY, sign_count, key.id),
        )
        self.env.invalidate_all()
        return key

    def _state_of(self, challenge):
        """Read the state through SQL so a raw-SQL write is always visible."""
        # ORM writes are cached until flushed, and raw SQL cannot see them.
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT state, checks_count FROM auth_twilio_verify_challenge "
            "WHERE id = %s",
            (challenge.id,),
        )
        return self.env.cr.fetchone()


class TwilioVerifyCase(TwilioVerifyMixin, TransactionCase):
    """Unit tests: the counter and claim writes run on the test cursor.

    Commit survival cannot be proven in a test transaction, so these writes are
    routed to the test cursor. A manual check covers commit survival (O35).
    """

    def setUp(self):
        super().setUp()
        test_cr = self.env.cr

        @contextmanager
        def same_cursor(dbname):
            # Rows created through the ORM are visible to the raw SQL only once
            # flushed; a separate cursor would see them only once committed.
            self.env.flush_all()
            yield test_cr

        for model_name in (CHALLENGE_MODEL, RATE_LIMIT_MODEL):
            self._start_patch(
                mock.patch.object(
                    type(self.env[model_name]),
                    "_dedicated_cursor",
                    staticmethod(same_cursor),
                )
            )


class TwilioVerifyHttpCase(TwilioVerifyMixin, HttpCase):
    """HTTP tests: the module uses its own cursors, as in production."""

    def csrf_token(self):
        response = self.url_open("/web/login")
        match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
        return match.group(1)

    def post_form(self, path, **fields_):
        fields_.setdefault("csrf_token", self.csrf_token())
        return self.url_open(path, data=fields_)

    def request_code(self, phone, **extra):
        return self.post_form("/web/login/twilio_verify/request", phone=phone, **extra)

    def check_code(self, phone, code, **extra):
        return self.post_form(
            "/web/login/twilio_verify/check", phone=phone, code=code, **extra
        )
