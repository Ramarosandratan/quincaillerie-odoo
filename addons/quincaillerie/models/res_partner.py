from odoo import fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    # Un client a une seule dette pour les deux magasins, que le vendeur doit pouvoir lui
    # dire. Odoo la réserve à la comptabilité, et l'additionne sans règle d'accès.
    credit = fields.Monetary(
        groups="account.group_account_invoice,account.group_account_readonly,"
               "quincaillerie.group_quinc_vendeur")
