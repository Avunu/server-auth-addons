# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
import hashlib
import hmac
import uuid
from datetime import datetime

from odoo.tests import tagged

from odoo.addons.auth_twilio_verify.controllers.main import client_key
from odoo.addons.auth_twilio_verify.models.auth_twilio_verify_rate_limit import (
    window_start,
)

from .common import PHONE, RATE_LIMIT_MODEL, TwilioVerifyCase


@tagged("post_install", "-at_install")
class TestRateLimit(TwilioVerifyCase):
    def setUp(self):
        super().setUp()
        self.model = self.env[RATE_LIMIT_MODEL].sudo()

    def _unique_key(self, scope="check_ip"):
        return self.model._hmac_key(scope, uuid.uuid4().hex)

    def _stored_count(self, key):
        self.env.cr.execute(
            "SELECT count FROM auth_twilio_verify_rate_limit WHERE key = %s", (key,)
        )
        return self.env.cr.fetchone()[0]

    def test_consume_denies_after_max(self):
        specs = [("check_ip", self._unique_key(), 3, 600)]
        results = [self.model._consume(specs) for _ in range(4)]
        self.assertEqual(results, [True, True, True, False])

    def test_consume_counts_even_when_denied(self):
        key = self._unique_key()
        specs = [("check_ip", key, 1, 600)]
        for _ in range(3):
            self.model._consume(specs)
        self.assertEqual(self._stored_count(key), 3)

    def test_consume_counts_every_bucket_after_a_denial(self):
        denied_key = self._unique_key()
        other_key = self._unique_key()
        specs = [("check_ip", denied_key, 0, 600), ("check_ip", other_key, 5, 600)]
        self.assertFalse(self.model._consume(specs))
        self.assertEqual(self._stored_count(other_key), 1)

    def test_buckets_are_per_window(self):
        earlier = datetime(2026, 1, 1, 0, 5)
        later = datetime(2026, 1, 1, 0, 15)
        self.assertEqual(window_start(earlier, 600), datetime(2026, 1, 1, 0, 0))
        self.assertEqual(window_start(later, 600), datetime(2026, 1, 1, 0, 10))
        self.assertNotEqual(window_start(earlier, 600), window_start(later, 600))

    def test_key_is_hmac_of_scope_and_value(self):
        key = self.model._hmac_key("check_phone", PHONE)
        secret = self.env["ir.config_parameter"].sudo().get_param("database.secret")
        expected = hmac.new(
            secret.encode(), f"check_phone|{PHONE}".encode(), hashlib.sha256
        ).hexdigest()
        self.assertEqual(key, expected)
        self.assertNotEqual(key, PHONE)
        self.assertNotEqual(key, PHONE.lstrip("+"))
        self.assertNotEqual(key, self.model._hmac_key("send_phone", PHONE))

    def test_specs_use_the_configured_limits(self):
        specs = self.model._specs("check_phone", PHONE)
        self.assertEqual(
            [(spec[2], spec[3]) for spec in specs], [(10, 600), (15, 86400)]
        )

    def test_ipv6_clients_share_a_slash_64_key(self):
        self.assertEqual(
            client_key("2001:db8:1:2::5"), client_key("2001:db8:1:2:ffff::9")
        )
        self.assertNotEqual(
            client_key("2001:db8:1:2::5"), client_key("2001:db8:1:3::5")
        )

    def test_ipv4_clients_keep_their_address(self):
        self.assertEqual(client_key("203.0.113.7"), "203.0.113.7")
        self.assertNotEqual(client_key("203.0.113.7"), client_key("203.0.113.8"))

    def test_ipv4_mapped_clients_keep_their_ipv4_key(self):
        self.assertEqual(client_key("::ffff:203.0.113.7"), "203.0.113.7")
        self.assertNotEqual(
            client_key("::ffff:203.0.113.7"), client_key("::ffff:203.0.113.8")
        )
