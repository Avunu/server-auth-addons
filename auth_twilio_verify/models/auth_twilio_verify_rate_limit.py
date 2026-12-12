# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
import hashlib
import hmac
from contextlib import contextmanager
from datetime import datetime, timezone

from odoo import api, fields, models
from odoo.modules.registry import Registry

# (max count, window in seconds) for each scope.
LIMITS = {
    "send_ip": ((10, 600), (50, 86400)),
    "send_phone": ((3, 600), (5, 86400)),
    "send_global": ((300, 3600),),
    "check_ip": ((30, 600),),
    "check_phone": ((10, 600), (15, 86400)),
}
GLOBAL_VALUE = "global"

INCREMENT_SQL = """
    INSERT INTO auth_twilio_verify_rate_limit
        (scope, key, bucket_start, count, create_date)
    VALUES (%s, %s, %s, 1, %s)
    ON CONFLICT (scope, key, bucket_start)
    DO UPDATE SET count = auth_twilio_verify_rate_limit.count + 1
    RETURNING count
"""


def window_start(now, window):
    """Start of the fixed UTC window of ``window`` seconds that contains ``now``."""
    seconds = int(now.replace(tzinfo=timezone.utc).timestamp())
    start = seconds - seconds % window
    return datetime.fromtimestamp(start, tz=timezone.utc).replace(tzinfo=None)


class AuthTwilioVerifyRateLimit(models.Model):
    _name = "auth_twilio_verify.rate_limit"
    _description = "Text-message sign-in rate-limit bucket"
    _sql_constraints = (
        (
            "scope_key_bucket_unique",
            "unique(scope, key, bucket_start)",
            "Each rate-limit bucket must be unique.",
        ),
    )

    scope = fields.Selection(
        [
            ("send_ip", "Send by IP"),
            ("send_phone", "Send by number"),
            ("send_global", "Send, all numbers"),
            ("check_ip", "Check by IP"),
            ("check_phone", "Check by number"),
        ],
        required=True,
    )
    key = fields.Char(required=True)
    bucket_start = fields.Datetime(required=True)
    count = fields.Integer(required=True, default=0)

    @classmethod
    @contextmanager
    def _dedicated_cursor(cls, dbname):
        """Cursor for counter writes that must survive an AccessDenied rollback."""
        # Leaving the ``with`` block commits when no exception was raised.
        with Registry(dbname).cursor() as cr:
            yield cr

    @api.model
    def _hmac_key(self, scope, value):
        """Keyed hash of the scope and value, so raw numbers are not stored here.

        The key is database.secret, which lives in the same database. This is a
        casual-read control only, not a privacy control.
        """
        secret = (
            self.env["ir.config_parameter"].sudo().get_param("database.secret") or ""
        )
        message = f"{scope}|{value}".encode()
        return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()

    @api.model
    def _specs(self, scope, value):
        key = self._hmac_key(scope, value)
        return [(scope, key, limit, window) for limit, window in LIMITS[scope]]

    @api.model
    def _consume(self, specs):
        """Count every named bucket and return True only if none is over its limit.

        Each bucket is counted even after an earlier denial in the same call.
        """
        now = fields.Datetime.now()
        allowed = True
        with self._dedicated_cursor(self.env.cr.dbname) as cr:
            for scope, key, limit, window in specs:
                cr.execute(INCREMENT_SQL, (scope, key, window_start(now, window), now))
                count = cr.fetchone()[0]
                allowed = allowed and count <= limit
        return allowed
