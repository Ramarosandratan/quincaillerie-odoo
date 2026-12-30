from odoo import fields, models


class ResUsers(models.Model):
    _inherit = "res.users"

    quinc_warehouse_ids = fields.Many2many("stock.warehouse", string="Magasins autorisés")

    def _get_invalidation_fields(self):
        # Les domaines des règles d'accès sont mis en cache : sans cela, un
        # changement de magasin ne prendrait effet qu'au redémarrage.
        return super()._get_invalidation_fields() | {"quinc_warehouse_ids"}
