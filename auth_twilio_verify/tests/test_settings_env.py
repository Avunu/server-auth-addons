# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
from odoo.exceptions import ValidationError
from odoo.tests import tagged

from odoo.addons.server_environment.tests.common import ServerEnvironmentCase

from .common import ACCOUNT_SID, SERVER_ENV_CONFIG, SETTINGS_MODEL, TEMPLATE_SID, TOKEN


@tagged("post_install", "-at_install")
class TestSettingsEnv(ServerEnvironmentCase):
    def test_token_from_server_env(self):
        with self.load_config(public=SERVER_ENV_CONFIG):
            settings = self.env[SETTINGS_MODEL]._get_singleton()
            self.assertEqual(settings.auth_token, TOKEN)
            self.assertTrue(settings.has_auth_token)

    def test_token_not_in_database(self):
        with self.load_config(public=SERVER_ENV_CONFIG):
            settings = self.env[SETTINGS_MODEL]._get_singleton()
            self.assertEqual(settings.auth_token, TOKEN)
        self.env.cr.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'auth_twilio_verify_settings'"
        )
        columns = {row[0] for row in self.env.cr.fetchall()}
        self.assertNotIn("x_auth_token_env_default", columns)
        self.env.cr.execute("SELECT * FROM auth_twilio_verify_settings")
        for row in self.env.cr.fetchall():
            self.assertNotIn(TOKEN, str(row))
        self.env.cr.execute(
            "SELECT count(*) FROM ir_config_parameter WHERE value LIKE %s",
            (f"%{TOKEN}%",),
        )
        self.assertEqual(self.env.cr.fetchone()[0], 0)

    def test_sid_constraints(self):
        settings = self.env[SETTINGS_MODEL]._get_singleton()
        bad_values = [
            {"account_sid": "AC123"},
            {"verify_service_sid": "XX" + "a" * 32},
            {"template_sid": "HJ" + "g" * 32, "origin_host": "erp.example.com"},
            {"template_sid": TEMPLATE_SID},
        ]
        for values in bad_values:
            with (
                self.subTest(values=values),
                self.assertRaises(ValidationError),
                self.env.cr.savepoint(),
            ):
                settings.write(values)
        settings.write(
            {
                "account_sid": ACCOUNT_SID,
                "template_sid": TEMPLATE_SID,
                "origin_host": "erp.example.com",
            }
        )
