"""Le magasin des devis, et la livraison prévue qui suit le devis que le vendeur modifie.

Hors propriétaire, un devis est toujours dans l'un des magasins de l'utilisateur. Les
règles d'accès (quinc_rules.xml) lui cachent les autres ; ce qu'elles ne voient pas à
l'écriture, la valeur nouvelle, est contrôlé ici.

Le vendeur n'a aucune écriture sur le stock. Quand Odoo reporte sur la livraison
un changement du devis (quantité, date, adresse, annulation, encaissement), les
méthodes ci-dessous l'annoncent dans le contexte, et stock.picking et stock.move
l'appliquent (voir `_quinc_livraisons_du_devis`). Un appel direct sur la
livraison reste refusé.
"""
from odoo import api, fields, models
from odoo.exceptions import AccessError

from .ecriture_directe import Marque

# Le contexte peut venir du navigateur. La marque est donc reconnue par son
# identité (`is`) : aucune valeur reçue de l'extérieur n'est cet objet.
CLE_FLUX_DEVIS = "quinc_flux_devis"
MARQUE_FLUX_DEVIS = Marque("flux-devis")


def _verifie_devis_accessibles(enregistrements, devis):
    """Refuse de rattacher ces enregistrements à un devis d'un autre magasin."""
    env = enregistrements.env
    if not env.su and env.user._quinc_est_cloisonne():
        devis.with_env(env).check_access("write")


def _magasins_proposes(modele):
    """Domaine des magasins où l'utilisateur peut faire un devis : un confort d'écran, le
    contrôle est dans `_check_quinc_magasin`."""
    utilisateur = modele.env.user
    return ([("id", "in", utilisateur.quinc_warehouse_ids.ids)]
            if utilisateur._quinc_est_cloisonne() else [])


class SaleOrder(models.Model):
    _inherit = "sale.order"

    warehouse_id = fields.Many2one(domain=_magasins_proposes)

    def _compute_warehouse_id(self):
        """Odoo prend le magasin du vendeur du devis, qui est souvent celui du client :
        ce peut être un vendeur de l'autre magasin. Ici, c'est celui de l'utilisateur, et
        changer de vendeur ne déplace pas le devis."""
        utilisateur = self.env.user
        if not utilisateur._quinc_est_cloisonne():
            return super()._compute_warehouse_id()
        for devis in self:
            if devis.warehouse_id.company_id != devis.company_id:
                devis.warehouse_id = utilisateur._quinc_magasin_pour(devis.company_id)

    @api.constrains("warehouse_id", "company_id")
    def _check_quinc_magasin(self):
        utilisateur = self.env.user
        if self.env.su or not utilisateur._quinc_est_cloisonne():
            return
        for devis in self.sudo():
            if devis.warehouse_id not in utilisateur.quinc_warehouse_ids:
                raise AccessError(self.env._(
                    "Un devis se fait dans l'un de vos magasins (%s).",
                    ", ".join(utilisateur.quinc_warehouse_ids.mapped("name"))
                    or self.env._("aucun ne vous est attribué")))

    @api.constrains("procurement_group_id")
    def _check_quinc_groupe(self):
        # Le groupe relie une commande à ses livraisons : jamais à celles d'une autre, ni
        # à un transfert. Voir aussi procurement_group.py.
        if self.env.su or not self.env.user._quinc_est_cloisonne():
            return
        if any(devis.procurement_group_id.sale_id != devis
               for devis in self.sudo() if devis.procurement_group_id):
            raise AccessError(self.env._(
                "Ce groupe de livraison n'est pas celui de cette commande."))

    def _quinc_est_engage(self):
        """Vrai si la commande est confirmée, ou si sa marchandise est déjà réservée ou
        sortie, quel que soit l'état qu'on lui a donné."""
        self.ensure_one()
        return self.state == "sale" or any(
            transfert.state != "cancel" for transfert in self.sudo().picking_ids)

    def _quinc_verifie_magasin_fige(self, magasin_id):
        """La marchandise part du magasin où la commande a été confirmée."""
        if self.env.su or not self.env.user._quinc_est_cloisonne():
            return
        self.check_access("write")
        if any(devis.warehouse_id.id != magasin_id and devis._quinc_est_engage()
               for devis in self):
            raise AccessError(self.env._(
                "Seul le propriétaire change le magasin d'une commande confirmée."))

    def write(self, values):
        if "warehouse_id" in values:
            self._quinc_verifie_magasin_fige(values["warehouse_id"])
        return super(SaleOrder, self.with_context(
            **{CLE_FLUX_DEVIS: MARQUE_FLUX_DEVIS})).write(values)

    def _action_cancel(self):
        return super(SaleOrder, self.with_context(
            **{CLE_FLUX_DEVIS: MARQUE_FLUX_DEVIS}))._action_cancel()


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    @api.constrains("order_id", "route_id")
    def _check_quinc_magasin(self):
        _verifie_devis_accessibles(self, self.sudo().order_id)
        if self._quinc_parties_d_ailleurs():
            raise AccessError(self.env._(
                "Cette route ferait partir la marchandise de l'autre magasin."))

    def _quinc_parties_d_ailleurs(self):
        """Les lignes dont la route fait partir la marchandise d'un magasin qui n'est pas à
        l'utilisateur : une route choisie sur la ligne l'emporte sur le magasin du devis."""
        utilisateur = self.env.user
        if self.env.su or not utilisateur._quinc_est_cloisonne():
            return self.browse()
        return self.sudo().filtered(
            lambda ligne: ligne.route_id
            and ligne.warehouse_id - utilisateur.quinc_warehouse_ids).with_env(self.env)

    def _action_launch_stock_rule(self, previous_product_uom_qty=False):
        # Une route posée par le propriétaire. Odoo refuserait aussi, mais sans dire
        # pourquoi : l'utilisateur ne peut pas créer de livraison dans l'autre magasin.
        ailleurs = self.filtered(
            lambda ligne: ligne.state == "sale")._quinc_parties_d_ailleurs()
        if ailleurs:
            raise AccessError(self.env._(
                "La route choisie pour « %s » fait partir la marchandise de l'autre magasin : "
                "seul le propriétaire peut confirmer ou modifier cette vente.",
                ", ".join(ailleurs.product_id.mapped("display_name"))))
        return super()._action_launch_stock_rule(
            previous_product_uom_qty=previous_product_uom_qty)

    def write(self, values):
        return super(SaleOrderLine, self.with_context(
            **{CLE_FLUX_DEVIS: MARQUE_FLUX_DEVIS})).write(values)


class SaleOrderOption(models.Model):
    _inherit = "sale.order.option"

    @api.constrains("order_id")
    def _check_quinc_magasin(self):
        _verifie_devis_accessibles(self, self.sudo().order_id)
