# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
import re
from urllib.parse import urlsplit

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from ..tools.twilio_verify import TwilioVerifyClient

SETTINGS_NAME = "twilio"
ACCOUNT_SID_PATTERN = re.compile(r"AC[0-9a-fA-F]{32}")
VERIFY_SERVICE_PATTERN = re.compile(r"VA[0-9a-fA-F]{32}")
TEMPLATE_PATTERN = re.compile(r"HJ[0-9a-fA-F]{32}")
ORIGIN_HOST_PATTERN = re.compile(r"[a-z0-9.-]+")


def _check_pattern(value, pattern, message):
    if value and not pattern.fullmatch(value):
        raise ValidationError(message)


def _web_base_host(env):
    base_url = env["ir.config_parameter"].sudo().get_param("web.base.url") or ""
    return urlsplit(base_url).hostname or ""


class AuthTwilioVerifySettings(models.Model):
    _name = "auth_twilio_verify.settings"
    _inherit = "server.env.mixin"
    _description = "Text-message sign-in settings"

    name = fields.Char(default=SETTINGS_NAME, required=True)
    account_sid = fields.Char(string="Account SID")
    verify_service_sid = fields.Char(string="Verify Service SID")
    template_sid = fields.Char(string="Message Template SID")
    origin_host = fields.Char(
        string="WebOTP Origin Host",
        help="Bare host name of the site, with no scheme, port or path. The "
        "message template must end with this host.",
    )
    auth_token = fields.Char()
    has_auth_token = fields.Boolean(compute="_compute_has_auth_token")

    @property
    def _server_env_fields(self):
        # no_default_field keeps the token out of the database: it is read from
        # the server environment only.
        fields_ = {"auth_token": {"no_default_field": True}}
        fields_.update(super()._server_env_fields)
        return fields_

    @api.depends("auth_token")
    def _compute_has_auth_token(self):
        for settings in self:
            settings.has_auth_token = bool(settings.auth_token)

    @api.constrains("account_sid", "verify_service_sid", "template_sid", "origin_host")
    def _check_identifiers(self):
        for settings in self:
            _check_pattern(
                settings.account_sid,
                ACCOUNT_SID_PATTERN,
                _("Account SID: AC followed by 32 hexadecimal characters."),
            )
            _check_pattern(
                settings.verify_service_sid,
                VERIFY_SERVICE_PATTERN,
                _("Verify Service SID: VA followed by 32 hexadecimal characters."),
            )
            _check_pattern(
                settings.template_sid,
                TEMPLATE_PATTERN,
                _("Message Template SID: HJ followed by 32 hexadecimal characters."),
            )
            _check_pattern(
                settings.origin_host,
                ORIGIN_HOST_PATTERN,
                _("WebOTP origin host: bare host name, no scheme, port or path."),
            )
            if settings.template_sid and not settings.origin_host:
                raise ValidationError(
                    _("A message template needs the WebOTP origin host.")
                )

    @api.onchange("origin_host")
    def _onchange_origin_host(self):
        web_host = _web_base_host(self.env)
        if self.origin_host and web_host and self.origin_host != web_host:
            return {
                "warning": {
                    "title": _("Origin host differs from the site"),
                    "message": _(
                        "The site host is %s. WebOTP only fills a code on the host "
                        "named in the message template.",
                        web_host,
                    ),
                }
            }
        return None

    def _is_configured(self):
        self.ensure_one()
        return bool(self.account_sid and self.verify_service_sid and self.auth_token)

    def _twilio_client(self):
        self.ensure_one()
        if not self._is_configured():
            return None
        return TwilioVerifyClient(
            self.account_sid, self.auth_token, self.verify_service_sid
        )

    @api.model
    def _get_singleton(self):
        settings = self.sudo().search([("name", "=", SETTINGS_NAME)], limit=1)
        if not settings:
            settings = self.sudo().create({"name": SETTINGS_NAME})
        return settings

    @api.model
    def action_open_settings(self):
        settings = self._get_singleton()
        return {
            "type": "ir.actions.act_window",
            "name": _("Text-Message Sign-in"),
            "res_model": self._name,
            "res_id": settings.id,
            "view_mode": "form",
            "target": "current",
        }
