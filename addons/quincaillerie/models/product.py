"""Articles : secret des prix d'achat, décisions du propriétaire et codes-barres internes.

Les prix d'achat et les coûts ne sont visibles que du propriétaire. Lui seul change le
prix de vente d'un article existant et les réglages dont dépendent son stock et son coût.
"""
from werkzeug.urls import url_encode

from odoo import SUPERUSER_ID, Command, api, fields, models
from odoo.exceptions import AccessError
from odoo.tools import float_compare, remove_accents
from odoo.tools.barcode import get_barcode_check_digit

from .res_company import QUINC_SHOPS

GROUPE_PROPRIETAIRE = "quincaillerie.group_quinc_proprietaire"

# Les comptes où vont les ventes et les achats d'un article.
CHAMPS_COMPTABLES = {
    "property_account_income_id", "property_account_expense_id",
    "property_account_creditor_price_difference"}

# Sur un article existant : son prix de vente, et ce qui change son stock, son achat
# ou son coût dans les deux magasins.
CHAMPS_RESERVES = {
    "list_price", "lst_price", "uom_id", "uom_po_id", "tracking", "purchase_method",
    "route_ids", "is_storable", "type", "categ_id", "taxes_id", "supplier_taxes_id",
    "invoice_policy",
    # La fiche d'une variante : en changer changerait tout ce qui précède.
    "product_tmpl_id"} | CHAMPS_COMPTABLES

CLE_ARTICLES_NEUFS = "quinc_articles_neufs"


def _decide_seul(env):
    """Vrai pour le propriétaire et pour Odoo. Odoo archive ou supprime en `sudo()`
    la variante dont on retire l'attribut : c'est l'utilisateur qui compte, et non
    le mode superutilisateur."""
    return env.uid == SUPERUSER_ID or env.user.has_group(GROUPE_PROPRIETAIRE)


def _verifie_archivage(articles, vals):
    """Un article ou sa fiche ne s'archive ni ne revient sans le propriétaire."""
    if "active" not in vals or _decide_seul(articles.env):
        return
    if articles.filtered(lambda a: a.active != bool(vals["active"])):
        raise AccessError(articles.env._(
            "Seul le propriétaire archive un article : il est commun aux deux magasins."))


class ArticlesNeufs:
    """Posé dans le contexte pendant une création ou une copie : reconnaît les articles
    qu'elle crée, qu'Odoo complète ensuite par des écritures. Tous les autres restent
    protégés. Le navigateur ne peut pas envoyer un tel objet."""
    __slots__ = ("_dernier",)

    def __init__(self, env):
        env.cr.execute("SELECT COALESCE(MAX(id), 0) FROM product_template")
        self._dernier = env.cr.fetchone()[0]

    def __contains__(self, enregistrement):
        if enregistrement._name == "product.template":
            return enregistrement.id > self._dernier
        return ("product_tmpl_id" in enregistrement._fields
                and enregistrement.product_tmpl_id.id > self._dernier)


def _pour_creation(modele):
    if _decide_seul(modele.env):
        return modele
    return modele.with_context(**{CLE_ARTICLES_NEUFS: ArticlesNeufs(modele.env)})


def _change(enregistrement, nom, valeur):
    """Vrai si écrire cette valeur changerait le champ."""
    champ = enregistrement._fields[nom]
    avant = champ.convert_to_cache(enregistrement[nom], enregistrement)
    if champ.type == "many2many":
        if any(isinstance(commande, (list, tuple))
               and commande[0] in (Command.CREATE, Command.UPDATE, Command.DELETE)
               for commande in valeur or ()):
            return True
        return set(avant) != set(champ.convert_to_cache(valeur, enregistrement))
    apres = champ.convert_to_cache(valeur, enregistrement)
    if champ.type == "float":
        return bool(float_compare(avant, apres, precision_digits=6))
    return avant != apres


