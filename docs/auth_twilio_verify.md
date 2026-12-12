# Sign-in with a Text Message (Twilio Verify)

Internal users can sign in with a code that Twilio Verify sends by text message to the
mobile number on their account. The password form stays the default. The text-message
option is added below it on the login page. The module targets Odoo 18.0 and depends on
`web`, `phone_validation` and `server_environment`.

## Why

Some users cannot or will not keep a password manager in step. A code that arrives on
their phone gives them a sign-in path that needs no password. The module adds no second
factor of its own. A user who also has a TOTP device is still asked for the TOTP code;
see [With auth_totp](#with-auth_totp).

## What it does

1. **Request.** The user enters a mobile number with the country code. The server checks
   the number against the one stored on the user account. When exactly one active
   internal user matches, the send is queued. The HTTP request never calls Twilio. For
   any other number the response is the same and nothing is sent.
2. **Send.** A cron job runs every minute, and the request triggers it as well. It
   creates the Twilio verification over SMS. When a message template is set, the text
   carries the WebOTP origin line, so Chrome on Android can fill in the code
   automatically.
3. **Verify.** The user types the code, or it is filled in automatically. The server
   checks the code against the verification SID stored when the code was sent. A correct
   code signs the user in through Odoo's standard session. An incorrect code is counted
   against the code's limit.

## Configuration

Open **Settings > Text-Message Sign-in** (administrators only).

| Field                | Value                                                                                                           |
| -------------------- | --------------------------------------------------------------------------------------------------------------- |
| Account SID          | Starts with `AC`, then 32 hexadecimal characters                                                                |
| Verify Service SID   | Starts with `VA`, then 32 hexadecimal characters                                                                |
| Message Template SID | Starts with `HJ`. Optional, but needed for the WebOTP line                                                      |
| WebOTP Origin Host   | Bare host name of the site, such as `erp.example.com`. No scheme, port or path. Required when a template is set |

The Auth Token is never stored in the database. Put it in the server environment, in the
section `[auth_twilio_verify_settings]`, under the key `auth_token`:

```ini
[auth_twilio_verify_settings]
auth_token = <Auth Token>
```

Set up on the Twilio side before go-live:

- The Verify Service uses 6-digit codes. The module accepts only six digits, so a
  service set to another length cannot sign anyone in.
- Fraud Guard is set to the Standard tier.
- The message template is approved by Twilio Support. Its body ends with the line
  `@<origin host> #{{code}}`, where the host is the WebOTP Origin Host field exactly.
  The module does not check the approved wording.

Deployment must run Odoo with `proxy_mode` enabled when Odoo sits behind a reverse
proxy. Without it, every user shares one client address, so the per-address limits and
the core login cooldown block all users at once.

## Security

Limits are kept in the database, in committed counters. Each limit covers one scope and
one window.

| Scope                     | Limit                                             |
| ------------------------- | ------------------------------------------------- |
| Sends per client address  | 10 per 10 minutes, 50 per day                     |
| Sends per number          | 3 per 10 minutes, 5 per day                       |
| Sends, all numbers        | 300 per hour (silent skip when reached)           |
| Checks per client address | 30 per 10 minutes                                 |
| Checks per number         | 10 per 10 minutes, 15 per day                     |
| Checks per code           | 3, then the code is refused without a Twilio call |

Other controls:

- Codes expire after 10 minutes. A new request supersedes an older code at once, and the
  superseded row drops the requester's address.
- Requests for one number are serialised per user, so two overlapping requests leave one
  live code.
- The global send count rises only after the code is queued. A failed queue write does
  not use up the hour.
- An IPv6 client is counted per /64 network. IPv4 clients are counted per address.
- Every send row is settled in its own savepoint. A row that fails for any reason ends
  in `failed`, clears its address, and does not stop the batch.
- The response bodies for known, unknown, ambiguous, archived and portal numbers are
  identical. Only whether a text is actually sent differs, and the response does not
  show it. Responses that do not depend on the account (bad input, rate limits, not
  configured) return at once. A passkey user's response to a correct code differs, but
  only someone who already holds the code can see it.
- Log lines hold no phone number, code, SID, login or user id.
- Redirects after sign-in are accepted only for plain paths on this site.
- Counter and claim writes use their own committed cursor, so a wrong code is counted
  even though the sign-in fails.

Residual risks that the module does not remove:

- An SMS code can be relayed in real time by a phishing site. WebOTP only stops
  automatic filling from a different origin. It does not stop a user who types a code
  that appears on another site.
- SMS codes are exposed to SIM swapping.
- The global send limit can be used up by someone who knows account numbers. Until the
  hour passes, nobody gets a text.
- The limits use fixed windows, so a burst across a window boundary can reach about
  twice a limit.
- The core login log names the login for a matched account and an empty login otherwise,
  so an operator with log access can infer that an account exists.
- The per-address cooldown in core Odoo can block a shared proxy or office address from
  password sign-in as well.
- The per-number limits (sends 3 per 10 minutes and 5 per day, checks 10 per 10 minutes
  and 15 per day) are shared by every requester. Anyone who knows a person's mobile
  number can use them up, and that person's text-message sign-in is then refused until
  the window resets, up to 24 hours. Password sign-in is unaffected. Keying the daily
  limits by requester would weaken the guess budget per account, so this lockout is
  accepted.
- The check route pads its responses to 3 seconds. A VerificationCheck round trip that
  runs longer than the pad can still show that a code is pending for a number. The tail
  beyond the pad is not closed.
- An IPv6 /64 network shares its address limits. Hosts inside one network cannot be told
  apart.

## With auth_totp

When a user has TOTP enabled and `auth_totp` is installed, the session stays partial
after the text-message code is accepted. The user is sent to the TOTP page, and the
second factor is still required. Trusted-device and TOTP policy rules are handled by
core Odoo, as they are for a password sign-in.

## Passkey users

A user with a passkey gets the same text-message code. When Twilio accepts the code, the
sign-in waits for the passkey. The user confirms with it, and only then is the session
signed in. The passkey must belong to the user whose code was accepted. The step stays
open for five minutes after the code, and a successful passkey confirmation closes it.
The passkey step comes before any TOTP page, so both factors apply.

A text-message code alone never signs a passkey user in. Password sign-in is unchanged,
and the passkey step does not apply to it. The module depends on `auth_passkey`, which
supplies the WebAuthn check.

A password sign-in that starts in the same browser session ends a pending passkey step.
The failed-login cooldown applies to the code step and the passkey step for passkey
users, so their responses match everyone else's during a cooldown. A passkey failure
that is not a cooldown is a plain refusal, whatever the cause: a missing challenge, a
malformed response or a verifier error.

## Limitations

- Internal users only. Portal users are excluded.
- A passkey user who has lost the passkey cannot finish a text-message sign-in. Password
  sign-in still works.
- Mobile numbers are maintained by an administrator. Changing a partner's mobile number
  raises an access error for anyone outside the Settings group, including internal users
  with contact access. Portal users cannot set it either.
- Only the mobile number is used. A landline cannot receive the code.
- A number stored on two accounts blocks text-message sign-in for both. Archived and
  portal accounts count as well.
- WebOTP fills the code automatically on Chrome for Android only, over HTTPS. Other
  browsers use manual entry.
- There is no sign-up by text message.
- Twilio may refuse a new verification while an earlier one is still open. The request
  gets the same reply, but no text arrives, so the user can wait and ask again.

## Tests

```sh
odoo-bin -c odoo.conf -d <testdb> -i auth_twilio_verify \
  --test-enable --test-tags /auth_twilio_verify --stop-after-init
```

The test database must install `server_environment`, `phone_validation` and
`auth_passkey`. No test calls Twilio: a mock stops any live call. The passkey tests
replace the WebAuthn signature check with a mock, so they need no authenticator. The
commit behaviour of the counters can only be checked on a database that is not a test
database.
