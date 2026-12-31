from odoo import api, models


class StockPicking(models.Model):
    _inherit = "stock.picking"

    def _quinc_verifie_emplacements(self):
        transferts = self.sudo()
        emplacements = transferts.location_id | transferts.location_dest_id
        emplacements.with_env(self.env)._quinc_verifie_magasin()

    @api.model_create_multi
    def create(self, vals_list):
        transferts = super().create(vals_list)
        transferts._quinc_verifie_emplacements()
        return transferts

    def write(self, vals):
        resultat = super().write(vals)
        if {"location_id", "location_dest_id", "picking_type_id"} & vals.keys():
            self._quinc_verifie_emplacements()
        return resultat
