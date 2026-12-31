from odoo import Command
from odoo.tests import TransactionCase


class QuincCommon(TransactionCase):
    """Classe de base des tests du module."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company

    @classmethod
    def _cree_utilisateur(cls, login, xmlid_groupe, codes_magasins):
        """Crée un utilisateur du groupe, autorisé sur les magasins donnés."""
        entrepots = cls.env["stock.warehouse"].search(
            [("code", "in", codes_magasins), ("company_id", "=", cls.company.id)])
        return cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": login,
            "login": f"quinc_{login}",
            # Odoo l'exige pour ouvrir et fermer une caisse (message de suivi).
            "email": f"quinc_{login}@example.com",
            "company_id": cls.company.id,
            "company_ids": [Command.set(cls.company.ids)],
            "groups_id": [Command.set(cls.env.ref(xmlid_groupe).ids)],
            "quinc_warehouse_ids": [Command.set(entrepots.ids)],
        })

    def _proprietaire(self):
        """L'utilisateur `patron` de la classe de test, ou un propriétaire neuf."""
        if not getattr(self, "patron", None):
            self.patron = self._cree_utilisateur(
                "proprietaire", "quincaillerie.group_quinc_proprietaire", [])
        return self.patron

    def _commande(self, fournisseur, entrepot, lignes):
        """Commande fournisseur créée et confirmée par le propriétaire, livrée à
        l'entrepôt. `lignes` : liste de (produit, quantité, unité, prix)."""
        commande = self.env["purchase.order"].with_user(self._proprietaire()).create({
            "partner_id": fournisseur.id,
            "company_id": entrepot.company_id.id,
            "picking_type_id": entrepot.in_type_id.id,
            "order_line": [Command.create({
                "product_id": produit.id, "product_qty": quantite,
                "product_uom": unite.id, "price_unit": prix,
            }) for produit, quantite, unite, prix in lignes],
        })
        commande.button_confirm()
        self.assertEqual(commande.state, "purchase")
        return commande

    def _recoit(self, reception, utilisateur, quantites=None):
        """Valide la réception avec les droits de l'utilisateur et la renvoie.

        `quantites` : {produit: quantité reçue, dans l'unité du mouvement} ; tout
        est reçu par défaut. Une réception partielle laisse un reliquat."""
        # Sans valeurs en cache, qui masqueraient un refus d'accès.
        self.env.flush_all()
        self.env.invalidate_all()
        reception = reception.with_user(utilisateur)
        for mouvement in reception.move_ids:
            mouvement.quantity = (
                mouvement.product_uom_qty if quantites is None
                else quantites.get(mouvement.product_id, 0))
            mouvement.picked = True
        resultat = reception.button_validate()
        if isinstance(resultat, dict):
            self.assertEqual(resultat["res_model"], "stock.backorder.confirmation")
            self.env[resultat["res_model"]].with_user(utilisateur).with_context(
                resultat["context"]).create({}).process()
        self.assertEqual(reception.state, "done")
        return reception

    def _transfert(self, src, dest, produit, qte, utilisateur):
        """L'utilisateur demande `qte` unités à l'entrepôt `src` pour l'entrepôt
        `dest`. Renvoie les deux bons : (expedition, reception)."""
        self.env.flush_all()
        self.env.invalidate_all()
        demande = self.env["quinc.transfert.demande"].with_user(utilisateur).create({
            "warehouse_dest_id": dest.id,
            "warehouse_src_id": src.id,
            "line_ids": [Command.create({"product_id": produit.id, "quantity": qte})],
        })
        action = demande.action_demander()
        self.assertEqual(action["res_model"], "stock.picking")
        reception = self.env["stock.picking"].browse(action["res_id"])
        bons = self.env["stock.picking"].search([("group_id", "=", reception.group_id.id)])
        return bons - reception, reception

    def _sortir(self, produit, entrepot, qte, uom):
        """Crée et valide une sortie du stock de l'entrepôt vers les clients."""
        move = self.env["stock.move"].create({
            "name": produit.display_name,
            "company_id": entrepot.company_id.id,
            "product_id": produit.id,
            "product_uom_qty": qte,
            "product_uom": uom.id,
            "location_id": entrepot.lot_stock_id.id,
            "location_dest_id": self.env.ref("stock.stock_location_customers").id,
        })
        move._action_confirm()
        move._action_assign()
        move.quantity = qte
        move.picked = True
        move._action_done()
        self.assertEqual(move.state, "done")
        return move
