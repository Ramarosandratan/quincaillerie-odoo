"""La fin de journée d'un magasin : ce que le responsable doit trouver, et les crédits du jour."""
from datetime import datetime, time, timedelta

import pytz
from markupsafe import Markup

from odoo import api, fields, models

from .account_move import FUSEAU, aujourd_hui, verifie_responsable
from .pos_payment import ENCAISSEES


class QuincFinDeJournee(models.TransientModel):
    """Rien n'est enregistré que le magasin et le jour. Les montants se calculent avec les
    droits de celui qui regarde (sauf les mouvements d'espèces), après le contrôle de son rôle et
    du magasin : changer le magasin, ou lire la fiche d'un autre, ne les donne pas."""
    _name = "quinc.fin.de.journee"
    _description = "Fin de journée"

    warehouse_id = fields.Many2one(
        "stock.warehouse", string="Magasin", required=True,
        default=lambda self: self.env.user._quinc_magasin_pour(self.env.company))
    jour = fields.Date("Jour", required=True, default=lambda self: aujourd_hui(self))
    currency_id = fields.Many2one(
        related="warehouse_id.company_id.currency_id", related_sudo=False)
    caisse = fields.Monetary(
        "Ventes de la caisse", compute="_compute_montants",
        help="Ce que les clients ont payé au comptoir, tous moyens de paiement, retours "
             "déduits. Le fond de caisse n'y est pas.")
    ecarts = fields.Monetary(
        "Écarts de caisse", compute="_compute_montants",
        help="Espèces comptées moins espèces attendues, pour les caisses clôturées ce jour-là. "
             "Négatif : il manque de l'argent.")
    mouvements = fields.Monetary(
        "Entrées et sorties d'espèces", compute="_compute_montants",
        help="L'argent mis dans la caisse ou retiré ce jour-là, hors ventes.")
    reglements = fields.Monetary(
        "Règlements des clients", compute="_compute_montants",
        help="Ce que les clients ont payé ce jour-là sur leurs factures à crédit.")
    total_a_trouver = fields.Monetary(
        "Total à trouver", compute="_compute_montants",
        help="Ventes de la caisse, entrées et sorties d'espèces et règlements des clients, avant "
             "les écarts.")
    nouveaux_credits = fields.Monetary(
        "Nouveaux crédits accordés", compute="_compute_montants",
        help="Les commandes confirmées ce jour-là, moins ce qui en a été payé à la caisse.")
    detail = fields.Html("Détail", compute="_compute_montants")

    @api.constrains("warehouse_id")
    def _quinc_verifie_acces(self):
        # Aussi en superutilisateur : seul compte l'utilisateur qui demande.
        verifie_responsable(self.env, self.warehouse_id, self.env._(
            "La fin de journée d'un magasin est réservée à son responsable et au propriétaire."))

    @api.depends("warehouse_id", "jour")
    @api.depends_context("uid")
    def _compute_montants(self):
        for fiche in self:
            if not fiche.warehouse_id or not fiche.jour:
                fiche.update({
                    "caisse": 0, "mouvements": 0, "ecarts": 0, "reglements": 0, "total_a_trouver": 0,
                    "nouveaux_credits": 0, "detail": False})
                continue
            fiche._quinc_verifie_acces()
            par_moyen = fiche._quinc_caisse_par_moyen()
            caisse = sum(montant for _moyen, montant in par_moyen)
            reglements = sum(fiche._quinc_reglements().mapped("amount_company_currency_signed"))
            mouvements = sum(fiche._quinc_mouvements_de_caisse().mapped("amount"))
            fiche.update({
                "caisse": caisse,
                "mouvements": mouvements,
                "ecarts": sum(fiche._quinc_sessions([
                    ("state", "=", "closed"), *fiche._quinc_ce_jour("stop_at"),
                ]).mapped("cash_register_difference")),
                "reglements": reglements,
                "total_a_trouver": caisse + mouvements + reglements,
                "nouveaux_credits": fiche._quinc_credits_du_jour(),
                "detail": fiche._quinc_detail(par_moyen),
            })

    def _quinc_ce_jour(self, champ):
        """Ce jour à Madagascar, pour un champ enregistré en temps universel."""
        fuseau = pytz.timezone(FUSEAU)
        debut, fin = (
            fuseau.localize(datetime.combine(jour, time.min)).astimezone(pytz.utc).replace(
                tzinfo=None) for jour in (self.jour, self.jour + timedelta(days=1)))
        return [(champ, ">=", debut), (champ, "<", fin)]

    def _quinc_sessions(self, domaine):
        return self.env["pos.session"].search([
            ("config_id.picking_type_id.warehouse_id", "=", self.warehouse_id.id), *domaine])

    def _quinc_caisse_par_moyen(self):
        """Un moyen de paiement sans journal ne fait rien entrer : c'est une vente à crédit."""
        return self.env["pos.payment"]._read_group([
            ("pos_order_id.config_id.picking_type_id.warehouse_id", "=", self.warehouse_id.id),
            ("pos_order_id.state", "in", list(ENCAISSEES)),
            ("payment_method_id.journal_id", "!=", False),
            *self._quinc_ce_jour("payment_date")], ["payment_method_id"], ["amount:sum"])

    def _quinc_mouvements_de_caisse(self):
        """En superutilisateur, après `_quinc_verifie_acces` : aucun rôle de magasin ne lit les
        relevés. Odoo nomme un mouvement « session-sens-motif » ; les lignes de la clôture, la
        vente et l'écart, ont un autre libellé."""
        return self.env["account.bank.statement.line"].sudo().search([
            ("pos_session_id.config_id.picking_type_id.warehouse_id", "=", self.warehouse_id.id),
            *self._quinc_ce_jour("create_date")]).filtered(
                lambda ligne: (ligne.payment_ref or "").startswith(
                    f"{ligne.pos_session_id.name}-"))

    def _quinc_reglements(self):
        return self.env["account.payment"].search([
            ("journal_id.quinc_warehouse_id", "=", self.warehouse_id.id),
            ("state", "in", ("in_process", "paid")), ("date", "=", self.jour)])

    def _quinc_credits_du_jour(self):
        total = 0
        for commande in self.env["sale.order"].search([
                ("warehouse_id", "=", self.warehouse_id.id), ("state", "=", "sale"),
                *self._quinc_ce_jour("date_order")]):
            paye = sum(
                sum(ligne.pos_order_line_ids._quinc_reglees(ligne.product_id).mapped(
                    "price_subtotal_incl")) for ligne in commande.order_line)
            total += commande.currency_id._convert(
                max(commande.amount_total - paye, 0), self.currency_id, commande.company_id,
                self.jour)
        return total

    def _quinc_detail(self, par_moyen):
        lignes = Markup().join(
            Markup("<tr><td>%s</td><td class='text-end'>%s</td></tr>") % (
                moyen.name, self.currency_id.format(montant)) for moyen, montant in par_moyen)
        tableau = Markup(
            "<table class='table table-sm'><thead><tr><th>%s</th><th class='text-end'>%s</th>"
            "</tr></thead><tbody>%s</tbody></table>") % (
                self.env._("Caisse, par moyen de paiement"), self.env._("Montant"),
                lignes or Markup("<tr><td colspan='2'>%s</td></tr>") % self.env._(
                    "Aucune vente encaissée."))
        if self._quinc_sessions([("state", "!=", "closed")]):
            tableau += Markup("<p>%s</p>") % self.env._(
                "La caisse de ce magasin est encore ouverte : ces montants peuvent changer, et "
                "les écarts viennent à la clôture.")
        return tableau
