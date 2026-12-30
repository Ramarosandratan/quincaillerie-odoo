"""La valorisation du stock lit le prix d'achat. C'est un calcul du système :
il se fait en superutilisateur, pour que le vendeur et le magasinier puissent
livrer et réceptionner sans voir ce prix. Les droits sur le transfert ont déjà
été vérifiés à ce stade."""
from odoo import api, models


class StockMove(models.Model):
    _inherit = "stock.move"

    def _create_in_svl(self, forced_quantity=None):
        return super(StockMove, self.sudo())._create_in_svl(forced_quantity)

    def _create_out_svl(self, forced_quantity=None):
        return super(StockMove, self.sudo())._create_out_svl(forced_quantity)

    # Sans `api.private`, cette méthode publique serait appelable à distance,
    # en superutilisateur, sur n'importe quel mouvement.
    @api.private
    def product_price_update_before_done(self, forced_qty=None):
        return super(StockMove, self.sudo()).product_price_update_before_done(forced_qty)
