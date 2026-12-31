"""Seuils minimum par magasin et réassort.

Le responsable tient les seuils de ses magasins et se réapprovisionne chez l'autre.
Commander à un fournisseur, soi-même ou en automatisant un seuil, reste au
propriétaire. Le magasinier lit seulement (ir.model.access.csv).
"""
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_round

from .ecriture_directe import (
    cree_directement, defauts_saisis, ecrit_directement, ecriture_directe, sans_defauts)
from .product import GROUPE_PROPRIETAIRE
from .stock_location import GROUPES_CLOISONNES


class StockWarehouseOrderpoint(models.Model):
    _inherit = "stock.warehouse.orderpoint"

    # « Auto » passerait commande au fournisseur sans que personne ne le demande.
    trigger = fields.Selection(default="manual")

    def _quinc_hors_de_ses_magasins(self):
        """Ceux de ces seuils qui portent sur le stock d'un autre magasin."""
        user = self.env.user
        if not any(user.has_group(groupe) for groupe in GROUPES_CLOISONNES):
            return self.browse()
        return self.filtered(
            lambda s: s.warehouse_id not in user.quinc_warehouse_ids
            or s.location_id.warehouse_id != s.warehouse_id)

    def _quinc_verifie_seuils(self):
        """Hors propriétaire : ni seuil automatique, ni seuil d'un autre magasin.
        Une règle d'accès ne voit que les anciennes valeurs d'une écriture."""
        user = self.env.user
        if self.env.su or user.has_group(GROUPE_PROPRIETAIRE):
            return
        seuils = self.sudo()
        if seuils._quinc_hors_de_ses_magasins():
            raise AccessError(_("Un seuil minimum ne porte que sur le stock de votre magasin."))
        if "auto" in seuils.mapped("trigger"):
            raise AccessError(_(
                "Seul le propriétaire automatise un seuil, ou modifie un seuil automatique : "
                "il commande au fournisseur sans autre validation."))

    @api.model
    def default_get(self, fields_list):
        return defauts_saisis(self, super().default_get(fields_list))

    @api.model_create_multi
    def create(self, vals_list):
        if not ecriture_directe(self):
            return super().create(vals_list)
        seuils = cree_directement(self, vals_list)
        seuils._quinc_verifie_seuils()
        return seuils

    def write(self, vals):
        if not ecriture_directe(self):
            return super().write(vals)
        self.check_access("write")
        self._quinc_verifie_seuils()
        resultat = ecrit_directement(self, vals)
        self._quinc_verifie_seuils()
        return resultat

    def unlink(self):
        self.check_access("unlink")
        self._quinc_verifie_seuils()
        return super().unlink()

    def action_replenish(self, force_to_max=False):
        if not self.env.su and not self.env.user.has_group(GROUPE_PROPRIETAIRE):
            self.check_access("write")
            achats = self.filtered(lambda s: "buy" in s.rule_ids.mapped("action"))
            if achats:
                raise UserError(_(
                    "Seul le propriétaire commande aux fournisseurs : %s. Pour faire venir la "
                    "marchandise de l'autre magasin, choisissez sa route sur le seuil.",
                    ", ".join(achats.product_id.mapped("display_name"))))
        # Entre magasins, Odoo crée lui-même les deux bons en superutilisateur.
        return super().action_replenish(force_to_max=force_to_max)

    @api.model
    def action_open_orderpoints(self):
        # L'écran d'Odoo crée, en superutilisateur, des seuils dans tous les magasins.
        if self.env.su or self.env.user.has_group(GROUPE_PROPRIETAIRE):
            return super().action_open_orderpoints()
        return self._quinc_action_a_recommander()

    @api.model
    def _quinc_action_a_recommander(self):
        action = self.env["ir.actions.actions"]._for_xml_id("stock.action_orderpoint_replenish")
        nom = _("À recommander")
        action.update({
            "name": nom,
            # Le titre de l'écran.
            "display_name": nom,
            "view_mode": "list,form",
            "views": [(self.env.ref("quincaillerie.view_quinc_a_recommander").id, "list"),
                      (False, "form")],
            "search_view_id": (
                self.env.ref("quincaillerie.view_quinc_a_recommander_recherche").id, "search"),
            "domain": self.env.user._quinc_domaine_magasins("warehouse_id") + [
                ("product_id.active", "=", True), ("qty_to_order", ">", 0)],
            "context": {"search_default_filter_not_snoozed": 1},
        })
        return action


class ProductReplenish(models.TransientModel):
    _inherit = "product.replenish"

    def launch_replenishment(self):
        # Odoo crée la commande ou les bons en superutilisateur, pour tout magasin.
        if not self.env.su and not self.env.user.has_group(GROUPE_PROPRIETAIRE):
            raise UserError(_(
                "Seul le propriétaire réapprovisionne depuis la fiche d'un article. Passez par "
                "« À recommander » ou « Demander un transfert », dans « Stock du magasin »."))
        return super().launch_replenishment()


class StockRule(models.Model):
    _inherit = "stock.rule"

    @api.model
    def _run_buy(self, procurements):
        # Odoo crée la commande en superutilisateur, mais avec le contexte de celui dont
        # l'action la déclenche : ses `default_*` la confirmeraient ou la rempliraient.
        return super(StockRule, sans_defauts(self))._run_buy([
            (self._quinc_unites_d_achat(besoin), regle)
            for besoin, regle in procurements])

    @api.model
    def _run_pull(self, procurements):
        # De même pour les mouvements d'une vente, d'un devis ou d'un transfert.
        return super(StockRule, sans_defauts(self))._run_pull(procurements)

    def _run_push(self, move):
        return super(StockRule, sans_defauts(self))._run_push(sans_defauts(move))

    @api.model
    def _quinc_unites_d_achat(self, besoin):
        """Le besoin d'un seuil, arrondi au-dessus à un nombre entier d'unités
        d'achat : on n'achète pas 0,26 rouleau."""
        achat = besoin.product_id.uom_po_id
        if not besoin.values.get("orderpoint_id") or achat == besoin.product_uom:
            return besoin
        nombre = float_round(
            besoin.product_uom._compute_quantity(besoin.product_qty, achat, round=False),
            precision_rounding=1, rounding_method="UP")
        return besoin._replace(
            product_qty=achat._compute_quantity(nombre, besoin.product_uom))
