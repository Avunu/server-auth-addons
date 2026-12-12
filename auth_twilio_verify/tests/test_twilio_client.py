# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
import requests

from odoo.tests import tagged

from odoo.addons.auth_twilio_verify.tools.twilio_verify import (
    TwilioVerifyClient,
    TwilioVerifyError,
)

from .common import (
    ACCOUNT_SID,
    PHONE,
    SERVICE_SID,
    TEMPLATE_SID,
    TOKEN,
    VERIFICATION_SID,
    TwilioVerifyCase,
    fake_response,
)

CODE = "123456"
VERIFICATIONS_URL = f"https://verify.twilio.com/v2/Services/{SERVICE_SID}/Verifications"
CHECK_URL = f"https://verify.twilio.com/v2/Services/{SERVICE_SID}/VerificationCheck"


@tagged("post_install", "-at_install")
class TestTwilioClient(TwilioVerifyCase):
    def setUp(self):
        super().setUp()
        self.client = TwilioVerifyClient(ACCOUNT_SID, TOKEN, SERVICE_SID)

    def test_create_posts_form_with_basic_auth_and_timeout(self):
        post = self.twilio_post(
            return_value=fake_response(201, {"sid": VERIFICATION_SID})
        )
        sid = self.client.create_verification(
            to=PHONE, channel="sms", device_ip="203.0.113.7", template_sid=TEMPLATE_SID
        )
        self.assertEqual(sid, VERIFICATION_SID)
        args, kwargs = post.call_args
        self.assertEqual(args[0], VERIFICATIONS_URL)
        self.assertEqual(
            kwargs["data"],
            {
                "To": PHONE,
                "Channel": "sms",
                "TemplateSid": TEMPLATE_SID,
                "DeviceIp": "203.0.113.7",
            },
        )
        self.assertEqual(kwargs["auth"], (ACCOUNT_SID, TOKEN))
        self.assertEqual(kwargs["timeout"], 10)
        self.assertFalse(kwargs["allow_redirects"])

    def test_create_accepts_200_with_sid(self):
        self.twilio_post(return_value=fake_response(200, {"sid": VERIFICATION_SID}))
        self.assertEqual(self.client.create_verification(to=PHONE), VERIFICATION_SID)

    def test_create_omits_invalid_device_ip_and_empty_template(self):
        post = self.twilio_post(
            return_value=fake_response(201, {"sid": VERIFICATION_SID})
        )
        self.client.create_verification(to=PHONE, device_ip="not-an-ip")
        self.assertEqual(post.call_args.kwargs["data"], {"To": PHONE, "Channel": "sms"})

    def test_create_403_raises_without_body_in_message(self):
        self.twilio_post(
            return_value=fake_response(403, {"code": 60410, "message": PHONE})
        )
        with self.assertRaises(TwilioVerifyError) as raised:
            self.client.create_verification(to=PHONE)
        self.assertEqual(raised.exception.status, 403)
        self.assertEqual(raised.exception.code, 60410)
        self.assertNotIn("612345678", str(raised.exception))

    def test_create_non_json_200_raises(self):
        self.twilio_post(return_value=fake_response(200))
        with self.assertRaises(TwilioVerifyError):
            self.client.create_verification(to=PHONE)

    def test_check_posts_verification_sid(self):
        post = self.twilio_post(return_value=fake_response(200, {"status": "approved"}))
        self.assertEqual(
            self.client.check_verification(VERIFICATION_SID, CODE), "approved"
        )
        args, kwargs = post.call_args
        self.assertEqual(args[0], CHECK_URL)
        self.assertEqual(
            kwargs["data"], {"VerificationSid": VERIFICATION_SID, "Code": CODE}
        )
        self.assertNotIn("To", kwargs["data"])

    def test_check_mapping(self):
        post = self.twilio_post()
        cases = [
            (fake_response(200, {"status": "approved"}), "approved"),
            (fake_response(200, {"status": "pending"}), "pending"),
            (fake_response(200, {"status": "max_attempts_reached"}), "max_attempts"),
            (fake_response(200, {"status": "canceled"}), "terminal"),
            (fake_response(200, {"status": "something-new"}), "unknown"),
            (fake_response(200), "unknown"),
            (fake_response(404, {"code": 20404}), "not_found"),
            (fake_response(429, {"code": 60202}), "max_attempts"),
        ]
        for response, expected in cases:
            with self.subTest(expected=expected):
                post.return_value = response
                self.assertEqual(
                    self.client.check_verification(VERIFICATION_SID, CODE), expected
                )

    def test_check_raises_for_other_errors(self):
        post = self.twilio_post()
        for response in (fake_response(429, {"code": 20429}), fake_response(500, {})):
            with self.subTest(status=response.status_code):
                post.return_value = response
                with self.assertRaises(TwilioVerifyError):
                    self.client.check_verification(VERIFICATION_SID, CODE)

    def test_requests_exceptions_wrapped(self):
        post = self.twilio_post()
        for error in (requests.Timeout(), requests.ConnectionError()):
            with self.subTest(error=type(error).__name__):
                post.side_effect = error
                with self.assertRaises(TwilioVerifyError):
                    self.client.check_verification(VERIFICATION_SID, CODE)

    def test_error_message_has_no_phone_or_code(self):
        self.twilio_post(
            return_value=fake_response(500, {"message": f"{PHONE} {CODE}"})
        )
        with self.assertRaises(TwilioVerifyError) as raised:
            self.client.check_verification(VERIFICATION_SID, CODE)
        message = str(raised.exception)
        self.assertNotIn(CODE, message)
        self.assertNotIn("612345678", message)
