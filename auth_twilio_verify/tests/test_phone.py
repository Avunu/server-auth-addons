# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
from unittest import mock

from odoo.tests import TransactionCase, tagged

from odoo.addons.auth_twilio_verify.tools import phone
from odoo.addons.auth_twilio_verify.tools.phone import normalise_e164


def _passthrough(number, *args, **kwargs):
    return number


@tagged("post_install", "-at_install")
class TestPhone(TransactionCase):
    def test_normalise_accepts_spaced_e164(self):
        self.assertEqual(
            normalise_e164("+33 6 12 34 56 78", None, None, require_plus=True),
            "+33612345678",
        )

    def test_normalise_rejects_missing_plus(self):
        self.assertIsNone(normalise_e164("0612345678", "FR", "33", require_plus=True))

    def test_normalise_rejects_letters_and_length(self):
        self.assertIsNone(normalise_e164("+33ABC45678", None, None, require_plus=True))
        self.assertIsNone(normalise_e164("+1", None, None, require_plus=True))
        self.assertIsNone(normalise_e164("+" + "1" * 24, None, None, require_plus=True))

    def test_normalise_uses_e164_format(self):
        with mock.patch.object(
            phone, "phone_format", return_value="+33612345678"
        ) as formatter:
            result = normalise_e164("06 12 34 56 78", "FR", "33")
        self.assertEqual(result, "+33612345678")
        self.assertEqual(formatter.call_args.kwargs["force_format"], "E164")
        self.assertFalse(formatter.call_args.kwargs["raise_exception"])

    def test_normalise_without_phonenumbers(self):
        with mock.patch.object(phone, "phone_format", _passthrough):
            self.assertEqual(normalise_e164("+33612345678", None, None), "+33612345678")
            self.assertIsNone(normalise_e164("+33 6 12 34 56 78", None, None))
