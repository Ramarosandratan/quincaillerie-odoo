from odoo import fields, models

from .product import GROUPE_PROPRIETAIRE


class PosOrderLine(models.Model):
    _inherit = "pos.order.line"

    total_cost = fields.Float(groups=GROUPE_PROPRIETAIRE)
    margin = fields.Monetary(groups=GROUPE_PROPRIETAIRE)
    margin_percent = fields.Float(groups=GROUPE_PROPRIETAIRE)

    def _compute_total_cost(self, stock_moves):
        # Calcul du système à partir du prix d'achat (voir stock_move.py).
        return super(PosOrderLine, self.sudo())._compute_total_cost(
            stock_moves and stock_moves.sudo())
