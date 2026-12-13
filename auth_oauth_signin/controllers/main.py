# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from odoo import http

from odoo.addons.auth_oauth.controllers.main import OAuthController
from odoo.addons.auth_oidc.controllers.main import OpenIDLogin

APPLE_AUTH_HOST = "appleid.apple.com"


class AppleOpenIDLogin(OpenIDLogin):
    """Ask Apple for a form_post callback.

    Apple rejects a request for the name or email scope unless the response
    comes back as a form_post, and auth_oidc does not set that.
    """

    def list_providers(self):
        providers = super().list_providers()
        for provider in providers:
            if APPLE_AUTH_HOST in (provider.get("auth_endpoint") or ""):
                provider["auth_link"] += "&response_mode=form_post"
        return providers


class AppleOAuthSignin(OAuthController):
    @http.route(
        "/auth_oauth/signin",
        type="http",
        auth="none",
        csrf=False,
        readonly=False,
    )
    def signin(self, **kw):
        """Accept Apple's form_post callback, which carries no CSRF token.

        Apple's cross-site POST cannot carry Odoo's csrf_token, so this route skips
        the check for every provider's POST, not only Apple's. Nothing ties the
        callback to the browser that started the login: the state value is not
        checked against the session. A page on another site can therefore send a
        victim's browser a callback for an account the attacker chose (login CSRF).
        That is an accepted risk until a server-side state check is added. See the
        README.
        """
        return super().signin(**kw)
