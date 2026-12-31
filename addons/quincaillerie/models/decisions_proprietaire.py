"""Les fiches communes aux deux magasins, hors articles, que seul le propriétaire décide.

La caisse (`point_of_sale`) donne au responsable tous les droits sur les unités de
mesure, les familles, les attributs, les listes de prix et les menus composés. Or changer
une unité déjà utilisée change le stock qu'elle fait entrer et le coût moyen, dans les deux
magasins ; une liste de prix ou un supplément change ce que paie le client."""
from odoo import api, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import clean_context

from .product import _decide_seul, _verifie_champs_reserves

# La valorisation du stock d'une famille.
CHAMPS_DE_VALORISATION = {
    "property_cost_method", "property_valuation", "property_stock_journal",
    "property_stock_account_input_categ_id", "property_stock_account_output_categ_id",
    "property_stock_valuation_account_id"}

# D'où viennent les articles d'une famille, par elle-même ou par sa famille parente.
CHAMPS_D_APPROVISIONNEMENT = {"route_ids", "parent_id"}


def _verifie_unites(modele):
    if not _decide_seul(modele.env):
        raise AccessError(modele.env._(
            "Seul le propriétaire crée, modifie ou supprime une unité de mesure : elle est "
            "commune aux deux magasins, et la changer fausserait le stock et les coûts."))


def _verifie_prix(modele):
    if not _decide_seul(modele.env):
        raise AccessError(modele.env._(
            "Seul le propriétaire crée, modifie ou supprime une liste de prix ou un menu "
            "composé : ils changent les prix de vente des deux magasins."))


def _verifie_prix_inchanges(enregistrements, vals):
    """Renvoyer une fiche sans la changer reste permis. Les lignes créées, modifiées ou
    supprimées à travers elle passent par leur propre contrôle."""
    _verifie_champs_reserves(enregistrements, vals, {
        nom for nom, champ in enregistrements._fields.items() if champ.type != "one2many"})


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
        _verifie_champs_reserves(
            self, vals, CHAMPS_DE_VALORISATION | CHAMPS_D_APPROVISIONNEMENT)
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


class ProductPricelist(models.Model):
    _inherit = "product.pricelist"

    @api.model_create_multi
    def create(self, vals_list):
        _verifie_prix(self)
        return super().create(vals_list)

    def write(self, vals):
        _verifie_prix_inchanges(self, vals)
        return super().write(vals)

    def unlink(self):
        _verifie_prix(self)
        return super().unlink()


class ProductPricelistItem(models.Model):
    _inherit = "product.pricelist.item"

    @api.constrains("base")
    def _check_quinc_base(self):
        # Même pour le propriétaire : le prix d'un devis laisserait calculer le coût.
        if any(regle.base == "standard_price" for regle in self):
            raise UserError(self.env._(
                "Un tarif ne se calcule pas sur le coût : le prix annoncé au client le "
                "laisserait deviner. Partez du prix de vente ou d'un autre tarif."))

    @api.model_create_multi
    def create(self, vals_list):
        _verifie_prix(self)
        return super().create(vals_list)

    def write(self, vals):
        _verifie_prix_inchanges(self, vals)
        return super().write(vals)

    def unlink(self):
        _verifie_prix(self)
        return super().unlink()


class ProductCombo(models.Model):
    _inherit = "product.combo"

    @api.model_create_multi
    def create(self, vals_list):
        _verifie_prix(self)
        return super().create(vals_list)

    def write(self, vals):
        _verifie_prix_inchanges(self, vals)
        return super().write(vals)

    def unlink(self):
        _verifie_prix(self)
        return super().unlink()


class ProductComboItem(models.Model):
    _inherit = "product.combo.item"

    @api.model_create_multi
    def create(self, vals_list):
        _verifie_prix(self)
        return super().create(vals_list)

    def write(self, vals):
        _verifie_prix_inchanges(self, vals)
        return super().write(vals)

    def unlink(self):
        # Changer les variantes d'un article supprime leurs lignes de menu, même sans aucune.
        if self:
            _verifie_prix(self)
        return super().unlink()


class ProcurementGroup(models.Model):
    _inherit = "procurement.group"

    @api.model
    def run_scheduler(self, use_new_cursor=False, company_id=False):
        # Il commande et réserve pour tous les magasins. Le travail planifié passe : il
        # tourne en superutilisateur.
        if not _decide_seul(self.env):
            raise AccessError(self.env._(
                "Seul le propriétaire lance le calcul des réassorts des deux magasins."))
        return super().run_scheduler(use_new_cursor=use_new_cursor, company_id=company_id)
