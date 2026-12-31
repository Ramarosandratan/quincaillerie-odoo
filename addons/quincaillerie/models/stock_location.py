"""D'un magasin à l'autre, la marchandise passe par un emplacement de transit.

Hors propriétaire, un mouvement ne touche que les emplacements internes des
magasins de l'utilisateur. Le contrôle est fait en Python : à l'écriture, une
règle d'accès ne voit que les anciennes valeurs et ne peut pas l'interdire.
Les traitements du système, en superutilisateur, ne sont pas concernés.
"""
from odoo import _, models
from odoo.exceptions import AccessError

from .product import GROUPE_PROPRIETAIRE

GROUPE_VENDEUR = "quincaillerie.group_quinc_vendeur"
GROUPE_MAGASINIER = "quincaillerie.group_quinc_magasinier"
GROUPE_RESPONSABLE = "quincaillerie.group_quinc_responsable"

# Le responsable de magasin a ces deux rôles.
GROUPES_CLOISONNES = (GROUPE_VENDEUR, GROUPE_MAGASINIER)


class StockLocation(models.Model):
    _inherit = "stock.location"

    def _quinc_verifie_magasin(self):
        user = self.env.user
        if (self.env.su or user.has_group(GROUPE_PROPRIETAIRE)
                or not any(user.has_group(groupe) for groupe in GROUPES_CLOISONNES)):
            return
        interdits = self.sudo().filtered(
            lambda e: e.usage == "internal" and e.warehouse_id not in user.quinc_warehouse_ids)
        if interdits:
            raise AccessError(_(
                "Emplacement d'un autre magasin : %s. Passez par un emplacement de transit.",
                ", ".join(interdits.mapped("complete_name"))))
