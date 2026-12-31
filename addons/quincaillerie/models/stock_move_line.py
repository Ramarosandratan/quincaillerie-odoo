from odoo import api, models


class StockMoveLine(models.Model):
    _inherit = "stock.move.line"

    def _quinc_verifie_emplacements(self):
        lignes = self.sudo()
        emplacements = lignes.location_id | lignes.location_dest_id
        emplacements.with_env(self.env)._quinc_verifie_magasin()

    def _free_reservation(self, *args, **kwargs):
        # Le système libère la réservation d'autrui quand le stock sort quand
        # même, y compris celle d'un envoi direct du propriétaire. Sans cela,
        # une vente en caisse ne sortirait pas le stock, sans erreur visible.
        return super(StockMoveLine, self.sudo())._free_reservation(*args, **kwargs)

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
