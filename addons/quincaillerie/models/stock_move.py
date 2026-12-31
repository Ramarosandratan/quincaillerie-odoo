"""La valorisation du stock lit le prix d'achat. C'est un calcul du système :
il se fait en superutilisateur, pour que le vendeur et le magasinier puissent
livrer et réceptionner sans voir ce prix. Les droits sur le transfert ont déjà
été vérifiés à ce stade."""
from odoo import api, models

# Ce qu'un devis confirmé reporte sur sa livraison : la demande, jamais la
# quantité sortie du stock.
CHAMPS_DU_DEVIS = {"product_uom_qty", "date_deadline", "product_packaging_id"}


class StockMove(models.Model):
    _inherit = "stock.move"

    def _quinc_verifie_emplacements(self):
        mouvements = self.sudo()
        emplacements = mouvements.location_id | mouvements.location_dest_id
        emplacements.with_env(self.env)._quinc_verifie_magasin()

    def _quinc_mouvements_du_devis(self):
        """Pendant une modification de devis par un simple vendeur : ceux de ces
        mouvements qui restent à livrer pour ses devis, en superutilisateur. Les
        autres (faits, annulés, retours) sont écartés : le devis n'y change rien.
        Sinon, les mouvements inchangés."""
        if not self or not self.env["stock.picking"]._quinc_flux_devis_du_vendeur():
            return self
        self.check_access("read")
        self.sale_line_id.order_id.check_access("write")
        return self.sudo().filtered(lambda m: m._quinc_a_livrer_pour_un_devis())

    def _quinc_a_livrer_pour_un_devis(self):
        self.ensure_one()
        return bool(
            self.sale_line_id and self.picking_type_id.code == "outgoing"
            and not self.origin_returned_move_id and self.state not in ("done", "cancel"))

    @api.model_create_multi
    def create(self, vals_list):
        mouvements = super().create(vals_list)
        mouvements._quinc_verifie_emplacements()
        return mouvements

    def write(self, vals):
        if vals.keys() <= CHAMPS_DU_DEVIS:
            self = self._quinc_mouvements_du_devis()
        # Odoo ne vérifie qu'après avoir déjà rédigé des messages de suivi.
        self.check_access("write")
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
