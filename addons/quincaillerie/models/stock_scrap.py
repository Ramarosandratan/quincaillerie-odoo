from odoo import _, api, models
from odoo.exceptions import UserError

from .ecriture_directe import (
    copie_directement, cree_directement, ecrit_directement, ecriture_directe,
    sans_defauts_techniques, traitement_d_odoo)
from .stock_move import CLE_REBUT, MARQUE_REBUT


class StockScrap(models.Model):
    _inherit = "stock.scrap"

    @api.model
    def default_get(self, fields_list):
        return super(StockScrap, sans_defauts_techniques(self)).default_get(fields_list)

    def copy(self, default=None):
        if ecriture_directe(self):
            return copie_directement(self, default)
        return super().copy(default)

    @api.model_create_multi
    def create(self, vals_list):
        if ecriture_directe(self):
            return cree_directement(self, vals_list)
        return super().create(vals_list)

    def write(self, vals):
        if ecriture_directe(self):
            if "done" in self.mapped("state"):
                raise UserError(_("Une mise au rebut validée ne se modifie plus."))
            return ecrit_directement(self, vals)
        return super().write(vals)

    @traitement_d_odoo
    def do_scrap(self):
        # Vérifié ici : depuis un bon déjà validé, le mouvement échappe aux
        # contrôles de la validation.
        if (self.env["stock.move"]._quinc_hors_proprietaire()
                and "transit" in self.sudo().scrap_location_id.mapped("usage")):
            raise UserError(_("Une mise au rebut ne va pas dans un emplacement de transit."))
        # Depuis un bon déjà validé, Odoo crée d'emblée un mouvement fait.
        return super(StockScrap, self.with_context(**{CLE_REBUT: MARQUE_REBUT})).do_scrap()
