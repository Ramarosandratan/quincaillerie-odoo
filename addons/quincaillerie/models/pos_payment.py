"""Les paiements d'un ticket de caisse.

Ils disent qu'un devis encaissé n'est pas à crédit (voir sale_credit.py). Hors propriétaire,
seule la caisse les enregistre, en envoyant ses ventes (`sync_from_ui`), et seulement sur une
vente pas encore encaissée.
"""
from odoo import api, models
from odoo.exceptions import AccessError

from .sale_credit import CLE_ENCAISSEMENT, MARQUE_ENCAISSEMENT
from .sale_order import _appel_du_client

ENCAISSEES = ("paid", "done", "invoiced")


def en_encaissement(env):
    """Vrai pendant que la caisse enregistre ses ventes."""
    return env.context.get(CLE_ENCAISSEMENT) is MARQUE_ENCAISSEMENT


class PosPayment(models.Model):
    _inherit = "pos.payment"

    def _quinc_verifie_la_caisse(self):
        """Un envoi de la caisse peut désigner le paiement d'une autre vente : sa marque ne
        suffit pas, la vente doit être encore ouverte."""
        if not _appel_du_client(self.env):
            return
        if not en_encaissement(self.env) or any(
                paiement.pos_order_id.state in ENCAISSEES for paiement in self.sudo()):
            raise AccessError(self.env._(
                "Un paiement s'enregistre à la caisse, et ne change plus une fois la vente "
                "encaissée. Pour rembourser, faites un retour à la caisse ; pour corriger, "
                "demandez au propriétaire."))

    @api.model_create_multi
    def create(self, vals_list):
        self.browse()._quinc_verifie_la_caisse()
        paiements = super().create(vals_list)
        paiements._quinc_verifie_la_caisse()
        return paiements

    def write(self, vals):
        self._quinc_verifie_la_caisse()
        resultat = super().write(vals)
        # Il a pu passer à une vente encaissée.
        self._quinc_verifie_la_caisse()
        return resultat

    def unlink(self):
        self._quinc_verifie_la_caisse()
        return super().unlink()
