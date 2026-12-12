# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
import ipaddress

import requests

TWILIO_VERIFY_URL = "https://verify.twilio.com/v2"
REQUEST_TIMEOUT = 10
MAX_CHECK_ATTEMPTS_CODE = 60202
CHECK_STATUSES = {
    "approved": "approved",
    "pending": "pending",
    "max_attempts_reached": "max_attempts",
    "canceled": "terminal",
    "deleted": "terminal",
    "failed": "terminal",
    "expired": "terminal",
}


class TwilioVerifyError(Exception):
    """A Twilio Verify request failed.

    The message never contains the phone number, the code or a SID. ``status``
    is the HTTP status when there was one and ``code`` the Twilio error code.
    """

    def __init__(self, message, status=None, code=None):
        super().__init__(message)
        self.status = status
        self.code = code


def valid_ip(value):
    if not isinstance(value, str):
        return False
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


class TwilioVerifyClient:
    """Minimal client for the Verify v2 endpoints used by the sign-in flow."""

    def __init__(self, account_sid, auth_token, service_sid):
        self._auth = (account_sid, auth_token)
        self._service_url = f"{TWILIO_VERIFY_URL}/Services/{service_sid}"

    def create_verification(self, to, channel="sms", device_ip=None, template_sid=None):
        """Start a verification and return its SID."""
        data = {"To": to, "Channel": channel}
        if template_sid:
            data["TemplateSid"] = template_sid
        if device_ip and valid_ip(device_ip):
            data["DeviceIp"] = device_ip
        status_code, body = self._post("/Verifications", data)
        if status_code not in (200, 201):
            raise _http_error(status_code, body)
        sid = body.get("sid")
        if not sid:
            raise TwilioVerifyError(
                "Twilio returned no verification SID", status=status_code
            )
        return sid

    def check_verification(self, verification_sid, code):
        """Check a code against a verification SID.

        Returns one of: approved, pending, max_attempts, terminal, not_found,
        unknown. Transport and unexpected responses raise TwilioVerifyError.
        """
        status_code, body = self._post(
            "/VerificationCheck",
            {"VerificationSid": verification_sid, "Code": code},
        )
        return _check_outcome(status_code, body)

    def _post(self, path, data):
        try:
            response = requests.post(
                self._service_url + path,
                data=data,
                auth=self._auth,
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            )
        except requests.RequestException:
            raise TwilioVerifyError("Twilio request failed") from None
        return response.status_code, _json_body(response)


def _json_body(response):
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _http_error(status_code, body):
    return TwilioVerifyError(
        f"Twilio returned HTTP {status_code}",
        status=status_code,
        code=body.get("code"),
    )


def _check_outcome(status_code, body):
    if status_code == 404:
        return "not_found"
    if status_code == 429 and str(body.get("code")) == str(MAX_CHECK_ATTEMPTS_CODE):
        return "max_attempts"
    if status_code == 200:
        status = body.get("status")
        if not isinstance(status, str):
            return "unknown"
        return CHECK_STATUSES.get(status, "unknown")
    raise _http_error(status_code, body)
