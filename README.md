<!-- odoo-nix:begin header -->

<div align="center">

<img src="auth_oauth_link_by_email/static/description/icon.svg" width="80" alt="">

# Avunu server auth addons

Sign in to Odoo with Google, Apple or a text message

[![CI](https://github.com/Avunu/server-auth-addons/actions/workflows/ci.yml/badge.svg?branch=18.0)](https://github.com/Avunu/server-auth-addons/actions/workflows/ci.yml)
[![License: AGPL-3](https://img.shields.io/badge/license-AGPL--3-blue)](LICENSE)
[![Odoo 18.0](https://img.shields.io/badge/Odoo-18.0-blue)](https://github.com/odoo/odoo/tree/18.0)
[![Documentation](https://img.shields.io/badge/docs-docs.avunu.net-blue)](https://docs.avunu.net/server-auth-addons/)

</div>

<!-- odoo-nix:end header -->

## Overview

These addons extend Odoo's `auth_oauth` and [OCA/server-auth](https://github.com/OCA/server-auth), so staff can sign in with an account or phone they already have.

<!-- odoo-nix:begin addons -->

## Addons

### [OAuth Sign-in: Link Existing Users by Email](auth_oauth_link_by_email/README.md)

`auth_oauth_link_by_email`

**This module trusts the OAuth providers you turn it on for.** A login from such a
provider whose verified email equals an existing user's login signs in as that user, the
first time and on every later sign-in, with no invitation and no manual linking. A user
can sign in with any number of providers and any number of accounts at each.

### [OAuth Sign-in: Link by Email with Multiple Tokens](auth_oauth_link_by_email_multi_token/README.md)

`auth_oauth_link_by_email_multi_token`

Glue between [`auth_oauth_link_by_email`](auth_oauth_link_by_email/README.md) and
OCA's `auth_oauth_multi_token`. It installs itself when both are installed and changes
nothing you configure.

### [OAuth Sign-in: Apple](auth_oauth_signin/README.md)

`auth_oauth_signin`

Apple sign-in on Odoo's standard `auth_oauth` and `auth_oidc`. Apple needs two things
that the standard flow does not provide, and this module adds both.

### [Sign-in with a Text Message (Twilio Verify)](auth_twilio_verify/README.md)

`auth_twilio_verify`

Internal users can sign in with a six-digit code that Twilio Verify sends by SMS to the
mobile number on their account. The password form stays the default. The text-message
option is added below it on the login page.

<!-- odoo-nix:end addons -->

<!-- odoo-nix:begin installation -->

## Installation

In a project built with [odoo-nix](https://github.com/Avunu/odoo-nix):

```sh
odoo module add Avunu/server-auth-addons 18.0-release
```

Anywhere else, clone the repository and add it to your `addons_path`:

```sh
git clone --branch 18.0-release https://github.com/Avunu/server-auth-addons.git
```

Each addon is also a zip and a wheel on the [releases page](https://github.com/Avunu/server-auth-addons/releases).

The addons build on others from [OCA/server-auth](https://github.com/OCA/server-auth) and [OCA/server-env](https://github.com/OCA/server-env). Each addon's `__manifest__.py` lists what it needs.

<!-- odoo-nix:end installation -->

<!-- odoo-nix:begin support -->

## Support

- Documentation: [docs.avunu.net/server-auth-addons/](https://docs.avunu.net/server-auth-addons/)
- Bug reports and questions: [GitHub issues](https://github.com/Avunu/server-auth-addons/issues)
- E-mail: <mail@avu.nu>

<!-- odoo-nix:end support -->

<!-- odoo-nix:begin development -->

## Development

```sh
direnv allow         # or: nix develop --no-pure-eval
devenv up            # PostgreSQL, Odoo and Mailpit
odoo db provision    # a database with every addon here installed
odoo test auth_oauth_link_by_email
```

Pull requests go to `18.0`. The managed files, checks and release flow are described in the [standards documentation](https://docs.avunu.net/odoo-nix/docs/standards/).

<!-- odoo-nix:end development -->

<!-- odoo-nix:begin license -->

## License

AGPL-3, Copyright (c) Avunu LLC → [LICENSE](LICENSE)

<!-- odoo-nix:end license -->
