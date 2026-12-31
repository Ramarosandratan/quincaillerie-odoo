from odoo import fields, models

from .product import GROUPE_PROPRIETAIRE


class ResUsers(models.Model):
    _inherit = "res.users"

    quinc_warehouse_ids = fields.Many2many("stock.warehouse", string="Magasins autorisés")

    def _get_invalidation_fields(self):
        # Les domaines des règles d'accès sont mis en cache : sans cela, un
        # changement de magasin ne prendrait effet qu'au redémarrage.
        return super()._get_invalidation_fields() | {"quinc_warehouse_ids"}

    def _quinc_domaine_magasins(self, champ):
        """Domaine qui limite une liste, dont `champ` donne le magasin, à ceux de
        l'utilisateur. C'est un confort d'affichage : le cloisonnement est dans
        les règles d'accès."""
        self.ensure_one()
        if self.has_group(GROUPE_PROPRIETAIRE):
            return []
        return [(champ, "in", self.quinc_warehouse_ids.ids)]
