"""Les fiches communes aux deux magasins, hors articles, que seul le propriétaire décide.

La caisse (`point_of_sale`) donne au responsable tous les droits sur les unités de
mesure, les familles et les attributs. Or changer une unité déjà utilisée change le
stock qu'elle fait entrer et le coût moyen, dans les deux magasins."""
from odoo import api, models
from odoo.exceptions import AccessError
from odoo.tools import clean_context

from .product import _decide_seul, _verifie_champs_reserves

# La valorisation du stock d'une famille.
CHAMPS_DE_VALORISATION = {
    "property_cost_method", "property_valuation", "property_stock_journal",
    "property_stock_account_input_categ_id", "property_stock_account_output_categ_id",
    "property_stock_valuation_account_id"}


def _verifie_unites(modele):
    if not _decide_seul(modele.env):
        raise AccessError(modele.env._(
            "Seul le propriétaire crée, modifie ou supprime une unité de mesure : elle est "
            "commune aux deux magasins, et la changer fausserait le stock et les coûts."))


class UomCategory(models.Model):
    _inherit = "uom.category"

    @api.model_create_multi
    def create(self, vals_list):
        _verifie_unites(self)
        return super().create(vals_list)

    def write(self, vals):
        _verifie_unites(self)
        return super().write(vals)

    def unlink(self):
        _verifie_unites(self)
        return super().unlink()


class UomUom(models.Model):
    _inherit = "uom.uom"

    @api.model_create_multi
    def create(self, vals_list):
        _verifie_unites(self)
        return super().create(vals_list)

    def write(self, vals):
        _verifie_unites(self)
        return super().write(vals)

    def unlink(self):
        _verifie_unites(self)
        return super().unlink()


class ProductCategory(models.Model):
    _inherit = "product.category"

    @api.model_create_multi
    def create(self, vals_list):
        familles = super().create(vals_list)
        if not _decide_seul(self.env):
            # L'écran renvoie les réglages de la société : seul un autre choix est
            # refusé, qu'il vienne des valeurs ou du contexte (`default_*`).
            reglages = self.with_context(clean_context(self.env.context)).default_get(
                list(CHAMPS_DE_VALORISATION))
            _verifie_champs_reserves(
                familles, {champ: reglages.get(champ, False) for champ in CHAMPS_DE_VALORISATION},
                CHAMPS_DE_VALORISATION)
        return familles

    def write(self, vals):
        _verifie_champs_reserves(self, vals, CHAMPS_DE_VALORISATION)
        return super().write(vals)


class ProductAttributeValue(models.Model):
    _inherit = "product.attribute.value"

    @api.model_create_multi
    def create(self, vals_list):
        valeurs = super().create(vals_list)
        _verifie_champs_reserves(valeurs, {"default_extra_price": 0}, {"default_extra_price"})
        return valeurs

    def write(self, vals):
        # Les articles qui reçoivent ensuite cette valeur reprennent son supplément.
        _verifie_champs_reserves(self, vals, {"default_extra_price"})
        return super().write(vals)


class ProductTemplateAttributeValue(models.Model):
    _inherit = "product.template.attribute.value"

    @api.model_create_multi
    def create(self, vals_list):
        valeurs = super().create(vals_list)
        for valeur in valeurs:
            # Odoo y reprend le supplément décidé sur la valeur d'attribut.
            _verifie_champs_reserves(valeur, {
                "price_extra": valeur.product_attribute_value_id.default_extra_price,
            }, {"price_extra"})
        return valeurs

    def write(self, vals):
        _verifie_champs_reserves(self, vals, {"price_extra"})
        return super().write(vals)