def _verifie_champs_reserves(enregistrements, vals, champs):
    """Refuse, hors propriétaire, une écriture qui change un de ces champs. Renvoyer la
    valeur déjà enregistrée reste permis : un écran ou une importation le fait."""
    champs = champs & vals.keys()
    if not champs or _decide_seul(enregistrements.env):
        return
    neufs = enregistrements.env.context.get(CLE_ARTICLES_NEUFS)
    # Un enregistrement sans identifiant n'est qu'un brouillon d'écran ou de création.
    for enregistrement in enregistrements.sudo().filtered("id"):
        if isinstance(neufs, ArticlesNeufs) and enregistrement in neufs:
            continue
        for nom in sorted(champs):
            if _change(enregistrement, nom, vals[nom]):
                libelle = enregistrement._fields[nom].get_description(
                    enregistrement.env, ["string"])["string"]
                raise AccessError(enregistrements.env._(
                    "Seul le propriétaire modifie « %(libelle)s » (%(champ)s) sur "
                    "« %(fiche)s », qui est commun aux deux magasins. Demandez-lui.",
                    libelle=libelle, champ=nom, fiche=enregistrement.display_name))


class ProductTemplate(models.Model):
    _inherit = "product.template"

    standard_price = fields.Float(groups=GROUPE_PROPRIETAIRE)
    quinc_reglages_reserves = fields.Boolean(
        compute="_compute_quinc_reglages_reserves",
        help="Article existant dont l'utilisateur ne change ni le prix ni les réglages : "
             "ses écrans les grisent.")

    @api.depends_context("uid")
    def _compute_quinc_reglages_reserves(self):
        reserves = not _decide_seul(self.env)
        for fiche in self:
            fiche.quinc_reglages_reserves = reserves and bool(fiche._origin)

    @api.model_create_multi
    def create(self, vals_list):
        # Odoo ajoute les taxes des autres sociétés après avoir créé l'article.
        fiches = super(ProductTemplate, _pour_creation(self)).create(vals_list)
        # Un article neuf suit la règle du projet, d'où que vienne un autre choix.
        _verifie_champs_reserves(
            fiches.filtered(lambda f: f.type == "consu").with_context(
                **{CLE_ARTICLES_NEUFS: None}),
            {"invoice_policy": self._quinc_politique_de_facturation()}, {"invoice_policy"})
        _verifie_champs_reserves(
            fiches.with_context(**{CLE_ARTICLES_NEUFS: None}),
            {champ: self._fields[champ].get_company_dependent_fallback(self)
             for champ in CHAMPS_COMPTABLES}, CHAMPS_COMPTABLES)
        return fiches.with_env(self.env)

    @api.model
    def _quinc_politique_de_facturation(self):
        """Ce qui se facture pour une marchandise : les quantités livrées, sauf si le
        propriétaire a choisi autre chose pour tous dans les réglages."""
        return self.env["ir.default"].sudo()._get(
            "product.template", "invoice_policy") or "delivery"

    @api.model
    def _quinc_retire_politique_globale(self):
        """Retire la valeur par défaut posée pour tous : elle vaudrait aussi pour les services.
        Sans elle, une marchandise se facture sur les quantités livrées, un service sur la
        commande."""
        self.env["ir.default"].search([
            ("field_id", "=", self.env["ir.model.fields"]._get(
                "product.template", "invoice_policy").id),
            ("user_id", "=", False), ("company_id", "=", False),
            ("condition", "=", False)]).unlink()

    @api.depends("type")
    def _compute_invoice_policy(self):
        # Un service reste facturé sur la commande, comme dans Odoo : personne n'en valide
        # la livraison.
        super()._compute_invoice_policy()
        politique = self._quinc_politique_de_facturation()
        for fiche in self:
            fiche.invoice_policy = politique if fiche.type == "consu" else "order"

    def copy_data(self, default=None):
        vals_list = super().copy_data(default=default)
        if not _decide_seul(self.env):
            for vals in vals_list:
                for champ in ({"invoice_policy"} | CHAMPS_COMPTABLES) - (default or {}).keys():
                    vals.pop(champ, None)
        return vals_list

    def write(self, vals):
        _verifie_archivage(self, vals)
        _verifie_champs_reserves(self, vals, CHAMPS_RESERVES)
        return super().write(vals)

    def copy(self, default=None):
        # Odoo écrit les suppléments de prix des variantes après avoir créé la copie.
        return super(ProductTemplate, _pour_creation(self)).copy(default).with_env(self.env)

    def unlink(self):
        # La base supprime les variantes avec leur fiche, sans passer par leur `unlink`.
        self.with_context(active_test=False).product_variant_ids._quinc_verifie_suppression()
        return super().unlink()

    def action_quinc_generate_barcode(self):
        self.product_variant_ids.action_quinc_generate_barcode()


