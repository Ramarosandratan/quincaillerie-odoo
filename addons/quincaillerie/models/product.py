"""Articles : secret des prix d'achat et codes-barres internes.

Les prix d'achat et les coûts ne sont visibles que du propriétaire.
"""
from werkzeug.urls import url_encode

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError
from odoo.tools.barcode import get_barcode_check_digit

from .res_company import QUINC_SHOPS

GROUPE_PROPRIETAIRE = "quincaillerie.group_quinc_proprietaire"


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


class ProductTemplate(models.Model):
    _inherit = "product.template"

    standard_price = fields.Float(groups=GROUPE_PROPRIETAIRE)

    def write(self, vals):
        _verifie_archivage(self, vals)
        return super().write(vals)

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

    def write(self, vals):
        _verifie_archivage(self, vals)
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
        for article in articles.sorted(lambda a: (a.display_name or "").lower()):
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
