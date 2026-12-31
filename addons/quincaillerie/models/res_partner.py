from odoo import api, fields, models
from odoo.exceptions import AccessError

from .product import _change, _decide_seul

# Le tarif du client, tel qu'on le lit et tel qu'Odoo l'enregistre.
CHAMPS_DU_TARIF = {"property_product_pricelist", "specific_property_product_pricelist"}


class ResPartner(models.Model):
    _inherit = "res.partner"

    # Un client a une seule dette pour les deux magasins, que le vendeur doit pouvoir lui
    # dire. Odoo la réserve à la comptabilité, et l'additionne sans règle d'accès.
    credit = fields.Monetary(
        groups="account.group_account_invoice,account.group_account_readonly,"
               "quincaillerie.group_quinc_vendeur")

    def _quinc_choisit_le_tarif(self):
        return self.env.su or _decide_seul(self.env) or self.env.user.has_group(
            "quincaillerie.group_quinc_responsable")

    def _quinc_refuse_le_tarif(self):
        raise AccessError(self.env._("Seul un responsable choisit le tarif d'un client."))

    @api.model_create_multi
    def create(self, vals_list):
        clients = super().create(vals_list)
        if not clients._quinc_choisit_le_tarif():
            # Un contact prend le tarif de son entreprise.
            for client in clients.sudo():
                tarif = client.specific_property_product_pricelist
                societe = client.commercial_partner_id - client
                if tarif and tarif != societe.specific_property_product_pricelist:
                    self._quinc_refuse_le_tarif()
        return clients

    def write(self, vals):
        champs = CHAMPS_DU_TARIF & vals.keys()
        if champs and not self._quinc_choisit_le_tarif() and any(
                _change(client, champ, vals[champ])
                for client in self.sudo() for champ in champs):
            self._quinc_refuse_le_tarif()
        return super().write(vals)

    def copy_data(self, default=None):
        vals_list = super().copy_data(default=default)
        if not self._quinc_choisit_le_tarif():
            for vals in vals_list:
                for champ in CHAMPS_DU_TARIF - (default or {}).keys():
                    vals.pop(champ, None)
        return vals_list
