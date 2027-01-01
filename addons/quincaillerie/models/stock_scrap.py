from odoo import _, api, models
from odoo.exceptions import AccessError, UserError

from .ecriture_directe import (
    copie_directement, cree_directement, defauts_saisis, ecrit_directement, ecriture_directe,
    traitement_d_odoo)
from .stock_move import CLE_REBUT, MARQUE_REBUT


class StockScrap(models.Model):
    _inherit = "stock.scrap"

    @api.model
    def default_get(self, fields_list):
        return defauts_saisis(self, super().default_get(fields_list))

    def copy(self, default=None):
        if ecriture_directe(self):
            copies = copie_directement(self, default)
            copies._quinc_verifie_destination()
            return copies
        return super().copy(default)

    @api.model_create_multi
    def create(self, vals_list):
        if ecriture_directe(self):
            rebuts = cree_directement(self, vals_list)
            rebuts._quinc_verifie_destination()
            return rebuts
        return super().create(vals_list)

    def write(self, vals):
        if ecriture_directe(self):
            if "done" in self.mapped("state"):
                raise UserError(_("Une mise au rebut validée ne se modifie plus."))
            resultat = ecrit_directement(self, vals)
            if "scrap_location_id" in vals:
                self._quinc_verifie_destination()
            return resultat
        return super().write(vals)

    def _quinc_verifie_destination(self):
        """Hors propriétaire, un rebut va dans un emplacement de rebut de la société ou du
        magasin. Vers un client, un fournisseur ou le transit, la marchandise partirait
        sans vente ni bon."""
        if not self.env["stock.move"]._quinc_hors_proprietaire():
            return
        for rebut in self.sudo():
            destination = rebut.scrap_location_id
            if not (destination.scrap_location and destination.active
                    and destination.usage in ("inventory", "internal")
                    and destination.company_id == rebut.company_id):
                raise AccessError(_(
                    "Une mise au rebut va dans un emplacement de rebut, et non vers « %s » "
                    "(client, fournisseur, transit ou stock). Seul le propriétaire en choisit "
                    "un autre.", destination.complete_name))
            destination.with_env(self.env)._quinc_verifie_magasin()

    @traitement_d_odoo
    def do_scrap(self):
        # Vérifié ici aussi : le brouillon peut venir d'un autre, et le mouvement d'un
        # rebut échappe aux contrôles de la validation.
        self._quinc_verifie_destination()
        # Depuis un bon déjà validé, Odoo crée d'emblée un mouvement fait.
        return super(StockScrap, self.with_context(**{CLE_REBUT: MARQUE_REBUT})).do_scrap()
