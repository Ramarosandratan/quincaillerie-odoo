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
