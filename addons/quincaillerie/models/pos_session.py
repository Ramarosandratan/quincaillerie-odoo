from odoo import models

from .ecriture_directe import sans_defauts


class PosSession(models.Model):
    _inherit = "pos.session"

    def _load_pos_data_relations(self, model, response):
        super()._load_pos_data_relations(model, response)
        # La caisse ne garde que les champs déclarés ici : sans cela, l'absence
        # du prix d'achat ferait planter la fiche d'information d'un article.
        if model == "product.product":
            response[model]["relations"].setdefault("standard_price", {
                "name": "standard_price", "type": "float",
                "compute": False, "related": False,
            })

    def _create_picking_at_end_of_session(self):
        # Même sortie de stock par le système que dans pos_order.py, quand la
        # société la fait à la clôture.
        self.check_access("write")
        super(PosSession, sans_defauts(self.sudo()))._create_picking_at_end_of_session()
        self.sudo().picking_ids.with_env(self.env)._quinc_verifie_emplacements_complets()
