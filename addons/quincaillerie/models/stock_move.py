"""La valorisation du stock lit le prix d'achat. C'est un calcul du système :
il se fait en superutilisateur, pour que le vendeur et le magasinier puissent
livrer et réceptionner sans voir ce prix. Les droits sur le transfert ont déjà
été vérifiés à ce stade."""
from odoo import api, models

from .stock_location import GROUPE_MAGASINIER, GROUPE_VENDEUR

# Ce qu'un devis confirmé reporte sur sa livraison : la demande, jamais la
# quantité sortie du stock.
CHAMPS_DU_DEVIS = {"product_uom_qty", "date_deadline", "product_packaging_id"}


class StockMove(models.Model):
    _inherit = "stock.move"

    def _quinc_verifie_emplacements(self):
        mouvements = self.sudo()
        emplacements = mouvements.location_id | mouvements.location_dest_id
        emplacements.with_env(self.env)._quinc_verifie_magasin()

    def _quinc_sudo_devis(self):
        """Les mouvements en superutilisateur si l'utilisateur, simple vendeur,
        peut modifier tous les devis dont ils viennent ; sinon, inchangés."""
        user = self.env.user
        if (self.env.su or not self or not user.has_group(GROUPE_VENDEUR)
                or user.has_group(GROUPE_MAGASINIER)):
            return self
        mouvements = self.sudo()
        if not all(mouvement.sale_line_id for mouvement in mouvements):
            return self
        self.check_access("read")
        mouvements.sale_line_id.order_id.with_env(self.env).check_access("write")
        return mouvements

    @api.model_create_multi
    def create(self, vals_list):
        mouvements = super().create(vals_list)
        mouvements._quinc_verifie_emplacements()
        return mouvements

    def write(self, vals):
        # Modifier un devis confirmé, ou l'encaisser, met à jour la livraison
        # prévue. Le vendeur n'a pas d'autre écriture sur les mouvements.
        if vals.keys() <= CHAMPS_DU_DEVIS and not (
                "product_uom_qty" in vals and "done" in self.sudo().mapped("state")):
            self = self._quinc_sudo_devis()
        # Avant (un mouvement de l'autre magasin ne se modifie pas) et après.
        self._quinc_verifie_emplacements()
        resultat = super().write(vals)
        self._quinc_verifie_emplacements()
        return resultat

    def _trigger_assign(self):
        # Réservation automatique par le système après une réception : elle peut
        # concerner un envoi direct préparé par le propriétaire.
        return super(StockMove, self.sudo())._trigger_assign()

    def _create_in_svl(self, forced_quantity=None):
        return super(StockMove, self.sudo())._create_in_svl(forced_quantity)

    def _create_out_svl(self, forced_quantity=None):
        return super(StockMove, self.sudo())._create_out_svl(forced_quantity)

    # Sans `api.private`, cette méthode publique serait appelable à distance,
    # en superutilisateur, sur n'importe quel mouvement.
    @api.private
    def product_price_update_before_done(self, forced_qty=None):
        return super(StockMove, self.sudo()).product_price_update_before_done(forced_qty)
