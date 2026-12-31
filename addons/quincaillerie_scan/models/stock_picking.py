from odoo import models


class StockPicking(models.Model):
    _inherit = "stock.picking"

    def action_barcode_scan(self, option_group=False, wiz=False):
        option_group = (
            option_group or self.picking_type_id.barcode_option_group_id
            or self.env.ref("quincaillerie_scan.option_group_scan"))
        return super().action_barcode_scan(option_group=option_group, wiz=wiz)
