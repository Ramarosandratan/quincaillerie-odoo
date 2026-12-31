from odoo import models

from .product import GROUPE_PROPRIETAIRE


class PosConfig(models.Model):
    _inherit = "pos.config"

    def _load_pos_data(self, data):
        resultat = super()._load_pos_data(data)
        # La caisse reçoit un coût nul hors propriétaire : la rubrique des
        # marges afficherait 100 %, quel que soit le réglage de la caisse.
        caisse = resultat["data"][0]
        if not self.env.user.has_group(GROUPE_PROPRIETAIRE):
            caisse["is_margins_costs_accessible_to_every_user"] = False
        # La caisse refuse une remise trop forte avant l'encaissement ; le serveur la refuse
        # de toute façon (voir pos_order.py).
        plafond = self.env.user._quinc_remise_permise(
            self.browse(caisse["id"]).company_id)
        caisse["_quinc_remise_max"] = 100 if plafond is None else plafond
        return resultat
