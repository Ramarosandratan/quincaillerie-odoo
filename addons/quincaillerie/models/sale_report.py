from odoo import models


class SaleReport(models.Model):
    _inherit = "sale.report"

    def _get_access_rule_fields(self):
        # La règle d'accès par magasin lit ce champ (voir quinc_rules.xml).
        return (*super()._get_access_rule_fields(), "warehouse_id")
