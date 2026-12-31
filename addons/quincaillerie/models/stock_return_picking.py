from odoo import _, models
from odoo.exceptions import UserError

from .ecriture_directe import traitement_d_odoo


class StockReturnPicking(models.TransientModel):
    _inherit = "stock.return.picking"

    @traitement_d_odoo
    def _create_return(self):
        if self.env["stock.move"]._quinc_hors_proprietaire():
            # Le mouvement retourné donne au retour son prix et ses droits sur un
            # transfert : Odoo accepterait celui d'un autre bon.
            self.picking_id.check_access("write")
            if (self.picking_id.state != "done"
                    or self.product_return_moves.move_id - self.picking_id.move_ids):
                raise UserError(_("Un « Retour » ne porte que sur les articles d'un bon validé."))
        return super()._create_return()

    @traitement_d_odoo
    def action_create_exchanges(self):
        return super().action_create_exchanges()
