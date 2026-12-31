from odoo.tests import tagged

from odoo.addons.quincaillerie.tests.common import QuincCommon
from odoo.addons.quincaillerie_demo.hooks import _nom_de_la_societe

LOGINS = {
    "demo_user_vendeur1": ("vendeur1", "quincaillerie.group_quinc_vendeur", ["MAG1"]),
    "demo_user_vendeur2": ("vendeur2", "quincaillerie.group_quinc_vendeur", ["MAG2"]),
    "demo_user_responsable1": ("responsable1", "quincaillerie.group_quinc_responsable", ["MAG1"]),
    "demo_user_proprietaire": ("patron", "quincaillerie.group_quinc_proprietaire", []),
}


@tagged("post_install", "-at_install")
class TestDemo(QuincCommon):
    def setUp(self):
        super().setUp()
        self.articles = self.env["product.template"].search(
            [("categ_id", "child_of", self.env.ref("quincaillerie.categ_quincaillerie").id)])

    def _magasin(self, code):
        return self.env["stock.warehouse"].search(
            [("code", "=", code), ("company_id", "=", self.company.id)])

    def _quantites(self, code):
        produits = self.articles.product_variant_id.with_context(
            warehouse_id=self._magasin(code).id)
        return {p.id: p.qty_available for p in produits}

    def test_volume_et_repartition(self):
        self.assertTrue(150 <= len(self.articles) <= 200)
        for categ in self.env.ref("quincaillerie.categ_quincaillerie").child_id:
            self.assertGreaterEqual(len(self.articles.filtered(lambda a: a.categ_id == categ)), 12)

    def test_articles_vendables_et_scannables(self):
        for a in self.articles:
            self.assertTrue(a.is_storable, a.name)
            self.assertTrue(a.available_in_pos, a.name)
            self.assertTrue(a.barcode, a.name)
            self.assertEqual(a.list_price, round(a.list_price), a.name)
            self.assertEqual(a.standard_price, round(a.standard_price), a.name)
            self.assertLess(0, a.standard_price, a.name)
            self.assertLess(a.standard_price, a.list_price, a.name)
        self.assertEqual(len(set(self.articles.mapped("name"))), len(self.articles))

    def test_une_categorie_de_caisse_par_article(self):
        for a in self.articles:
            self.assertEqual(len(a.pos_categ_ids), 1, a.name)
            self.assertEqual(a.pos_categ_ids.name, a.categ_id.name, a.name)

    def test_unites(self):
        metre, kg = self.env.ref("uom.product_uom_meter"), self.env.ref("uom.product_uom_kgm")
        self.assertGreaterEqual(len(self.articles.filtered(lambda a: a.uom_id == metre)), 10)
        self.assertGreaterEqual(len(self.articles.filtered(lambda a: a.uom_id == kg)), 10)
        achat_plus_grand = self.articles.filtered(lambda a: a.uom_po_id.factor < a.uom_id.factor)
        self.assertGreaterEqual(len(achat_plus_grand), 5)
        for xmlid in ("uom_rouleau_100m", "uom_sac_50kg", "uom_barre_12m"):
            self.assertIn(self.env.ref(f"quincaillerie.{xmlid}"), achat_plus_grand.uom_po_id)

    def test_stock_dans_les_deux_magasins(self):
        for code in ("MAG1", "MAG2"):
            en_stock = [q for q in self._quantites(code).values() if q > 0]
            self.assertGreater(len(en_stock), 100, code)

    def test_stocks_differents_et_ruptures_au_magasin_2(self):
        mag1, mag2 = self._quantites("MAG1"), self._quantites("MAG2")
        self.assertGreaterEqual(len([q for q in mag2.values() if q == 0]), 5)
        for produit, quantite in mag1.items():
            self.assertNotEqual(quantite, mag2[produit])

    def test_nom_de_la_societe(self):
        """Seul le nom par défaut d'Odoo est remplacé."""
        self.assertEqual(self.company.name, "Quincaillerie Démo (fictif)")
        self.company.name = "Nom choisi"
        _nom_de_la_societe(self.env)
        self.assertEqual(self.company.name, "Nom choisi")
        self.company.name = "My Company"
        _nom_de_la_societe(self.env)
        self.assertEqual(self.company.name, "Quincaillerie Démo (fictif)")

    def test_tiers_fictifs(self):
        ids = self.env["ir.model.data"].search(
            [("module", "=", "quincaillerie_demo"), ("model", "=", "res.partner")]).mapped("res_id")
        # Sans les partenaires que les comptes de démonstration créent.
        comptes = self.env["res.users"].browse([
            self.env.ref(f"quincaillerie_demo.{xmlid}").id for xmlid in LOGINS])
        tiers = self.env["res.partner"].browse(ids) - comptes.partner_id
        clients = tiers.filtered("customer_rank")
        fournisseurs = tiers.filtered("supplier_rank")
        self.assertEqual((len(clients), len(fournisseurs)), (6, 4))
        self.assertEqual(len(clients.filtered("is_company")), 3)
        for tiers_ in tiers:
            self.assertRegex(tiers_.name, r" \(ficti(f|fs|ve)\)$")
            self.assertEqual(tiers_.city, "Antananarivo", tiers_.name)
            self.assertEqual(tiers_.country_id, self.env.ref("base.mg"), tiers_.name)

    def test_utilisateurs_de_demo(self):
        v1 = self.env.ref("quincaillerie_demo.demo_user_vendeur1")
        self.assertEqual(v1.quinc_warehouse_ids.mapped("code"), ["MAG1"])
        self.assertEqual(
            self.env["pos.config"].with_user(v1).search([]).mapped("name"), ["Caisse Magasin 1"])

    def test_comptes_de_demo(self):
        francais = self.env["res.lang"].search_count([("code", "=", "fr_FR")])
        for xmlid, (login, groupe, codes) in LOGINS.items():
            utilisateur = self.env.ref(f"quincaillerie_demo.{xmlid}")
            self.assertEqual(utilisateur.login, login)
            self.assertEqual(utilisateur.email, f"{login}@example.com")
            self.assertTrue(utilisateur.has_group(groupe), login)
            self.assertEqual(sorted(utilisateur.quinc_warehouse_ids.mapped("code")), codes, login)
            if francais:
                self.assertEqual(utilisateur.lang, "fr_FR", login)
            # Mot de passe de démonstration : identique au login.
            utilisateur.with_user(utilisateur)._check_credentials(
                {"type": "password", "password": login}, {"interactive": True})
        self.assertFalse(self.env.ref("quincaillerie_demo.demo_user_vendeur1").has_group(
            "quincaillerie.group_quinc_responsable"))

    def test_vendeur_ouvre_sa_caisse(self):
        v1 = self.env.ref("quincaillerie_demo.demo_user_vendeur1")
        caisse = self.env["pos.config"].with_user(v1).search([])
        caisse.open_ui()
        session = caisse.current_session_id
        session.set_opening_control(50000, "")
        self.assertEqual(session.state, "opened")
        donnees = session.load_data([])
        self.assertGreaterEqual(len(donnees["product.product"]["data"]), 150)
