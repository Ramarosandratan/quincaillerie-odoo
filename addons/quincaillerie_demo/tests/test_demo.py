from odoo.tests import tagged

from odoo.addons.quincaillerie.tests.common import QuincCommon
from odoo.addons.quincaillerie_demo.hooks import _nom_de_la_societe
from odoo.addons.quincaillerie_demo.ventes import jeu_de_ventes

LOGINS = {
    "demo_user_vendeur1": ("vendeur1", "quincaillerie.group_quinc_vendeur", ["MAG1"]),
    "demo_user_vendeur2": ("vendeur2", "quincaillerie.group_quinc_vendeur", ["MAG2"]),
    "demo_user_responsable1": ("responsable1", "quincaillerie.group_quinc_responsable", ["MAG1"]),
    "demo_user_responsable2": ("responsable2", "quincaillerie.group_quinc_responsable", ["MAG2"]),
    "demo_user_proprietaire": ("patron", "quincaillerie.group_quinc_proprietaire", []),
    "demo_user_magasinier1": ("magasinier1", "quincaillerie.group_quinc_magasinier", ["MAG1"]),
    "demo_user_magasinier2": ("magasinier2", "quincaillerie.group_quinc_magasinier", ["MAG2"]),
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
        self.assertEqual((len(clients), len(fournisseurs)), (7, 4))
        self.assertEqual(len(clients.filtered("is_company")), 4)
        for tiers_ in tiers:
            self.assertRegex(tiers_.name, r" \(ficti(f|fs|ve)\)$")
            self.assertEqual(tiers_.city, "Antananarivo", tiers_.name)
            self.assertEqual(tiers_.country_id, self.env.ref("base.mg"), tiers_.name)
            self.assertFalse(tiers_.phone or tiers_.mobile, tiers_.name)
            self.assertRegex(tiers_.email or "x@example.com", r"@example\.com$", tiers_.name)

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

    def test_fournisseur_et_prix_d_achat_de_chaque_article(self):
        for article in self.articles:
            offres = article.seller_ids
            self.assertEqual(len(offres), 1, article.name)
            self.assertIn("(fict", offres.partner_id.name, article.name)
            self.assertEqual(offres.product_uom, article.uom_po_id, article.name)
            self.assertEqual(offres.price, round(offres.price), article.name)
            prix_unite_de_stock = article.uom_po_id._compute_price(offres.price, article.uom_id)
            self.assertLess(0, prix_unite_de_stock, article.name)
            self.assertLess(prix_unite_de_stock, article.list_price, article.name)
        self.assertEqual(len(self.articles.seller_ids.partner_id), 4)

    def test_seuils_poses_par_le_proprietaire(self):
        patron = self.env.ref("quincaillerie_demo.demo_user_proprietaire")
        for code in ("MAG1", "MAG2"):
            seuils = self.env["stock.warehouse.orderpoint"].search(
                [("warehouse_id", "=", self._magasin(code).id),
                 ("product_id", "in", self.articles.product_variant_id.ids)])
            self.assertGreaterEqual(len(seuils), 30, code)
            # Un seuil manuel créé par le superutilisateur est supprimé une fois servi.
            self.assertEqual(seuils.create_uid, patron, code)
            self.assertEqual(set(seuils.mapped("trigger")), {"manual"}, code)

    def test_sous_le_seuil_dans_un_magasin_et_pas_dans_l_autre(self):
        sous_le_seuil = {}
        for code in ("MAG1", "MAG2"):
            seuils = self.env["stock.warehouse.orderpoint"].search(
                [("warehouse_id", "=", self._magasin(code).id)])
            sous_le_seuil[code] = seuils.filtered(lambda s: s.qty_to_order > 0).product_id
            self.assertTrue(sous_le_seuil[code], code)
        self.assertTrue(sous_le_seuil["MAG1"] - sous_le_seuil["MAG2"])
        self.assertTrue(sous_le_seuil["MAG2"] - sous_le_seuil["MAG1"])

    def test_commande_creee_dans_la_langue_du_proprietaire(self):
        if not self.env["res.lang"].search_count([("code", "=", "fr_FR")]):
            self.skipTest("Français non installé.")
        commande = self.env["purchase.order"].search(
            [("state", "=", "purchase"), ("company_id", "=", self.company.id),
             ("picking_type_id", "=", self._magasin("MAG1").in_type_id.id)])
        messages = " ".join(str(m) for m in commande.picking_ids.message_ids.mapped("body"))
        self.assertIn(commande.name, messages)
        self.assertNotIn("This transfer", messages)

    def test_commande_a_recevoir_au_magasin_1(self):
        commande = self.env["purchase.order"].search(
            [("state", "=", "purchase"),
             ("picking_type_id", "=", self._magasin("MAG1").in_type_id.id),
             ("company_id", "=", self.company.id)])
        self.assertEqual(len(commande), 1)
        self.assertEqual(commande.user_id,
                         self.env.ref("quincaillerie_demo.demo_user_proprietaire"))
        self.assertEqual(commande.picking_ids.mapped("state"), ["assigned"])
        self.assertIn(10, commande.order_line.mapped("product_qty"))
        # La réception fera bouger le coût moyen d'au moins un article.
        self.assertTrue(any(
            ligne.product_uom._compute_price(ligne.price_unit, ligne.product_id.uom_id)
            > ligne.product_id.standard_price
            for ligne in commande.order_line))

    # --- Clients professionnels ---

    def _pro(self, numero):
        return self.env.ref(f"quincaillerie_demo.demo_client_pro{numero}")

    def _commandes(self, *etats):
        return self.env["sale.order"].search([
            ("partner_id", "in", [self._pro(n).id for n in range(1, 5)]),
            ("state", "in", etats)])

    def test_plafonds_et_tarifs_des_professionnels(self):
        clients = self.env["res.partner"].union(*(self._pro(n) for n in range(1, 5)))
        self.assertTrue(all(client.credit_limit > 0 for client in clients))
        pro = clients.filtered(
            lambda c: c.property_product_pricelist == self.company.quinc_tarif_pro_id)
        self.assertEqual(pro, self._pro(1) | self._pro(2))
        self.assertEqual((clients - pro).property_product_pricelist,
                         self.company.quinc_tarif_public_id)
        # Un seul est proche de son plafond, sans le dépasser.
        proches = clients.filtered(
            lambda c: 0.8 * c.credit_limit <= c.quinc_dette <= c.credit_limit)
        self.assertEqual(proches, self._pro(2))

    def test_devis_pret_a_confirmer(self):
        devis = self._commandes("draft", "sent")
        self.assertEqual(len(devis), 1)
        self.assertEqual(devis.warehouse_id, self._magasin("MAG1"))
        self.assertEqual(devis.pricelist_id, self.company.quinc_tarif_pro_id)
        for ligne in devis.order_line:
            self.assertEqual(ligne.price_unit * (1 - ligne.discount / 100),
                             round(ligne.product_id.list_price * 0.95))
        # Le vendeur du magasin le confirme sans dépasser le plafond.
        vendeur = self.env.ref("quincaillerie_demo.demo_user_vendeur1")
        self.env.invalidate_all()
        devis.with_user(vendeur).action_confirm()
        self.assertEqual(devis.state, "sale")

    def test_commande_livree_en_partie_et_reglee_en_partie(self):
        commande = self._commandes("sale")
        responsable = self.env.ref("quincaillerie_demo.demo_user_responsable1")
        self.assertEqual((commande.partner_id, commande.warehouse_id, commande.create_uid),
                         (self._pro(2), self._magasin("MAG1"), responsable))
        self.assertEqual(commande.delivery_status, "partial")
        self.assertEqual(sorted(commande.picking_ids.mapped("state")), ["assigned", "done"])
        facture = commande.invoice_ids
        self.assertEqual((len(facture), facture.state, facture.payment_state,
                          facture.quinc_warehouse_id),
                         (1, "posted", "partial", self._magasin("MAG1")))
        for ligne in commande.order_line:
            self.assertEqual(ligne.qty_invoiced, ligne.qty_delivered)
        self.assertLess(0, facture.amount_residual)
        paiement = self.env["account.payment"].search([("partner_id", "=", self._pro(2).id)])
        self.assertEqual(paiement.journal_id.quinc_warehouse_id, self._magasin("MAG1"))
        self.assertEqual(paiement.amount, facture.amount_total - facture.amount_residual)

    def test_ventes_dans_la_langue_du_responsable(self):
        if not self.env["res.lang"].search_count([("code", "=", "fr_FR")]):
            self.skipTest("Français non installé.")
        messages = " ".join(str(m) for m in self._commandes(
            "sale").picking_ids.message_ids.mapped("body"))
        self.assertIn("transfert a été créé", messages)
        self.assertNotIn("This transfer", messages)

    def test_ventes_creees_une_seule_fois(self):
        """La mise à jour d'une démonstration déjà servie n'y ajoute rien."""
        avant = self.env["sale.order"].search([])
        jeu_de_ventes(self.env)
        self.assertEqual(self.env["sale.order"].search([]), avant)
