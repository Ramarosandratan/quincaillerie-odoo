"""Les fiches communes aux deux magasins, hors articles, que seul le propriétaire décide.

La caisse (`point_of_sale`) donne au responsable tous les droits sur les unités de
mesure, les familles, les attributs, les listes de prix et les menus composés. Or changer
une unité déjà utilisée change le stock qu'elle fait entrer et le coût moyen, dans les deux
magasins ; une liste de prix ou un supplément change ce que paie le client."""
from datetime import datetime

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import clean_context

from .product import _decide_seul, _verifie_champs_reserves

# La valorisation du stock d'une famille.
CHAMPS_DE_VALORISATION = {
    "property_cost_method", "property_valuation", "property_stock_journal",
    "property_stock_account_input_categ_id", "property_stock_account_output_categ_id",
    "property_stock_valuation_account_id"}

# Les comptes où vont les ventes et les achats de ses articles.
CHAMPS_COMPTABLES_DE_FAMILLE = {
    "property_account_income_categ_id", "property_account_expense_categ_id",
    "property_account_downpayment_categ_id", "property_account_creditor_price_difference_categ"}

# D'où viennent les articles d'une famille, par elle-même ou par sa famille parente, et dans
# quel ordre ils sortent du stock.
CHAMPS_D_APPROVISIONNEMENT = {"route_ids", "parent_id", "removal_strategy_id"}

CHAMPS_DE_FAMILLE = (
    CHAMPS_DE_VALORISATION | CHAMPS_COMPTABLES_DE_FAMILLE | CHAMPS_D_APPROVISIONNEMENT)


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

    quinc_reglages_reserves = fields.Boolean(
        compute="_compute_quinc_reglages_reserves",
        # Le calcul ne dépend d'aucun champ : sur une fiche neuve, l'écran prend le défaut.
        default=lambda self: not _decide_seul(self.env),
        help="L'utilisateur ne change pas les réglages de la famille : ses écrans les grisent.")

    @api.depends_context("uid")
    def _compute_quinc_reglages_reserves(self):
        self.quinc_reglages_reserves = not _decide_seul(self.env)

    @api.model_create_multi
    def create(self, vals_list):
        familles = super().create(vals_list)
        if not _decide_seul(self.env):
            # L'écran renvoie les réglages de la société : seul un autre choix est
            # refusé, qu'il vienne des valeurs ou du contexte (`default_*`).
            reglages = self.with_context(clean_context(self.env.context)).default_get(
                list(CHAMPS_DE_FAMILLE))
            _verifie_champs_reserves(
                familles, {champ: reglages.get(champ, False) for champ in CHAMPS_DE_FAMILLE},
                CHAMPS_DE_FAMILLE)
        return familles

    def write(self, vals):
        _verifie_champs_reserves(self, vals, CHAMPS_DE_FAMILLE)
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


# Tout ce dont dépend le prix que donne une règle de tarif.
CHAMPS_DE_REGLE = (
    "pricelist_id", "date_start", "date_end", "min_quantity", "applied_on", "categ_id",
    "product_tmpl_id", "product_id", "base", "base_pricelist_id", "compute_price",
    "fixed_price", "percent_price", "price_discount", "price_round", "price_surcharge",
    "price_markup", "price_min_margin", "price_max_margin")

CLE_TARIF_AU = "quinc_tarif_au"


class TarifAu:
    """Posé dans le contexte pour lire les tarifs et les prix de vente tels qu'ils étaient à
    ce moment. Le navigateur ne peut pas envoyer un tel objet."""
    __slots__ = ("moment",)

    def __init__(self, moment):
        self.moment = moment

    @classmethod
    def lu(cls, env):
        objet = env.context.get(CLE_TARIF_AU)
        return objet.moment if isinstance(objet, cls) else None


