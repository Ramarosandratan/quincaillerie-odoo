from odoo import api, models

from .product import GROUPE_PROPRIETAIRE


class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    @api.depends_context("uid")
    def _compute_display_name(self):
        # Le nom d'une commande se lit depuis sa réception, et Odoo y ajoute le
        # montant si le contexte, choisi par l'appelant, le demande.
        if (not self.env.context.get("show_total_amount")
                or self.env.user.has_group(GROUPE_PROPRIETAIRE)):
            return super()._compute_display_name()
        sans_montant = self.with_context(show_total_amount=False)
        super(PurchaseOrder, sans_montant)._compute_display_name()
        for commande, vue in zip(self, sans_montant):
            commande.display_name = vue.display_name
