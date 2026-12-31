from lxml import etree

from odoo import SUPERUSER_ID, Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .test_transfert import QuincTransfertCommon

REFUS_D_ACHAT = "Seul le propriétaire commande aux fournisseurs"
REFUS_D_ARCHIVER = "Seul le propriétaire archive un article"
REFUS_DE_SUPPRIMER = (
    "Cet article a un seuil dans un autre magasin (ou un seuil automatique) : "
    "seul le propriétaire le supprime.")


class QuincSeuilsCommon(QuincTransfertCommon):
    """Mini 10, maxi 30. MAG1 a 4 unités ; MAG2 en a 20, puis 50."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Quant = cls.env["stock.quant"]
        Quant._update_available_quantity(cls.article, cls.mag1.lot_stock_id, 4)
        Quant._update_available_quantity(cls.article, cls.mag2.lot_stock_id, 30)
        cls.env["product.supplierinfo"].create({
            "partner_id": cls.fournisseur.id, "price": 1000,
            "product_tmpl_id": cls.article.product_tmpl_id.id})
        cls.depuis_mag2 = cls.mag1.resupply_route_ids.filtered(
            lambda r: r.supplier_wh_id == cls.mag2)

    def _seuil(self, magasin=None, utilisateur=None, article=None, **valeurs):
        """Créé par le propriétaire par défaut : une fois servi, Odoo supprime un
        seuil créé par le superutilisateur."""
        return self._comme(
            self.env["stock.warehouse.orderpoint"], utilisateur or self.patron).create({
                "product_id": (article or self.article).id,
                "warehouse_id": (magasin or self.mag1).id,
                "product_min_qty": 10, "product_max_qty": 30, **valeurs}).with_env(self.env)

    def _action(self, utilisateur):
        return self._comme(self.env.ref(
            "quincaillerie.menu_quinc_stock_a_recommander").sudo().action, utilisateur).run()

    def _a_recommander(self, utilisateur):
        """Ce que l'écran « À recommander » montre pour les articles du test."""
        action = self._action(utilisateur)
        return self._comme(self.env[action["res_model"]], utilisateur).search(
            action["domain"]).filtered(lambda s: s.product_id == self.article).with_env(self.env)

    def _achats(self, article=None):
        return self.env["purchase.order.line"].search(
            [("product_id", "=", (article or self.article).id)]).order_id

    def _mouvements(self, article=None):
        return self.env["stock.move"].search([
            ("product_id", "=", (article or self.article).id), ("picking_id", "!=", False)])


