"""La livraison prévue suit le devis que le vendeur modifie.

Le vendeur n'a aucune écriture sur le stock. Quand Odoo reporte sur la livraison
un changement du devis (quantité, date, adresse, annulation, encaissement), les
méthodes ci-dessous l'annoncent dans le contexte, et stock.picking et stock.move
l'appliquent (voir `_quinc_livraisons_du_devis`). Un appel direct sur la
livraison reste refusé.
"""
from odoo import models

from .ecriture_directe import Marque

# Le contexte peut venir du navigateur. La marque est donc reconnue par son
# identité (`is`) : aucune valeur reçue de l'extérieur n'est cet objet.
CLE_FLUX_DEVIS = "quinc_flux_devis"
MARQUE_FLUX_DEVIS = Marque("flux-devis")


class SaleOrder(models.Model):
    _inherit = "sale.order"

    def write(self, values):
        return super(SaleOrder, self.with_context(
            **{CLE_FLUX_DEVIS: MARQUE_FLUX_DEVIS})).write(values)

    def _action_cancel(self):
        return super(SaleOrder, self.with_context(
            **{CLE_FLUX_DEVIS: MARQUE_FLUX_DEVIS}))._action_cancel()


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    def write(self, values):
        return super(SaleOrderLine, self.with_context(
            **{CLE_FLUX_DEVIS: MARQUE_FLUX_DEVIS})).write(values)
