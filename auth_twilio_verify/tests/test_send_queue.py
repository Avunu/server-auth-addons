# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
from unittest import mock

from odoo import fields
from odoo.tests import tagged

from odoo.addons.auth_twilio_verify.models.auth_twilio_verify_rate_limit import (
    window_start,
)

from .common import (
    CHALLENGE_MODEL,
    PHONE,
    RATE_LIMIT_MODEL,
    VERIFICATION_SID,
    TwilioVerifyCase,
    TwilioVerifyHttpCase,
    fake_response,
)

LOGGER = "odoo.addons.auth_twilio_verify.models.auth_twilio_verify_challenge"
CONTROLLER_LOGGER = "odoo.addons.auth_twilio_verify.controllers.main"


@tagged("post_install", "-at_install")
class TestSendQueue(TwilioVerifyCase):
    def setUp(self):
        super().setUp()
        self.user = self._make_user("queue.user@example.com")
        self.model = self.env[CHALLENGE_MODEL].sudo()
        self.post = self.twilio_post(
            return_value=fake_response(201, {"sid": VERIFICATION_SID})
        )

    def _queue(self, user=None):
        return self.model._queue(user or self.user, "203.0.113.7")

    def test_cron_sends_only_queued_rows(self):
        queued = self._queue()
        other = self._make_user("queue.other@example.com", mobile="06 98 76 54 32")
        pending = self._pending_challenge(other)
        superseded = self.model.create({"user_id": other.id, "state": "superseded"})
        self.model._cron_send()
        self.assertEqual(self.post.call_count, 1)
        self.assertEqual(self._state_of(queued)[0], "pending")
        self.env.cr.execute(
            "SELECT twilio_sid FROM auth_twilio_verify_challenge WHERE id = %s",
            (queued.id,),
        )
        self.assertEqual(self.env.cr.fetchone()[0], VERIFICATION_SID)
        self.assertEqual(self._state_of(pending)[0], "pending")
        self.assertEqual(self._state_of(superseded)[0], "superseded")
        data = self.post.call_args.kwargs["data"]
        self.assertEqual(
            data, {"To": PHONE, "Channel": "sms", "DeviceIp": "203.0.113.7"}
        )

    def test_cron_failure_marks_failed_without_phone_in_log(self):
        queued = self._queue()
        # The body echoes the number and a code-like value. Neither may reach the log.
        self.post.return_value = fake_response(
            403, {"code": 60200, "message": f"Invalid {PHONE} 123456"}
        )
        with self.assertLogs(LOGGER, level="WARNING") as logs:
            self.model._cron_send()
        self.assertEqual(self._state_of(queued)[0], "failed")
        output = "\n".join(logs.output)
        self.assertIn("403", output)
        self.assertNotIn(PHONE, output)
        self.assertNotIn("33612345678", output)
        self.assertNotIn("612345678", output)
        self.assertNotIn("123456", output)

    def test_unexpected_error_marks_row_failed_and_batch_continues(self):
        first = self._queue()
        other = self._make_user("queue.second@example.com", mobile="06 98 76 54 32")
        second = self.model.create({"user_id": other.id, "state": "queued"})
        self.post.side_effect = [
            RuntimeError("boom"),
            fake_response(201, {"sid": VERIFICATION_SID}),
        ]
        with self.assertLogs(LOGGER, level="WARNING") as logs:
            self.model._cron_send()
        self.assertEqual(self._state_of(first)[0], "failed")
        self.assertEqual(self._state_of(second)[0], "pending")
        self.assertEqual(self.post.call_count, 2)
        self.assertIn("RuntimeError", "\n".join(logs.output))

    def test_cron_rechecks_uniqueness_before_call(self):
        queued = self._queue()
        self._make_user("queue.twin@example.com")
        self.model._cron_send()
        self.post.assert_not_called()
        self.assertEqual(self._state_of(queued)[0], "failed")

    def test_cron_skips_blocked_user(self):
        queued = self._queue()
        with mock.patch.object(
            type(self.user), "_twilio_verify_blocked", return_value=True
        ):
            self.model._cron_send()
        self.post.assert_not_called()
        self.assertEqual(self._state_of(queued)[0], "failed")


@tagged("post_install", "-at_install")
class TestGlobalCapSkip(TwilioVerifyHttpCase):
    def _exhaust_global_cap(self):
        rate_limit = self.env[RATE_LIMIT_MODEL].sudo()
        key = rate_limit._hmac_key("send_global", "global")
        now = fields.Datetime.now()
        self.env.cr.execute(
            "INSERT INTO auth_twilio_verify_rate_limit "
            "(scope, key, bucket_start, count, create_date) "
            "VALUES ('send_global', %s, %s, 300, %s)",
            (key, window_start(now, 3600), now),
        )

    def test_global_cap_skip_is_silent(self):
        self._make_user("global.cap@example.com")
        self._exhaust_global_cap()
        # The skip is logged for operators at WARNING; the responses stay identical.
        with self.assertLogs(CONTROLLER_LOGGER, level="WARNING"):
            known = self.request_code(PHONE)
            unknown = self.request_code("+33698765432")
        self.assertEqual(known.status_code, 200)
        self.assertEqual(known.json(), unknown.json())
        self.env.cr.execute(
            "SELECT count(*) FROM auth_twilio_verify_challenge WHERE state = 'queued'"
        )
        self.assertEqual(self.env.cr.fetchone()[0], 0)
