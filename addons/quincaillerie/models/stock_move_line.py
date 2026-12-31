from odoo import _, api, models
from odoo.exceptions import UserError

from .ecriture_directe import (
    copie_directement, cree_directement, defauts_saisis, ecrit_directement, ecriture_directe,
    traitement_d_odoo)

# Ce qui, sur une ligne faite, déplace du stock ou change ce qui a été compté.
CHAMPS_D_UNE_LIGNE_FAITE = {
    "quantity", "quantity_product_uom", "product_uom_id", "product_id", "quant_id",
    "location_id", "location_dest_id", "lot_id", "package_id", "result_package_id",
    "owner_id", "move_id", "picking_id", "state"}


class StockMoveLine(models.Model):
    _inherit = "stock.move.line"

    @api.model
    def default_get(self, fields_list):
        return defauts_saisis(self, super().default_get(fields_list))

    def copy(self, default=None):
        if ecriture_directe(self):
            return copie_directement(self, default)
        return super().copy(default)

    def _quinc_verifie_emplacements(self):
        lignes = self.sudo()
        emplacements = lignes.location_id | lignes.location_dest_id
        emplacements.with_env(self.env)._quinc_verifie_magasin()

    def _quinc_verifie_mouvement(self):
        """Hors propriétaire, une ligne porte sur l'article de son mouvement. En
        transit, elle en suit aussi le trajet, à un rayon du magasin près : c'est
        la ligne qui déplace le stock, et le transfert suit le mouvement."""
        if not self.env["stock.move"]._quinc_hors_proprietaire():
            return
        for ligne in self.sudo():
            mouvement = ligne.move_id
            if not mouvement:
                continue
            if ligne.product_id != mouvement.product_id:
                raise UserError(_(
                    "Une ligne porte sur le même article que son mouvement (« %s »).",
                    mouvement.product_id.display_name))
            if "transit" not in (
                    ligne.location_id | ligne.location_dest_id
                    | mouvement.location_id | mouvement.location_dest_id).mapped("usage"):
                continue
            if not (ligne.location_id._child_of(mouvement.location_id)
                    and ligne.location_dest_id._child_of(mouvement.location_dest_id)):
                raise UserError(_(
                    "« %s » : une ligne garde l'origine et la destination de son mouvement "
                    "quand la marchandise passe par le transit.",
                    mouvement.product_id.display_name))

    def _free_reservation(self, *args, **kwargs):
        # Le système libère la réservation d'autrui quand le stock sort quand
        # même, y compris celle d'un envoi direct du propriétaire. Sans cela,
        # une vente en caisse ne sortirait pas le stock, sans erreur visible.
        return super(StockMoveLine, self.sudo())._free_reservation(*args, **kwargs)

    def _quinc_faites(self):
        return self.filtered(lambda l: "done" in (l.state, l.move_id.state))

    @api.model_create_multi
    def create(self, vals_list):
        if ecriture_directe(self):
            return cree_directement(self, vals_list)
        Mouvement = self.env["stock.move"]
        # Avant, pour que ce refus précède les erreurs de la valorisation, en tenant
        # compte du document fourni par une valeur par défaut ; et après.
        documents = self.default_get(["move_id", "picking_id"])
        for vals in ({**documents, **vals} for vals in vals_list):
            if (vals.get("state") == "done"
                    or Mouvement.browse(vals.get("move_id")).state == "done"
                    or self.env["stock.picking"].browse(
                        vals.get("picking_id")).state == "done"):
                Mouvement._quinc_refuse_correction()
        lignes = super().create(vals_list)
        if lignes._quinc_faites():
            Mouvement._quinc_refuse_correction()
        lignes._quinc_verifie_emplacements()
        lignes._quinc_verifie_mouvement()
        return lignes

    def write(self, vals):
        if ecriture_directe(self):
            return ecrit_directement(self, vals)
        if CHAMPS_D_UNE_LIGNE_FAITE & vals.keys() and (
                vals.get("state") == "done" or self._quinc_faites()
                or self.env["stock.move"].browse(vals.get("move_id")).state == "done"):
            self.env["stock.move"]._quinc_refuse_correction()
        # Avant aussi : modifier une ligne validée déplace du stock aux
        # emplacements qu'elle avait.
        self._quinc_verifie_emplacements()
        resultat = super().write(vals)
        self._quinc_verifie_emplacements()
        if {"location_id", "location_dest_id", "quant_id", "move_id", "product_id"} & vals.keys():
            self._quinc_verifie_mouvement()
        return resultat

    @traitement_d_odoo
    def unlink(self):
        if self._quinc_faites():
            self.env["stock.move"]._quinc_refuse_correction()
        return super().unlink()
