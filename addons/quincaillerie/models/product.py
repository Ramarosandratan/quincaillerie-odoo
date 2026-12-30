"""Les prix d'achat et les coûts ne sont visibles que du propriétaire."""
from odoo import fields, models

GROUPE_PROPRIETAIRE = "quincaillerie.group_quinc_proprietaire"


class ProductTemplate(models.Model):
    _inherit = "product.template"

    standard_price = fields.Float(groups=GROUPE_PROPRIETAIRE)


class ProductProduct(models.Model):
    _inherit = "product.product"

    standard_price = fields.Float(groups=GROUPE_PROPRIETAIRE)
    value_svl = fields.Float(groups=GROUPE_PROPRIETAIRE)
    avg_cost = fields.Monetary(groups=GROUPE_PROPRIETAIRE)
    total_value = fields.Monetary(groups=GROUPE_PROPRIETAIRE)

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
