from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.service.model import get_public_method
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

    def _comme(self, enregistrements, utilisateur):
        """Comme un appel du navigateur : sans superutilisateur ni valeurs en
        cache, qui masqueraient un refus d'accès."""
        self.env.flush_all()
        self.env.invalidate_all()
        enregistrements = enregistrements.with_user(utilisateur)
        self.assertFalse(enregistrements.env.su)
        return enregistrements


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

    def _transfert_valide(self, transfert, utilisateur, quantite=None):
        for move in transfert.move_ids:
            move.quantity = quantite or move.product_uom_qty
            move.picked = True
        return self._comme(transfert, utilisateur).button_validate()

    def test_reliquat_et_retour_par_le_magasinier(self):
        achat = self._commande_achat(400)
        reception = self._comme(achat.picking_ids, self.magasinier1)
        for move in reception.move_ids:
            move.quantity = 4
            move.picked = True
        self._comme(reception, self.magasinier1).with_context(
            skip_backorder=True).button_validate()
        self.assertEqual(reception.state, "done")
        reliquat = achat.picking_ids - reception.sudo()
        self.assertEqual(len(reliquat), 1)
        self._transfert_valide(self._comme(reliquat, self.magasinier1), self.magasinier1)
        self.assertEqual(reliquat.state, "done")

        assistant = self._comme(self.env["stock.return.picking"], self.magasinier1).with_context(
            active_id=reception.id, active_model="stock.picking").create({})
        assistant.product_return_moves.quantity = 1
        retour = self.env["stock.picking"].browse(assistant.action_create_returns()["res_id"])
        self._transfert_valide(self._comme(retour, self.magasinier1), self.magasinier1)
        self.assertEqual(retour.state, "done")

    def _ouvre(self, enregistrement, utilisateur):
        """Ouvre la fiche comme le navigateur : vues, puis lecture des champs
        avec le nom des enregistrements liés."""
        modele = self._comme(self.env[enregistrement._name], utilisateur)
        vues = modele.get_views([(False, "form"), (False, "list"), (False, "kanban")])
        specification = {
            champ: {"fields": {"display_name": {}}} if description.get("relation") else {}
            for champ, description in vues["models"][modele._name]["fields"].items()
        }
        self._comme(enregistrement, utilisateur).web_read(specification)

    def test_ecrans_de_reception_et_de_prevision_du_magasinier(self):
        reception = self._commande_achat(400).picking_ids
        for utilisateur in (self.magasinier1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                self._ouvre(reception, utilisateur)
                rapport = self._comme(
                    self.env["stock.forecasted_product_product"], utilisateur)
                rapport.with_context(warehouse_id=self.mag1.id).get_report_values(
                    docids=self.articles.ids)

    def test_ecrans_de_commande_de_caisse(self):
        session = self.env["pos.session"].create(
            {"config_id": self._caisse("Caisse Magasin 1").id})
        session.set_opening_control(0, "")
        commande = self.env["pos.order"].create({
            "session_id": session.id, "company_id": self.company.id,
            "amount_tax": 0, "amount_total": 500, "amount_paid": 0, "amount_return": 0,
            "lines": [Command.create({
                "product_id": self.articles[0].id, "qty": 1, "price_unit": 500,
                "price_subtotal": 500, "price_subtotal_incl": 500})]})
        for utilisateur in (self.vendeur1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                self._ouvre(commande, utilisateur)
                self._ouvre(session, utilisateur)

    def test_vente_a_decouvert_puis_reception(self):
        """Stock négatif en coût moyen et premier entré : la réception suivante
        régularise la valorisation."""
        sortie = self._commande_vente(25)
        self._transfert_valide(
            self._comme(sortie.picking_ids, self.magasinier1), self.magasinier1)
        self.assertEqual(sortie.picking_ids.state, "done")
        self._receptionne(600)

    def test_remboursement_par_le_responsable(self):
        session = self.env["pos.session"].create(
            {"config_id": self._caisse("Caisse Magasin 1").id})
        session.set_opening_control(0, "")
        article = self.articles[0]
        commande = self.env["pos.order"].create({
            "session_id": session.id, "company_id": self.company.id,
            "amount_tax": 0, "amount_total": 500, "amount_paid": 500, "amount_return": 0,
            "lines": [Command.create({
                "product_id": article.id, "qty": 1, "price_unit": 500,
                "price_subtotal": 500, "price_subtotal_incl": 500})]})
        action = self._comme(commande, self.responsable1).refund()
        self.assertTrue(self._comme(
            self.env["pos.order"].browse(action["res_id"]), self.responsable1).lines)

    def _commande_vente(self, quantite):
        client = self.env["res.partner"].create(
            {"name": "Client test", "credit_limit": 10000000})
        devis = self.env["sale.order"].with_user(self.vendeur1).create({
            "partner_id": client.id,
            "warehouse_id": self.mag1.id,
            "order_line": [Command.create(
                {"product_id": article.id, "product_uom_qty": quantite})
                for article in self.articles],
        })
        self._comme(devis, self.vendeur1).action_confirm()
        return devis.sudo()

    def test_devis_et_livraison(self):
        client = self.env["res.partner"].create(
            {"name": "Client test", "credit_limit": 10000000})
        devis = self.env["sale.order"].with_user(self.vendeur1).create({
            "partner_id": client.id,
            "warehouse_id": self.mag1.id,
            "order_line": [Command.create(
                {"product_id": article.id, "product_uom_qty": 2})
                for article in self.articles],
        })
        self._comme(devis, self.vendeur1).action_confirm()
        livraison = self._comme(devis.sudo().picking_ids, self.magasinier1)
        for move in livraison.move_ids:
            move.quantity = 2
            move.picked = True
        self._comme(livraison, self.magasinier1).button_validate()
        self.assertEqual(livraison.state, "done")

    def test_inventaire_saisi_par_le_magasinier(self):
        """Il compte ; le responsable applique les écarts."""
        quants = self.env["stock.quant"].search([
            ("product_id", "in", self.articles.ids),
            ("location_id", "=", self.mag1.lot_stock_id.id)])
        for quantite in (8, 12):  # un manquant puis un surplus
            vus = self._comme(quants, self.magasinier1)
            vus.with_context(inventory_mode=True).write({"inventory_quantity": quantite})
            self._comme(quants, self.responsable1).action_apply_inventory()
            self.assertEqual(set(quants.mapped("quantity")), {quantite})

    def _commande_achat(self, prix):
        fournisseur = self.env["res.partner"].create({"name": "Fournisseur test"})
        achat = self.env["purchase.order"].create({
            "partner_id": fournisseur.id,
            "picking_type_id": self.mag1.in_type_id.id,
            "order_line": [Command.create(
                {"product_id": article.id, "product_qty": 10, "price_unit": prix})
                for article in self.articles],
        })
        achat.button_confirm()
        return achat

    def _receptionne(self, prix):
        achat = self._commande_achat(prix)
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


@tagged("post_install", "-at_install")
class TestCloisonnementOperations(QuincSecurityCommon):
    """Spec §9 : rien des opérations de l'autre magasin n'est visible ni
    modifiable ; le prix d'achat et les marges sont réservés au propriétaire."""

    # Champ lu et écrit par modèle d'opération.
    CHAMPS = {
        "pos.session": "opening_notes",
        "pos.order": "general_note",
        "pos.order.line": "customer_note",
        "pos.payment": "transaction_id",
        "stock.picking": "note",
        "stock.move": "description_picking",
        "stock.move.line": "owner_id",
        "stock.scrap": "origin",
    }

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.restreints = (cls.vendeur1, cls.magasinier1, cls.responsable1)
        cls.fournisseur = cls.env["res.partner"].create({"name": "Fournisseur test"})
        cls.article = cls.env["product.product"].create({
            "name": "Boulon test", "is_storable": True, "available_in_pos": True,
            "standard_price": 300, "list_price": 500,
            "seller_ids": [Command.create(
                {"partner_id": cls.fournisseur.id, "price": 300})],
        })
        cls.entrees_caisse = {}
        cls.operations = {code: cls._operations(code) for code in ("MAG1", "MAG2")}
        cls.achat = cls.env["purchase.order"].create({
            "partner_id": cls.fournisseur.id,
            "picking_type_id": cls._magasin("MAG1").in_type_id.id,
            "order_line": [Command.create(
                {"product_id": cls.article.id, "product_qty": 1, "price_unit": 300})],
        })

    @classmethod
    def _operations(cls, code):
        """Un enregistrement de chaque modèle d'opération pour le magasin."""
        magasin = cls._magasin(code)
        caisse = cls._caisse(f"Caisse Magasin {code[-1]}")
        cls.env["stock.quant"]._update_available_quantity(
            cls.article, magasin.lot_stock_id, 20)
        session = cls.env["pos.session"].create({"config_id": caisse.id})
        session.set_opening_control(0, "")
        especes = caisse.payment_method_ids.filtered("is_cash_count")
        commande = cls.env["pos.order"].create({
            "session_id": session.id, "company_id": cls.company.id,
            "amount_tax": 0, "amount_total": 500, "amount_paid": 500, "amount_return": 0,
            "lines": [Command.create({
                "product_id": cls.article.id, "qty": 1, "price_unit": 500,
                "price_subtotal": 500, "price_subtotal_incl": 500})],
            "payment_ids": [Command.create(
                {"amount": 500, "payment_method_id": especes.id})],
        })
        cls.entrees_caisse[code] = cls.env["account.bank.statement.line"].create({
            "journal_id": especes.journal_id.id, "pos_session_id": session.id,
            "amount": 100, "payment_ref": "Fond de caisse"})
        transfert = cls.env["stock.picking"].create({
            "picking_type_id": magasin.out_type_id.id,
            "location_id": magasin.lot_stock_id.id,
            "location_dest_id": cls.env.ref("stock.stock_location_customers").id,
            "move_ids": [Command.create({
                "name": "Sortie", "product_id": cls.article.id, "product_uom_qty": 1,
                "location_id": magasin.lot_stock_id.id,
                "location_dest_id": cls.env.ref("stock.stock_location_customers").id})],
        })
        transfert.action_confirm()
        transfert.action_assign()
        rebut = cls.env["stock.scrap"].create({
            "product_id": cls.article.id, "scrap_qty": 1,
            "location_id": magasin.lot_stock_id.id})
        return {
            "pos.session": session,
            "pos.order": commande,
            "pos.order.line": commande.lines,
            "pos.payment": commande.payment_ids,
            "stock.picking": transfert,
            "stock.move": transfert.move_ids,
            "stock.move.line": transfert.move_line_ids,
            "stock.scrap": rebut,
        }

    def test_operations_de_lautre_magasin_invisibles_et_intouchables(self):
        for utilisateur in self.restreints:
            for modele, champ in self.CHAMPS.items():
                enregistrement = self.operations["MAG2"][modele]
                self.assertEqual(len(enregistrement), 1, modele)
                with self.subTest(utilisateur=utilisateur.login, modele=modele):
                    vu = self._comme(enregistrement, utilisateur)
                    with self.assertRaises(AccessError):
                        vu.read([champ])
                    with self.assertRaises(AccessError):
                        self._comme(enregistrement, utilisateur).write({champ: False})
                    for operation in ("read", "write", "unlink"):
                        self.assertFalse(vu.has_access(operation), operation)
                    if vu.browse().has_access("read"):
                        self.assertFalse(vu.search([("id", "=", vu.id)]))

    def test_operations_de_son_magasin_accessibles(self):
        for utilisateur in self.restreints:
            for modele, champ in self.CHAMPS.items():
                enregistrement = self.operations["MAG1"][modele]
                with self.subTest(utilisateur=utilisateur.login, modele=modele):
                    vu = self._comme(enregistrement, utilisateur)
                    # La règle n'ajoute rien aux droits standard sur son magasin,
                    # sauf pour le vendeur : il ne fait que lire le stock.
                    lecture_seule = (
                        utilisateur == self.vendeur1 and modele.startswith("stock."))
                    for operation in ("read", "write", "unlink"):
                        permis = vu.browse().has_access(operation) and not (
                            lecture_seule and operation != "read")
                        self.assertEqual(vu.has_access(operation), permis, operation)
                    if vu.browse().has_access("read"):
                        vu.read([champ])
        magasinier = self.env["stock.move"].with_user(self.magasinier1)
        self.assertTrue(magasinier.has_access("write"))

    def test_proprietaire_voit_les_operations_des_deux_magasins(self):
        for code in ("MAG1", "MAG2"):
            for modele, champ in self.CHAMPS.items():
                with self.subTest(magasin=code, modele=modele):
                    self._comme(self.operations[code][modele], self.patron).read([champ])

    def test_ecritures_de_caisse_fermees_aux_roles_de_magasin(self):
        """Les règles standard d'Odoo les leur refusent déjà, pour les deux
        magasins : la caisse les crée elle-même en superutilisateur."""
        for code, entree in self.entrees_caisse.items():
            session = self.operations[code]["pos.session"]
            for utilisateur in self.restreints:
                with self.subTest(magasin=code, utilisateur=utilisateur.login):
                    with self.assertRaises(AccessError):
                        self._comme(entree, utilisateur).read(["payment_ref"])
                    with self.assertRaises(AccessError):
                        self._comme(entree, utilisateur).write({"payment_ref": "x"})
                    with self.assertRaises(AccessError):
                        self._comme(
                            self.env["account.bank.statement.line"], utilisateur).create({
                                "journal_id": entree.journal_id.id,
                                "pos_session_id": session.id,
                                "amount": 1, "payment_ref": "x"})
            self._comme(entree, self.patron).read(["payment_ref"])

    def test_mouvement_dinventaire_cloisonne(self):
        """Sans type d'opération : l'emplacement désigne le magasin."""
        for code, visible in (("MAG1", True), ("MAG2", False)):
            move = self._sortir(
                self.article, self._magasin(code), 1, self.article.uom_id)
            self.assertFalse(move.picking_type_id)
            for enregistrement in (move, move.move_line_ids):
                with self.subTest(magasin=code, modele=enregistrement._name):
                    vu = self._comme(enregistrement, self.vendeur1)
                    self.assertEqual(vu.has_access("read"), visible)
                    self.assertFalse(vu.has_access("write"))
                    vu = self._comme(enregistrement, self.magasinier1)
                    self.assertEqual(vu.has_access("read"), visible)
                    self.assertEqual(vu.has_access("write"), visible)

    def test_pas_de_mouvement_cree_dans_lautre_magasin(self):
        magasin = self._magasin("MAG2")
        for utilisateur in self.restreints:
            with self.subTest(utilisateur=utilisateur.login), self.assertRaises(AccessError):
                self._comme(self.env["stock.move"], utilisateur).create({
                    "name": "Intrus", "product_id": self.article.id, "product_uom_qty": 1,
                    "picking_type_id": magasin.out_type_id.id,
                    "location_id": magasin.lot_stock_id.id,
                    "location_dest_id": self.env.ref("stock.stock_location_customers").id})

    def test_rapport_de_caisse_cloisonne(self):
        commandes = self.operations["MAG1"]["pos.order"] + self.operations["MAG2"]["pos.order"]
        domaine = [("order_id", "in", commandes.ids)]
        for utilisateur in (self.vendeur1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                lignes = self._comme(self.env["report.pos.order"], utilisateur).search(domaine)
                self.assertEqual(lignes.order_id.ids, self.operations["MAG1"]["pos.order"].ids)
        lignes = self._comme(self.env["report.pos.order"], self.patron).search(domaine)
        self.assertEqual(len(lignes.order_id), 2)

    def test_inventaire_de_lautre_magasin_refuse(self):
        emplacement = self._magasin("MAG2").lot_stock_id
        quant = self.env["stock.quant"].search(
            [("product_id", "=", self.article.id), ("location_id", "=", emplacement.id)])
        quantite = quant.quantity
        for utilisateur in self.restreints:
            with self.subTest(utilisateur=utilisateur.login):
                self.assertEqual(
                    self._comme(quant, utilisateur).read(["quantity"])[0]["quantity"],
                    quantite)
                with self.assertRaises(AccessError):
                    self._comme(quant, utilisateur).with_context(inventory_mode=True).write(
                        {"inventory_quantity": 0})
                with self.assertRaises(AccessError):
                    self._comme(quant, utilisateur).with_context(
                        set_inventory_quantity_auto_apply=True).action_apply_inventory()
                for champ in ("inventory_quantity", "inventory_quantity_auto_apply"):
                    with self.assertRaises(AccessError):
                        self._comme(self.env["stock.quant"], utilisateur).with_context(
                            inventory_mode=True).create({
                                "product_id": self.article.id, "location_id": emplacement.id,
                                champ: 3})
                self.assertEqual(quant.sudo().quantity, quantite)

    def test_comptage_par_creation_dans_son_magasin(self):
        emplacement = self._magasin("MAG1").lot_stock_id
        quant = self._comme(self.env["stock.quant"], self.responsable1).with_context(
            inventory_mode=True).create({
                "product_id": self.article.id, "location_id": emplacement.id,
                "inventory_quantity_auto_apply": 3})
        self.assertEqual(quant.sudo().quantity, 3)

    def test_comptage_en_cours_non_validable_par_lautre_magasin(self):
        quant = self.env["stock.quant"].search([
            ("product_id", "=", self.article.id),
            ("location_id", "=", self._magasin("MAG2").lot_stock_id.id)])
        quantite = quant.quantity
        self._comme(quant, self.patron).with_context(inventory_mode=True).write(
            {"inventory_quantity": 1})
        for utilisateur in self.restreints:
            with self.subTest(utilisateur=utilisateur.login), self.assertRaises(AccessError):
                self._comme(quant, utilisateur).action_apply_inventory()
        self.assertEqual(quant.sudo().quantity, quantite)

    def test_choix_du_fournisseur_sans_voir_son_prix(self):
        """Le tri des fournisseurs porte sur le prix : il doit rester possible."""
        for utilisateur in self.restreints:
            with self.subTest(utilisateur=utilisateur.login):
                fournisseur = self._comme(self.article, utilisateur)._select_seller(quantity=1)
                self.assertEqual(fournisseur, self.article.seller_ids)
                self.assertFalse(fournisseur.env.su)
                with self.assertRaises(AccessError):
                    fournisseur.read(["price"])

    def test_couts_et_marges_reserves_au_proprietaire(self):
        ligne = self.operations["MAG1"]["pos.order.line"]
        rapport = self.env["report.pos.order"].search(
            [("order_id", "=", ligne.order_id.id)])
        secrets = [
            (self.article, ["standard_price", "value_svl", "avg_cost", "total_value"]),
            (self.article.seller_ids, ["price", "price_discounted"]),
            (ligne.order_id, ["margin", "margin_percent"]),
            (ligne, ["total_cost", "margin", "margin_percent"]),
            (rapport, ["margin"]),
            (self.achat, ["amount_total"]),
            (self.achat.order_line, ["price_unit"]),
        ]
        for enregistrement, champs in secrets:
            for champ in champs:
                for utilisateur in self.restreints:
                    with self.subTest(modele=enregistrement._name, champ=champ,
                                      utilisateur=utilisateur.login):
                        with self.assertRaises(AccessError):
                            self._comme(enregistrement, utilisateur).read([champ])
                with self.subTest(modele=enregistrement._name, champ=champ,
                                  utilisateur="proprietaire"):
                    self._comme(enregistrement, self.patron).read([champ])

    def test_fiche_article_de_la_caisse(self):
        caisse = self._caisse("Caisse Magasin 1")
        for utilisateur in (self.vendeur1, self.responsable1):
            infos = self._comme(self.article, utilisateur).get_product_info_pos(500, 1, caisse.id)
            self.assertEqual(infos["suppliers"], [])
            self.assertTrue(infos["warehouses"])
        infos = self._comme(self.article, self.patron).get_product_info_pos(500, 1, caisse.id)
        self.assertEqual([f["price"] for f in infos["suppliers"]], [300])
        with self.assertRaises(AccessError):
            self._comme(self.article, self.vendeur1).get_product_info_pos(
                500, 1, self._caisse("Caisse Magasin 2").id)

    def test_marges_masquees_a_la_caisse(self):
        caisse = self._caisse("Caisse Magasin 1")
        caisse.is_margins_costs_accessible_to_every_user = True
        session = self.operations["MAG1"]["pos.session"]
        for utilisateur, visible in ((self.responsable1, False), (self.patron, True)):
            donnees = self._comme(session, utilisateur).load_data(["pos.config"])
            self.assertEqual(
                donnees["pos.config"]["data"][0]["is_margins_costs_accessible_to_every_user"],
                visible)

    def test_mise_a_jour_du_cout_fermee_au_rpc(self):
        with self.assertRaises(AccessError):
            get_public_method(self.env["stock.move"], "product_price_update_before_done")


@tagged("post_install", "-at_install")
class TestEmplacements(QuincSecurityCommon):
    """Hors propriétaire, un mouvement ne touche que les emplacements internes
    de ses magasins : d'un magasin à l'autre, on passe par le transit."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.mag1 = cls._magasin("MAG1")
        cls.stock1 = cls.mag1.lot_stock_id
        cls.stock2 = cls._magasin("MAG2").lot_stock_id
        cls.transit = cls.env["stock.location"].create(
            {"name": "Transit test", "usage": "transit", "company_id": cls.company.id})
        cls.article = cls.env["product.product"].create(
            {"name": "Rivet test", "is_storable": True})
        for emplacement in (cls.stock1, cls.stock2):
            cls.env["stock.quant"]._update_available_quantity(cls.article, emplacement, 20)

    def _quantite(self, emplacement):
        return self.env["stock.quant"].sudo()._get_available_quantity(
            self.article, emplacement)

    def _valeurs_move(self, source, destination):
        return {
            "name": "Envoi", "product_id": self.article.id, "product_uom_qty": 1,
            "location_id": source.id, "location_dest_id": destination.id}

    def _valeurs_transfert(self, source, destination):
        return {
            "picking_type_id": self.mag1.int_type_id.id,
            "location_id": source.id,
            "location_dest_id": destination.id,
            "move_ids": [Command.create(self._valeurs_move(source, destination))],
        }

    def _transfert(self, source, destination, utilisateur):
        return self._comme(self.env["stock.picking"], utilisateur).create(
            self._valeurs_transfert(source, destination))

    def _valide(self, transfert, utilisateur):
        self._comme(transfert, utilisateur).action_confirm()
        self._comme(transfert, utilisateur).action_assign()
        for move in transfert.sudo().move_ids:
            move.quantity = 1
            move.picked = True
        self._comme(transfert, utilisateur).button_validate()
        self.assertEqual(transfert.sudo().state, "done")

    def test_transfert_touchant_lautre_magasin_refuse(self):
        for source, destination in ((self.stock2, self.stock1), (self.stock1, self.stock2)):
            with self.subTest(source=source.complete_name):
                with self.assertRaises(AccessError):
                    self._transfert(source, destination, self.magasinier1)
                # En-tête seul, puis mouvement seul.
                valeurs = self._valeurs_transfert(source, destination)
                del valeurs["move_ids"]
                with self.assertRaises(AccessError):
                    self._comme(self.env["stock.picking"], self.magasinier1).create(valeurs)
                with self.assertRaises(AccessError):
                    self._comme(self.env["stock.move"], self.magasinier1).create(dict(
                        self._valeurs_move(source, destination),
                        picking_type_id=self.mag1.int_type_id.id))

    def test_emplacement_de_lautre_magasin_non_attribuable_apres_coup(self):
        transfert = self._transfert(self.stock1, self.transit, self.magasinier1)
        self._comme(transfert, self.magasinier1).action_confirm()
        self._comme(transfert, self.magasinier1).action_assign()
        for enregistrement in (transfert, transfert.sudo().move_ids,
                               transfert.sudo().move_line_ids):
            for champ in ("location_id", "location_dest_id"):
                with self.subTest(modele=enregistrement._name, champ=champ):
                    with self.assertRaises(AccessError):
                        self._comme(enregistrement, self.magasinier1).write(
                            {champ: self.stock2.id})

    def test_transfert_prepare_par_autrui_non_validable(self):
        transfert = self.env["stock.picking"].create(
            self._valeurs_transfert(self.stock2, self.stock1))
        with self.assertRaises(AccessError):
            self._valide(transfert, self.magasinier1)
        self.assertEqual((self._quantite(self.stock1), self._quantite(self.stock2)), (20, 20))

    def test_mouvement_de_lautre_magasin_non_rapatriable(self):
        """Le corriger vers son propre magasin reviendrait à y toucher."""
        transfert = self.env["stock.picking"].create(
            self._valeurs_transfert(self.stock2, self.transit))
        transfert.action_confirm()
        transfert.action_assign()
        for enregistrement in (transfert.move_ids, transfert.move_line_ids):
            with self.subTest(modele=enregistrement._name), self.assertRaises(AccessError):
                self._comme(enregistrement, self.magasinier1).write(
                    {"location_id": self.stock1.id})

    def test_deplacement_direct_du_stock_de_lautre_magasin_refuse(self):
        quant = self.env["stock.quant"].search(
            [("product_id", "=", self.article.id), ("location_id", "=", self.stock2.id)])
        with self.assertRaises(AccessError):
            self._comme(quant, self.magasinier1).move_quants(location_dest_id=self.stock1)
        self.assertEqual((self._quantite(self.stock1), self._quantite(self.stock2)), (20, 20))

    def test_transit_et_interne_permis(self):
        rayon = self.env["stock.location"].create(
            {"name": "Rayon test", "usage": "internal", "location_id": self.stock1.id})
        for destination in (self.transit, rayon):
            with self.subTest(destination=destination.name):
                self._valide(
                    self._transfert(self.stock1, destination, self.magasinier1),
                    self.magasinier1)
        self.assertEqual(self._quantite(self.transit), 1)

    def test_proprietaire_sans_restriction(self):
        for source, destination in ((self.stock2, self.stock1), (self.stock1, self.stock2)):
            self._valide(self._transfert(source, destination, self.patron), self.patron)
        quant = self.env["stock.quant"].search(
            [("product_id", "=", self.article.id), ("location_id", "=", self.stock2.id)])
        self._comme(quant, self.patron).move_quants(location_dest_id=self.stock1)
        self.assertEqual(self._quantite(self.stock2), 0)

    def test_reception_malgre_un_envoi_direct_en_attente(self):
        """La réservation automatique qui suit une réception ne doit pas buter
        sur un envoi direct que le propriétaire a préparé."""
        article = self.env["product.product"].create(
            {"name": "Écrou test", "is_storable": True})
        envoi, reception = [
            self.env["stock.picking"].create({
                "picking_type_id": self.mag1.int_type_id.id,
                "location_id": source.id,
                "location_dest_id": destination.id,
                "move_ids": [Command.create(dict(
                    self._valeurs_move(source, destination), product_id=article.id))],
            })
            for source, destination in (
                (self.stock1, self.stock2), (self.transit, self.stock1))
        ]
        envoi.action_confirm()
        self.assertEqual(envoi.state, "confirmed")
        self._valide(reception, self.magasinier1)
        self.assertEqual(envoi.state, "assigned")

    def _envoi_direct_reservant_tout(self, article):
        """Le propriétaire réserve les dernières unités de MAG1 pour MAG2."""
        self.env["stock.quant"]._update_available_quantity(article, self.stock1, 5)
        envoi = self.env["stock.picking"].create({
            "picking_type_id": self.mag1.int_type_id.id,
            "location_id": self.stock1.id,
            "location_dest_id": self.stock2.id,
            "move_ids": [Command.create(dict(
                self._valeurs_move(self.stock1, self.stock2),
                product_id=article.id, product_uom_qty=5))],
        })
        self._comme(envoi, self.patron).action_confirm()
        self._comme(envoi, self.patron).action_assign()
        self.assertEqual(envoi.sudo().move_ids.quantity, 5)
        return envoi.sudo()

    def _en_stock(self, article):
        self.env.invalidate_all()
        return article.with_context(warehouse_id=self.mag1.id).qty_available

    def test_vente_en_caisse_dun_article_reserve_pour_un_envoi_direct(self):
        article = self.env["product.product"].create({
            "name": "Charnière test", "is_storable": True,
            "available_in_pos": True, "list_price": 500})
        envoi = self._envoi_direct_reservant_tout(article)
        caisse = self._caisse("Caisse Magasin 1")
        session = self.env["pos.session"].create({"config_id": caisse.id})
        self._comme(session, self.vendeur1).set_opening_control(0, "")
        especes = caisse.payment_method_ids.filtered("is_cash_count")
        self._comme(self.env["pos.order"], self.vendeur1).sync_from_ui([{
            "uuid": "quinc-reserve-1", "name": "Vente réservée",
            "session_id": session.id, "user_id": self.vendeur1.id, "partner_id": False,
            "date_order": fields.Datetime.to_string(fields.Datetime.now()),
            "state": "paid", "amount_tax": 0, "amount_total": 500,
            "amount_paid": 500, "amount_return": 0,
            "lines": [Command.create({
                "product_id": article.id, "qty": 1, "price_unit": 500,
                "price_subtotal": 500, "price_subtotal_incl": 500})],
            "payment_ids": [Command.create(
                {"amount": 500, "payment_method_id": especes.id})],
        }])
        vente = session.sudo().order_ids.picking_ids
        self.assertEqual(vente.mapped("state"), ["done"])
        self.assertEqual(self._en_stock(article), 4)
        self.assertEqual(envoi.move_ids.quantity, 4)

    def test_livraison_dun_article_reserve_pour_un_envoi_direct(self):
        article = self.env["product.product"].create(
            {"name": "Verrou test", "is_storable": True})
        envoi = self._envoi_direct_reservant_tout(article)
        client = self.env.ref("stock.stock_location_customers")
        livraison = self._comme(self.env["stock.picking"], self.magasinier1).create({
            "picking_type_id": self.mag1.out_type_id.id,
            "location_id": self.stock1.id, "location_dest_id": client.id,
            "move_ids": [Command.create(dict(
                self._valeurs_move(self.stock1, client), product_id=article.id))],
        })
        self._valide(livraison, self.magasinier1)
        self.assertEqual(self._en_stock(article), 4)
        self.assertEqual(envoi.move_ids.quantity, 4)

    def test_quant_non_deplacable_vers_lautre_magasin(self):
        """Hors mode inventaire, Odoo laisse écrire l'emplacement d'un quant :
        le stock changerait de magasin sans mouvement ni trace."""
        rayon = self.env["stock.location"].create(
            {"name": "Rayon quant", "usage": "internal", "location_id": self.stock1.id})
        quant = self.env["stock.quant"].search(
            [("product_id", "=", self.article.id), ("location_id", "=", self.stock1.id)])
        for utilisateur in (self.vendeur1, self.magasinier1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login), self.assertRaises(AccessError):
                self._comme(quant, utilisateur).write({"location_id": self.stock2.id})
        self.assertEqual(quant.location_id, self.stock1)
        self._comme(quant, self.magasinier1).write({"location_id": rayon.id})
        self.assertEqual(quant.sudo().location_id, rayon)
        self._comme(quant, self.patron).write({"location_id": self.stock2.id})
        self.assertEqual(quant.sudo().location_id, self.stock2)

    def test_ligne_ajoutee_depuis_les_operations_detaillees(self):
        """L'écran crée la ligne avec le transfert, sans mouvement."""
        for code, permis in (("MAG1", True), ("MAG2", False)):
            magasin = self._magasin(code)
            transfert = self.env["stock.picking"].create({
                "picking_type_id": magasin.int_type_id.id,
                "location_id": magasin.lot_stock_id.id,
                "location_dest_id": self.transit.id})
            contexte = self._comme(transfert.sudo(), self.patron).action_detailed_operations()
            for utilisateur in (self.vendeur1, self.magasinier1, self.responsable1):
                with self.subTest(magasin=code, utilisateur=utilisateur.login):
                    Ligne = self._comme(
                        self.env["stock.move.line"], utilisateur
                    ).with_context(contexte["context"])
                    valeurs = {"product_id": self.article.id, "quantity": 1}
                    if permis and utilisateur != self.vendeur1:
                        ligne = Ligne.create(valeurs)
                        self.assertEqual(ligne.sudo().move_id.picking_id, transfert)
                    else:
                        with self.assertRaises(AccessError):
                            Ligne.create(valeurs)


@tagged("post_install", "-at_install")
class TestVendeurEtStock(QuincSecurityCommon):
    """Le vendeur consulte le stock et vend ; seuls le magasinier, le
    responsable et le propriétaire corrigent le stock."""

    MODELES = ("stock.quant", "stock.scrap", "stock.picking", "stock.move", "stock.move.line")

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.mag1, cls.mag2 = cls._magasin("MAG1"), cls._magasin("MAG2")
        cls.stock1 = cls.mag1.lot_stock_id
        cls.clients = cls.env.ref("stock.stock_location_customers")
        cls.article = cls.env["product.product"].create({
            "name": "Équerre test", "is_storable": True, "available_in_pos": True,
            "list_price": 500, "taxes_id": False})
        for magasin, quantite in ((cls.mag1, 20), (cls.mag2, 7)):
            cls.env["stock.quant"]._update_available_quantity(
                cls.article, magasin.lot_stock_id, quantite)
        cls.quant = cls.env["stock.quant"].search(
            [("product_id", "=", cls.article.id), ("location_id", "=", cls.stock1.id)])

    def _stock(self, magasin=None):
        self.env.flush_all()
        self.env.invalidate_all()
        return self.article.with_context(
            warehouse_id=(magasin or self.mag1).id).qty_available

    def _reception(self):
        """Une réception de MAG1 prête à valider."""
        fournisseurs = self.env.ref("stock.stock_location_suppliers")
        reception = self.env["stock.picking"].create({
            "picking_type_id": self.mag1.in_type_id.id,
            "location_id": fournisseurs.id, "location_dest_id": self.stock1.id,
            "move_ids": [Command.create({
                "name": "Entrée", "product_id": self.article.id, "product_uom_qty": 5,
                "location_id": fournisseurs.id, "location_dest_id": self.stock1.id})],
        })
        reception.action_confirm()
        reception.move_ids.write({"quantity": 5, "picked": True})
        return reception

    def test_vendeur_ne_corrige_pas_le_stock(self):
        reception = self._reception()
        with self.subTest(geste="inventaire"), self.assertRaises(AccessError):
            self._comme(self.quant, self.vendeur1).with_context(
                inventory_mode=True).write({"inventory_quantity": 1})
        with self.subTest(geste="rebut"), self.assertRaises(AccessError):
            self._comme(self.env["stock.scrap"], self.vendeur1).create({
                "product_id": self.article.id, "scrap_qty": 1,
                "location_id": self.stock1.id})
        with self.subTest(geste="réception"), self.assertRaises(AccessError):
            self._comme(reception, self.vendeur1).button_validate()
        self.assertEqual(reception.state, "assigned")
        self.assertEqual(self._stock(), 20)

    def test_vendeur_sans_aucun_droit_decriture_sur_le_stock(self):
        """Le rôle Caisse d'Odoo donne tous les droits sur les transferts : sans
        règle, le vendeur corrigerait le stock par un mouvement."""
        faite = self._sortir(self.article, self.mag1, 1, self.article.uom_id)
        reception = self._reception()
        rebut = self.env["stock.scrap"].create({
            "product_id": self.article.id, "scrap_qty": 1, "location_id": self.stock1.id})
        enregistrements = (
            self.quant, rebut, reception, reception.move_ids, reception.move_line_ids,
            faite, faite.move_line_ids)
        self.assertEqual({e._name for e in enregistrements}, set(self.MODELES))
        for enregistrement in enregistrements:
            with self.subTest(modele=enregistrement._name, id=enregistrement.id):
                for operation in ("write", "unlink"):
                    self.assertFalse(
                        self._comme(enregistrement, self.vendeur1).has_access(operation))
                self.assertTrue(
                    self._comme(enregistrement, self.magasinier1).has_access("write"))
                self.assertTrue(
                    self._comme(enregistrement, self.responsable1).has_access("write"))

        mouvement = {
            "name": "Perte", "product_id": self.article.id, "product_uom_qty": 1,
            "location_id": self.stock1.id, "location_dest_id": self.clients.id}
        gestes = {
            "corriger une ligne faite": lambda: self._comme(
                faite.move_line_ids, self.vendeur1).write({"quantity": 3}),
            "corriger un mouvement fait": lambda: self._comme(
                faite, self.vendeur1).write({"quantity": 3}),
            "créer un mouvement": lambda: self._comme(
                self.env["stock.move"], self.vendeur1).create(mouvement),
            "créer une ligne": lambda: self._comme(
                self.env["stock.move.line"], self.vendeur1).create({
                    "picking_id": reception.id, "product_id": self.article.id,
                    "quantity": 1, "location_id": self.stock1.id,
                    "location_dest_id": self.clients.id}),
            "créer un transfert": lambda: self._comme(
                self.env["stock.picking"], self.vendeur1).create({
                    "picking_type_id": self.mag1.out_type_id.id,
                    "location_id": self.stock1.id, "location_dest_id": self.clients.id}),
            "compter par création": lambda: self._comme(
                self.env["stock.quant"], self.vendeur1).with_context(
                    inventory_mode=True).create({
                        "product_id": self.article.id, "location_id": self.stock1.id,
                        "inventory_quantity_auto_apply": 3}),
            "valider un comptage": lambda: self._comme(
                self.quant, self.vendeur1).action_apply_inventory(),
            "annuler une réception": lambda: self._comme(
                reception, self.vendeur1).action_cancel(),
        }
        for geste, action in gestes.items():
            with self.subTest(geste=geste), self.assertRaises(AccessError):
                action()
        self.assertEqual(self._stock(), 19)

    def test_vendeur_consulte_le_stock_des_deux_magasins(self):
        for magasin, quantite in ((self.mag1, 20), (self.mag2, 7)):
            with self.subTest(magasin=magasin.code):
                vu = self._comme(self.article, self.vendeur1).with_context(
                    warehouse_id=magasin.id)
                self.assertEqual(vu.qty_available, quantite)
        # Sans le groupe d'Odoo qui ouvre les écrans de correction.
        self.assertFalse(self.vendeur1.has_group("stock.group_stock_user"))
        self.assertTrue(self.responsable1.has_group("stock.group_stock_user"))

    def _vend(self, quantite, uuid, ligne_devis=None, client=None):
        """Ouvre la caisse de MAG1 en vendeur et y encaisse une vente."""
        caisse = self._caisse("Caisse Magasin 1")
        session = self.env["pos.session"].with_user(self.vendeur1).create(
            {"config_id": caisse.id})
        self._comme(session, self.vendeur1).set_opening_control(0, "")
        self._encaisse(session, quantite, uuid, ligne_devis, client)
        return session

    def _encaisse(self, session, quantite, uuid, ligne_devis=None, client=None):
        caisse = session.sudo().config_id
        total = 500 * quantite
        ligne = {
            "product_id": self.article.id, "qty": quantite, "price_unit": 500,
            "price_subtotal": total, "price_subtotal_incl": total}
        if ligne_devis:
            ligne.update(sale_order_origin_id=ligne_devis.order_id.id,
                         sale_order_line_id=ligne_devis.id)
        especes = caisse.payment_method_ids.filtered("is_cash_count")
        self._comme(self.env["pos.order"], self.vendeur1).sync_from_ui([{
            "uuid": uuid, "name": uuid, "session_id": session.id,
            "user_id": self.vendeur1.id, "partner_id": client.id if client else False,
            "date_order": fields.Datetime.to_string(fields.Datetime.now()),
            "state": "paid", "amount_tax": 0, "amount_total": total,
            "amount_paid": total, "amount_return": 0,
            "lines": [Command.create(ligne)],
            "payment_ids": [Command.create(
                {"amount": total, "payment_method_id": especes.id})],
        }])

    def _cloture(self, session, especes):
        self._comme(session, self.vendeur1).post_closing_cash_details(especes)
        resultat = self._comme(session, self.vendeur1).close_session_from_ui()
        self.assertTrue(resultat["successful"], resultat)

    def test_vendeur_vend_toujours_a_la_caisse(self):
        session = self._vend(3, "quinc-vendeur-1")
        self.assertEqual(session.sudo().order_ids.picking_ids.mapped("state"), ["done"])
        self.assertEqual(self._stock(), 17)
        self._cloture(session, 1500)
        self.assertEqual(self._stock(), 17)
        self.assertEqual(self._stock(self.mag2), 7)

    def test_cloture_declenche_un_achat_en_brouillon(self):
        """Seuil automatique : la caisse passe commande à sa clôture, sans rien y choisir."""
        fournisseur = self.env["res.partner"].create({"name": "Fournisseur test"})
        self.article.seller_ids = [
            Command.create({"partner_id": fournisseur.id, "price": 300})]
        self.env["stock.warehouse.orderpoint"].create({
            "product_id": self.article.id, "warehouse_id": self.mag1.id, "trigger": "auto",
            "product_min_qty": 18, "product_max_qty": 30})
        session = self._vend(4, "quinc-vendeur-seuil")
        env = self.env
        self.env = env(context={
            **env.context, "default_notes": "INTRUS",
            "default_order_line": [[0, 0, {
                "name": "INTRUS", "product_id": self.article.id, "product_qty": 99,
                "price_unit": 7, "date_planned": "2030-01-01 00:00:00"}]]})
        self._cloture(session, 2000)
        self.env = env
        ligne = env["purchase.order.line"].search([("product_id", "=", self.article.id)])
        self.assertEqual((ligne.product_qty, ligne.price_unit), (14, 300))
        self.assertEqual((ligne.order_id.state, ligne.order_id.notes), ("draft", False))

    def test_vendeur_vend_avec_sortie_de_stock_a_la_cloture(self):
        self.company.point_of_sale_update_stock_quantities = "closing"
        session = self._vend(3, "quinc-vendeur-2")
        self.assertEqual(self._stock(), 20)
        self._cloture(session, 1500)
        self.assertEqual(session.sudo().picking_ids.mapped("state"), ["done"])
        self.assertEqual(self._stock(), 17)

    def test_valeurs_par_defaut_sans_effet_sur_une_vente(self):
        """La caisse sort le stock en superutilisateur, avec le contexte du vendeur."""
        env = self.env
        for mode in ("real", "closing"):
            with self.subTest(mode=mode):
                self.company.point_of_sale_update_stock_quantities = mode
                avant = self._stock()
                self.env = env(context={
                    **env.context, "default_quantity": 9, "default_product_uom_qty": 9,
                    "default_location_dest_id": self.mag2.lot_stock_id.id})
                session = self._vend(3, f"quinc-defaut-{mode}")
                self._cloture(session, 1500)
                self.env = env
                self.assertEqual(self._stock(), avant - 3)
                self.assertEqual(self._stock(self.mag2), 7)

    def _devis_confirme(self):
        devis = self.env["sale.order"].with_user(self.vendeur1).create({
            "partner_id": self.env["res.partner"].create(
                {"name": "Client test", "credit_limit": 10000000}).id,
            "warehouse_id": self.mag1.id,
            "order_line": [Command.create(
                {"product_id": self.article.id, "product_uom_qty": 5})],
        })
        self._comme(devis, self.vendeur1).action_confirm()
        return devis.sudo()

    def test_vendeur_modifie_et_annule_son_devis_confirme(self):
        """La livraison prévue suit le devis, sans que le vendeur y touche."""
        devis = self._devis_confirme()
        livraison = devis.picking_ids
        self.assertEqual(livraison.move_ids.product_uom_qty, 5)
        with self.assertRaises(AccessError):
            self._comme(livraison, self.vendeur1).button_validate()
        for quantite in (8, 3):
            self._comme(devis.order_line, self.vendeur1).write({"product_uom_qty": quantite})
            self.assertEqual(sum(livraison.move_ids.mapped("product_uom_qty")), quantite)
        date = fields.Datetime.add(fields.Datetime.now(), days=9)
        self._comme(devis, self.vendeur1).write({"commitment_date": date})
        self.assertEqual(livraison.move_ids.date_deadline, date)
        adresse = self.env["res.partner"].create({"name": "Chantier test"})
        self._comme(devis, self.vendeur1).write({"partner_shipping_id": adresse.id})
        for contact in (adresse, devis.partner_id):
            self._comme(devis, self.vendeur1).with_context(
                update_delivery_shipping_partner=True).write(
                    {"partner_shipping_id": contact.id})
            self.assertEqual(livraison.partner_id, contact)
        self._comme(devis, self.vendeur1).with_context(
            disable_cancel_warning=True).action_cancel()
        self.assertEqual(devis.state, "cancel")
        self.assertEqual(livraison.state, "cancel")
        self.assertEqual(self._stock(), 20)

    def test_vendeur_encaisse_un_devis_a_la_caisse(self):
        devis = self._devis_confirme()
        session = self._vend(5, "quinc-vendeur-3", devis.order_line)
        self.assertEqual(session.sudo().order_ids.picking_ids.mapped("state"), ["done"])
        self.assertEqual(devis.picking_ids.state, "cancel")
        self.assertEqual(self._stock(), 15)

    def test_vendeur_encaisse_une_partie_dun_devis(self):
        devis = self._devis_confirme()
        self._vend(2, "quinc-vendeur-4", devis.order_line)
        reste = devis.picking_ids.move_ids
        self.assertEqual(
            (reste.state, reste.product_uom_qty, reste.quantity), ("assigned", 3, 3))
        self.assertEqual(self._stock(), 18)

    def test_vendeur_ne_touche_pas_aux_livraisons(self):
        """Seul le devis du vendeur entraîne sa livraison, et jamais les
        quantités sorties."""
        sien, autre = self._devis_confirme(), self._devis_confirme()
        autre.user_id = self.patron
        autre.picking_ids.do_unreserve()
        for valeurs in ({"quantity": 1}, {"picked": True},
                        {"product_uom_qty": 9, "quantity": 9}):
            with self.subTest(valeurs=valeurs), self.assertRaises(AccessError):
                self._comme(sien.picking_ids.move_ids, self.vendeur1).write(valeurs)
        with self.assertRaises(AccessError):
            self._comme(autre.picking_ids.move_ids, self.vendeur1).write(
                {"product_uom_qty": 9})
        for methode in ("action_cancel", "action_assign"):
            with self.subTest(methode=methode), self.assertRaises(AccessError):
                getattr(self._comme(autre.picking_ids, self.vendeur1), methode)()
        with self.assertRaises(AccessError):
            self._comme(autre.picking_ids, self.vendeur1).write(
                {"partner_id": self.patron.partner_id.id})
        livraison = sien.picking_ids
        livraison.move_ids.picked = True
        livraison.button_validate()
        self.assertEqual(livraison.state, "done")
        with self.assertRaises(AccessError):
            self._comme(livraison.move_ids, self.vendeur1).write({"product_uom_qty": 9})

    def test_vente_a_un_client_livre_dans_lautre_magasin_refusee(self):
        """L'emplacement client d'un contact peut désigner le stock de l'autre
        magasin : la vente y ferait passer la marchandise sans transit."""
        client = self.env["res.partner"].create({
            "name": "Client détourné",
            "property_stock_customer": self.mag2.lot_stock_id.id})
        for mode in ("real", "closing"):
            for quantite in (3, -5):
                with self.subTest(mode=mode, quantite=quantite):
                    self.company.point_of_sale_update_stock_quantities = mode
                    with self.assertRaises(AccessError):
                        session = self._vend(
                            quantite, f"quinc-detourne-{mode}{quantite}", client=client)
                        self._cloture(session, 500 * quantite)
                    self.assertEqual((self._stock(), self._stock(self.mag2)), (20, 7))

    def test_vendeur_rend_un_article_a_la_caisse(self):
        """Les quantités négatives restent permises, dans les deux modes."""
        for mode, attendu in (("real", 21), ("closing", 22)):
            with self.subTest(mode=mode):
                self.company.point_of_sale_update_stock_quantities = mode
                session = self._vend(3, f"quinc-rendu-{mode}")
                self._encaisse(session, -4, f"quinc-rendu-moins-{mode}")
                self._cloture(session, -500)
                self.assertEqual(self._stock(), attendu)

    def _livre(self, devis, quantite):
        """Le magasinier livre une partie du devis ; le reste attend."""
        livraison = devis.picking_ids
        livraison.move_ids.write({"quantity": quantite, "picked": True})
        self._comme(livraison, self.magasinier1).with_context(
            skip_backorder=True).button_validate()
        self.assertEqual(livraison.state, "done")
        return livraison

    def _retour(self, livraison):
        assistant = self.env["stock.return.picking"].with_context(
            active_id=livraison.id, active_model="stock.picking").create({})
        assistant.product_return_moves.quantity = 5
        retour = self.env["stock.picking"].browse(
            assistant.action_create_returns()["res_id"])
        self.assertNotIn(retour.state, ("done", "cancel"))
        self.assertTrue(retour.move_ids.sale_line_id)
        return retour

    def _ajoute_un_article(self, livraison):
        """Le magasinier ajoute à la livraison un article hors devis."""
        article = self.env["product.product"].create(
            {"name": "Hors devis", "is_storable": True})
        ajout = self.env["stock.move"].create({
            "name": "Hors devis", "product_id": article.id, "product_uom_qty": 1,
            "picking_id": livraison.id, "location_id": livraison.location_id.id,
            "location_dest_id": livraison.location_dest_id.id})
        ajout._action_confirm()
        return ajout

    def test_vendeur_nagit_pas_directement_sur_ses_livraisons(self):
        """Même la livraison de son propre devis : elle ne suit que le devis."""
        date = fields.Datetime.now()
        faite = self._devis_confirme()
        livraison = self._livre(faite, 5)
        retour = self._retour(livraison)
        mixte = self._devis_confirme().picking_ids
        self._ajoute_un_article(mixte)
        attente = self._devis_confirme().picking_ids
        attente.do_unreserve()
        contact = {"partner_id": self.patron.partner_id.id}
        gestes = [
            (retour, "action_cancel", ()),
            (retour.move_ids, "write", ({"product_uom_qty": 1},)),
            (mixte, "action_cancel", ()),
            (livraison, "write", (contact,)),
            (livraison.move_ids, "write", ({"date_deadline": date},)),
            (attente, "action_assign", ()),
            (attente, "action_cancel", ()),
            (attente, "write", (contact,)),
            (attente.move_ids, "write", ({"product_uom_qty": 1},)),
            (attente.move_ids, "write", ({"date_deadline": date},)),
        ]
        # Un contexte envoyé par le navigateur n'y change rien.
        for contexte in ({}, {"quinc_flux_devis": True}):
            for enregistrement, methode, arguments in gestes:
                with self.subTest(etat=enregistrement.id, modele=enregistrement._name,
                                  methode=methode, contexte=contexte):
                    vu = self._comme(enregistrement, self.vendeur1).with_context(**contexte)
                    with self.assertRaises(AccessError):
                        getattr(vu, methode)(*arguments)
        with self.assertRaises(AccessError):
            self._comme(attente, self.vendeur1).activity_schedule(
                "mail.mail_activity_data_warning", note="x")

    def test_devis_livre_en_partie(self):
        """Adresse et date suivent sur le reste à livrer ; la livraison faite et
        le retour en attente ne bougent pas."""
        devis = self._devis_confirme()
        faite = self._livre(devis, 2)
        reste = devis.picking_ids - faite
        self.assertEqual(reste.move_ids.product_uom_qty, 3)
        client, echeance = faite.partner_id, faite.move_ids.date_deadline
        adresse = self.env["res.partner"].create({"name": "Chantier test"})
        self._comme(devis, self.vendeur1).write({"partner_shipping_id": devis.partner_id.id})
        self.assertTrue(reste.activity_ids)
        self._comme(devis, self.vendeur1).with_context(
            update_delivery_shipping_partner=True).write({"partner_shipping_id": adresse.id})
        date = fields.Datetime.add(fields.Datetime.now(), days=9)
        self._comme(devis, self.vendeur1).write({"commitment_date": date})
        self.assertEqual((reste.partner_id, reste.move_ids.date_deadline), (adresse, date))
        self.assertEqual((faite.partner_id, faite.move_ids.date_deadline), (client, echeance))
        self._comme(devis, self.vendeur1).with_context(
            disable_cancel_warning=True).action_cancel()
        self.assertEqual((devis.state, reste.state, faite.state), ("cancel", "cancel", "done"))

    def test_annuler_un_devis_ne_supprime_pas_ce_qui_nen_vient_pas(self):
        """Un retour en attente ou un article ajouté par le magasinier : le
        vendeur ne peut pas annuler, il passe par le magasinier."""
        avec_retour = self._devis_confirme()
        retour = self._retour(self._livre(avec_retour, 5))
        mixte = self._devis_confirme()
        self._ajoute_un_article(mixte.picking_ids)
        for devis in (avec_retour, mixte):
            with self.subTest(devis=devis.name), self.assertRaises(AccessError):
                self._comme(devis, self.vendeur1).with_context(
                    disable_cancel_warning=True).action_cancel()
            self.assertEqual(devis.state, "sale")
        self.assertNotEqual(retour.state, "cancel")

    def test_encaisser_un_devis_dont_la_livraison_a_un_article_en_plus(self):
        """La vente passe ; l'article ajouté par le magasinier reste à livrer."""
        devis = self._devis_confirme()
        ajout = self._ajoute_un_article(devis.picking_ids)
        self._vend(5, "quinc-vendeur-5", devis.order_line)
        self.assertEqual(self._stock(), 15)
        demande = devis.picking_ids.move_ids - ajout
        self.assertEqual(sum(demande.mapped("product_uom_qty")), 0)
        self.assertEqual(ajout.product_uom_qty, 1)
        self.assertNotIn(ajout.state, ("done", "cancel"))
