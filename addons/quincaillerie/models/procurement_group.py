"""Le groupe qui relie une commande de vente à ses livraisons.

Odoo laisse tout utilisateur interne créer et modifier ces groupes. Changer la commande
d'un groupe y rattacherait les livraisons suivantes de l'autre magasin, et annuler la
vraie commande ne les annulerait plus.
"""
from odoo import api, models
from odoo.exceptions import AccessError

from .ecriture_directe import defauts_saisis, ecriture_directe, valeurs_saisies
from .sale_order import _verifie_devis_accessibles


class ProcurementGroup(models.Model):
    _inherit = "procurement.group"

    @api.model
    def default_get(self, fields_list):
        return defauts_saisis(self, super().default_get(fields_list))

    @api.model_create_multi
    def create(self, vals_list):
        if not ecriture_directe(self):
            return super().create(vals_list)
        groupes = super().create(
            [valeurs_saisies(self, vals, creation=True) for vals in vals_list])
        _verifie_devis_accessibles(groupes, groupes.sudo().sale_id)
        return groupes

    def write(self, vals):
        if ecriture_directe(self):
            vals = valeurs_saisies(self, vals)
            groupes = self.sudo()
            # Sans commande de vente, c'est un transfert ou une vente en caisse : Odoo ne
            # modifie jamais ces groupes avec les droits de l'utilisateur.
            if not all(groupe.sale_id for groupe in groupes):
                raise AccessError(self.env._(
                    "Seul le propriétaire modifie un groupe de livraison sans commande."))
            _verifie_devis_accessibles(self, groupes.sale_id)
        return super().write(vals)
