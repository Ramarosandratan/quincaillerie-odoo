from odoo import api, models

from .sale_order import CLE_FLUX_DEVIS, MARQUE_FLUX_DEVIS
from .stock_location import GROUPE_MAGASINIER, GROUPE_VENDEUR


class StockPicking(models.Model):
    _inherit = "stock.picking"

    def _quinc_flux_devis_du_vendeur(self):
        """Vrai si un simple vendeur est en train de modifier un devis, et non
        s'il appelle directement une méthode du stock."""
        user = self.env.user
        return (not self.env.su
                and self.env.context.get(CLE_FLUX_DEVIS) is MARQUE_FLUX_DEVIS
                and user.has_group(GROUPE_VENDEUR)
                and not user.has_group(GROUPE_MAGASINIER))

    def _quinc_livraisons_du_devis(self):
        """Pendant une modification de devis par un simple vendeur : ceux de ces
        transferts qui restent à livrer et ne contiennent que des articles de ses
        devis, en superutilisateur, et les autres transferts en cours."""
        self.check_access("read")
        self.move_ids.sale_line_id.order_id.check_access("write")
        en_cours = self.sudo().filtered(lambda t: t.state not in ("done", "cancel"))
        livraisons = en_cours.filtered(
            lambda t: t.move_ids.sale_line_id and all(
                m._quinc_a_livrer_pour_un_devis()
                for m in t.move_ids if m.state != "cancel"))
        return livraisons, (en_cours - livraisons).with_env(self.env)

    def action_cancel(self):
        if not self._quinc_flux_devis_du_vendeur():
            return super().action_cancel()
        livraisons, autres = self._quinc_livraisons_du_devis()
        # Un retour attendu, un article ajouté par le magasinier : refusé.
        autres.check_access("write")
        return super(StockPicking, livraisons).action_cancel()

    def action_assign(self):
        if not self._quinc_flux_devis_du_vendeur():
            return super().action_assign()
        # Réserver le reste ne doit pas bloquer l'encaissement d'un devis : ce
        # qui n'en vient pas est laissé au magasinier.
        livraisons, _autres = self._quinc_livraisons_du_devis()
        return super(StockPicking, livraisons).action_assign() if livraisons else True

    def activity_schedule(self, *args, **kwargs):
        # Changer l'adresse d'un devis dépose une note sur sa livraison.
        if self._quinc_flux_devis_du_vendeur():
            self = self._quinc_livraisons_du_devis()[0]
        return super(StockPicking, self).activity_schedule(*args, **kwargs)

    def _quinc_verifie_emplacements(self):
        transferts = self.sudo()
        emplacements = transferts.location_id | transferts.location_dest_id
        emplacements.with_env(self.env)._quinc_verifie_magasin()

    def _quinc_verifie_emplacements_complets(self):
        """Les transferts, leurs mouvements et leurs lignes, avec les droits de
        l'utilisateur : pour ce que le système vient de créer."""
        transferts = self.sudo()
        for enregistrements in (transferts, transferts.move_ids, transferts.move_line_ids):
            enregistrements.with_env(self.env)._quinc_verifie_emplacements()

    @api.model_create_multi
    def create(self, vals_list):
        transferts = super().create(vals_list)
        transferts._quinc_verifie_emplacements()
        return transferts

    def write(self, vals):
        if vals.keys() == {"partner_id"} and self._quinc_flux_devis_du_vendeur():
            self = self._quinc_livraisons_du_devis()[0]
        if not {"location_id", "location_dest_id", "picking_type_id", "move_ids",
                "move_ids_without_package"} & vals.keys():
            return super().write(vals)
        # Les emplacements du bon se reportent sur ses mouvements.
        with self.move_ids._quinc_garde_transfert():
            resultat = super().write(vals)
        if {"location_id", "location_dest_id", "picking_type_id"} & vals.keys():
            self._quinc_verifie_emplacements()
        return resultat
