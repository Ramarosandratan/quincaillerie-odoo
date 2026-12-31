from odoo import models

from .ecriture_directe import pour_odoo, sans_defauts


class StockInventoryConflict(models.TransientModel):
    _inherit = "stock.inventory.conflict"

    def action_keep_difference(self):
        # Odoo recalcule la quantité comptée : ce n'est pas un nouveau comptage,
        # le nom de qui a compté ne change pas.
        return super(
            StockInventoryConflict, pour_odoo(sans_defauts(self))).action_keep_difference()
