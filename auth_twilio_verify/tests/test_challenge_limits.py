# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
from odoo.tests import tagged

from .common import CHALLENGE_MODEL, TwilioVerifyCase


@tagged("post_install", "-at_install")
class TestChallengeLimits(TwilioVerifyCase):
    def setUp(self):
        super().setUp()
        self.user = self._make_user("limits.user@example.com")
        self.model = self.env[CHALLENGE_MODEL].sudo()

    def test_queue_supersedes_pending_and_queued(self):
        pending = self._pending_challenge(self.user)
        first = self.model._queue(self.user, False)
        second = self.model._queue(self.user, "203.0.113.7")
        self.assertEqual(self._state_of(pending)[0], "superseded")
        self.assertEqual(self._state_of(first)[0], "superseded")
        self.assertEqual(self._state_of(second)[0], "queued")

    def test_queue_clears_device_ip_of_superseded_row(self):
        first = self.model._queue(self.user, "203.0.113.7")
        self.model._queue(self.user, "203.0.113.8")
        self.assertEqual(self._state_of(first)[0], "superseded")
        self.env.cr.execute(
            "SELECT device_ip FROM auth_twilio_verify_challenge WHERE id = %s",
            (first.id,),
        )
        self.assertIsNone(self.env.cr.fetchone()[0])

    def test_finish_only_from_pending(self):
        challenge = self._pending_challenge(self.user)
        self.model._finish(challenge.id, "approved")
        self.model._finish(challenge.id, "failed")
        self.assertEqual(self._state_of(challenge)[0], "approved")

    def test_finish_rejects_other_states(self):
        challenge = self._pending_challenge(self.user)
        with self.assertRaises(ValueError):
            self.model._finish(challenge.id, "pending")

    def test_cron_purge_removes_old_rows(self):
        old = self._pending_challenge(self.user)
        recent = self._pending_challenge(self.user)
        self.env.cr.execute(
            "UPDATE auth_twilio_verify_challenge "
            "SET create_date = now() - interval '3 days' WHERE id = %s",
            (old.id,),
        )
        self.env.cr.execute(
            "INSERT INTO auth_twilio_verify_rate_limit "
            "(scope, key, bucket_start, count, create_date) "
            "VALUES ('check_ip', 'old-bucket', now() - interval '3 days', 1, now())"
        )
        self.model._cron_purge()
        self.env.cr.execute(
            "SELECT count(*) FROM auth_twilio_verify_challenge WHERE id = %s",
            (old.id,),
        )
        self.assertEqual(self.env.cr.fetchone()[0], 0)
        self.env.cr.execute(
            "SELECT count(*) FROM auth_twilio_verify_challenge WHERE id = %s",
            (recent.id,),
        )
        self.assertEqual(self.env.cr.fetchone()[0], 1)
        self.env.cr.execute(
            "SELECT count(*) FROM auth_twilio_verify_rate_limit "
            "WHERE key = 'old-bucket'"
        )
        self.assertEqual(self.env.cr.fetchone()[0], 0)
