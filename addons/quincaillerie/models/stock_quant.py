from odoo import api, models


class StockQuant(models.Model):
    _inherit = "stock.quant"

    @api.model_create_multi
    def create(self, vals_list):
        quants = super().create(vals_list)
        # En mode inventaire, Odoo écrit le comptage en superutilisateur : les
        # règles de magasin sont vérifiées ici. Un refus annule la transaction.
        if not self.env.su and self._is_inventory_mode():
            quants.with_env(self.env).check_access("write")
        return quants

    def write(self, vals):
        resultat = super().write(vals)
        # Hors mode inventaire, Odoo laisse changer l'emplacement d'un quant :
        # la règle d'accès ne voit que l'ancien.
        if "location_id" in vals:
            self.sudo().location_id.with_env(self.env)._quinc_verifie_magasin()
        return resultat
