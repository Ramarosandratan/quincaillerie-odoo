from odoo import fields, models

from .product import GROUPE_PROPRIETAIRE


class ProductSupplierinfo(models.Model):
    _inherit = "product.supplierinfo"
    # L'ordre standard inclut le prix : un utilisateur qui ne le voit pas ne
    # pourrait plus ouvrir la fiche d'un article.
    _order = "sequence, min_qty DESC, id"

    price = fields.Float(groups=GROUPE_PROPRIETAIRE)
    price_discounted = fields.Float(groups=GROUPE_PROPRIETAIRE)
