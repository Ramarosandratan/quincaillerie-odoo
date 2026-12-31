from odoo import models

from .stock_move import CLE_REBUT, MARQUE_REBUT


class StockScrap(models.Model):
    _inherit = "stock.scrap"

    def do_scrap(self):
        # Depuis un bon déjà validé, Odoo crée d'emblée un mouvement fait.
        return super(StockScrap, self.with_context(**{CLE_REBUT: MARQUE_REBUT})).do_scrap()
