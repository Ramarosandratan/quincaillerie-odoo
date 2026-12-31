from odoo import api, fields, models
from odoo.exceptions import AccessError

from .ecriture_directe import sans_defauts
from .product import GROUPE_PROPRIETAIRE
from .sale_order import CLE_FLUX_DEVIS, MARQUE_FLUX_DEVIS


class PosOrder(models.Model):
    _inherit = "pos.order"

    margin = fields.Monetary(groups=GROUPE_PROPRIETAIRE)
    margin_percent = fields.Float(groups=GROUPE_PROPRIETAIRE)

    @api.constrains("procurement_group_id")
    def _check_quinc_groupe(self):
        # Une vente à livrer plus tard rejoindrait la livraison d'une autre commande.
        if self.env.su or not self.env.user._quinc_est_cloisonne():
            return
        if any(vente.procurement_group_id.pos_order_id != vente
               for vente in self.sudo() if vente.procurement_group_id):
            raise AccessError(self.env._(
                "Ce groupe de livraison n'est pas celui de cette vente."))

    def _create_order_picking(self):
        # Le vendeur n'écrit pas dans le stock : c'est le système qui sort la
        # marchandise vendue, pour une commande que le vendeur peut modifier.
        self.check_access("write")
        super(PosOrder, sans_defauts(self.sudo()))._create_order_picking()
        # La destination vient de la fiche du client : elle peut désigner le
        # stock de l'autre magasin. Un refus annule la vente.
        self.sudo().picking_ids.with_env(self.env)._quinc_verifie_emplacements_complets()

    @api.model
    def sync_from_ui(self, orders):
        # Encaisser un devis réduit ou annule sa livraison (voir sale_order.py).
        return super(PosOrder, self.with_context(
            **{CLE_FLUX_DEVIS: MARQUE_FLUX_DEVIS})).sync_from_ui(orders)
