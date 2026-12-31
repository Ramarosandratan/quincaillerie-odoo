from odoo import _, models
from odoo.exceptions import UserError

from .stock_move import CLE_REBUT, MARQUE_REBUT


class StockScrap(models.Model):
    _inherit = "stock.scrap"

    def do_scrap(self):
        # Vérifié ici : depuis un bon déjà validé, le mouvement échappe aux
        # contrôles de la validation.
        if (self.env["stock.move"]._quinc_hors_proprietaire()
                and "transit" in self.sudo().scrap_location_id.mapped("usage")):
            raise UserError(_("Une mise au rebut ne va pas dans un emplacement de transit."))
        # Depuis un bon déjà validé, Odoo crée d'emblée un mouvement fait.
        return super(StockScrap, self.with_context(**{CLE_REBUT: MARQUE_REBUT})).do_scrap()