class ProductProduct(models.Model):
    _inherit = "product.product"

    standard_price = fields.Float(groups=GROUPE_PROPRIETAIRE)
    value_svl = fields.Float(groups=GROUPE_PROPRIETAIRE)
    avg_cost = fields.Monetary(groups=GROUPE_PROPRIETAIRE)
    total_value = fields.Monetary(groups=GROUPE_PROPRIETAIRE)

    @api.model_create_multi
    def create(self, vals_list):
        # Odoo écrit le prix de vente saisi (`lst_price`) après avoir créé l'article.
        return super(ProductProduct, _pour_creation(self)).create(vals_list).with_env(self.env)

    def write(self, vals):
        _verifie_archivage(self, vals)
        _verifie_champs_reserves(self, vals, CHAMPS_RESERVES)
        resultat = super().write(vals)
        if "active" in vals and not vals["active"]:
            self._quinc_archive_seuils()
        return resultat

    def unlink(self):
        self._quinc_verifie_suppression()
        return super().unlink()

    def _unlink_or_archive(self, check_access=True):
        # Odoo avale l'erreur de `unlink`, puis tenterait d'archiver. Les variantes déjà
        # archivées, qu'il réessaie de supprimer à chaque fois, restent alors en place.
        self.filtered("active")._quinc_verifie_suppression()
        return super()._unlink_or_archive(check_access=check_access)

    def _quinc_verifie_suppression(self):
        """Supprimer un article supprime ses seuils, archivés compris : il ne faut pas
        en perdre un que l'utilisateur ne pourrait pas supprimer lui-même."""
        if _decide_seul(self.env):
            return
        self.check_access("unlink")
        seuils = self.env["stock.warehouse.orderpoint"].sudo().with_context(
            active_test=False).search([("product_id", "in", self.ids)])
        if (seuils._quinc_hors_de_ses_magasins()
                or seuils.filtered(lambda s: s.trigger == "auto")):
            raise AccessError(self.env._(
                "Cet article a un seuil dans un autre magasin (ou un seuil automatique) : "
                "seul le propriétaire le supprime."))

    def _quinc_archive_seuils(self):
        """Dans tous les magasins, même si l'article était déjà archivé. Odoo ne le
        fait qu'au changement, et sur les seuils que voit l'utilisateur."""
        self.check_access("write")
        self.env["stock.warehouse.orderpoint"].sudo().search(
            [("product_id", "in", self.ids)]).write({"active": False})

    # Écran « Consulter le stock » : une colonne par magasin.
    quinc_stock_mag1 = fields.Float(
        "Magasin 1", compute="_compute_quinc_stock", digits="Product Unit of Measure")
    quinc_stock_mag2 = fields.Float(
        "Magasin 2", compute="_compute_quinc_stock", digits="Product Unit of Measure")

    @api.depends("qty_available")
    @api.depends_context("company")
    def _compute_quinc_stock(self):
        for champ, (nom, code) in zip(("quinc_stock_mag1", "quinc_stock_mag2"), QUINC_SHOPS):
            magasin = self.env.company._quinc_shop_warehouse(nom, code)
            articles = self.with_context(warehouse_id=magasin.id, location=False)
            for article, vu in zip(self, articles):
                # Sans magasin, Odoo compterait le stock de toute la société.
                article[champ] = vu.qty_available if magasin else 0

    # Odoo trie les fournisseurs sur leur prix : le tri se fait en
    # superutilisateur, le résultat revient avec les droits de l'appelant.
    def _prepare_sellers(self, params=False):
        fournisseurs = super(ProductProduct, self.sudo())._prepare_sellers(params)
        return fournisseurs.with_env(self.env)

    def _select_seller(self, *args, **kwargs):
        fournisseur = super(ProductProduct, self.sudo())._select_seller(*args, **kwargs)
        return fournisseur.with_env(self.env)

    def get_product_info_pos(self, price, quantity, pos_config_id):
        if self.env.su or self.env.user.has_group(GROUPE_PROPRIETAIRE):
            return super().get_product_info_pos(price, quantity, pos_config_id)
        # La méthode standard lit le prix des fournisseurs : elle s'exécute en
        # superutilisateur, après vérification des droits de l'appelant, et la
        # liste des fournisseurs est retirée de la réponse.
        self.check_access("read")
        self.env["pos.config"].browse(pos_config_id).check_access("read")
        infos = super(ProductProduct, self.sudo()).get_product_info_pos(
            price, quantity, pos_config_id)
        infos["suppliers"] = []
        return infos

    def _load_pos_data_fields(self, config_id):
        champs = super()._load_pos_data_fields(config_id)
        if not self.env.su and not self.env.user.has_group(GROUPE_PROPRIETAIRE):
            champs = [champ for champ in champs if champ != "standard_price"]
        return champs

    def _process_pos_ui_product_product(self, products, config_id):
        # La caisse attend un nombre : zéro, jamais le vrai prix d'achat.
        for product in products:
            product.setdefault("standard_price", 0)
        super()._process_pos_ui_product_product(products, config_id)

    @api.model
    def _quinc_ean13_checksum(self, code12):
        # La fonction d'Odoo attend le code complet : elle ignore le dernier chiffre.
        return str(get_barcode_check_digit(code12 + "0"))

    def action_quinc_generate_barcode(self):
        """Attribue un EAN-13 interne aux articles qui n'ont pas de code-barres."""
        # Avant de consommer un numéro de la séquence.
        self.check_access("write")
        for product in self.filtered(lambda p: not p.barcode):
            product.barcode = self._quinc_next_barcode()

    @api.model
    def _quinc_next_barcode(self):
        """Le prochain code de la séquence que rien n'utilise encore."""
        # Le préfixe 200 est réservé à l'usage interne d'un magasin. Les codes
        # sont uniques dans toute la base : la recherche ignore volontairement
        # les sociétés, les droits d'accès et l'archivage.
        usages = [
            self.env[modele].sudo().with_context(active_test=False)
            for modele in ("product.product", "product.packaging")
        ]
        while True:
            code12 = "200" + self.env["ir.sequence"].next_by_code("quinc.barcode")
            code = code12 + self._quinc_ean13_checksum(code12)
            if not any(u.search_count([("barcode", "=", code)], limit=1) for u in usages):
                return code


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    # Ce que l'écran des réglages annonce tant que rien n'y est choisi.
    default_invoice_policy = fields.Selection(default="delivery")

    def set_values(self):
        resultat = super().set_values()
        if self.default_invoice_policy == "delivery":
            self.env["product.template"]._quinc_retire_politique_globale()
        return resultat


