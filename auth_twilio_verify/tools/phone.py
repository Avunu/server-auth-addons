# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
import re

from odoo.addons.phone_validation.tools.phone_validation import phone_format

# A plus sign, a country code that does not start with zero, then at most 14 digits.
E164_PATTERN = re.compile(r"\+[1-9][0-9]{1,14}")


def normalise_e164(number, country_code, country_phone_code, require_plus=False):
    """Return ``number`` in E.164 form, or None when it cannot be used.

    phone_validation returns its input unchanged when the phonenumbers library
    is missing, so the final pattern check is the only gate in that case.
    Only numbers that are already E.164 pass it then.
    """
    if not number or not isinstance(number, str):
        return None
    number = number.strip()
    if require_plus and not number.startswith("+"):
        return None
    formatted = phone_format(
        number,
        country_code,
        country_phone_code,
        force_format="E164",
        raise_exception=False,
    )
    if isinstance(formatted, str) and E164_PATTERN.fullmatch(formatted):
        return formatted
    return None
