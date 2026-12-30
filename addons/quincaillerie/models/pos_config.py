from odoo import models

from .product import GROUPE_PROPRIETAIRE


class PosConfig(models.Model):
    _inherit = "pos.config"

    def _load_pos_data(self, data):
        resultat = super()._load_pos_data(data)
        # La caisse reçoit un coût nul hors propriétaire : la rubrique des
        # marges afficherait 100 %, quel que soit le réglage de la caisse.
        if not self.env.user.has_group(GROUPE_PROPRIETAIRE):
            resultat["data"][0]["is_margins_costs_accessible_to_every_user"] = False
        return resultat