@tagged("post_install", "-at_install")
class TestSeuils(QuincSeuilsCommon):
    def test_alerte_sous_le_seuil(self):
        seuil = self._seuil()
        self.assertEqual(seuil.location_id, self.mag1.lot_stock_id)
        self.assertEqual(seuil.trigger, "manual")
        for utilisateur in (self.magasinier1, self.responsable1, self.patron):
            with self.subTest(utilisateur=utilisateur.login):
                self.assertEqual(self._comme(seuil, utilisateur).qty_to_order, 26)
                self.assertEqual(self._a_recommander(utilisateur), seuil)

    def test_alerte_propre_a_chaque_magasin(self):
        seuil1, seuil2 = self._seuil(), self._seuil(self.mag2)
        self.assertEqual(seuil2.qty_to_order, 0)
        self.assertEqual(self._a_recommander(self.patron), seuil1)
        for utilisateur in (self.magasinier2, self.responsable2):
            self.assertFalse(self._a_recommander(utilisateur))
        for utilisateur in (self.vendeur1, self.magasinier1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                vus = self._comme(seuil1, utilisateur).search(
                    [("product_id", "=", self.article.id)])
                self.assertEqual(vus.ids, seuil1.ids)
                with self.assertRaises(AccessError):
                    self._comme(seuil2, utilisateur).read(["product_min_qty"])
        self.assertEqual(self._comme(seuil2, self.patron).product_min_qty, 10)

    def test_magasinier_lit_sans_modifier(self):
        seuil = self._seuil(route_id=self.depuis_mag2.id)
        autre = self._cree_article("Écrou test")
        gestes = {
            "écrire": lambda s: s.write({"product_min_qty": 5}),
            "créer": lambda s: s.create({
                "product_id": autre.id, "warehouse_id": self.mag1.id,
                "product_min_qty": 1, "product_max_qty": 2}),
            "supprimer": lambda s: s.unlink(),
            "commander": lambda s: s.action_replenish(),
            "commander au maximum": lambda s: s.action_replenish(force_to_max=True),
            "automatiser": lambda s: s.action_replenish_auto(),
            "effacer la quantité": lambda s: s.action_remove_manual_qty_to_order(),
            "reporter": lambda s: s.env["stock.orderpoint.snooze"].create(
                {"orderpoint_ids": [Command.set(s.ids)], "snoozed_until": "2099-01-01"}
            ).action_snooze(),
        }
        for utilisateur in (self.magasinier1, self.vendeur1):
            self.assertEqual(self._comme(seuil, utilisateur).product_min_qty, 10)
            for geste, action in gestes.items():
                with self.subTest(geste=geste, utilisateur=utilisateur.login), \
                        self.assertRaises(AccessError):
                    action(self._comme(seuil, utilisateur))
        self.assertFalse(self._mouvements())

    def test_responsable_cree_et_modifie(self):
        seuil = self._seuil(utilisateur=self.responsable1)
        self.assertEqual((seuil.warehouse_id, seuil.trigger), (self.mag1, "manual"))
        self._comme(seuil, self.responsable1).write(
            {"product_min_qty": 5, "product_max_qty": 40, "route_id": self.depuis_mag2.id})
        self.assertEqual(self._comme(seuil, self.responsable1).qty_to_order, 36)
        self._comme(seuil, self.responsable1).qty_to_order = 12
        self.assertEqual(self._comme(seuil, self.responsable1).qty_to_order, 12)
        self._comme(seuil, self.responsable1).action_remove_manual_qty_to_order()
        self.assertEqual(self._comme(seuil, self.responsable1).qty_to_order, 36)
        self._comme(seuil, self.responsable1).unlink()
        self.assertFalse(seuil.exists())

    def test_responsable_cree_depuis_la_fiche_article(self):
        """Ce que le navigateur envoie pour une ligne neuve de la liste d'Odoo."""
        action = self._comme(self.article, self.responsable1).action_view_orderpoints()
        modele = self._comme(self.env["stock.warehouse.orderpoint"], self.responsable1
                             ).with_context(**action["context"])
        vue = etree.fromstring(modele.get_view(action["views"][0][0], "list")["arch"])
        champs = {noeud.get("name"): {} for noeud in vue.xpath("//field")}
        depart = modele.onchange({}, [], champs)["value"]
        self.assertEqual(depart["product_id"], self.article.id)
        resultat = modele.web_save({
            "active": True, "company_id": self.company.id, "product_id": self.article.id,
            "warehouse_id": self.mag1.id, "location_id": self.mag1.lot_stock_id.id,
            "qty_on_hand": 4, "qty_forecast": 4, "visibility_days": 0, "route_id": False,
            "supplier_id": False, "group_id": False, "trigger": "manual", "product_min_qty": 10,
            "product_max_qty": 30, "qty_multiple": 1, "qty_to_order": 0,
            "qty_to_order_manual": 0}, champs)
        seuil = self.env["stock.warehouse.orderpoint"].browse(resultat[0]["id"])
        self.assertEqual(self._comme(seuil, self.responsable1).qty_to_order, 26)

    def test_reception_en_attente_comptee(self):
        seuil = self._seuil()
        self._commande(self.fournisseur, self.mag1, [(self.article, 30, self.unite, 1000)])
        for utilisateur in (self.magasinier1, self.responsable1, self.patron):
            with self.subTest(utilisateur=utilisateur.login):
                self.assertEqual(self._comme(seuil, utilisateur).qty_to_order, 0)
                self.assertFalse(self._a_recommander(utilisateur))

    def test_ecran_selon_le_role(self):
        self._seuil()
        boutons = {}
        for utilisateur in (self.magasinier1, self.responsable1, self.patron):
            action = self._action(utilisateur)
            self.assertEqual(action["display_name"], "À recommander")
            modele = self._comme(self.env[action["res_model"]], utilisateur)
            vue = etree.fromstring(modele.get_view(action["views"][0][0], "list")["arch"])
            # L'écran d'Odoo crée des seuils dans tous les magasins après chaque commande.
            self.assertFalse(vue.get("js_class"))
            boutons[utilisateur] = {b.get("name") for b in vue.xpath("//button")}
            champs = {n.get("name"): {} for n in vue.xpath("//field")}
            lignes = modele.web_search_read(action["domain"], champs)["records"]
            self.assertIn(26, [ligne["qty_to_order"] for ligne in lignes])
        self.assertNotIn("action_replenish", boutons[self.magasinier1])
        self.assertIn("action_replenish", boutons[self.responsable1])
        self.assertNotIn("action_replenish_auto", boutons[self.responsable1])
        self.assertNotIn("action_stock_replenishment_info", boutons[self.responsable1])
        self.assertLessEqual({"action_replenish", "action_replenish_auto"}, boutons[self.patron])


@tagged("post_install", "-at_install")
class TestSeuilsProteges(QuincSeuilsCommon):
    """Ce qu'un responsable pourrait tenter par un appel technique (RPC)."""

    def test_seuil_de_l_autre_magasin(self):
        seuil1 = self._seuil()
        seuil2 = self._seuil(self.mag2, route_id=self.mag2.resupply_route_ids.id)
        article = self._cree_article("Écrou test")
        stock1, stock2 = self.mag1.lot_stock_id, self.mag2.lot_stock_id
        base = {"product_id": article.id, "product_min_qty": 1, "product_max_qty": 2}
        for utilisateur in (self.magasinier1, self.responsable1):
            def seuils(**contexte):
                return self._comme(seuil1, utilisateur).with_context(**contexte)
            gestes = {
                "entrepôt": lambda: seuils().create({**base, "warehouse_id": self.mag2.id}),
                "emplacement": lambda: seuils().create({**base, "location_id": stock2.id}),
                "les deux": lambda: seuils().create(
                    {**base, "warehouse_id": self.mag1.id, "location_id": stock2.id}),
                "emplacement du sien": lambda: seuils().create(
                    {**base, "warehouse_id": self.mag2.id, "location_id": stock1.id}),
                "transit": lambda: seuils().create(
                    {**base, "warehouse_id": self.mag1.id, "location_id": self.transit.id}),
                "contexte": lambda: seuils(default_warehouse_id=self.mag2.id).create(base),
                "contexte, emplacement": lambda: seuils(
                    default_location_id=stock2.id).create({**base, "warehouse_id": self.mag1.id}),
                "déplacer": lambda: seuils().write({"warehouse_id": self.mag2.id}),
                "déplacer l'emplacement": lambda: seuils().write({"location_id": stock2.id}),
                "vers le transit": lambda: seuils().write({"location_id": self.transit.id}),
                "modifier": lambda: self._comme(seuil2, utilisateur).write({"product_min_qty": 1}),
                "supprimer": lambda: self._comme(seuil2, utilisateur).unlink(),
                "commander": lambda: self._comme(seuil2, utilisateur).action_replenish(),
            }
            for geste, action in gestes.items():
                with self.subTest(geste=geste, utilisateur=utilisateur.login), \
                        self.assertRaises(AccessError):
                    action()
                    self.env.flush_all()
        self.assertEqual(self.env["stock.warehouse.orderpoint"].search(
            [("product_id", "in", (self.article + article).ids)]), seuil1 + seuil2)
        self.assertFalse(self._mouvements())
        # Le propriétaire agit partout.
        self.assertTrue(self._seuil(self.mag2, self.patron, article))
        self._comme(seuil2, self.patron).write({"product_min_qty": 3})
        self.assertEqual(seuil2.product_min_qty, 3)

    def test_champs_reserves_au_proprietaire(self):
        """L'automatisation commanderait au fournisseur sans le propriétaire."""
        seuil = self._seuil()
        article = self._cree_article("Écrou test")
        fournisseur = self.article.seller_ids
        groupe = self.env["procurement.group"].create({"name": "Autre"})
        for valeurs in ({"trigger": "auto"}, {"supplier_id": fournisseur.id},
                        {"group_id": groupe.id}):
            with self.subTest(valeurs=valeurs):
                with self.assertRaises(AccessError):
                    self._comme(seuil, self.responsable1).write(valeurs)
                with self.assertRaises(AccessError):
                    self._seuil(utilisateur=self.responsable1, article=article, **valeurs)
        with self.assertRaises(AccessError):
            self._comme(seuil, self.responsable1).with_context(default_trigger="auto").create(
                {"product_id": article.id, "warehouse_id": self.mag1.id,
                 "product_min_qty": 1, "product_max_qty": 2})
        with self.assertRaises(AccessError):
            self._comme(seuil, self.responsable1).action_replenish_auto()
        for utilisateur in (self.magasinier1, self.responsable1):
            with self.assertRaises(AccessError):
                self._comme(self.env["ir.default"], utilisateur).set(
                    "stock.warehouse.orderpoint", "warehouse_id", self.mag2.id, user_id=True)
        self.assertEqual(seuil.trigger, "manual")
        self.assertFalse(self._achats())
        self._comme(seuil, self.patron).write(
            {"trigger": "auto", "supplier_id": fournisseur.id})
        self.assertEqual(seuil.trigger, "auto")

    def test_seuil_automatique_du_proprietaire(self):
        """Une sortie faite par le magasinier déclenche l'achat que le propriétaire a
        automatisé ; le responsable n'y touche pas."""
        seuil = self._seuil(trigger="auto")
        for geste in (lambda s: s.write({"product_max_qty": 9999}),
                      lambda s: s.write({"trigger": "manual"}), lambda s: s.unlink()):
            with self.assertRaises(AccessError):
                geste(self._comme(seuil, self.responsable1))
        for utilisateur in (self.magasinier1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                # Un article par rôle : la première sortie suffit à refaire le stock.
                article = self._article_automatique(utilisateur.login)
                self._livraison(article, utilisateur).action_confirm()
                achat = self._verifie_achat_simple(article)
                self.assertFalse(
                    self._comme(achat, utilisateur).search([("id", "=", achat.id)]))

    def _article_achete(self, nom, fournisseur=None, **valeurs):
        """Acheté 1 000, chez un fournisseur qui n'a pas d'autre commande en cours."""
        fournisseur = fournisseur or self.env["res.partner"].create({"name": f"Chez {nom}"})
        return self._cree_article(nom, seller_ids=[
            Command.create({"partner_id": fournisseur.id, "price": 1000})], **valeurs)

    def _article_automatique(self, nom, fournisseur=None):
        """4 en stock à MAG1, et un seuil automatisé par le propriétaire."""
        article = self._article_achete(nom, fournisseur)
        self.env["stock.quant"]._update_available_quantity(
            article, self.mag1.lot_stock_id, 4)
        self._seuil(article=article, trigger="auto")
        return article

    def _livraison(self, article, utilisateur):
        """Un bon de sortie ordinaire de 2 unités, en brouillon."""
        clients = self.env.ref("stock.stock_location_customers")
        return self._comme(self.env["stock.picking"], utilisateur).create({
            "picking_type_id": self.mag1.out_type_id.id,
            "location_id": self.mag1.lot_stock_id.id, "location_dest_id": clients.id,
            "move_ids": [Command.create({
                "name": "Sortie", "product_id": article.id, "product_uom_qty": 2,
                "location_id": self.mag1.lot_stock_id.id, "location_dest_id": clients.id})]})

    def _devis(self, article):
        """Un devis de 2 unités, fait par le vendeur."""
        return self._comme(self.env["sale.order"], self.vendeur1).create({
            "partner_id": self.env["res.partner"].create({"name": "Client test"}).id,
            "warehouse_id": self.mag1.id,
            "order_line": [Command.create({"product_id": article.id, "product_uom_qty": 2})]})

    def _contexte_force(self):
        """Ce qu'un appel technique (RPC) ajouterait pour passer lui-même commande."""
        intrus = self._cree_article("INTRUS")
        return {
            "default_state": "purchase",
            "default_order_line": [[0, 0, {
                "name": "INTRUS", "product_id": intrus.id, "product_qty": 99,
                "product_uom": self.unite.id, "price_unit": 7,
                "date_planned": "2030-01-01 00:00:00"}]],
            "default_notes": "INTRUS",
            "default_partner_id": self.env["res.partner"].create({"name": "Autre"}).id,
            "default_partner_ref": "INTRUS",
            "default_price_unit": 7,
            "default_sequence": 77,
        }

    def _verifie_achat_simple(self, article, quantite=28):
        """Un brouillon ordinaire, au prix du fournisseur, sans rien d'autre."""
        achat = self._achats(article)
        self.assertEqual(len(achat), 1)
        self.assertEqual(
            (achat.state, achat.partner_id, achat.partner_ref, achat.notes),
            ("draft", article.seller_ids.partner_id, False, False))
        self.assertEqual(
            [(ligne.product_id, ligne.product_qty, ligne.price_unit, ligne.sequence)
             for ligne in achat.order_line], [(article, quantite, 1000, 10)])
        return achat

    def test_achat_automatique_sans_valeur_de_l_appelant(self):
        """Le contexte de l'appelant ne confirme pas l'achat et n'y ajoute rien."""
        def sortie(utilisateur):
            return lambda article: self._livraison(article, utilisateur)

        for utilisateur, document in (
                (self.magasinier1, sortie(self.magasinier1)),
                (self.responsable1, sortie(self.responsable1)),
                (self.vendeur1, self._devis)):
            for cle, valeur in [*self._contexte_force().items(), ("tout", None)]:
                with self.subTest(utilisateur=utilisateur.login, cle=cle):
                    article = self._article_automatique(f"{utilisateur.login} {cle}")
                    contexte = self._contexte_force() if cle == "tout" else {cle: valeur}
                    document(article).with_context(**contexte).action_confirm()
                    self._verifie_achat_simple(article)

    def test_achat_automatique_complete_sans_valeur_de_l_appelant(self):
        """De même quand la ligne s'ajoute à un brouillon qui existe déjà."""
        for utilisateur in (self.magasinier1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                premier = self._article_automatique(f"{utilisateur.login} 1")
                second = self._article_automatique(
                    f"{utilisateur.login} 2", premier.seller_ids.partner_id)
                self._livraison(premier, utilisateur).action_confirm()
                self._livraison(second, utilisateur).with_context(
                    **self._contexte_force()).action_confirm()
                achat = self._achats(premier)
                self.assertEqual(self._achats(second), achat)
                self.assertEqual((achat.state, achat.notes), ("draft", False))
                self.assertEqual(
                    [(ligne.product_id, ligne.product_qty, ligne.price_unit, ligne.sequence)
                     for ligne in achat.order_line],
                    [(premier, 28, 1000, 10), (second, 28, 1000, 10)])

    def test_dates_et_quantite_automatiques_sans_contexte_de_l_appelant(self):
        """Ces clés, sans être des valeurs par défaut, changeraient l'achat."""
        temoin = self._article_automatique("Témoin")
        self._livraison(temoin, self.magasinier1).action_confirm()
        temoin = self._verifie_achat_simple(temoin)
        for utilisateur in (self.magasinier1, self.responsable1):
            for contexte in ({"global_visibility_days": 400}, {"owner_id": self.fournisseur.id}):
                with self.subTest(utilisateur=utilisateur.login, contexte=contexte):
                    article = self._article_automatique(f"{utilisateur.login} {contexte}")
                    self._livraison(article, utilisateur).with_context(
                        **contexte).action_confirm()
                    achat = self._verifie_achat_simple(article)
                    self.assertEqual(achat.date_order.date(), temoin.date_order.date())
                    self.assertEqual(achat.order_line.date_planned.date(),
                                     temoin.order_line.date_planned.date())

    def test_planificateur_sans_valeur_de_l_appelant(self):
        """`run_scheduler` est une méthode publique, réservée au propriétaire."""
        for utilisateur in (self.patron,):
            with self.subTest(utilisateur=utilisateur.login):
                article = self._article_automatique(utilisateur.login)
                self._comme(self.env["procurement.group"], utilisateur).with_context(
                    **self._contexte_force()).run_scheduler(company_id=self.company.id)
                self._verifie_achat_simple(article, 26)

    def test_service_achete_sans_valeur_de_l_appelant(self):
        """Un service sous-traité s'achète à la confirmation du devis, sans seuil."""
        for cle, valeur in [*self._contexte_force().items(), ("tout", None)]:
            with self.subTest(cle=cle):
                service = self._article_achete(
                    f"Pose {cle}", type="service", is_storable=False, service_to_purchase=True)
                contexte = self._contexte_force() if cle == "tout" else {cle: valeur}
                self._devis(service).with_context(**contexte).action_confirm()
                self._verifie_achat_simple(service, 2)

    def test_defauts_du_proprietaire_conserves(self):
        """Ses propres commandes gardent les valeurs que ses écrans proposent."""
        achat = self._comme(self.env["purchase.order"], self.patron).with_context(
            default_partner_id=self.fournisseur.id, default_notes="À livrer le matin").create({})
        self.assertEqual(achat.partner_id, self.fournisseur)
        self.assertIn("À livrer le matin", achat.notes)

    def test_ecran_de_reassort_d_odoo(self):
        """Il crée des seuils dans tous les magasins, en superutilisateur."""
        rupture = self._cree_article("Rupture")
        for magasin in (self.mag1, self.mag2):
            self._sortir(rupture, magasin, 5, self.unite)
        Seuil = self.env["stock.warehouse.orderpoint"]
        domaine = [("product_id", "=", rupture.id)]
        for utilisateur in (self.vendeur1, self.magasinier1, self.responsable1):
            action = self._comme(Seuil, utilisateur).action_open_orderpoints()
            self.assertEqual(action["name"], "À recommander")
            self.assertFalse(Seuil.search(domaine), utilisateur.login)
        self._comme(Seuil, self.patron).action_open_orderpoints()
        seuils = Seuil.search(domaine)
        self.assertEqual(seuils.warehouse_id, self.mag1 + self.mag2)
        self.assertEqual(seuils.create_uid.id, SUPERUSER_ID)
        # Un tel seuil disparaît une fois servi, y compris par le responsable.
        self.env["stock.quant"]._update_available_quantity(rupture, self.mag2.lot_stock_id, 20)
        seuil = seuils.filtered(lambda s: s.warehouse_id == self.mag1)
        self._comme(seuil, self.responsable1).route_id = self.depuis_mag2
        self._comme(seuil, self.responsable1).action_replenish()
        self.assertFalse(seuil.exists())
        self.assertEqual(self._mouvements(rupture).mapped("product_uom_qty"), [5, 5])


@tagged("post_install", "-at_install")
class TestReassortDepuisLesSeuils(QuincSeuilsCommon):
    def test_responsable_ne_cree_pas_de_commande_fournisseur(self):
        seuil = self._seuil()
        autre = self._seuil(
            article=self._cree_article("Écrou test"), route_id=self.depuis_mag2.id)
        for seuils in (seuil, seuil + autre):
            for au_maximum in (False, True):
                with self.subTest(seuils=len(seuils), au_maximum=au_maximum), \
                        self._refus(REFUS_D_ACHAT):
                    self._comme(seuils, self.responsable1).action_replenish(au_maximum)
        self.assertFalse(self._achats())
        self.assertFalse(self._mouvements() + self._mouvements(autre.product_id))

    def test_assistant_de_reassort_reserve_au_proprietaire(self):
        """« Réapprovisionner », sur la fiche d'un article : ni achat, ni transfert
        pour l'autre magasin."""
        achat = self.env.ref("purchase_stock.route_warehouse0_buy")
        for utilisateur in (self.magasinier1, self.responsable1):
            for magasin, route in ((self.mag1, achat), (self.mag2, self.mag2.resupply_route_ids)):
                with self.subTest(utilisateur=utilisateur.login, magasin=magasin.code), \
                        self._refus("Seul le propriétaire"):
                    self._assistant(utilisateur, magasin, route).launch_replenishment()
            for vue in ("product.product_template_only_form_view",
                        "product.product_normal_form_view",
                        "product.product_variant_easy_edit_view"):
                vue = self.env.ref(vue)
                nom = str(self.env.ref("stock.action_product_replenish").id)
                for role, visible in ((utilisateur, False), (self.patron, True)):
                    arch = etree.fromstring(self._comme(
                        self.env[vue.model], role).get_view(vue.id, "form")["arch"])
                    self.assertEqual(
                        bool(arch.xpath(f"//button[@name='{nom}']")), visible,
                        (vue.name, role.login))
        self.assertFalse(self._achats())
        self.assertFalse(self._mouvements())
        self._assistant(self.patron, self.mag1, achat).launch_replenishment()
        self.assertEqual(self._achats().state, "draft")

    def _assistant(self, utilisateur, magasin, route):
        return self._comme(self.env["product.replenish"], utilisateur).create({
            "product_id": self.article.id, "product_tmpl_id": self.article.product_tmpl_id.id,
            "product_uom_id": self.unite.id, "quantity": 3, "warehouse_id": magasin.id,
            "route_id": route.id})

    def test_responsable_reassort_depuis_l_autre_magasin(self):
        seuil = self._seuil(utilisateur=self.responsable1, route_id=self.depuis_mag2.id)
        self._comme(seuil, self.responsable1).action_replenish()
        mouvements = self._mouvements()
        expedition = mouvements.picking_id.filtered(
            lambda t: t.picking_type_id == self.mag2.out_type_id)
        reception = mouvements.picking_id - expedition
        self.assertEqual((len(expedition), len(reception)), (1, 1))
        self.assertEqual(reception.picking_type_id, self.mag1.in_type_id)
        self.assertEqual(expedition.location_dest_id, self.transit)
        self.assertEqual(reception.location_id, self.transit)
        self.assertEqual(mouvements.mapped("product_uom_qty"), [26, 26])
        self.assertEqual(expedition.move_ids.move_dest_ids, reception.move_ids)
        self.assertFalse(self._achats())
        # Chacun ne voit toujours que son bon, et il n'y a plus rien à recommander.
        for utilisateur, bon in ((self.responsable1, reception), (self.responsable2, expedition)):
            vus = self._comme(self.env["stock.picking"], utilisateur).search(
                [("id", "in", (expedition + reception).ids)])
            self.assertEqual(vus.ids, bon.ids)
        self.assertFalse(self._a_recommander(self.responsable1))
        with self.assertRaises(UserError):
            self._saisit(reception, 26, self.magasinier1)
        self._recoit(expedition, self.magasinier2)
        self._recoit(reception, self.magasinier1)
        self.assertEqual(self._stocks(), (24, 0, 30))

    def test_deux_reassorts_de_suite(self):
        """Le second complète le bon encore à faire, sans rien perdre en transit."""
        seuil = self._seuil(route_id=self.depuis_mag2.id)
        self._comme(seuil, self.responsable1).action_replenish()
        self._comme(seuil, self.responsable1).write(
            {"product_min_qty": 35, "product_max_qty": 40})
        self.assertEqual(self._comme(seuil, self.responsable1).qty_to_order, 10)
        self._comme(seuil, self.responsable1).action_replenish()
        bons = self._mouvements().picking_id
        expedition = bons.filtered(lambda t: t.picking_type_id == self.mag2.out_type_id)
        self.assertEqual(len(expedition), 1)
        self.assertEqual(sum((expedition.move_ids & self._mouvements()).mapped(
            "product_uom_qty")), 36)
        self._recoit(expedition, self.magasinier2)
        self._recoit(bons - expedition, self.magasinier1)
        self.assertEqual(self._stocks(), (14, 0, 40))

    def test_proprietaire_commande(self):
        """26 m demandés, acheté au rouleau de 100 m : un rouleau entier."""
        rouleau = self.env.ref("quincaillerie.uom_rouleau_100m")
        for magasin, responsable in ((self.mag1, self.responsable1),
                                     (self.mag2, self.responsable2)):
            cable = self._cree_article(
                f"Câble {magasin.code}", uom_id=self.env.ref("uom.product_uom_meter").id,
                uom_po_id=rouleau.id,
                seller_ids=[Command.create({"partner_id": self.fournisseur.id, "price": 180000})])
            self.env["stock.quant"]._update_available_quantity(cable, magasin.lot_stock_id, 4)
            seuil = self._seuil(magasin, article=cable)
            self.assertEqual(self._comme(seuil, self.patron).qty_to_order, 26)
            self._comme(seuil, self.patron).action_replenish()
            achat = self._achats(cable)
            self.assertEqual(len(achat), 1)
            self.assertEqual((achat.state, achat.partner_id), ("draft", self.fournisseur))
            self.assertEqual(achat.picking_type_id, magasin.in_type_id)
            self.assertEqual(
                (achat.order_line.product_qty, achat.order_line.product_uom,
                 achat.order_line.price_unit), (1, rouleau, 180000))
            # Le brouillon compte déjà, même pour qui ne le voit pas.
            for utilisateur in (self.patron, responsable):
                self.assertEqual(self._comme(seuil, utilisateur).qty_to_order, 0)

    def test_quantite_exacte_en_unites_d_achat(self):
        """Un nombre entier de rouleaux n'est pas arrondi au-dessus."""
        rouleau = self.env.ref("quincaillerie.uom_rouleau_100m")
        cable = self._cree_article(
            "Câble", uom_id=self.env.ref("uom.product_uom_meter").id, uom_po_id=rouleau.id,
            seller_ids=[Command.create({"partner_id": self.fournisseur.id, "price": 180000})])
        seuil = self._seuil(article=cable, product_min_qty=300, product_max_qty=300)
        self._comme(seuil, self.patron).action_replenish()
        self.assertEqual(self._achats(cable).order_line.product_qty, 3)

    def test_proprietaire_transfere(self):
        seuil = self._seuil(route_id=self.depuis_mag2.id)
        self._comme(seuil, self.patron).action_replenish()
        self.assertEqual(self._mouvements().picking_id.picking_type_id,
                         self.mag2.out_type_id + self.mag1.in_type_id)


@tagged("post_install", "-at_install")
class TestArchivageDesArticles(QuincSeuilsCommon):
    """Un article est commun aux deux magasins."""

    def test_reserve_au_proprietaire(self):
        seuils = self._seuil() + self._seuil(self.mag2)
        archive = self._cree_article("Archivé")
        self._comme(archive.product_tmpl_id, self.patron).action_archive()
        for enregistrement in (self.article, self.article.product_tmpl_id):
            for methode in ("action_archive", "toggle_active"):
                with self.subTest(modele=enregistrement._name, methode=methode), \
                        self._refus(REFUS_D_ARCHIVER):
                    getattr(self._comme(enregistrement, self.responsable1), methode)()
            with self.assertRaises(AccessError):
                self._comme(enregistrement, self.magasinier1).action_archive()
        for enregistrement in (archive, archive.product_tmpl_id):
            with self._refus(REFUS_D_ARCHIVER):
                self._comme(enregistrement, self.responsable1).action_unarchive()
            with self.assertRaises(AccessError):
                self._comme(enregistrement, self.magasinier1).action_unarchive()
        with self._refus(REFUS_D_ARCHIVER):
            self._comme(self.article.product_tmpl_id, self.responsable1).write({
                "product_variant_ids": [Command.update(self.article.id, {"active": False})]})
        self.assertTrue(self.article.active and self.article.product_tmpl_id.active)
        self.assertFalse(archive.active or archive.product_tmpl_id.active)
        self.assertEqual(seuils.mapped("active"), [True, True])
        # Le reste de la fiche s'écrit toujours, « actif » inchangé compris.
        self._comme(self.article, self.responsable1).write(
            {"active": True, "description_sale": "Au détail"})
        self.assertEqual(self.article.description_sale, "Au détail")

    def _gant(self):
        """Un article en tailles S et L : la variante L, la ligne d'attribut, et ce
        qu'il faut y écrire pour retirer L."""
        attribut = self.env["product.attribute"].create({
            "name": "Taille", "value_ids": [Command.create({"name": "S"}),
                                            Command.create({"name": "L"})]})
        fiche = self.env["product.template"].create({
            "name": "Gant", "is_storable": True, "attribute_line_ids": [Command.create({
                "attribute_id": attribut.id, "value_ids": [Command.set(attribut.value_ids.ids)]})]})
        return (fiche.product_variant_ids[1], fiche.attribute_line_ids,
                {"value_ids": [Command.unlink(attribut.value_ids[1].id)]})

    def _seuils_intouchables(self):
        """Ceux que le responsable de MAG1 ne peut pas supprimer lui-même."""
        return {
            "autre magasin": {"magasin": self.mag2},
            "autre magasin, automatique": {"magasin": self.mag2, "trigger": "auto"},
            "autre magasin, archivé": {"magasin": self.mag2, "active": False},
            "le sien, automatique": {"trigger": "auto"},
        }

    def test_suppression_refusee_avec_un_seuil_intouchable(self):
        for cas, valeurs in self._seuils_intouchables().items():
            for champ in ("id", "product_tmpl_id"):
                with self.subTest(cas=cas, champ=champ):
                    article = self._cree_article("Écrou test")
                    seuil = self._seuil(article=article, **valeurs)
                    fiche = article if champ == "id" else article.product_tmpl_id
                    with self._refus(REFUS_DE_SUPPRIMER):
                        self._comme(fiche, self.responsable1).unlink()
                    self.assertTrue(seuil.exists() and article.exists())
                    self._comme(fiche, self.patron).unlink()
                    self.assertFalse(seuil.exists() or article.exists())

    def test_suppression_d_un_article_neuf(self):
        """Sans seuil, ou avec le seul seuil manuel de son magasin."""
        for avec_seuil in (False, True):
            for champ in ("id", "product_tmpl_id"):
                with self.subTest(avec_seuil=avec_seuil, champ=champ):
                    article = self._cree_article("Écrou test")
                    if avec_seuil:
                        self._seuil(article=article)
                    fiche = article if champ == "id" else article.product_tmpl_id
                    self._comme(fiche, self.responsable1).unlink()
                    self.assertFalse(article.exists())

    def test_attribut_retire_d_une_variante_neuve(self):
        for cas, valeurs in self._seuils_intouchables().items():
            with self.subTest(cas=cas):
                variante, ligne, retrait = self._gant()
                seuil = self._seuil(article=variante, **valeurs)
                with self._refus(REFUS_DE_SUPPRIMER):
                    self._comme(ligne, self.responsable1).write(retrait)
                self.assertTrue(seuil.exists() and variante.exists().active)
                self._comme(ligne, self.patron).write(retrait)
                self.assertFalse(seuil.exists() or variante.exists())
        for avec_seuil in (False, True):
            with self.subTest(avec_seuil=avec_seuil):
                variante, ligne, retrait = self._gant()
                if avec_seuil:
                    self._seuil(article=variante)
                self._comme(ligne, self.responsable1).write(retrait)
                self.assertFalse(variante.exists())

    def test_variante_archivee_ne_bloque_pas_les_attributs(self):
        """Odoo réessaie de supprimer les variantes archivées à chaque changement."""
        variante, ligne, retrait = self._gant()
        seuil = self._seuil(self.mag2, article=variante)
        self._comme(variante, self.patron).action_archive()
        moyen = self.env["product.attribute.value"].create(
            {"name": "M", "attribute_id": ligne.attribute_id.id})
        self._comme(ligne, self.responsable1).write(
            {"value_ids": [*retrait["value_ids"], Command.link(moyen.id)]})
        self.assertEqual(len(ligne.product_tmpl_id.product_variant_ids), 2)
        self.assertTrue(variante.exists() and seuil.exists())
        self.assertFalse(variante.active or seuil.active)

    def test_variante_retiree_par_ses_attributs(self):
        """Retirer une valeur d'attribut archive la variante déjà utilisée."""
        variante, ligne, retrait = self._gant()
        self._sortir(variante, self.mag1, 1, self.unite)
        with self._refus(REFUS_D_ARCHIVER):
            self._comme(ligne, self.responsable1).write(retrait)
        self.assertTrue(variante.active)
        self._comme(ligne, self.patron).write(retrait)
        self.assertFalse(variante.active)

    def test_seuils_archives_avec_l_article(self):
        for champ in ("id", "product_tmpl_id"):
            with self.subTest(champ=champ):
                article = self._cree_article("Écrou test")
                seuils = self._seuil(article=article) + self._seuil(
                    self.mag2, article=article, trigger="auto")
                fiche = article if champ == "id" else article.product_tmpl_id
                self._comme(fiche, self.patron).action_archive()
                self.assertFalse(article.active)
                self.assertEqual(seuils.mapped("active"), [False, False])
                self._comme(fiche, self.patron).action_unarchive()
                self.assertEqual(seuils.mapped("active"), [True, True])

    def test_seuil_reste_actif_sur_un_article_archive(self):
        """L'écran l'ignore, et archiver de nouveau l'article répare."""
        seuil = self._seuil()
        self._comme(self.article, self.patron).action_archive()
        seuil.active = True
        for utilisateur in (self.magasinier1, self.responsable1, self.patron):
            self.assertFalse(self._a_recommander(utilisateur), utilisateur.login)
        self._comme(self.article, self.patron).write({"active": False})
        self.assertFalse(seuil.active)
