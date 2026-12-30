from odoo.tests import TransactionCase


class QuincCommon(TransactionCase):
    """Classe de base des tests du module."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company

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
