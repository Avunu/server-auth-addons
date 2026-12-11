# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
from unittest import mock

from odoo.tests import tagged

from .common import PHONE, TwilioVerifyCase


@tagged("post_install", "-at_install")
class TestUserLookup(TwilioVerifyCase):
    def _lookup(self, phone):
        return self.env["res.users"]._twilio_verify_lookup(self.env, phone)

    def test_partner_mobile_normalised_to_stored_field(self):
        user = self._make_user("lookup.mobile@example.com", mobile="06 12 34 56 78")
        self.assertEqual(user.twilio_verify_phone, PHONE)

    def test_lookup_single_active_internal_user(self):
        user = self._make_user("lookup.single@example.com")
        self.assertEqual(self._lookup(PHONE), user)

    def test_lookup_ambiguous_returns_empty(self):
        self._make_user("lookup.first@example.com")
        self._make_user("lookup.second@example.com")
        self.assertFalse(self._lookup(PHONE))

    def test_lookup_refuses_when_archived_shares_number(self):
        self._make_user("lookup.active@example.com")
        self._make_user("lookup.archived@example.com", active=False)
        self.assertFalse(self._lookup(PHONE))

    def test_lookup_refuses_when_portal_shares_number(self):
        self._make_user("lookup.owner@example.com")
        self._make_user("lookup.portal@example.com", portal=True)
        self.assertFalse(self._lookup(PHONE))

    def test_lookup_empty_phone_returns_empty(self):
        with mock.patch.object(type(self.env["res.users"]), "search") as search:
            self.assertFalse(self._lookup(None))
            self.assertFalse(self._lookup(False))
        search.assert_not_called()

    def test_lookup_unknown_number(self):
        self._make_user("lookup.other@example.com", mobile="06 98 76 54 32")
        self.assertFalse(self._lookup(PHONE))
