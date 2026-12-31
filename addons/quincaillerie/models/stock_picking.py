from odoo import api, models


class StockPicking(models.Model):
    _inherit = "stock.picking"

    # Changer l'adresse d'un devis confirmé dépose une note sur la livraison,
    # que le vendeur lit sans pouvoir l'écrire. Même réglage que les devis.
    _mail_post_access = "read"

    def _quinc_sudo_devis(self):
        """Les transferts en superutilisateur s'ils livrent les devis d'un simple
        vendeur (voir stock_move.py) ; sinon, inchangés."""
        if self.env.su or not all(t.move_ids.sale_line_id for t in self.sudo()):
            return self
        mouvements = self.sudo().move_ids.filtered("sale_line_id")
        if not mouvements.with_env(self.env)._quinc_sudo_devis().env.su:
            return self
        self.check_access("read")
        return self.sudo()

    def action_cancel(self):
        # Annuler un devis annule sa livraison.
        return super(StockPicking, self._quinc_sudo_devis()).action_cancel()

    def action_assign(self):
        # Encaisser une partie d'un devis réserve de nouveau le reste.
        return super(StockPicking, self._quinc_sudo_devis()).action_assign()

    def _quinc_verifie_emplacements(self):
        transferts = self.sudo()
        emplacements = transferts.location_id | transferts.location_dest_id
        emplacements.with_env(self.env)._quinc_verifie_magasin()

    @api.model_create_multi
    def create(self, vals_list):
        transferts = super().create(vals_list)
        transferts._quinc_verifie_emplacements()
        return transferts

    def write(self, vals):
        if vals.keys() == {"partner_id"}:
            # Le devis reporte son adresse de livraison.
            self = self._quinc_sudo_devis()
        resultat = super().write(vals)
        if {"location_id", "location_dest_id", "picking_type_id"} & vals.keys():
            self._quinc_verifie_emplacements()
        return resultat
