from odoo import api, models


class StockMoveLine(models.Model):
    _inherit = "stock.move.line"

    def _quinc_verifie_emplacements(self):
        lignes = self.sudo()
        emplacements = lignes.location_id | lignes.location_dest_id
        emplacements.with_env(self.env)._quinc_verifie_magasin()

    @api.model_create_multi
    def create(self, vals_list):
        lignes = super().create(vals_list)
        lignes._quinc_verifie_emplacements()
        return lignes

    def write(self, vals):
        # Avant aussi : modifier une ligne validée déplace du stock aux
        # emplacements qu'elle avait.
        self._quinc_verifie_emplacements()
        resultat = super().write(vals)
        self._quinc_verifie_emplacements()
        return resultat
