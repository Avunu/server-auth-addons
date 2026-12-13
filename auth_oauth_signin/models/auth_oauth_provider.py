# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

import logging
import time

from odoo import _, fields, models
from odoo.exceptions import UserError

try:
    from jose import jwt
except ImportError:  # pragma: no cover - auth_oidc depends on python-jose
    jwt = None

_logger = logging.getLogger(__name__)

APPLE_AUDIENCE = "https://appleid.apple.com"

# Apple accepts a client secret JWT for at most six months.
APPLE_CLIENT_SECRET_MAX_AGE = 60 * 60 * 24 * 180


def mint_apple_client_secret(team_id, key_id, client_id, private_key, now=None):
    """Return Apple's client secret: an ES256 JWT signed with the .p8 key.

    Apple issues no static secret. The JWT is what goes into the token
    exchange as HTTP Basic password, so it must be re-minted before it
    expires. See ``_cron_rotate_apple_client_secret``.
    """
    issued_at = int(time.time()) if now is None else now
    claims = {
        "iss": team_id,
        "iat": issued_at,
        "exp": issued_at + APPLE_CLIENT_SECRET_MAX_AGE,
        "aud": APPLE_AUDIENCE,
        "sub": client_id,
    }
    return jwt.encode(claims, private_key, algorithm="ES256", headers={"kid": key_id})


class AuthOauthProvider(models.Model):
    _name = "auth.oauth.provider"
    _inherit = ["auth.oauth.provider", "server.env.mixin"]

    apple_team_id = fields.Char(
        string="Apple Team ID",
        help="From the Apple Developer portal's Membership page.",
    )
    apple_key_id = fields.Char(
        string="Apple Key ID",
        help="The Key ID of the 'Sign in with Apple' key (.p8) in the "
        "Apple Developer portal.",
    )
    apple_private_key = fields.Text(
        help="The contents of the .p8 file. Read from the server environment "
        "(server_environment), never stored in the database.",
    )

    @property
    def _server_env_fields(self):
        base_fields = super()._server_env_fields
        # no_default_field: a value typed in the UI is dropped, not stored in the
        # database. The key comes only from the server environment.
        return {"apple_private_key": {"no_default_field": True}, **base_fields}

    def _mint_apple_client_secret(self):
        self.ensure_one()
        if jwt is None:
            raise UserError(
                _("python-jose is not installed; cannot mint an Apple client secret.")
            )
        return mint_apple_client_secret(
            self.apple_team_id,
            self.apple_key_id,
            self.client_id,
            self.apple_private_key,
        )

    def _cron_rotate_apple_client_secret(self):
        """Re-mint Apple's client secret. Scheduled every 30 days (data/ir_cron.xml).

        The private key comes from the server environment and cannot be searched on,
        so it is checked per record here. A provider without a key is skipped, and a
        failure on one provider does not stop the others.
        """
        # A provider without a Client ID would mint a secret with an empty sub, and
        # overwrite a working one, so it is left out here.
        providers = self.search(
            [
                ("apple_team_id", "!=", False),
                ("apple_key_id", "!=", False),
                ("client_id", "!=", False),
            ]
        )
        for provider in providers:
            if not provider.apple_private_key:
                continue
            try:
                provider.client_secret = provider._mint_apple_client_secret()
            except Exception:  # noqa: BLE001 - one provider must not stop the rest
                _logger.exception(
                    "Apple client secret not rotated for auth.oauth.provider %s (%s).",
                    provider.name,
                    provider.id,
                )
                continue
            _logger.info(
                "Rotated the Apple client secret of auth.oauth.provider %s (%s).",
                provider.name,
                provider.id,
            )
