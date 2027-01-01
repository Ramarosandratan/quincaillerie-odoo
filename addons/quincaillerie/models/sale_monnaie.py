"""Les devis et les commandes se font dans la monnaie de la société, l'ariary.

Odoo installe un tarif en dollars : un client sans tarif pouvait le recevoir, et sa facture ne se
serait pas réglée au magasin.
"""
from odoo import api, models
from odoo.exceptions import UserError

from .product import _decide_seul
from .sale_credit import CLE_ENCAISSEMENT, MARQUE_ENCAISSEMENT


class ProductPricelist(models.Model):
    _inherit = "product.pricelist"

    # Le tarif d'un client, qu'il soit choisi sur sa fiche ou proposé par Odoo.

    def _get_partner_pricelist_multi_search_domain_hook(self, company_id):
        return super()._get_partner_pricelist_multi_search_domain_hook(company_id) + [
            ("currency_id", "=", self.env["res.company"].browse(company_id).currency_id.id)]

    def _get_partner_pricelist_multi_filter_hook(self):
        return super()._get_partner_pricelist_multi_filter_hook().filtered(
            lambda tarif: tarif.currency_id == self.env.company.currency_id)


class SaleOrder(models.Model):
    _inherit = "sale.order"

    @api.model_create_multi
    def create(self, vals_list):
        commandes = super().create(vals_list)
        commandes._quinc_verifie_la_monnaie()
        return commandes

    def write(self, values):
        resultat = super().write(values)
        if (values.get("state") == "sale"
                or {"pricelist_id", "currency_id", "company_id"} & values.keys()):
            self._quinc_verifie_la_monnaie()
        return resultat

    def _quinc_verifie_la_monnaie(self):
        """Seul le propriétaire vend dans une autre monnaie. Un ancien devis déjà payé à la
        caisse se confirme encore : l'argent est reçu, en ariary."""
        if (_decide_seul(self.env)
                or self.env.context.get(CLE_ENCAISSEMENT) is MARQUE_ENCAISSEMENT):
            return
        for commande in self.sudo():
            monnaie = commande.company_id.currency_id
            if commande.currency_id != monnaie:
                raise UserError(self.env._(
                    "%(devis)s est en %(autre)s : les ventes se font en %(monnaie)s. Le "
                    "responsable du magasin choisit un tarif en %(monnaie)s sur le devis, puis "
                    "met les prix à jour.", devis=commande.name,
                    autre=commande.currency_id.name, monnaie=monnaie.name))
