"""Ce que dit le nom d'un document à qui n'a pas le droit de le lire.

Odoo donne le nom d'une fiche liée sans contrôler aucun droit sur elle : `onchange`, le nom de
l'objet d'une activité... Or il met dans plusieurs noms le montant, le client, la référence du
fournisseur ou l'article, toujours ou quand le contexte, choisi par l'appelant, le demande. Hors
propriétaire, ces documents ne s'appellent plus que par leur numéro, ou par celui du document
qui les contient.
"""
from collections import defaultdict

from odoo import api, fields, models

from .product import _decide_seul


class QuincNomReduit(models.AbstractModel):
    _name = "quinc.nom.reduit"
    _description = "Nom réduit au numéro, hors propriétaire"

    @api.depends_context("uid")
    def _compute_display_name(self):
        # Odoo lit ces noms en superutilisateur : c'est l'utilisateur qui compte.
        if _decide_seul(self.env):
            return super()._compute_display_name()
        for fiche in self:
            fiche.display_name = fiche.sudo()._quinc_nom_reduit() or ""

    def _quinc_nom_reduit(self):
        return self.name


def _cherche_par_nom(modele, champ, operateur, valeur):
    """Cherche par le nom que voit l'utilisateur, qui n'est pas enregistré. Limite : toutes les
    fiches qu'il lit sont chargées, puis comparées une à une. C'est sans conséquence pour des
    activités ; sur des années de messages, la recherche sera lente."""
    fiches = modele.with_context(active_test=False).search([])
    return [("id", "in", fiches.filtered_domain([(champ, operateur, valeur)]).ids)]


# La réduction vient en premier dans `_inherit` : elle passe avant les noms d'Odoo.

class AccountMove(models.Model):
    _name = "account.move"
    _inherit = ["quinc.nom.reduit", "account.move"]

    def _quinc_nom_reduit(self):
        # Le numéro, ou « Facture brouillon » : ni montant, ni client, ni référence.
        return self.with_context(
            name_as_amount_total=False, input_full_display_name=False)._get_move_display_name()


class AccountMoveLine(models.Model):
    _name = "account.move.line"
    _inherit = ["quinc.nom.reduit", "account.move.line"]

    def _quinc_nom_reduit(self):
        return self.move_id and self.move_id._quinc_nom_reduit()


class AccountAnalyticLine(models.Model):
    _name = "account.analytic.line"
    _inherit = ["quinc.nom.reduit", "account.analytic.line"]

    def _quinc_nom_reduit(self):
        # Son nom est le texte de la ligne de facture.
        return (self.move_line_id._quinc_nom_reduit() if self.move_line_id
                else self.env._("Ligne analytique"))


class PurchaseOrder(models.Model):
    _name = "purchase.order"
    _inherit = ["quinc.nom.reduit", "purchase.order"]


class PurchaseOrderLine(models.Model):
    _name = "purchase.order.line"
    _inherit = ["quinc.nom.reduit", "purchase.order.line"]

    def _quinc_nom_reduit(self):
        return self.order_id.name


class PurchaseBillUnion(models.Model):
    _name = "purchase.bill.union"
    _inherit = ["quinc.nom.reduit", "purchase.bill.union"]


class PurchaseBillMatch(models.Model):
    _name = "purchase.bill.line.match"
    _inherit = ["quinc.nom.reduit", "purchase.bill.line.match"]

    def _quinc_nom_reduit(self):
        return self.purchase_order_id.name or self.account_move_id.name


class SaleOrder(models.Model):
    _name = "sale.order"
    _inherit = ["quinc.nom.reduit", "sale.order"]


class SaleOrderLine(models.Model):
    _name = "sale.order.line"
    _inherit = ["quinc.nom.reduit", "sale.order.line"]

    def _quinc_nom_reduit(self):
        return self.order_id.name


class SaleOrderOption(models.Model):
    _name = "sale.order.option"
    _inherit = ["quinc.nom.reduit", "sale.order.option"]

    def _quinc_nom_reduit(self):
        return self.order_id.name


class PosOrderLine(models.Model):
    _name = "pos.order.line"
    _inherit = ["quinc.nom.reduit", "pos.order.line"]

    def _quinc_nom_reduit(self):
        return self.order_id.name


class PosPayment(models.Model):
    _name = "pos.payment"
    _inherit = ["quinc.nom.reduit", "pos.payment"]

    def _quinc_nom_reduit(self):
        return self.pos_order_id.name


class StockMove(models.Model):
    _name = "stock.move"
    _inherit = ["quinc.nom.reduit", "stock.move"]

    def _quinc_nom_reduit(self):
        # Sans bon, le nom d'un mouvement est un texte libre ou celui de l'article.
        return self.picking_id.name or self.env._("Mouvement de stock")


class StockMoveLine(models.Model):
    _name = "stock.move.line"
    _inherit = ["quinc.nom.reduit", "stock.move.line"]

    def _quinc_nom_reduit(self):
        return self.picking_id.name or self.env._("Mouvement de stock")


class MailMessage(models.Model):
    _name = "mail.message"
    _inherit = ["quinc.nom.reduit", "mail.message"]

    # Odoo y enregistre le nom qu'avait le document pour l'auteur, et le rend tel quel à tout
    # lecteur du message. Calculé, il est celui que le lecteur a le droit de voir.
    record_name = fields.Char(
        compute="_compute_record_name", search="_search_record_name", store=False)

    @api.depends("model", "res_id")
    @api.depends_context("uid")
    def _compute_record_name(self):
        # Le message lui-même se lit déjà ; son document, par paquets.
        numeros = defaultdict(set)
        for message in self.sudo():
            if message.model in self.env and message.res_id:
                numeros[message.model].add(message.res_id)
        noms = {(document._name, document.id): document.display_name
                for modele, ids in numeros.items()
                for document in self.env[modele].sudo().browse(ids).exists()}
        for message, lu in zip(self, self.sudo()):
            message.record_name = noms.get((lu.model, lu.res_id), False)

    def _search_record_name(self, operator, value):
        return _cherche_par_nom(self, "record_name", operator, value)

    def _quinc_nom_reduit(self):
        return self.record_name


class MailActivity(models.Model):
    _inherit = "mail.activity"

    # De même pour une activité donnée par le propriétaire à quelqu'un d'autre.
    res_name = fields.Char(store=False, search="_search_res_name")

    @api.depends_context("uid")
    def _compute_res_name(self):
        return super()._compute_res_name()

    def _search_res_name(self, operator, value):
        return _cherche_par_nom(self, "res_name", operator, value)