class QuincRegleAncienne(models.Model):
    """Ce qu'était une règle de tarif avant chaque modification. Odoo ne le garde pas ; une
    caisse ouverte avant vend encore à ce prix. Écrit par le serveur seul."""
    _name = "quinc.regle.ancienne"
    _description = "Ancienne valeur d'une règle de tarif"
    _order = "id"

    # Un nombre et non un lien : la règle a pu être supprimée.
    regle = fields.Integer("Règle", required=True, index=True)
    pricelist_id = fields.Many2one(
        "product.pricelist", string="Tarif", required=True, index=True, ondelete="cascade")
    remplacee_le = fields.Datetime(
        "Remplacée le", required=True, index=True, default=fields.Datetime.now)
    creee_le = fields.Datetime("Créée le")
    valeurs = fields.Json("Anciennes valeurs", required=True)

    @api.model
    def _quinc_garde(self, regles):
        """L'appelant vient de vérifier le droit de changer ces règles."""
        self.sudo().create([{
            "regle": regle.id, "pricelist_id": regle.pricelist_id.id,
            "creee_le": regle.create_date,
            "valeurs": {
                nom: fields.Datetime.to_string(valeur) if isinstance(valeur, datetime) else valeur
                for nom, valeur in regle.read(CHAMPS_DE_REGLE, load="")[0].items()
                if nom != "id"},
        } for regle in regles.sudo()])


class ProductPricelist(models.Model):
    _inherit = "product.pricelist"

    def _get_applicable_rules(self, products, date, **kwargs):
        regles = super()._get_applicable_rules(products, date, **kwargs)
        moment = TarifAu.lu(self.env)
        return self._quinc_regles_au(moment, date) if self and moment else regles

    def _quinc_regles_au(self, moment, date):
        """Les règles de ce tarif telles qu'elles étaient à ce moment, dans l'ordre d'Odoo."""
        Regle = self.env["product.pricelist.item"].with_context(active_test=False)
        # Une règle a pu venir d'un autre tarif : on part de tout ce qui a changé depuis.
        anciennes = {}
        for ancienne in self.env["quinc.regle.ancienne"].sudo().search(
                [("remplacee_le", ">=", moment)]):
            anciennes.setdefault(ancienne.regle, ancienne)
        etat = [
            (regle.id, regle) for regle in Regle.search(
                [("pricelist_id", "=", self.id), ("id", "not in", list(anciennes))])
            if regle.create_date.replace(microsecond=0) <= moment]
        for numero, ancienne in anciennes.items():
            valeurs = ancienne.valeurs
            if valeurs["pricelist_id"] == self.id and (
                    not ancienne.creee_le
                    or ancienne.creee_le.replace(microsecond=0) <= moment):
                etat.append((numero, Regle.new(valeurs)))
        etat = [(numero, regle) for numero, regle in etat
                if (not regle.date_start or regle.date_start <= date)
                and (not regle.date_end or regle.date_end >= date)]
        # « applied_on, min_quantity desc, categ_id desc, id desc »
        etat.sort(key=lambda r: r[0], reverse=True)
        etat.sort(key=lambda r: r[1].categ_id.complete_name or "", reverse=True)
        etat.sort(key=lambda r: (r[1].applied_on, -r[1].min_quantity))
        return Regle.concat(*(regle for _numero, regle in etat)).with_context(self.env.context)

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


class ProductTemplate(models.Model):
    _inherit = "product.template"

    def _quinc_prix_de_vente_au(self, moment):
        """Le prix de la fiche à ce moment : celui qu'a remplacé le premier changement
        depuis, dans le suivi d'Odoo."""
        self.ensure_one()
        suivi = self.env["mail.tracking.value"].sudo().search([
            ("mail_message_id.model", "=", "product.template"),
            ("mail_message_id.res_id", "=", self.id),
            ("field_id.name", "=", "list_price"),
            ("create_date", ">=", moment),
        ], order="id", limit=1)
        return suivi.old_value_float if suivi else self.list_price


class ProductProduct(models.Model):
    _inherit = "product.product"

    def _price_compute(self, price_type, uom=None, currency=None, company=None, date=False):
        prix = super()._price_compute(
            price_type, uom=uom, currency=currency, company=company, date=date)
        moment = TarifAu.lu(self.env)
        if moment and price_type == "list_price":
            for article in self:
                fiche = article.product_tmpl_id
                ecart = fiche._quinc_prix_de_vente_au(moment) - fiche.list_price
                if uom:
                    ecart = article.uom_id._compute_price(ecart, uom)
                if currency:
                    ecart = article.currency_id._convert(
                        ecart, currency, company or self.env.company,
                        date or fields.Date.context_today(self), round=False)
                prix[article.id] += ecart
        return prix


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
        if set(CHAMPS_DE_REGLE) & vals.keys():
            self.env["quinc.regle.ancienne"]._quinc_garde(self)
        return super().write(vals)

    def unlink(self):
        _verifie_prix(self)
        self.env["quinc.regle.ancienne"]._quinc_garde(self)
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
