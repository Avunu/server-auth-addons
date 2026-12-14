# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
import configparser
from unittest import mock

from odoo.tests import TransactionCase, tagged

from odoo.addons.server_environment.models import server_env_mixin

PROVIDER_MODEL = "auth.oauth.provider"
PROVIDER_LOGGER = "odoo.addons.auth_oauth_signin.models.auth_oauth_provider"


@tagged("post_install", "-at_install")
class TestAppleClientSecretRotation(TransactionCase):
    def _apple_provider(self, name="Apple (test)"):
        google = self.env.ref("auth_oauth.provider_google")
        return google.copy(
            {
                "name": name,
                "client_id": "com.example.signin",
                "apple_team_id": "TEAMID1234",
                "apple_key_id": "KEYID12345",
            }
        )

    def _server_env_keys(self, keys):
        """Put the .p8 contents in the server environment, as production does."""
        config = configparser.ConfigParser()
        config.read_dict(
            {
                f"auth_oauth_provider.{name}": {"apple_private_key": key}
                for name, key in keys.items()
            }
        )
        return mock.patch.object(server_env_mixin, "serv_config", config)

    def test_cron_skips_provider_without_private_key(self):
        # The test environment has no .p8 key, so the cron must not try to mint.
        provider = self._apple_provider()
        self.assertFalse(provider.apple_private_key)
        with mock.patch.object(type(provider), "_mint_apple_client_secret") as mint:
            self.env[PROVIDER_MODEL]._cron_rotate_apple_client_secret()
        mint.assert_not_called()

    def test_cron_keeps_rotating_after_one_provider_fails(self):
        # A provider whose key cannot be used must not stop the others from rotating.
        failing = self._apple_provider("Apple A")
        working = self._apple_provider("Apple B")

        def fake_mint(provider):
            if provider.name == "Apple A":
                raise ValueError("bad key")
            return "minted-secret"

        with (
            self._server_env_keys({"Apple A": "key-a", "Apple B": "key-b"}),
            mock.patch.object(
                type(self.env[PROVIDER_MODEL]),
                "_mint_apple_client_secret",
                fake_mint,
            ),
            # The cron logs the failure at ERROR. The test checks for that line
            # here, so it stays out of the shared log the test gate reads.
            self.assertLogs(PROVIDER_LOGGER, level="ERROR"),
        ):
            self.env[PROVIDER_MODEL]._cron_rotate_apple_client_secret()
        self.assertEqual(working.client_secret, "minted-secret")
        self.assertNotEqual(failing.client_secret, "minted-secret")

    def test_private_key_has_no_database_default_field(self):
        # A value written in the UI must not be stored in the database.
        self.assertNotIn(
            "x_apple_private_key_env_default", self.env[PROVIDER_MODEL]._fields
        )
