from odoo import fields, models

from .product import GROUPE_PROPRIETAIRE


class PosOrder(models.Model):
    _inherit = "pos.order"

    margin = fields.Monetary(groups=GROUPE_PROPRIETAIRE)
    margin_percent = fields.Float(groups=GROUPE_PROPRIETAIRE)
