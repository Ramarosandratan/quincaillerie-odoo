from odoo.tests import TransactionCase


class QuincCommon(TransactionCase):
    """Classe de base des tests du module."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