class ReportPlancheCodes(models.AbstractModel):
    _name = "report.quincaillerie.report_planche_codes"
    _description = "Planche de codes-barres"

    @api.model
    def _get_report_values(self, docids, data=None):
        # La route /report mêle au rendu les paramètres de l'adresse (`data`) : la
        # planche n'en lit aucun, et tout vient des droits de l'utilisateur.
        fiches = self.env["product.template"].browse(docids)
        # Une case par variante : c'est elle qui porte le code-barres.
        articles = fiches.product_variant_ids.with_context(display_default_code=False)
        return {
            "doc_ids": docids,
            "doc_model": "product.template",
            "docs": fiches,
            "familles": self._quinc_familles(articles),
            "devise": self.env.company.currency_id,
        }

    def _quinc_familles(self, articles):
        """Les articles par famille de caisse, dans l'ordre de la caisse, en
        rangées de trois. Les articles sans famille viennent à la fin."""
        par_famille = {}
        for article in articles.sorted(
                lambda a: remove_accents(a.display_name or "").lower()):
            # Un article rangé dans plusieurs familles n'est imprimé qu'une fois.
            famille = article.pos_categ_ids.sorted(lambda f: (f.sequence, f.id))[:1]
            par_famille.setdefault(famille, []).append(
                {"article": article, "image": self._quinc_image_code(article.barcode)})
        ordre = sorted(par_famille, key=lambda f: (not f, f.sequence, f.id))
        return [{
            "nom": famille.name or self.env._("Sans famille"),
            "rangees": [par_famille[famille][i:i + 3]
                        for i in range(0, len(par_famille[famille]), 3)],
        } for famille in ordre]

    def _quinc_image_code(self, code):
        """Adresse de l'image dessinée par Odoo. `auto` donne un EAN-13 (ou un
        EAN-8) quand le code en est un, et sinon un Code 128 de même valeur."""
        if not code:
            return False
        return "/report/barcode/?" + url_encode(
            {"barcode_type": "auto", "value": code, "width": 600, "height": 168})
