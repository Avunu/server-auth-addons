# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
import json
import logging

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessDenied
from odoo.modules.registry import Registry

from ..tools.phone import normalise_e164
from ..tools.twilio_verify import TwilioVerifyError, valid_ip

_logger = logging.getLogger(__name__)

TWILIO_VERIFY_TYPE = "twilio_verify"
# The second step for a passkey user, after the text-message code. The controller
# builds it from the uid that the code step left in the session. A client cannot
# name the uid itself.
PASSKEY_STEP_TYPE = "twilio_verify_passkey"
PASSKEY_MODEL = "auth.passkey.key"
SETTINGS_MODEL = "auth_twilio_verify.settings"
CHALLENGE_MODEL = "auth_twilio_verify.challenge"
SEND_CRON_XMLID = "auth_twilio_verify.ir_cron_twilio_verify_send"


def _parse_webauthn(raw):
    """Return the WebAuthn response as a dict, or deny when it is not one."""
    try:
        webauthn = json.loads(raw or "")
    except (TypeError, ValueError):
        raise AccessDenied() from None
    if not isinstance(webauthn, dict) or not isinstance(webauthn.get("id"), str):
        raise AccessDenied()
    return webauthn


class ResUsers(models.Model):
    _inherit = "res.users"

    twilio_verify_phone = fields.Char(
        compute="_compute_twilio_verify_phone",
        compute_sudo=True,
        store=True,
        index=True,
        readonly=True,
        copy=False,
        groups="base.group_system",
    )

    @api.depends("partner_id.mobile", "partner_id.country_id")
    def _compute_twilio_verify_phone(self):
        for user in self:
            partner = user.partner_id
            country = partner.country_id
            user.twilio_verify_phone = (
                normalise_e164(
                    partner.mobile,
                    country.code or None,
                    country.phone_code or None,
                )
                or False
            )

    @classmethod
    def _twilio_verify_lookup(cls, env, e164):
        """Return the one active internal user with this number, or an empty recordset.

        Archived and portal accounts count too, so a number shared with one of
        them matches nothing.
        """
        model = env[cls._name].sudo().with_context(active_test=False)
        if not e164:
            return model.browse()
        matches = model.search([("twilio_verify_phone", "=", e164)], limit=2)
        if len(matches) != 1 or not matches.active or matches.share:
            return model.browse()
        return matches

    @classmethod
    def _login(cls, db, credential, user_agent_env):
        kind = credential.get("type")
        if kind == TWILIO_VERIFY_TYPE:
            # The caller's login is never trusted: it is replaced by the matched one.
            with Registry(db).cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                user = cls._twilio_verify_lookup(env, credential.get("phone"))
                credential["login"] = user.login if user else ""
        elif kind == PASSKEY_STEP_TYPE:
            # The login comes from the uid that the code step left in the session.
            with Registry(db).cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                user = env[cls._name].browse(credential.get("pending_uid")).exists()
                credential["login"] = user.login if user else ""
        return super()._login(db, credential, user_agent_env=user_agent_env)

    def _check_credentials(self, credential, user_agent_env):
        kind = credential.get("type")
        if kind not in (TWILIO_VERIFY_TYPE, PASSKEY_STEP_TYPE):
            return super()._check_credentials(credential, user_agent_env)
        # auth_oauth_multi_token reads env["interactive"] without a default in
        # its AccessDenied handler, so a missing key must be filled in before
        # either guard refuses. The missing key is refused as non-interactive.
        if user_agent_env is not None:
            user_agent_env.setdefault("interactive", False)
        if kind == PASSKEY_STEP_TYPE:
            return self._twilio_verify_passkey_check(credential, user_agent_env)
        # A text-message code alone never signs in a passkey user. The controller
        # runs the passkey step after the code, and that step is the only way in.
        if self._twilio_verify_has_passkey():
            raise AccessDenied()
        self._twilio_verify_code_ok(credential, user_agent_env)
        return {"uid": self.id, "auth_method": TWILIO_VERIFY_TYPE, "mfa": "default"}

    def _twilio_verify_code_ok(self, credential, user_agent_env):
        """Check the text-message code; raise AccessDenied unless Twilio approves."""
        self._twilio_verify_guard(credential, user_agent_env)
        challenge_id, twilio_sid = self._twilio_verify_claim()
        status = self._twilio_verify_call(twilio_sid, credential.get("code"))
        self._twilio_verify_apply(challenge_id, status)

    def _twilio_verify_guard(self, credential, user_agent_env):
        if not (user_agent_env or {}).get("interactive"):
            raise AccessDenied()
        user = self.sudo()
        phone = credential.get("phone")
        if not phone or phone != user.twilio_verify_phone:
            raise AccessDenied()

    def _twilio_verify_claim(self):
        claim = self.env[CHALLENGE_MODEL]._claim_check(self.id)
        if not claim:
            raise AccessDenied()
        return claim

    def _twilio_verify_call(self, twilio_sid, code):
        client = self.env[SETTINGS_MODEL]._get_singleton()._twilio_client()
        if client is None:
            raise AccessDenied()
        try:
            return client.check_verification(verification_sid=twilio_sid, code=code)
        except TwilioVerifyError:
            raise AccessDenied() from None

    def _twilio_verify_apply(self, challenge_id, status):
        challenge = self.env[CHALLENGE_MODEL]
        if status == "approved":
            challenge._finish(challenge_id, "approved")
            return
        if status in ("max_attempts", "terminal"):
            challenge._finish(challenge_id, "failed")
        # not_found, pending and unknown change no state.
        raise AccessDenied()

    def _twilio_verify_has_passkey(self):
        self.ensure_one()
        passkeys = (
            self.env[PASSKEY_MODEL].sudo().search_count([("create_uid", "=", self.id)])
        )
        return bool(passkeys)

    def _twilio_verify_passkey_check(self, credential, user_agent_env):
        """Verify the passkey step: a passkey of the user whose code was accepted."""
        self.ensure_one()
        if not (user_agent_env or {}).get("interactive"):
            raise AccessDenied()
        if credential.get("pending_uid") != self.id:
            raise AccessDenied()
        webauthn = _parse_webauthn(credential.get("webauthn_response"))
        passkeys = self.env[PASSKEY_MODEL].sudo()
        passkey = passkeys.search(
            [
                ("create_uid", "=", self.id),
                ("credential_identifier", "=", webauthn["id"]),
            ],
            limit=1,
        )
        if not passkey:
            raise AccessDenied()
        try:
            new_sign_count = passkeys._verify_auth(
                webauthn, passkey.public_key, passkey.sign_count
            )
        except Exception:  # noqa: BLE001 - any failure to verify is a refusal
            # Covers a missing challenge, a malformed authenticatorData and any other
            # verifier error. Each becomes a plain refusal, so none reaches the
            # client as a 500 or as a cooldown. The log has no account identifiers.
            _logger.info("Passkey response refused in the text-message sign-in.")
            raise AccessDenied() from None
        passkey.sign_count = new_sign_count
        # mfa "default": a second factor set up with auth_totp still applies.
        return {"uid": self.id, "auth_method": PASSKEY_STEP_TYPE, "mfa": "default"}

    def _twilio_verify_queue(self, remote_ip):
        self.ensure_one()
        user = self.sudo()
        device_ip = remote_ip if valid_ip(remote_ip) else False
        user.env[CHALLENGE_MODEL]._queue(user, device_ip)
        user.env.ref(SEND_CRON_XMLID).sudo()._trigger()
