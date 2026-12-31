from odoo.tests import tagged

from .common import QuincCommon


@tagged("post_install", "-at_install")
class TestSetup(QuincCommon):
    def test_module_installe(self):
        module = self.env["ir.module.module"].search([("name", "=", "quincaillerie")])
        self.assertEqual(module.state, "installed")

    def test_categories_de_caisse(self):
        familles = ("visserie", "outillage", "plomberie", "electricite",
                    "peinture", "gros_oeuvre", "serrurerie", "divers")
        for famille in familles:
            caisse = self.env.ref(f"quincaillerie.pos_categ_{famille}")
            article = self.env.ref(f"quincaillerie.categ_{famille}")
            self.assertEqual(caisse.name, article.name)
        # Les caisses les affichent toutes.
        configs = self.env["pos.config"].search([("company_id", "=", self.company.id)])
        self.assertTrue(configs)
        self.assertFalse(any(configs.mapped("limit_categories")))

    def test_deux_magasins(self):
        wh = self.env["stock.warehouse"].search([("company_id", "=", self.company.id)])
        self.assertEqual(sorted(wh.mapped("code")), ["MAG1", "MAG2"])

    def test_types_d_operation_des_deux_magasins(self):
        """Mêmes noms français et numérotation propre à chaque magasin."""
        self.assertTrue(self.env["res.lang"]._get_code("fr_FR"))
        champs = ("in_type_id", "out_type_id", "int_type_id", "pick_type_id", "pack_type_id",
                  "qc_type_id", "store_type_id", "xdock_type_id", "pos_type_id")
        magasins = self._entrepots(self.company).with_context(lang="fr_FR")
        mag1 = magasins.filtered(lambda w: w.code == "MAG1")
        mag2 = magasins.filtered(lambda w: w.code == "MAG2")
        self.assertEqual(mag1.in_type_id.name, "Réceptions")
        for champ in champs:
            self.assertTrue(mag1[champ], champ)
            self.assertEqual(mag2[champ].name, mag1[champ].name, champ)
        self.assertEqual(mag1.pos_type_id.sequence_id.prefix, "MAG1/POS/")
        self.assertEqual(mag2.pos_type_id.sequence_id.prefix, "MAG2/POS/")

    def test_devise_ariary_sans_decimales(self):
        self.assertEqual(self.company.currency_id.name, "MGA")
        self.assertEqual(self.company.currency_id.rounding, 1.0)
        # Odoo arrondit la demie vers le haut.
        self.assertEqual(self.company.currency_id.round(1250.50), 1251.0)

    def test_une_caisse_par_magasin(self):
        configs = self.env["pos.config"].search([("company_id", "=", self.company.id)])
        self.assertEqual(sorted(configs.mapped("name")), ["Caisse Magasin 1", "Caisse Magasin 2"])
        self.assertEqual(
            sorted(configs.mapped("picking_type_id.warehouse_id.code")), ["MAG1", "MAG2"])

    def test_moyens_de_paiement(self):
        configs = self.env["pos.config"].search([("company_id", "=", self.company.id)])
        self.assertEqual(len(configs), 2)
        for config in configs:
            self.assertEqual(
                sorted(config.payment_method_ids.mapped("name")),
                ["Airtel Money", "Chèque", "Espèces", "MVola", "Orange Money"])
            cash = config.payment_method_ids.filtered(lambda m: m.name == "Espèces")
            self.assertIn(config.picking_type_id.warehouse_id.name, cash.journal_id.name)

    def test_pas_de_credit_a_la_caisse(self):
        methodes = self.env["pos.payment.method"].search([])
        self.assertTrue(methodes)
        self.assertFalse([n for n in methodes.mapped("name") if "rédit" in n])
        # Une méthode sans journal est un « compte client », c'est-à-dire du crédit.
        self.assertFalse(methodes.filtered(lambda m: not m.journal_id))

    def test_aucune_taxe_par_defaut(self):
        """Le plan générique apporte une taxe américaine de 15 % : elle ne doit
        pas s'ajouter aux prix (régime de TVA à valider avec le propriétaire)."""
        self.assertTrue(self.company.chart_template)
        self.assertEqual(self.company.country_id, self.env.ref("base.mg"))
        self.assertEqual(self.company.account_fiscal_country_id, self.env.ref("base.mg"))
        self.assertFalse(self.company.account_sale_tax_id)
        self.assertFalse(self.company.account_purchase_tax_id)
        article = self.env["product.template"].create({"name": "Article d'essai"})
        self.assertFalse(article.taxes_id)
        self.assertFalse(article.supplier_taxes_id)

    def test_mise_en_place_idempotente(self):
        def compte(modele):
            return self.env[modele].with_context(active_test=False).search_count(
                [("company_id", "=", self.company.id)])

        def entrepots():
            return [(w.id, w.name, w.code) for w in self._entrepots(self.company)]

        avant = {m: compte(m) for m in
                 ["stock.warehouse", "pos.config", "account.journal", "pos.payment.method"]}
        self.assertEqual(avant["pos.config"], 2)
        entrepots_avant = entrepots()
        self.company._quinc_setup_shops()
        self.company._quinc_setup_shops()
        self.assertEqual(avant, {m: compte(m) for m in avant})
        self.assertEqual(entrepots_avant, entrepots())

    def _entrepots(self, societe):
        return self.env["stock.warehouse"].with_context(active_test=False).search(
            [("company_id", "=", societe.id)], order="id")

    def test_entrepot_etranger_intact(self):
        """Seul l'entrepôt par défaut est renommé : un dépôt reste un dépôt."""
        societe = self.env["res.company"].create({"name": "Société d'essai"})
        # En test, Odoo crée lui-même l'entrepôt par défaut de la société.
        defaut = self._entrepots(societe)
        self.assertEqual(len(defaut), 1)
        depot = self.env["stock.warehouse"].create(
            {"name": "Dépôt", "code": "DEP", "company_id": societe.id})
        societe._quinc_setup_shops()
        self.assertEqual((depot.name, depot.code), ("Dépôt", "DEP"))
        self.assertEqual((defaut.name, defaut.code), ("Magasin 1", "MAG1"))
        self.assertEqual(
            sorted(self._entrepots(societe).mapped("code")), ["DEP", "MAG1", "MAG2"])

    def test_magasin_retrouve_par_son_nom(self):
        """Un code modifié à la main ne fait ni doublon ni erreur."""
        magasin = self._entrepots(self.company).filtered(lambda w: w.code == "MAG2")
        magasin.code = "M2"
        avant = self._entrepots(self.company)
        self.company._quinc_setup_shops()
        self.assertEqual(self._entrepots(self.company), avant)
        self.assertEqual((magasin.name, magasin.code), ("Magasin 2", "M2"))
