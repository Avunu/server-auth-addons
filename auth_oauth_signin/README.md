# OAuth Sign-in: Apple

Apple sign-in on Odoo's standard `auth_oauth` and `auth_oidc`. Apple needs two things
that the standard flow does not provide, and this module adds both.

## What it adds

- **Apple form_post.** Apple's callback is a cross-site POST, so `/auth_oauth/signin` is
  CSRF-exempt. The exemption applies to every provider's POST to that route, not only
  Apple's. The `state` value is not checked against the browser that started the login,
  so a login CSRF is possible. See "Open items". The authorize link of the Apple
  provider carries `response_mode=form_post`, which Apple requires for the `name` and
  `email` scopes.
- **Apple client secret.** Apple issues no static secret. The client secret is an ES256
  JWT, signed with the `.p8` key and valid for at most 180 days. The cron
  `OAuth: rotate Apple client secret` runs every 30 days and re-mints it.

## Setup

Apple:

1. Apple Developer portal: create a Services ID (its identifier is the provider's
   **Client ID**), enable Sign in with Apple on it, and add
   `https://<host>/auth_oauth/signin` as the return URL. Create a Sign in with Apple key
   and download the `.p8`.
2. Create the **Apple** provider (`auth.oauth.provider`) with these values:
   - Name: `Apple`. Login button label: `Log in with Apple`.
   - Auth Flow: `OpenID Connect (authorization code flow)`, which is `id_token_code`.
     The default `OAuth2` flow would send `response_type=token`, which Apple does not
     offer.
   - Authorization URL: `https://appleid.apple.com/auth/authorize`
   - Token URL: `https://appleid.apple.com/auth/token`
   - JWKS URL: `https://appleid.apple.com/auth/keys`
   - Scope: `name email`
   - UserInfo URL: leave it empty. Apple has no UserInfo endpoint, and `auth_oidc` does
     not require one.
3. On that provider, set **Apple Team ID**, **Apple Key ID** and the Client ID (the
   Services ID) in the form. Put the `.p8` contents in the server environment
   (`server_environment`), in the section `[auth_oauth_provider.<provider name>]`, as
   the key `apple_private_key`. The form does not show that field, and it is never
   stored in the database. A value typed into the UI is discarded. Indent every line of
   the PEM after its first line, because the INI parser rejects an unindented line.
4. Run the cron once by hand, which writes the client secret. Then enable the provider.

The client secret expires 180 days after it is minted. The cron re-mints it every 30
days, so the `.p8` key must stay available on the server. A provider without a key is
skipped. If minting fails for one provider, the others are still rotated, and the
failure is logged. The minted JWT is stored in the provider's `client_secret` field, so
it is a 180-day bearer credential held in the database.

## Open items

- **Login CSRF on `/auth_oauth/signin`.** Nothing binds the callback to the browser that
  started the login, so a crafted cross-site POST can sign a victim into an account the
  attacker chose. The fix is a one-time `state` nonce stored in the database when the
  authorize link is built, and rejected on the callback unless it is found. A session
  check cannot replace it: the callback is a cross-site POST, and whether the browser
  sends Odoo's session cookie on it depends on the browser's SameSite default, which
  Odoo does not set.
