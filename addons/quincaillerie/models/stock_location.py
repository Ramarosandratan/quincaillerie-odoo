"""D'un magasin à l'autre, la marchandise passe par un emplacement de transit.

Hors propriétaire, un mouvement ne touche que les emplacements internes des
magasins de l'utilisateur, et un bon ne désigne que ceux qu'implique son type
d'opération (`_quinc_verifie_trajet`). Le contrôle est fait en Python : à l'écriture, une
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
        hors_societe = self.sudo().filtered(
            lambda e: e.company_id and e.company_id not in user.company_ids
            or e._quinc_entre_societes())
        if hors_societe:
            raise AccessError(_(
                "Emplacement d'une autre société, ou entre sociétés : %s.",
                ", ".join(hors_societe.mapped("complete_name"))))
        interdits = self.sudo().filtered(
            lambda e: e.usage == "internal" and e.warehouse_id not in user.quinc_warehouse_ids)
        if interdits:
            raise AccessError(_(
                "Emplacement d'un autre magasin : %s. Passez par un emplacement de transit.",
                ", ".join(interdits.mapped("complete_name"))))

    def _quinc_entre_societes(self):
        """Odoo compte comme livré à un client ce qui part vers ce transit."""
        self.ensure_one()
        intersociete = self.env.ref(
            "stock.stock_location_inter_company", raise_if_not_found=False)
        return bool(intersociete) and self._child_of(intersociete)

    def _quinc_verifie_trajet(self, document):
        """Ces emplacements, que l'utilisateur vient de donner à ce bon, ce mouvement ou
        cette ligne, sont ceux qu'implique son type d'opération. Ailleurs, la marchandise
        quitterait le stock sans vente ni mise au rebut."""
        self._quinc_verifie_magasin()
        document = document.sudo()
        bon = document if document._name == "stock.picking" else document.picking_id
        mouvement = document.move_id if document._name == "stock.move.line" else (
            document if document._name == "stock.move" else document.browse())
        contenant = mouvement if document._name == "stock.move.line" and mouvement else bon
        types = bon.picking_type_id or (
            mouvement and mouvement.picking_type_id)
        if not types:
            # Un mouvement sans bon : les opérations ordinaires des magasins.
            magasins = self.env.user.quinc_warehouse_ids.sudo()
            types = magasins.in_type_id | magasins.out_type_id
        racines = types.default_location_src_id | types.default_location_dest_id
        # Il suit le document qui le contient, vérifié en même temps que lui.
        suivis = self.browse() if contenant == document else (
            contenant.location_id | contenant.location_dest_id)
        vente = bon.sale_id or mouvement and mouvement.sale_line_id
        codes = set(types.mapped("code"))
        partenaire = bon.partner_id.with_company(types.company_id[:1])

        def permis(emplacement):
            if (emplacement.usage == "internal" or emplacement in suivis
                    or any(emplacement._child_of(racine) for racine in racines)):
                return True
            if emplacement.usage == "customer":
                return emplacement == partenaire.property_stock_customer
            if emplacement.usage == "supplier":
                # Une sortie sans vente rend aussi la marchandise à un fournisseur.
                return not vente and (
                    codes == {"outgoing"} or emplacement == partenaire.property_stock_supplier)
            if emplacement.usage == "transit":
                # Celui de la société a ses propres règles, à la validation.
                return emplacement == types.company_id.internal_transit_location_id or (
                    codes == {"internal"} and emplacement.company_id == types.company_id)
            return False

        interdits = self.sudo().filtered(lambda e: not e.active or not permis(e))
        if interdits:
            raise AccessError(_(
                "Seul le propriétaire choisit cet emplacement, que ce type d'opération "
                "n'utilise pas : %s.", ", ".join(interdits.mapped("complete_name"))))
