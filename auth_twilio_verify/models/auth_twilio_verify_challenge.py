# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
import logging
from contextlib import contextmanager
from datetime import timedelta

from odoo import api, fields, models
from odoo.modules.registry import Registry

from ..tools.twilio_verify import TwilioVerifyError

_logger = logging.getLogger(__name__)

CODE_TTL_SECONDS = 600
MAX_CHECKS_PER_CODE = 3
SEND_BATCH = 50
PURGE_AGE = timedelta(days=2)

# The subquery only selects the row. The outer predicates are rechecked after a row
# lock wait, which the subquery is not, so a code superseded or expired meanwhile
# cannot be claimed.
CLAIM_SQL = """
    UPDATE auth_twilio_verify_challenge
    SET checks_count = checks_count + 1
    WHERE id = (
        SELECT id FROM auth_twilio_verify_challenge
        WHERE user_id = %s
          AND state = 'pending'
          AND expires_at > %s
          AND twilio_sid IS NOT NULL
        ORDER BY create_date DESC, id DESC
        LIMIT 1
    )
      AND checks_count < %s
      AND state = 'pending'
      AND expires_at > %s
      AND twilio_sid IS NOT NULL
    RETURNING id, twilio_sid
"""


class AuthTwilioVerifyChallenge(models.Model):
    _name = "auth_twilio_verify.challenge"
    _description = "Text-message sign-in code"

    user_id = fields.Many2one(
        "res.users", required=True, ondelete="cascade", index=True
    )
    twilio_sid = fields.Char(readonly=True, copy=False)
    state = fields.Selection(
        [
            ("queued", "Queued"),
            ("sending", "Sending"),
            ("pending", "Pending"),
            ("approved", "Approved"),
            ("failed", "Failed"),
            ("superseded", "Superseded"),
        ],
        default="queued",
        required=True,
        index=True,
        readonly=True,
    )
    checks_count = fields.Integer(default=0, readonly=True)
    expires_at = fields.Datetime(readonly=True)
    # Personal data: cleared once the send is attempted and purged by the cron.
    device_ip = fields.Char(readonly=True, copy=False)

    @classmethod
    @contextmanager
    def _dedicated_cursor(cls, dbname):
        """Cursor for writes that must survive an AccessDenied rollback."""
        # Leaving the ``with`` block commits when no exception was raised.
        with Registry(dbname).cursor() as cr:
            yield cr

    @api.model
    def _queue(self, user, device_ip):
        # Lock the user's row so that a concurrent request waits here, then sees this
        # request's row. Otherwise both rows survive and the first code is refused.
        self.env.cr.execute(
            "SELECT id FROM res_users WHERE id = %s FOR UPDATE", (user.id,)
        )
        challenges = self.sudo()
        open_rows = challenges.search(
            [("user_id", "=", user.id), ("state", "in", ("queued", "pending"))]
        )
        open_rows.write({"state": "superseded", "device_ip": False})
        return challenges.create({"user_id": user.id, "device_ip": device_ip or False})

    @api.model
    def _claim_check(self, user_id):
        """Count one check against the newest pending code.

        Returns (challenge_id, twilio_sid), or None when no code can be checked.
        """
        now = fields.Datetime.now()
        with self._dedicated_cursor(self.env.cr.dbname) as cr:
            cr.execute(CLAIM_SQL, (user_id, now, MAX_CHECKS_PER_CODE, now))
            return cr.fetchone()

    @api.model
    def _finish(self, challenge_id, state):
        if state not in ("approved", "failed"):
            raise ValueError(f"Unsupported final state: {state}")
        with self._dedicated_cursor(self.env.cr.dbname) as cr:
            cr.execute(
                "UPDATE auth_twilio_verify_challenge SET state = %s "
                "WHERE id = %s AND state = 'pending'",
                (state, challenge_id),
            )

    @api.model
    def _cron_send(self):
        queued_ids = (
            self.sudo()
            .search(
                [("state", "=", "queued")], order="create_date, id", limit=SEND_BATCH
            )
            .ids
        )
        if not queued_ids:
            return
        settings = self.env["auth_twilio_verify.settings"]._get_singleton()
        client = settings._twilio_client()
        for challenge_id in queued_ids:
            self._send_one(challenge_id, settings, client)

    def _send_one(self, challenge_id, settings, client):
        claimed = self._claim_send(challenge_id)
        if claimed is None:
            return
        try:
            with self.env.cr.savepoint():
                self._deliver(challenge_id, settings, client, claimed[0])
        except Exception as error:  # noqa: BLE001 - one row must not stop the batch
            # Never log the phone number, the code or a SID; the class name is enough.
            _logger.warning(
                "Text-message sign-in code could not be sent (%s)",
                type(error).__name__,
            )
            self._set_send_state(challenge_id, "failed")

    def _deliver(self, challenge_id, settings, client, device_ip):
        user = self.sudo().browse(challenge_id).user_id
        if client is None or not self._still_eligible(user):
            self._set_send_state(challenge_id, "failed")
            return
        try:
            sid = client.create_verification(
                to=user.twilio_verify_phone,
                channel="sms",
                device_ip=device_ip or None,
                template_sid=settings.template_sid or None,
            )
        except TwilioVerifyError as error:
            _logger.warning(
                "Text-message sign-in code was not sent (HTTP %s, Twilio code %s)",
                error.status,
                error.code,
            )
            self._set_send_state(challenge_id, "failed")
            return
        self._mark_pending(challenge_id, user.id, sid)

    def _still_eligible(self, user):
        """Re-check the unique, active, non-passkey match before the Twilio call."""
        phone = user.twilio_verify_phone
        if not phone:
            return False
        match = self.env["res.users"]._twilio_verify_lookup(self.env, phone)
        return bool(match) and match.id == user.id and not user._twilio_verify_blocked()

    def _claim_send(self, challenge_id):
        with self._dedicated_cursor(self.env.cr.dbname) as cr:
            cr.execute(
                "UPDATE auth_twilio_verify_challenge SET state = 'sending' "
                "WHERE id = %s AND state = 'queued' RETURNING device_ip",
                (challenge_id,),
            )
            return cr.fetchone()

    def _set_send_state(self, challenge_id, state):
        with self._dedicated_cursor(self.env.cr.dbname) as cr:
            cr.execute(
                "UPDATE auth_twilio_verify_challenge "
                "SET state = %s, device_ip = NULL "
                "WHERE id = %s AND state = 'sending'",
                (state, challenge_id),
            )

    def _mark_pending(self, challenge_id, user_id, sid):
        expires_at = fields.Datetime.now() + timedelta(seconds=CODE_TTL_SECONDS)
        with self._dedicated_cursor(self.env.cr.dbname) as cr:
            cr.execute(
                "UPDATE auth_twilio_verify_challenge "
                "SET state = 'pending', twilio_sid = %s, expires_at = %s, "
                "device_ip = NULL "
                "WHERE id = %s AND state = 'sending'",
                (sid, expires_at, challenge_id),
            )
            cr.execute(
                "UPDATE auth_twilio_verify_challenge SET state = 'superseded' "
                "WHERE user_id = %s AND state = 'pending' AND id <> %s",
                (user_id, challenge_id),
            )

    @api.model
    def _cron_purge(self):
        # One bulk delete per table. Loading every expired row through the ORM can
        # exhaust memory when a client has made many distinct keys.
        cutoff = fields.Datetime.now() - PURGE_AGE
        self.env.cr.execute(
            "DELETE FROM auth_twilio_verify_challenge WHERE create_date < %s",
            (cutoff,),
        )
        self.env.cr.execute(
            "DELETE FROM auth_twilio_verify_rate_limit WHERE bucket_start < %s",
            (cutoff,),
        )
