# Copyright 2026 Avunu LLC (avu.nu)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html)
from odoo import _, models
from odoo.exceptions import AccessError


class ResPartner(models.Model):
    _inherit = "res.partner"

    def write(self, vals):
        # The mobile number is the text-message sign-in destination. Core leaves it
        # writable by internal users with contact access, so only an administrator
        # may change it here.
        if (
            "mobile" in vals
            and not self.env.su
            and not self.env.user.has_group("base.group_system")
        ):
            raise AccessError(_("Only an administrator can change a mobile number."))
        return super().write(vals)
