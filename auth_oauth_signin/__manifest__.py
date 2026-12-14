# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
{
    "name": "OAuth Sign-in: Apple",
    "summary": "Apple sign-in on core auth_oauth: Apple's form_post callback, and the "
    "JWT client secret that Apple requires in place of a static secret.",
    "version": "18.0.1.0.0",
    "category": "Technical",
    "author": "Avunu LLC",
    "website": "https://github.com/Avunu/server-auth-addons",
    "license": "AGPL-3",
    "depends": [
        "auth_oauth",  # the sign-in provider model this module extends
        "auth_oidc",  # the OpenID Connect code flow that Apple uses
        "server_environment",  # keeps the .p8 private key out of the database
    ],
    "external_dependencies": {"python": ["python-jose"]},
    "data": [
        "views/auth_oauth_provider_views.xml",
        "data/ir_cron.xml",
    ],
    "installable": True,
}
