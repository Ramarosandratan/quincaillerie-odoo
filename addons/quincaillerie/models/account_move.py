"""Le magasin d'une facture, et le règlement qu'y enregistre le responsable."""
import math

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .ecriture_directe import contexte_neuf
from .product import _decide_seul

GROUPE_RESPONSABLE = "quincaillerie.group_quinc_responsable"

# Les deux magasins sont à Madagascar : le jour d'un règlement ne dépend ni de la machine ni
# des préférences de celui qui l'enregistre.
FUSEAU = "Indian/Antananarivo"


def aujourd_hui(modele):
    return fields.Date.context_today(modele.with_context(tz=FUSEAU))


def verifie_responsable(env, magasins, message):
    """Le responsable de ces magasins, ou le propriétaire."""
    if _decide_seul(env):
        return
    if (not env.user.has_group(GROUPE_RESPONSABLE)
            or not magasins or magasins - env.user.quinc_warehouse_ids):
        raise AccessError(message)


class AccountMove(models.Model):
    _name = "account.move"
    _inherit = ["quinc.comptabilite.reservee", "account.move"]

    quinc_warehouse_id = fields.Many2one(
        "stock.warehouse", string="Magasin", index=True,
        help="Le magasin qui a vendu, d'après la commande ou la caisse. Ses vendeurs et son "
             "responsable voient la facture ; sans magasin, seul le propriétaire la voit.")

    @api.model_create_multi
    def create(self, vals_list):
        factures = super().create(vals_list)
        factures._quinc_rattache_au_magasin()
        return factures

    def _quinc_rattache_au_magasin(self):
        """Le magasin vient du document d'origine. Seul le propriétaire en choisit un autre :
        pour quelqu'un d'autre, Odoo a pu prendre une valeur du contexte."""
        for facture in self.sudo().filtered(lambda f: f.is_sale_document(include_receipts=True)):
            if facture.quinc_warehouse_id and _decide_seul(self.env):
                continue
            origine = facture._quinc_magasin_d_origine()
            if facture.quinc_warehouse_id != origine:
                facture.quinc_warehouse_id = origine

    def _quinc_magasin_d_origine(self):
        """Celui de la caisse, sinon celui de la commande, sinon celui de la facture qu'un avoir
        corrige. Aucun si la facture en réunit plusieurs."""
        self.ensure_one()
        for magasins in (
                self.pos_order_ids.session_id.config_id.picking_type_id.warehouse_id,
                self.line_ids.sale_line_ids.order_id.warehouse_id,
                self.reversed_entry_id.quinc_warehouse_id):
            if magasins:
                return magasins if len(magasins) == 1 else magasins.browse()
        return self.env["stock.warehouse"]

    def action_quinc_enregistrer_reglement(self, montant, reference=None):
        """Le responsable du magasin encaisse tout ou partie de cette facture, aujourd'hui, dans
        le journal des règlements du magasin. `reference` : un numéro de chèque ou de
        transaction."""
        self.ensure_one()
        self.check_access("read")
        verifie_responsable(self.env, self.quinc_warehouse_id, self.env._(
            "Seul le responsable du magasin, ou le propriétaire, enregistre un règlement."))
        if (self.move_type != "out_invoice" or self.state != "posted"
                or self.payment_state not in ("not_paid", "partial")):
            raise UserError(self.env._(
                "Un règlement s'enregistre sur une facture client validée et pas encore payée."))
        monnaie = self.company_id.currency_id
        if self.currency_id != monnaie:
            if _decide_seul(self.env):
                raise UserError(self.env._(
                    "Cette facture est en %(autre)s, et ce bouton n'encaisse que des %(monnaie)s. "
                    "Utilisez le bouton « Payer » d'Odoo.",
                    autre=self.currency_id.name, monnaie=monnaie.name))
            raise UserError(self.env._(
                "Cette facture n'est pas en %s : demandez au propriétaire.", monnaie.name))
        if (isinstance(montant, bool) or not isinstance(montant, (int, float))
                or not math.isfinite(montant)):
            raise UserError(self.env._("Le montant du règlement doit être un nombre."))
        montant = monnaie.round(montant)
        if monnaie.compare_amounts(montant, 0) <= 0:
            raise UserError(self.env._("Le montant du règlement doit être positif."))
        if monnaie.compare_amounts(montant, self.amount_residual) > 0:
            raise UserError(self.env._(
                "Il ne reste que %s à payer sur cette facture.",
                monnaie.format(self.amount_residual)))
        if reference and not isinstance(reference, str):
            raise UserError(self.env._("La référence du règlement est un texte."))
        return self._quinc_enregistre_le_reglement(
            montant, (reference or "").strip()).with_env(self.env)

    def _quinc_enregistre_le_reglement(self, montant, reference):
        """L'appelant a contrôlé l'utilisateur, la facture et le montant. Deux règlements au même
        instant écrivent la même facture : Odoo fait recommencer le second, qui revoit alors le
        reste dû."""
        facture = contexte_neuf(self).with_company(self.company_id).sudo()
        journal = facture.env["account.journal"].search(
            [("quinc_warehouse_id", "=", facture.quinc_warehouse_id.id)])
        if not facture.quinc_warehouse_id or not journal:
            raise UserError(self.env._(
                "Cette facture n'a pas de magasin, ou son magasin n'a pas de journal de "
                "règlements clients. Le propriétaire choisit le magasin sur la facture."))
        return facture.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=facture.ids).create({
                "journal_id": journal.id,
                "currency_id": facture.currency_id.id,
                "amount": montant,
                "payment_date": aujourd_hui(facture),
                "payment_difference_handling": "open",
                "communication": " - ".join(filter(None, (facture.name, reference))),
            })._create_payments()


class AccountMoveLine(models.Model):
    _name = "account.move.line"
    _inherit = ["quinc.comptabilite.reservee", "account.move.line"]
