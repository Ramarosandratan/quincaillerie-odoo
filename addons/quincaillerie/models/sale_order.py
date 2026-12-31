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
from odoo import api, models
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


class SaleOrder(models.Model):
    _inherit = "sale.order"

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
        # Le groupe relie une commande à ses livraisons : jamais à celles d'une autre.
        _verifie_devis_accessibles(self, self.sudo().procurement_group_id.sale_id)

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
        lignes = self.sudo()
        _verifie_devis_accessibles(self, lignes.order_id)
        utilisateur = self.env.user
        if self.env.su or not utilisateur._quinc_est_cloisonne():
            return
        # Une route choisie sur la ligne l'emporte sur le magasin du devis.
        if lignes.filtered("route_id").warehouse_id - utilisateur.quinc_warehouse_ids:
            raise AccessError(self.env._(
                "Cette route ferait partir la marchandise de l'autre magasin."))

    def write(self, values):
        return super(SaleOrderLine, self.with_context(
            **{CLE_FLUX_DEVIS: MARQUE_FLUX_DEVIS})).write(values)


class SaleOrderOption(models.Model):
    _inherit = "sale.order.option"

    @api.constrains("order_id")
    def _check_quinc_magasin(self):
        _verifie_devis_accessibles(self, self.sudo().order_id)
