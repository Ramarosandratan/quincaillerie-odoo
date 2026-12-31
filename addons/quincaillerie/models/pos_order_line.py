from odoo import api, fields, models

from .product import GROUPE_PROPRIETAIRE
from .sale_order import _verifie_devis_accessibles


class PosOrderLine(models.Model):
    _inherit = "pos.order.line"

    total_cost = fields.Float(groups=GROUPE_PROPRIETAIRE)
    margin = fields.Monetary(groups=GROUPE_PROPRIETAIRE)
    margin_percent = fields.Float(groups=GROUPE_PROPRIETAIRE)

    @api.constrains("sale_order_origin_id", "sale_order_line_id")
    def _check_quinc_devis(self):
        # Encaisser un devis change ses quantités livrées et annule sa livraison, en
        # superutilisateur (voir pos_order.py).
        lignes = self.sudo()
        _verifie_devis_accessibles(
            self, lignes.sale_order_origin_id | lignes.sale_order_line_id.order_id)

    def _compute_total_cost(self, stock_moves):
        # Calcul du système à partir du prix d'achat (voir stock_move.py).
        return super(PosOrderLine, self.sudo())._compute_total_cost(
            stock_moves and stock_moves.sudo())
