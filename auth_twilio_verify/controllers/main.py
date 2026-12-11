# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
import ipaddress
import logging
import re
import time

from odoo import http
from odoo.exceptions import AccessDenied
from odoo.http import request

from odoo.addons.web.controllers.utils import _get_login_redirect_url

from ..models.res_users import TWILIO_VERIFY_TYPE
from ..tools.phone import normalise_e164

_logger = logging.getLogger(__name__)

# Padding applies only to outcomes computed after the account lookup. It must cover
# the usual Twilio VerificationCheck round trip, so that a matched account with a
# pending code does not answer more slowly than the others. The tail beyond it is a
# residual risk, recorded in the spec.
MIN_RESPONSE_SECONDS = 3.0
RETRY_AFTER_SECONDS = 600
MAX_PHONE_LENGTH = 32
PHONE_SEPARATORS = re.compile(r"[\s().-]")
# Twilio Verify codes are 6 digits. The guess budget in the spec assumes that length.
CODE_PATTERN = re.compile(r"[0-9]{6}")
GLOBAL_VALUE = "global"
IP_SCOPES = ("send_ip", "check_ip")
MAX_REDIRECT_LENGTH = 2048

UNAVAILABLE = {
    "error": "unavailable",
    "message": "Text-message sign-in is not available. Sign in with your password.",
}
INVALID_PHONE = {
    "error": "invalid_phone",
    "message": "Enter your mobile number with the country code, starting with +.",
}
REQUESTED = {
    "status": "ok",
    "message": "If this number can be used to sign in, we have sent a code by text "
    "message. Enter the code below.",
}
RATE_LIMITED_SEND = {
    "error": "rate_limited",
    "message": "Too many code requests. Wait a few minutes and try again.",
}
INVALID_CODE_FORMAT = {
    "error": "invalid_code_format",
    "message": "Enter the code from the text message. It has 6 digits.",
}
INVALID_CODE = {
    "error": "invalid_code",
    "message": "That code is not valid or has expired. Request a new code.",
}
RATE_LIMITED_CHECK = {
    "error": "rate_limited",
    "message": "Too many attempts. Wait a few minutes before trying again.",
}


def _respond(start, status, payload, pad=False):
    if pad:
        remaining = MIN_RESPONSE_SECONDS - (time.monotonic() - start)
        if remaining > 0:
            time.sleep(remaining)
    headers = {"Cache-Control": "no-store"}
    if status == 429:
        headers["Retry-After"] = str(RETRY_AFTER_SECONDS)
    return request.make_json_response(payload, headers=headers, status=status)


def _settings_configured():
    settings = request.env["auth_twilio_verify.settings"].sudo()._get_singleton()
    return settings._is_configured()


def client_key(remote):
    """Key for the per-client limits.

    An IPv6 client is counted per /64, because one host can hold a whole /64 and
    would otherwise get a fresh address on every request. An IPv4-mapped address
    keeps its IPv4 key, so mapped clients do not share one bucket. IPv4 is unchanged.
    """
    try:
        address = ipaddress.ip_address(remote)
    except ValueError:
        return remote
    if address.version == 4:
        return str(address)
    if address.ipv4_mapped is not None:
        return str(address.ipv4_mapped)
    # Clear the low 64 bits. This also drops any IPv6 zone identifier.
    return str(ipaddress.IPv6Address(int(address) >> 64 << 64))


def _within_limit(scope, value):
    if scope in IP_SCOPES:
        value = client_key(value)
    rate_limit = request.env["auth_twilio_verify.rate_limit"].sudo()
    return rate_limit._consume(rate_limit._specs(scope, value))


def _normalise_input(phone):
    if not isinstance(phone, str) or len(phone) > MAX_PHONE_LENGTH:
        return None
    cleaned = PHONE_SEPARATORS.sub("", phone)
    return normalise_e164(cleaned, None, None, require_plus=True)


def _safe_redirect(value):
    """Return the redirect only when it is a plain path on this site."""
    if not isinstance(value, str) or not 1 <= len(value) <= MAX_REDIRECT_LENGTH:
        return None
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return None
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        return None
    return value


class _GlobalCapReached(Exception):
    """Raised inside the savepoint so that an over-cap queue write is rolled back."""


def _queue_for_user(user, remote):
    try:
        with request.env.cr.savepoint():
            user._twilio_verify_queue(remote)
            # Counted after the queue write, so a failed write does not use up the hour.
            if not _within_limit("send_global", GLOBAL_VALUE):
                raise _GlobalCapReached()
    except _GlobalCapReached:
        _logger.warning("Text-message sign-in global send limit reached; send skipped")
    except Exception:  # noqa: BLE001 - any failure must leave the response unchanged
        _logger.warning("Text-message sign-in code could not be queued")


def _requested_response(start, e164, remote):
    env = request.env(su=True)
    user = env["res.users"]._twilio_verify_lookup(env, e164)
    if user and not user._twilio_verify_blocked():
        _queue_for_user(user, remote)
    _logger.info("Text-message sign-in code request handled")
    return _respond(start, 200, REQUESTED, pad=True)


def _denied_response(start, error):
    if error.args == AccessDenied().args:
        return _respond(start, 401, INVALID_CODE, pad=True)
    message = error.args[0] if error.args else ""
    return _respond(start, 429, {"error": "cooldown", "message": message}, pad=True)


def _sign_in_response(start, e164, code, redirect):
    credential = {"type": TWILIO_VERIFY_TYPE, "login": "", "phone": e164, "code": code}
    try:
        auth_info = request.session.authenticate(request.db, credential)
    except AccessDenied as error:
        return _denied_response(start, error)
    target = _get_login_redirect_url(auth_info["uid"], _safe_redirect(redirect))
    return _respond(start, 200, {"status": "ok", "redirect": target}, pad=True)


class TwilioVerifyController(http.Controller):
    @http.route(
        "/web/login/twilio_verify/request",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=True,
        readonly=False,
    )
    def twilio_verify_request(self, **post):
        start = time.monotonic()
        if not _settings_configured():
            return _respond(start, 503, UNAVAILABLE)
        remote = request.httprequest.remote_addr
        if not _within_limit("send_ip", remote):
            return _respond(start, 429, RATE_LIMITED_SEND)
        e164 = _normalise_input(post.get("phone"))
        if not e164:
            return _respond(start, 400, INVALID_PHONE)
        if not _within_limit("send_phone", e164):
            return _respond(start, 429, RATE_LIMITED_SEND)
        return _requested_response(start, e164, remote)

    @http.route(
        "/web/login/twilio_verify/check",
        type="http",
        auth="public",
        methods=["POST"],
        csrf=True,
        readonly=False,
    )
    def twilio_verify_check(self, **post):
        start = time.monotonic()
        if not _settings_configured():
            return _respond(start, 503, UNAVAILABLE)
        if not _within_limit("check_ip", request.httprequest.remote_addr):
            return _respond(start, 429, RATE_LIMITED_CHECK)
        e164 = _normalise_input(post.get("phone"))
        if not e164:
            return _respond(start, 400, INVALID_PHONE)
        code = post.get("code")
        if not isinstance(code, str) or not CODE_PATTERN.fullmatch(code):
            return _respond(start, 400, INVALID_CODE_FORMAT)
        if not _within_limit("check_phone", e164):
            return _respond(start, 429, RATE_LIMITED_CHECK)
        return _sign_in_response(start, e164, code, post.get("redirect"))
