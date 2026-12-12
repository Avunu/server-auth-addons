# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
{
    "name": "Sign-in with a Text Message (Twilio Verify)",
    "summary": "Passwordless sign-in for internal users with a code that Twilio "
    "Verify texts to the mobile number on their account.",
    "version": "18.0.1.0.0",
    "category": "Technical",
    "author": "Avunu LLC",
    "website": "https://github.com/Avunu/server-auth-addons",
    "license": "AGPL-3",
    "depends": [
        "web",  # the login page that gets the text-message option
        "phone_validation",  # phone_format for E.164 (auto-installs mail)
        "server_environment",  # keeps the Auth Token out of the database
        "auth_passkey",  # passkey users confirm with their passkey after the text code
    ],
    "data": [
        "security/ir.model.access.csv",
        "data/ir_cron.xml",
        "views/auth_twilio_verify_settings_views.xml",
        "views/twilio_verify_login_templates.xml",
    ],
    "assets": {
        "web.assets_frontend": [
            "auth_twilio_verify/static/src/js/twilio_verify_login.js",
        ],
    },
    "installable": True,
}
