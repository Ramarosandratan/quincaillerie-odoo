from odoo import models


class StockInventoryConflict(models.TransientModel):
    _inherit = "stock.inventory.conflict"

    def action_keep_difference(self):
        # Odoo recalcule la quantité comptée : ce n'est pas un nouveau comptage,
        # le nom de qui a compté ne change pas.
        return super(StockInventoryConflict, self.with_context(
            inventory_mode=False)).action_keep_difference()
