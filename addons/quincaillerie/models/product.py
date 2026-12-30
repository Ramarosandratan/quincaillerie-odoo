"""Le prix d'achat n'est visible que du propriétaire."""
from odoo import fields, models

GROUPE_PROPRIETAIRE = "quincaillerie.group_quinc_proprietaire"


class ProductTemplate(models.Model):
    _inherit = "product.template"

    standard_price = fields.Float(groups=GROUPE_PROPRIETAIRE)


class ProductProduct(models.Model):
    _inherit = "product.product"

    standard_price = fields.Float(groups=GROUPE_PROPRIETAIRE)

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
