from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import ValidationError

from .product import GROUPE_PROPRIETAIRE

# Tout rôle du projet comprend l'un de ces deux-là.
ROLES_DE_MAGASIN = "quincaillerie.group_quinc_vendeur,quincaillerie.group_quinc_magasinier"


class ResUsers(models.Model):
    _inherit = "res.users"

    quinc_warehouse_ids = fields.Many2many("stock.warehouse", string="Magasins autorisés")
    quinc_magasin_defaut_id = fields.Many2one(
        "stock.warehouse", string="Magasin par défaut",
        compute="_compute_quinc_magasin_defaut_id", store=True, readonly=False,
        help="Le magasin des devis que fait cet utilisateur : l'un de ses magasins autorisés.")

    @api.depends("quinc_warehouse_ids")
    def _compute_quinc_magasin_defaut_id(self):
        for utilisateur in self:
            # `_origin` : l'écran compare des brouillons de fiches.
            magasins = utilisateur.quinc_warehouse_ids._origin
            utilisateur.quinc_magasin_defaut_id = (
                utilisateur.quinc_magasin_defaut_id._origin & magasins or magasins[:1])

    @api.constrains("quinc_magasin_defaut_id", "quinc_warehouse_ids")
    def _check_quinc_magasin_defaut(self):
        for utilisateur in self:
            if utilisateur.quinc_magasin_defaut_id - utilisateur.quinc_warehouse_ids:
                raise ValidationError(self.env._(
                    "Le magasin par défaut de « %s » doit être l'un de ses magasins autorisés.",
                    utilisateur.name))

    def _get_invalidation_fields(self):
        # Les domaines des règles d'accès sont mis en cache : sans cela, un
        # changement de magasin ne prendrait effet qu'au redémarrage.
        return super()._get_invalidation_fields() | {"quinc_warehouse_ids"}

    def _quinc_est_cloisonne(self):
        """Vrai si l'utilisateur est limité à ses magasins. Lu par les règles d'accès."""
        self.ensure_one()
        return (self.has_groups(ROLES_DE_MAGASIN)
                and not self.has_group(GROUPE_PROPRIETAIRE))

    def _quinc_magasin_pour(self, societe):
        """Son magasin par défaut dans cette société."""
        magasins = self.quinc_warehouse_ids.filtered(lambda m: m.company_id == societe)
        return self.quinc_magasin_defaut_id & magasins or magasins[:1]

    def _quinc_remise_permise(self, societe):
        """Ce qu'il peut accorder seul par rapport au tarif, en pourcentage : `None` pour le
        propriétaire, qui n'a pas de limite, et 0 pour qui n'est pas responsable."""
        self.ensure_one()
        if self.id == SUPERUSER_ID or self.has_group(GROUPE_PROPRIETAIRE):
            return None
        if self.has_group("quincaillerie.group_quinc_responsable"):
            return societe.sudo().quinc_remise_max_responsable
        return 0

    def _get_default_warehouse_id(self):
        return (self._quinc_magasin_pour(self.env.company)
                or super()._get_default_warehouse_id())

    def _quinc_domaine_magasins(self, champ):
        """Domaine qui limite une liste, dont `champ` donne le magasin, à ceux de
        l'utilisateur. C'est un confort d'affichage : le cloisonnement est dans
        les règles d'accès."""
        self.ensure_one()
        if self.has_group(GROUPE_PROPRIETAIRE):
            return []
        return [(champ, "in", self.quinc_warehouse_ids.ids)]
