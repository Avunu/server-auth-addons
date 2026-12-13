# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

from odoo.tests import TransactionCase, tagged

from odoo.addons.auth_oauth_signin.models.auth_oauth_provider import (
    mint_apple_client_secret,
)


@tagged("post_install", "-at_install")
class TestAppleClientSecret(TransactionCase):
    def test_mint_claims_and_header(self):
        try:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import ec
            from jose import jwt
        except ImportError:
            self.skipTest("cryptography or python-jose is not installed")
        key = ec.generate_private_key(ec.SECP256R1())
        pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode()
        public_pem = (
            key.public_key()
            .public_bytes(
                serialization.Encoding.PEM,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            .decode()
        )

        secret = mint_apple_client_secret(
            "TEAMID1234", "KEYID12345", "com.example.signin", pem, now=1_000_000
        )
        # `now` is fixed in 1970, so skip the exp check here; exp is asserted below.
        claims = jwt.decode(
            secret,
            public_pem,
            algorithms=["ES256"],
            audience="https://appleid.apple.com",
            options={"verify_exp": False},
        )
        header = jwt.get_unverified_header(secret)

        self.assertEqual(header["kid"], "KEYID12345")
        self.assertEqual(claims["iss"], "TEAMID1234")
        self.assertEqual(claims["sub"], "com.example.signin")
        self.assertEqual(claims["iat"], 1_000_000)
        # Apple's limit is 180 days. Written out here, so that changing the module
        # constant cannot make this test pass by itself.
        self.assertEqual(claims["exp"], 1_000_000 + 180 * 24 * 60 * 60)
