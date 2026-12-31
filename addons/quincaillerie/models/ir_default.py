from odoo import models
from odoo.exceptions import AccessError

from .ecriture_directe import CHAMPS_SAISIS
from .product import GROUPE_PROPRIETAIRE

MODELES_DU_STOCK = {
    *CHAMPS_SAISIS, "stock.quant", "stock.return.picking", "stock.return.picking.line"}


class IrDefault(models.Model):
    _inherit = "ir.default"

    def _check_accessible_field_id(self):
        super()._check_accessible_field_id()
        # Tout utilisateur interne peut se créer des valeurs par défaut. Celles du
        # stock sont déjà filtrées à la lecture (voir `defauts_saisis`).
        if (not self.env.su and not self.env.user.has_group(GROUPE_PROPRIETAIRE)
                and MODELES_DU_STOCK & set(self.sudo().field_id.mapped("model"))):
            raise AccessError(self.env._(
                "Seul le propriétaire choisit des valeurs par défaut pour le stock."))
