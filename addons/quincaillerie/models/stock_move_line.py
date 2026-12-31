from odoo import api, models

# Ce qui, sur une ligne faite, déplace du stock ou change ce qui a été compté.
CHAMPS_D_UNE_LIGNE_FAITE = {
    "quantity", "quantity_product_uom", "product_uom_id", "product_id", "quant_id",
    "location_id", "location_dest_id", "lot_id", "package_id", "result_package_id",
    "owner_id", "move_id", "picking_id", "state"}


class StockMoveLine(models.Model):
    _inherit = "stock.move.line"

    def _quinc_verifie_emplacements(self):
        lignes = self.sudo()
        emplacements = lignes.location_id | lignes.location_dest_id
        emplacements.with_env(self.env)._quinc_verifie_magasin()

    def _free_reservation(self, *args, **kwargs):
        # Le système libère la réservation d'autrui quand le stock sort quand
        # même, y compris celle d'un envoi direct du propriétaire. Sans cela,
        # une vente en caisse ne sortirait pas le stock, sans erreur visible.
        return super(StockMoveLine, self.sudo())._free_reservation(*args, **kwargs)

    def _quinc_faites(self):
        return self.filtered(lambda l: "done" in (l.state, l.move_id.state))

    @api.model_create_multi
    def create(self, vals_list):
        Mouvement = self.env["stock.move"]
        # Avant, pour que ce refus précède les erreurs de la valorisation ; après,
        # parce que le contexte peut fournir des valeurs par défaut.
        for vals in vals_list:
            if (vals.get("state") == "done"
                    or Mouvement.browse(vals.get("move_id")).state == "done"
                    or self.env["stock.picking"].browse(
                        vals.get("picking_id")).state == "done"):
                Mouvement._quinc_refuse_correction()
        lignes = super().create(vals_list)
        if lignes._quinc_faites():
            Mouvement._quinc_refuse_correction()
        lignes._quinc_verifie_emplacements()
        return lignes

    def write(self, vals):
        if CHAMPS_D_UNE_LIGNE_FAITE & vals.keys() and (
                vals.get("state") == "done" or self._quinc_faites()
                or self.env["stock.move"].browse(vals.get("move_id")).state == "done"):
            self.env["stock.move"]._quinc_refuse_correction()
        # Avant aussi : modifier une ligne validée déplace du stock aux
        # emplacements qu'elle avait.
        self._quinc_verifie_emplacements()
        resultat = super().write(vals)
        self._quinc_verifie_emplacements()
        return resultat

    def unlink(self):
        if self._quinc_faites():
            self.env["stock.move"]._quinc_refuse_correction()
        return super().unlink()
