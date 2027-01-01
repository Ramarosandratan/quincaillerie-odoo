"""La comptabilité ne s'écrit pas à la main, sauf par le propriétaire.

Le responsable crée une facture et enregistre un règlement par deux boutons (sale_order.py,
account_move.py), qui contrôlent son rôle et son magasin puis écrivent pour lui. Il n'a aucun
groupe comptable d'Odoo : tout le reste est refusé ici, même si un groupe était donné par erreur.
"""
from odoo import api, fields, models
from odoo.exceptions import AccessError

from .ecriture_directe import defauts_saisis, ecriture_directe

LECTEURS_COMPTABLES = "account.group_account_invoice,account.group_account_readonly"


class QuincComptabiliteReservee(models.AbstractModel):
    """Aucune création, écriture ou suppression demandée par un autre que le propriétaire, y
    compris par une copie ou une importation. Odoo écrit en superutilisateur, ou pendant un
    traitement marqué : ouvrir, tenir et clôturer une caisse reste possible."""
    _name = "quinc.comptabilite.reservee"
    _description = "Comptabilité réservée au propriétaire"

    @api.model
    def default_get(self, fields_list):
        # Odoo écrit ici en superutilisateur, mais au nom de l'utilisateur : une valeur par
        # défaut personnelle s'y appliquerait.
        return defauts_saisis(
            self.sudo(), super().default_get(fields_list), permis=set(self._fields))

    def onchange(self, values, field_names, fields_spec):
        # Odoo n'y contrôle aucun droit, et calcule en superutilisateur les champs calculés et
        # enregistrés : ils diraient ce que contient une fiche que l'on ne lit pas.
        self._quinc_verifie_comptabilite(vide=True)
        return super().onchange(values, field_names, fields_spec)

    def _quinc_verifie_comptabilite(self, vide=False):
        # Annuler une commande sans facture passe par ici sans rien écrire.
        if (self or vide) and ecriture_directe(self):
            raise AccessError(self.env._(
                "Seul le propriétaire écrit dans la comptabilité (« %s »). Le responsable du "
                "magasin passe par les boutons « Créer la facture » d'une commande et "
                "« Enregistrer un règlement » d'une facture.", self._description))

    @api.model_create_multi
    def create(self, vals_list):
        self._quinc_verifie_comptabilite(vide=True)
        return super().create(vals_list)

    def write(self, vals):
        self._quinc_verifie_comptabilite()
        return super().write(vals)

    def unlink(self):
        self._quinc_verifie_comptabilite()
        return super().unlink()


# Le contrôle vient en premier dans `_inherit` : il passe avant les méthodes d'Odoo.
# Les factures et les paiements sont dans account_move.py et account_payment.py.

class AccountPartialReconcile(models.Model):
    _name = "account.partial.reconcile"
    _inherit = ["quinc.comptabilite.reservee", "account.partial.reconcile"]


class AccountFullReconcile(models.Model):
    _name = "account.full.reconcile"
    _inherit = ["quinc.comptabilite.reservee", "account.full.reconcile"]


class AccountBankStatement(models.Model):
    _name = "account.bank.statement"
    _inherit = ["quinc.comptabilite.reservee", "account.bank.statement"]


class AccountBankStatementLine(models.Model):
    _name = "account.bank.statement.line"
    _inherit = ["quinc.comptabilite.reservee", "account.bank.statement.line"]


class AccountAccount(models.Model):
    _name = "account.account"
    _inherit = ["quinc.comptabilite.reservee", "account.account"]


class AccountTax(models.Model):
    _name = "account.tax"
    _inherit = ["quinc.comptabilite.reservee", "account.tax"]


class AccountJournal(models.Model):
    _name = "account.journal"
    _inherit = ["quinc.comptabilite.reservee", "account.journal"]

    quinc_warehouse_id = fields.Many2one(
        "stock.warehouse", string="Règlements clients du magasin", copy=False,
        index="btree_not_null",
        help="Le journal où ce magasin encaisse les règlements de ses clients.")

    # Odoo les calcule sans règle d'accès, et la caisse fait lire tous les journaux : un
    # vendeur y verrait le solde des espèces de l'autre magasin.
    kanban_dashboard = fields.Text(groups=LECTEURS_COMPTABLES)
    kanban_dashboard_graph = fields.Text(groups=LECTEURS_COMPTABLES)
    current_statement_balance = fields.Monetary(groups=LECTEURS_COMPTABLES)

    _sql_constraints = [(
        "quinc_warehouse_unique", "UNIQUE(quinc_warehouse_id)",
        "Ce magasin a déjà un journal de règlements clients.")]


# Les assistants d'Odoo. Celui de la facturation des commandes est dans sale_order.py.

class AccountPaymentRegister(models.TransientModel):
    _name = "account.payment.register"
    _inherit = ["quinc.comptabilite.reservee", "account.payment.register"]


class AccountMoveReversal(models.TransientModel):
    _name = "account.move.reversal"
    _inherit = ["quinc.comptabilite.reservee", "account.move.reversal"]


class ValidateAccountMove(models.TransientModel):
    _name = "validate.account.move"
    _inherit = ["quinc.comptabilite.reservee", "validate.account.move"]


class AutomaticEntryWizard(models.TransientModel):
    _name = "account.automatic.entry.wizard"
    _inherit = ["quinc.comptabilite.reservee", "account.automatic.entry.wizard"]


class ReSequenceWizard(models.TransientModel):
    _name = "account.resequence.wizard"
    _inherit = ["quinc.comptabilite.reservee", "account.resequence.wizard"]


class AccountMoveSendWizard(models.TransientModel):
    _name = "account.move.send.wizard"
    _inherit = ["quinc.comptabilite.reservee", "account.move.send.wizard"]

    def action_send_and_print(self, *args, **kwargs):
        # Un envoi préparé par le propriétaire est visible des vendeurs.
        self._quinc_verifie_comptabilite()
        return super().action_send_and_print(*args, **kwargs)


class AccountMoveSendBatchWizard(models.TransientModel):
    _name = "account.move.send.batch.wizard"
    _inherit = ["quinc.comptabilite.reservee", "account.move.send.batch.wizard"]

    def action_send_and_print(self, *args, **kwargs):
        self._quinc_verifie_comptabilite()
        return super().action_send_and_print(*args, **kwargs)
