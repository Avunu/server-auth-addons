# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import TwilioVerifyCase


@tagged("post_install", "-at_install")
class TestPartnerMobile(TwilioVerifyCase):
    """The sign-in number is the partner mobile, so only an administrator may set it."""

    def setUp(self):
        super().setUp()
        self.user = self._make_user("mobile.user@example.com")
        self.colleague = self._make_user(
            "mobile.colleague@example.com", mobile="06 98 76 54 32"
        )

    def test_internal_user_cannot_change_another_mobile(self):
        partner = self.user.partner_id
        with self.assertRaises(AccessError):
            partner.with_user(self.colleague).write({"mobile": "06 11 22 33 44"})
        self.assertEqual(partner.sudo().mobile, "06 12 34 56 78")

    def test_administrator_can_change_mobile(self):
        admin = self.env.ref("base.user_admin")
        partner = self.user.partner_id
        partner.with_user(admin).write({"mobile": "06 11 22 33 44"})
        self.assertEqual(partner.sudo().mobile, "06 11 22 33 44")
