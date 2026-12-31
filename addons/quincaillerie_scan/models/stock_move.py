from odoo import models

from odoo.addons.quincaillerie.models.ecriture_directe import ecriture_directe


class StockMove(models.Model):
    _inherit = "stock.move"

    def write(self, vals):
        # La corbeille des opérations détaillées réécrit « à faire » sur le mouvement, le
        # plus souvent sans rien changer : seule une vraie modification est refusée.
        champ = "barcode_backorder_action"
        if (champ in vals and ecriture_directe(self)
                and set(self.mapped(champ)) <= {vals[champ]}):
            vals = {cle: valeur for cle, valeur in vals.items() if cle != champ}
        return super().write(vals)

    def _set_quantity(self):
        # Appelée quand la quantité d'un mouvement est saisie, pas par une réservation.
        resultat = super()._set_quantity()
        self.move_line_ids._quinc_suit_la_quantite()
        return resultat

    def _action_done(self, cancel_backorder=False):
        """`stock_barcodes` valide à part les mouvements soldés « sans reliquat » mais ne
        les renvoie pas : les contrôles du transit, faits ensuite, les ignoreraient."""
        soldes = self.browse() if cancel_backorder else self.filtered(
            lambda m: m.barcode_backorder_action == "skip_backorder")
        if not soldes:
            return super()._action_done(cancel_backorder=cancel_backorder)
        faits = super(StockMove, soldes)._action_done(cancel_backorder=True)
        reste = self - soldes
        return faits | super(StockMove, reste)._action_done() if reste else faits
