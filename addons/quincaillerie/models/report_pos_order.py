from odoo import fields, models

from .product import GROUPE_PROPRIETAIRE


class ReportPosOrder(models.Model):
    _inherit = "report.pos.order"

    margin = fields.Float(groups=GROUPE_PROPRIETAIRE)
