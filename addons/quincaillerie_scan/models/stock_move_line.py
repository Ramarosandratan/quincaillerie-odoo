from odoo import models

from odoo.addons.quincaillerie.models.ecriture_directe import (
    CHAMPS_SAISIS, CHAMPS_SANS_DEFAUT, ecriture_directe)
from odoo.addons.quincaillerie.models.stock_move_line import CHAMPS_D_UNE_LIGNE_FAITE

# Les deux champs que le scan remplit sur une ligne. La quantité lue a le même sens et
# les mêmes contrôles que la quantité faite, que l'utilisateur saisit déjà ; elle se
# modifie aussi dans la fenêtre des opérations détaillées. L'état de lecture ne sert
# qu'à l'écran de scan.
CHAMPS_SAISIS["stock.move.line"].update({"qty_picked", "barcode_scan_state"})
CHAMPS_D_UNE_LIGNE_FAITE.add("qty_picked")
CHAMPS_SANS_DEFAUT["stock.move.line"].add("qty_picked")


class StockMoveLine(models.Model):
    _inherit = "stock.move.line"

    def write(self, vals):
        resultat = super().write(vals)
        if "quantity" in vals and "qty_picked" not in vals:
            # Le propriétaire écrit aussi en réservant du stock : une augmentation ne dit
            # pas que l'article a été lu. Pour les autres, c'est toujours une saisie.
            corrigees = self if ecriture_directe(self) else self.filtered(
                lambda l: l.qty_picked > l.quantity)
            corrigees._quinc_suit_la_quantite()
        return resultat

    def _quinc_suit_la_quantite(self):
        """`stock_move_line_qty_picked` valide la quantité lue : corriger la quantité
        d'une ligne déjà cochée resterait sans effet."""
        for ligne in self:
            if (ligne.picked and ligne.state not in ("done", "cancel")
                    and ligne.qty_picked != ligne.quantity):
                ligne.qty_picked = ligne.quantity
