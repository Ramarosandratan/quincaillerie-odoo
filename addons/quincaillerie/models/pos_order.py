from odoo import fields, models

from .product import GROUPE_PROPRIETAIRE


class PosOrder(models.Model):
    _inherit = "pos.order"

    margin = fields.Monetary(groups=GROUPE_PROPRIETAIRE)
    margin_percent = fields.Float(groups=GROUPE_PROPRIETAIRE)

    def _create_order_picking(self):
        # Le vendeur n'écrit pas dans le stock : c'est le système qui sort la
        # marchandise vendue, pour une commande que le vendeur peut modifier.
        self.check_access("write")
        return super(PosOrder, self.sudo())._create_order_picking()
