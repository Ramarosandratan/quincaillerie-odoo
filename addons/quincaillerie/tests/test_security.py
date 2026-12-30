from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import QuincCommon


class QuincSecurityCommon(QuincCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.vendeur1 = cls._cree_utilisateur("v1", "quincaillerie.group_quinc_vendeur", ["MAG1"])
        cls.vendeur0 = cls._cree_utilisateur("v0", "quincaillerie.group_quinc_vendeur", [])
        cls.magasinier1 = cls._cree_utilisateur(
            "m1", "quincaillerie.group_quinc_magasinier", ["MAG1"])
        cls.responsable1 = cls._cree_utilisateur(
            "r1", "quincaillerie.group_quinc_responsable", ["MAG1"])
        cls.patron = cls._cree_utilisateur("p", "quincaillerie.group_quinc_proprietaire", [])

    @classmethod
    def _magasin(cls, code):
        return cls.env["stock.warehouse"].search(
            [("code", "=", code), ("company_id", "=", cls.company.id)])

    @classmethod
    def _caisse(cls, nom):
        return cls.env["pos.config"].search(
            [("name", "=", nom), ("company_id", "=", cls.company.id)])


@tagged("post_install", "-at_install")
class TestSecurity(QuincSecurityCommon):
    def test_vendeur_ne_voit_que_sa_caisse(self):
        configs = self.env["pos.config"].with_user(self.vendeur1).search([])
        self.assertEqual(configs.mapped("name"), ["Caisse Magasin 1"])

    def test_vendeur_sans_magasin_ne_voit_aucune_caisse(self):
        # Review Focus 2
        self.assertFalse(self.env["pos.config"].with_user(self.vendeur0).search([]))

    def test_vendeur_ne_voit_pas_les_operations_de_lautre_magasin(self):
        types = self.env["stock.picking.type"].with_user(self.vendeur1).search([])
        self.assertEqual(set(types.mapped("warehouse_id.code")), {"MAG1"})

    def test_magasinier_et_responsable_cloisonnes(self):
        for utilisateur in (self.magasinier1, self.responsable1):
            types = self.env["stock.picking.type"].with_user(utilisateur).search([])
            self.assertEqual(set(types.mapped("warehouse_id.code")), {"MAG1"})

    def test_vendeur_ne_peut_pas_ecrire_sur_lautre_caisse(self):
        autre = self._caisse("Caisse Magasin 2")
        with self.assertRaises(AccessError):
            autre.with_user(self.vendeur1).write({"name": "x"})

    def test_vendeur_ne_peut_pas_ouvrir_la_caisse_de_lautre_magasin(self):
        autre = self._caisse("Caisse Magasin 2")
        with self.assertRaises(AccessError):
            self.env["pos.session"].with_user(self.vendeur1).create({"config_id": autre.id})

    def test_sessions_commandes_et_transferts_cloisonnes(self):
        session = self.env["pos.session"].create(
            {"config_id": self._caisse("Caisse Magasin 2").id})
        commande = self.env["pos.order"].create({
            "session_id": session.id, "company_id": self.company.id,
            "amount_tax": 0, "amount_total": 0, "amount_paid": 0, "amount_return": 0})
        magasin = self._magasin("MAG2")
        transfert = self.env["stock.picking"].create({
            "picking_type_id": magasin.int_type_id.id,
            "location_id": magasin.lot_stock_id.id,
            "location_dest_id": magasin.lot_stock_id.id})
        for enregistrement in (session, commande, transfert):
            with self.subTest(modele=enregistrement._name):
                modele = self.env[enregistrement._name]
                domaine = [("id", "=", enregistrement.id)]
                self.assertFalse(modele.with_user(self.vendeur1).search(domaine))
                self.assertEqual(modele.with_user(self.patron).search(domaine), enregistrement)

    def test_changer_les_magasins_prend_effet_aussitot(self):
        Config = self.env["pos.config"].with_user(self.vendeur1)
        self.assertEqual(Config.search([]).mapped("name"), ["Caisse Magasin 1"])
        self.vendeur1.quinc_warehouse_ids = [Command.set(self._magasin("MAG2").ids)]
        self.assertEqual(Config.search([]).mapped("name"), ["Caisse Magasin 2"])

    def test_vendeur_lit_le_stock_de_lautre_magasin(self):
        mag2 = self._magasin("MAG2")
        article = self.env["product.product"].create({"name": "Vis test", "is_storable": True})
        self.env["stock.quant"]._update_available_quantity(article, mag2.lot_stock_id, 7)
        vu = article.with_user(self.vendeur1).with_context(warehouse_id=mag2.id)
        self.assertEqual(vu.qty_available, 7)

    def test_proprietaire_voit_les_deux_caisses(self):
        self.assertEqual(len(self.env["pos.config"].with_user(self.patron).search([])), 2)

    def test_vendeur_ne_voit_pas_le_prix_dachat(self):
        article = self.env["product.product"].create({"name": "Vis test", "standard_price": 100})
        for enregistrement in (article, article.product_tmpl_id):
            with self.assertRaises(AccessError):
                enregistrement.with_user(self.vendeur1).read(["standard_price"])
            enregistrement.with_user(self.patron).read(["standard_price"])

    def test_vendeur_voit_les_unites_de_mesure(self):
        self.assertTrue(self.vendeur1.has_group("uom.group_uom"))


@tagged("post_install", "-at_install")
class TestFluxSansPrixDachat(QuincSecurityCommon):
    """Les écrans et opérations standard restent utilisables sans droit sur le
    prix d'achat."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.mag1 = cls._magasin("MAG1")
        moyenne = cls.env["product.category"].create(
            {"name": "Coût moyen", "property_cost_method": "average"})
        premier_entre = cls.env["product.category"].create(
            {"name": "Premier entré", "property_cost_method": "fifo"})
        cls.articles = cls.env["product.product"].create([
            {"name": nom, "is_storable": True, "available_in_pos": True,
             "list_price": 500, "standard_price": 300, "categ_id": categorie.id}
            for nom, categorie in (
                ("Clou test", cls.env.ref("quincaillerie.categ_quincaillerie")),
                ("Colle test", moyenne),
                ("Peinture test", premier_entre))
        ])
        for article in cls.articles:
            cls.env["stock.quant"]._update_available_quantity(
                article, cls.mag1.lot_stock_id, 10)

    def _comme(self, enregistrements, utilisateur):
        """Comme un appel du navigateur : sans superutilisateur ni valeurs en
        cache, qui masqueraient un refus d'accès."""
        self.env.flush_all()
        self.env.invalidate_all()
        enregistrements = enregistrements.with_user(utilisateur)
        self.assertFalse(enregistrements.env.su)
        return enregistrements

    def test_ecrans_articles(self):
        for utilisateur in (self.vendeur1, self.magasinier1, self.responsable1):
            for modele in ("product.template", "product.product"):
                with self.subTest(utilisateur=utilisateur.login, modele=modele):
                    Modele = self.env[modele].with_user(utilisateur)
                    vues = Modele.get_views(
                        [(False, "form"), (False, "list"), (False, "kanban")])
                    for vue in vues["views"].values():
                        self.assertNotIn('name="standard_price"', vue["arch"])
                    champs = vues["models"][modele]["fields"]
                    self.assertNotIn("standard_price", champs)
                    article = self.articles[0]
                    if modele == "product.template":
                        article = article.product_tmpl_id
                    self._comme(article, utilisateur).read(list(champs))

    def test_responsable_cree_et_copie_un_article(self):
        article = self._comme(self.env["product.template"], self.responsable1).create(
            {"name": "Article du responsable"})
        self.assertTrue(article.product_variant_ids)
        self._comme(self.articles[0].product_tmpl_id, self.responsable1).copy()

    def test_vente_en_caisse(self):
        caisse = self._caisse("Caisse Magasin 1")
        session = self.env["pos.session"].with_user(self.vendeur1).create(
            {"config_id": caisse.id})
        # `pos.session.create` renvoie la session en superutilisateur.
        self._comme(session, self.vendeur1).set_opening_control(0, "")

        donnees = self._comme(session, self.vendeur1).load_data([])
        self.assertFalse({m: d["error"] for m, d in donnees.items() if d.get("error")})
        articles = donnees["product.product"]
        charges = {a["id"]: a for a in articles["data"]}
        for article in self.articles:
            # Le prix d'achat n'est jamais envoyé à la caisse du vendeur.
            self.assertEqual(charges[article.id]["standard_price"], 0)
        # Absent des champs que la caisse redemande au serveur, mais déclaré
        # dans son modèle pour que les fiches article restent utilisables.
        self.assertNotIn("standard_price", articles["fields"])
        self.assertIn("standard_price", articles["relations"])

        # Un service n'a pas de mouvement de stock : son coût est lu sans
        # qu'aucune valorisation ne l'ait mis en cache.
        service = self.env["product.product"].create({
            "name": "Découpe test", "type": "service", "available_in_pos": True,
            "list_price": 500, "standard_price": 300})
        vendus = self.articles + service
        especes = caisse.payment_method_ids.filtered("is_cash_count")
        client = self.env["res.partner"].create({"name": "Client test"})
        total = 500 * len(vendus)
        # Une vente au comptoir, puis une vente facturée.
        for numero, facture in enumerate((False, True), start=1):
            self._comme(self.env["pos.order"], self.vendeur1).sync_from_ui([{
                "uuid": f"quinc-test-{numero}",
                "name": f"Vente test {numero}",
                "session_id": session.id,
                "user_id": self.vendeur1.id,
                "partner_id": client.id if facture else False,
                "to_invoice": facture,
                "date_order": fields.Datetime.to_string(fields.Datetime.now()),
                "state": "paid",
                "amount_tax": 0,
                "amount_total": total,
                "amount_paid": total,
                "amount_return": 0,
                "lines": [Command.create({
                    "product_id": article.id, "qty": 1, "price_unit": 500,
                    "price_subtotal": 500, "price_subtotal_incl": 500,
                }) for article in vendus],
                "payment_ids": [Command.create(
                    {"amount": total, "payment_method_id": especes.id})],
            }])
        commandes = session.order_ids
        self.assertEqual(len(commandes), 2)
        self.assertEqual(len(commandes.account_move), 1)

        self._comme(session, self.vendeur1).post_closing_cash_details(2 * total)
        resultat = self._comme(session, self.vendeur1).close_session_from_ui()
        self.assertTrue(resultat["successful"], resultat)
        self.assertEqual(session.state, "closed")
        # Le coût, lui, est bien calculé pour le propriétaire.
        self.assertEqual(set(commandes.lines.mapped("total_cost")), {300})
        for article in self.articles:
            self.assertEqual(
                article.with_context(warehouse_id=self.mag1.id).qty_available, 8)

    def test_devis_et_livraison(self):
        client = self.env["res.partner"].create({"name": "Client test"})
        devis = self.env["sale.order"].with_user(self.vendeur1).create({
            "partner_id": client.id,
            "warehouse_id": self.mag1.id,
            "order_line": [Command.create(
                {"product_id": article.id, "product_uom_qty": 2})
                for article in self.articles],
        })
        self._comme(devis, self.vendeur1).action_confirm()
        livraison = self._comme(devis, self.vendeur1).picking_ids
        for move in livraison.move_ids:
            move.quantity = 2
            move.picked = True
        self._comme(livraison, self.vendeur1).button_validate()
        self.assertEqual(livraison.state, "done")

    def test_inventaire_par_le_magasinier(self):
        quants = self.env["stock.quant"].search([
            ("product_id", "in", self.articles.ids),
            ("location_id", "=", self.mag1.lot_stock_id.id)])
        for quantite in (8, 12):  # un manquant puis un surplus
            vus = self._comme(quants, self.magasinier1)
            vus.with_context(inventory_mode=True).write({"inventory_quantity": quantite})
            self._comme(quants, self.magasinier1).action_apply_inventory()
            self.assertEqual(set(quants.mapped("quantity")), {quantite})

    def _receptionne(self, prix):
        fournisseur = self.env["res.partner"].create({"name": "Fournisseur test"})
        achat = self.env["purchase.order"].create({
            "partner_id": fournisseur.id,
            "picking_type_id": self.mag1.in_type_id.id,
            "order_line": [Command.create(
                {"product_id": article.id, "product_qty": 10, "price_unit": prix})
                for article in self.articles],
        })
        achat.button_confirm()
        reception = self._comme(achat.picking_ids, self.magasinier1)
        for move in reception.move_ids:
            move.quantity = 10
            move.picked = True
        self._comme(reception, self.magasinier1).button_validate()
        self.assertEqual(reception.state, "done")

    def test_reception_par_le_magasinier(self):
        self._receptionne(400)
        # Le coût moyen est mis à jour par la réception (le stock initial,
        # posé sans écriture de valorisation, ne compte pas).
        self.assertEqual(self.articles[1].standard_price, 400)
        # La deuxième réception relit le coût pour le moyenner.
        self._receptionne(600)
        self.assertEqual(self.articles[1].standard_price, 500)
