from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged

from .test_achats import QuincAchatsCommon


class QuincTransfertCommon(QuincAchatsCommon):
    """MAG1 demande de la marchandise à MAG2, qui en a 20 au coût de 1 000."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.transit = cls.company.internal_transit_location_id
        cls.article.standard_price = 1000
        cls.env["stock.quant"]._update_available_quantity(
            cls.article, cls.mag2.lot_stock_id, 20)

    def _demande(self, quantite=5, utilisateur=None, article=None):
        return self._transfert(self.mag2, self.mag1, article or self.article, quantite,
                               utilisateur or self.magasinier1)

    def _en_transit(self, article=None):
        return sum(self.env["stock.quant"].search([
            ("product_id", "=", (article or self.article).id),
            ("location_id", "=", self.transit.id)]).mapped("quantity"))

    def _stocks(self, article=None):
        """Stock de MAG2, en transit, de MAG1."""
        self.env.flush_all()
        self.env.invalidate_all()
        article = article or self.article
        return (self._stock(article, self.mag2), self._en_transit(article),
                self._stock(article, self.mag1))

    def _saisit(self, bon, quantite, utilisateur):
        """Saisit la quantité et valide, sans reliquat ni confirmation."""
        mouvement = self._comme(bon.move_ids, utilisateur)
        mouvement.quantity = quantite
        mouvement.picked = True
        return self._comme(bon, utilisateur).with_context(
            skip_backorder=True).button_validate()


@tagged("post_install", "-at_install")
class TestTransfert(QuincTransfertCommon):
    def test_demande_cree_expedition_et_reception(self):
        expedition, reception = self._demande()
        stock1, stock2 = self.mag1.lot_stock_id, self.mag2.lot_stock_id
        self.assertEqual(len(expedition), 1)
        self.assertEqual(len(reception), 1)
        self.assertEqual(expedition.picking_type_id, self.mag2.out_type_id)
        self.assertEqual(reception.picking_type_id, self.mag1.in_type_id)
        for bon, source, destination in ((expedition, stock2, self.transit),
                                         (reception, self.transit, stock1)):
            self.assertEqual((bon.location_id, bon.location_dest_id), (source, destination))
            self.assertEqual((bon.move_ids.location_id, bon.move_ids.location_dest_id),
                             (source, destination))
            self.assertEqual(bon.move_ids.product_uom_qty, 5)
            self.assertIn(self.magasinier1.name, bon.origin)
        self.assertTrue(expedition.group_id)
        self.assertEqual(expedition.group_id, reception.group_id)
        self.assertEqual(expedition.move_ids.move_dest_ids, reception.move_ids)
        self.assertFalse(self.env["stock.move"].search([
            ("product_id", "=", self.article.id),
            ("location_id", "=", stock2.id), ("location_dest_id", "=", stock1.id)]))

    def test_demande_depuis_lecran(self):
        rouleau = self.env.ref("quincaillerie.uom_rouleau_100m")
        cable = self._cree_article("Câble test", uom_id=self.env.ref("uom.product_uom_meter").id)
        self.env.invalidate_all()
        ecran = Form(self.env["quinc.transfert.demande"].with_user(self.magasinier1))
        self.assertEqual(ecran.warehouse_dest_id, self.mag1)
        self.assertEqual(ecran.warehouse_src_id, self.mag2)
        with ecran.line_ids.new() as ligne:
            ligne.product_id = self.article
            ligne.quantity = 3
            self.assertEqual(ligne.uom_id, self.unite)
        with ecran.line_ids.new() as ligne:
            ligne.product_id = cable
            ligne.quantity = 2
            ligne.uom_id = rouleau
        reception = self.env["stock.picking"].browse(ecran.save().action_demander()["res_id"])
        quantites = {m.product_id: m.product_qty for m in reception.move_ids}
        self.assertEqual(quantites, {self.article: 3, cable: 200})

    def test_menu_reserve_au_magasinier(self):
        menu = self.env.ref("quincaillerie.menu_quinc_stock_transfert")
        for utilisateur, visible in ((self.vendeur1, False), (self.magasinier1, True),
                                     (self.responsable1, True), (self.patron, True)):
            menus = self._comme(self.env["ir.ui.menu"], utilisateur)._visible_menu_ids()
            self.assertEqual(menu.id in menus, visible, utilisateur.login)

    def test_chacun_ne_voit_que_son_bon(self):
        expedition, reception = self._demande()
        for utilisateur, visible, cache in ((self.magasinier1, reception, expedition),
                                            (self.magasinier2, expedition, reception)):
            for modele, champ in (("stock.picking", "id"), ("stock.move", "picking_id")):
                vus = self._comme(self.env[modele], utilisateur).search(
                    [(champ, "in", (expedition + reception).ids)])
                self.assertEqual(vus.ids, (visible if champ == "id" else visible.move_ids).ids)
            with self.assertRaises(AccessError):
                self._comme(cache, utilisateur).read(["name"])
            with self.assertRaises(AccessError):
                self._comme(cache.move_ids, utilisateur).read(["product_uom_qty"])
            with self.assertRaises(AccessError):
                self._comme(cache, utilisateur).action_cancel()

    def test_reception_impossible_avant_expedition(self):
        expedition, reception = self._demande()
        self.assertEqual(reception.state, "waiting")
        self._comme(reception, self.magasinier1).action_assign()
        self.assertEqual(reception.state, "waiting")
        self.assertEqual(reception.move_ids.quantity, 0)
        with self.assertRaises(UserError):
            self._comme(reception, self.magasinier1).button_validate()
        # Même en saisissant la quantité à la main.
        with self.assertRaises(UserError):
            self._saisit(reception, 5, self.magasinier1)
        self.assertEqual(self._stocks(), (20, 0, 0))

    def test_marchandise_d_un_autre_transfert_non_recue(self):
        """Ce qui est en transit pour MAG2 ne compte pas pour MAG1."""
        self.env["stock.quant"]._update_available_quantity(
            self.article, self.mag1.lot_stock_id, 5)
        envoi, attendu = self._transfert(
            self.mag1, self.mag2, self.article, 5, self.magasinier2)
        self._recoit(envoi, self.magasinier1)
        _expedition, reception = self._demande()
        self._comme(reception, self.magasinier1).action_assign()
        self.assertEqual(reception.move_ids.quantity, 0)
        with self.assertRaises(UserError):
            self._saisit(reception, 5, self.magasinier1)
        # Ni par une réception faite à la main, sans demande.
        bon = self._comme(self.env["stock.picking"], self.magasinier1).create({
            "picking_type_id": self.mag1.in_type_id.id,
            "location_id": self.transit.id, "location_dest_id": self.mag1.lot_stock_id.id,
            "move_ids": [Command.create({
                "name": "À la main", "product_id": self.article.id, "product_uom_qty": 5,
                "location_id": self.transit.id,
                "location_dest_id": self.mag1.lot_stock_id.id})]})
        bon.action_confirm()
        with self.assertRaises(UserError):
            self._saisit(bon, 5, self.magasinier1)
        # Ni par une ligne prise au transit dans une réception fournisseur.
        fournisseurs = self.env.ref("stock.stock_location_suppliers")
        bon = self._comme(self.env["stock.picking"], self.magasinier1).create({
            "picking_type_id": self.mag1.in_type_id.id,
            "location_id": fournisseurs.id, "location_dest_id": self.mag1.lot_stock_id.id,
            "move_ids": [Command.create({
                "name": "Détour", "product_id": self.article.id, "product_uom_qty": 5,
                "location_id": fournisseurs.id,
                "location_dest_id": self.mag1.lot_stock_id.id})]})
        bon.action_confirm()
        bon.move_line_ids.location_id = self.transit
        with self.assertRaises(UserError):
            self._saisit(bon, 5, self.magasinier1)
        self.assertEqual(self._stocks(), (20, 5, 0))
        self._recoit(attendu, self.magasinier2)
        self.assertEqual(self._stocks(), (25, 0, 0))

    def test_transfert_complet(self):
        cout = self.article.standard_price
        valeur = self.article.value_svl
        expedition, reception = self._demande()
        self.assertEqual(expedition.state, "assigned")
        self._recoit(expedition, self.magasinier2)
        self.assertEqual(self._stocks(), (15, 5, 0))
        self.assertEqual(reception.state, "assigned")
        self.assertEqual(self.article.standard_price, cout)
        self._recoit(reception, self.magasinier1)
        self.assertEqual(self._stocks(), (15, 0, 5))
        self.assertEqual(self.article.standard_price, cout)
        self.assertEqual(self.article.value_svl, valeur)
        self.assertFalse((expedition + reception).move_ids.stock_valuation_layer_ids)

    def test_expedition_partielle(self):
        expedition, reception = self._demande()
        self._recoit(expedition, self.magasinier2, {self.article: 3})
        self.assertEqual(self._stocks(), (17, 3, 0))
        self.assertEqual(reception.move_ids.quantity, 3)
        with self.assertRaises(UserError):
            self._saisit(reception, 5, self.magasinier1)
        self._recoit(reception, self.magasinier1, {self.article: 3})
        self.assertEqual(self._stocks(), (17, 0, 3))
        # Le reste suit le même chemin.
        groupe = [("group_id", "=", expedition.group_id.id), ("state", "!=", "done")]
        reste = self.env["stock.picking"].search(groupe)
        envoi = reste.filtered(lambda t: t.picking_type_id == self.mag2.out_type_id)
        arrivee = reste - envoi
        self.assertEqual((len(envoi), len(arrivee)), (1, 1))
        self.assertEqual(arrivee.move_ids.quantity, 0)
        self._recoit(envoi, self.magasinier2)
        self.assertEqual(arrivee.state, "assigned")
        self._recoit(arrivee, self.magasinier1)
        self.assertEqual(self._stocks(), (15, 0, 5))

    def test_expedition_partielle_sans_reliquat(self):
        expedition, reception = self._demande()
        self._comme(expedition, self.magasinier2)
        mouvement = self._comme(expedition.move_ids, self.magasinier2)
        mouvement.quantity = 3
        mouvement.picked = True
        self._comme(expedition, self.magasinier2).with_context(
            skip_backorder=True, picking_ids_not_to_backorder=expedition.ids).button_validate()
        self.assertEqual(expedition.state, "done")
        self.assertEqual(reception.move_ids.quantity, 3)
        self._recoit(reception, self.magasinier1, {self.article: 3})
        self.assertEqual(self._stocks(), (17, 0, 3))

    def test_reception_en_deux_fois(self):
        expedition, reception = self._demande()
        self._recoit(expedition, self.magasinier2)
        self._recoit(reception, self.magasinier1, {self.article: 2})
        self.assertEqual(self._stocks(), (15, 3, 2))
        reste = self.env["stock.picking"].search([("backorder_id", "=", reception.id)])
        self.assertEqual(reste.state, "assigned")
        with self.assertRaises(UserError):
            self._saisit(reste, 4, self.magasinier1)
        self._recoit(reste, self.magasinier1)
        self.assertEqual(self._stocks(), (15, 0, 5))

    def test_demande_refusee_hors_de_son_magasin(self):
        for utilisateur in (self.magasinier1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login), self.assertRaises(AccessError):
                self._transfert(self.mag1, self.mag2, self.article, 1, utilisateur)
        with self.assertRaises(AccessError):
            self._demande(utilisateur=self.vendeur1)
        # Une demande préparée par un autre ne se lance pas non plus.
        demande = self.env["quinc.transfert.demande"].create({
            "warehouse_dest_id": self.mag2.id, "warehouse_src_id": self.mag1.id,
            "line_ids": [Command.create({"product_id": self.article.id, "quantity": 1})]})
        with self.assertRaises(AccessError):
            self._comme(demande, self.magasinier1).action_demander()
        with self.assertRaises(AccessError):
            self._comme(demande, self.vendeur1).action_demander()
        self.assertFalse(self._comme(
            self.env["quinc.transfert.demande"], self.magasinier1).search(
                [("id", "=", demande.id)]))
        with self.assertRaises(AccessError):
            self._comme(demande.line_ids, self.magasinier1).read(["quantity"])
        self.assertFalse(self.env["stock.move"].search([("product_id", "=", self.article.id)]))

    def test_responsable_et_proprietaire_demandent(self):
        for utilisateur in (self.responsable1, self.patron):
            expedition, reception = self._demande(utilisateur=utilisateur)
            self.assertIn(utilisateur.name, expedition.origin)
            self.assertIn(utilisateur.name, reception.origin)

    def test_demande_invalide(self):
        service = self.env["product.product"].create({"name": "Pose", "type": "service"})
        for article, quantite in ((self.article, 0), (self.article, -1), (service, 1)):
            with self.subTest(article=article.name, quantite=quantite), \
                    self.assertRaises(ValidationError):
                self._demande(quantite, article=article)
        vide = self.env["quinc.transfert.demande"].with_user(self.magasinier1).create(
            {"warehouse_dest_id": self.mag1.id, "warehouse_src_id": self.mag2.id})
        with self.assertRaises(UserError):
            vide.action_demander()
        with self.assertRaises(UserError):
            self._transfert(self.mag1, self.mag1, self.article, 1, self.magasinier1)

    def test_quantite_superieure_au_stock_de_l_autre(self):
        rare = self._cree_article("Article rare")
        self.env["stock.quant"]._update_available_quantity(rare, self.mag2.lot_stock_id, 5)
        expedition, reception = self._demande(50, article=rare)
        self.assertEqual(expedition.move_ids.product_uom_qty, 50)
        self.assertEqual(expedition.move_ids.state, "partially_available")
        self.assertEqual(expedition.move_ids.quantity, 5)
        self.assertEqual(reception.state, "waiting")
        self.assertEqual(self._stocks(rare), (5, 0, 0))
        self.assertFalse(self.env["stock.quant"].search(
            [("product_id", "=", rare.id), ("quantity", "<", 0)]))

    # --- Annulation et retours ---

    def test_annulation_par_le_magasin_qui_donne(self):
        """L'expédition était réservée : le stock est libéré, et la réception
        attendue par l'autre magasin est annulée avec elle."""
        expedition, reception = self._demande()
        quant = self.env["stock.quant"].search([
            ("product_id", "=", self.article.id),
            ("location_id", "=", self.mag2.lot_stock_id.id)])
        self.assertEqual(quant.reserved_quantity, 5)
        self._comme(expedition, self.magasinier2).action_cancel()
        self.assertEqual(expedition.state, "cancel")
        self.assertEqual(reception.state, "cancel")
        self.assertEqual(quant.reserved_quantity, 0)
        self.assertEqual(self._stocks(), (20, 0, 0))

    def test_annulation_du_reste_apres_un_envoi_partiel(self):
        """Annuler le reliquat ne touche pas à ce qui est déjà parti."""
        expedition, reception = self._demande()
        self._recoit(expedition, self.magasinier2, {self.article: 3})
        reste = self.env["stock.picking"].search([("backorder_id", "=", expedition.id)])
        self._comme(reste, self.magasinier2).action_cancel()
        self.assertEqual(reste.state, "cancel")
        self._recoit(reception, self.magasinier1, {self.article: 3})
        self.assertEqual(self._stocks(), (17, 0, 3))

    def test_vente_d_un_article_reserve_pour_l_autre_magasin(self):
        """La réservation d'un envoi vers le transit cède devant une sortie."""
        expedition, _reception = self._demande(20)
        clients = self.env.ref("stock.stock_location_customers")
        livraison = self._comme(self.env["stock.picking"], self.magasinier2).create({
            "picking_type_id": self.mag2.out_type_id.id,
            "location_id": self.mag2.lot_stock_id.id, "location_dest_id": clients.id,
            "move_ids": [Command.create({
                "name": "Vente", "product_id": self.article.id, "product_uom_qty": 2,
                "location_id": self.mag2.lot_stock_id.id, "location_dest_id": clients.id})]})
        livraison.action_confirm()
        self._recoit(livraison, self.magasinier2)
        self.assertEqual(self._stocks(), (18, 0, 0))
        self.assertEqual(expedition.move_ids.quantity, 18)

    def _assistant_de_retour(self, bon, utilisateur, quantite):
        assistant = self._comme(self.env["stock.return.picking"], utilisateur).with_context(
            active_id=bon.id, active_model="stock.picking").create({})
        assistant.product_return_moves.quantity = quantite
        return self.env["stock.picking"].browse(assistant.action_create_returns()["res_id"])

    def test_marchandise_rendue_a_l_autre_magasin(self):
        """MAG1 renvoie une partie de ce qu'il a reçu ; MAG2 la reprend."""
        expedition, reception = self._demande()
        self._recoit(expedition, self.magasinier2)
        self._recoit(reception, self.magasinier1)
        retour = self._assistant_de_retour(reception, self.magasinier1, 2)
        self.assertEqual(retour.location_dest_id, self.transit)
        self._recoit(retour, self.magasinier1)
        self.assertEqual(self._stocks(), (15, 2, 3))
        reprise = self._assistant_de_retour(expedition, self.magasinier2, 2)
        self.assertEqual(reprise.location_dest_id, self.mag2.lot_stock_id)
        self._recoit(reprise, self.magasinier2)
        self.assertEqual(self._stocks(), (17, 0, 3))
        self.assertEqual(self.article.standard_price, 1000)

    def test_retour_au_fournisseur_d_un_article_recu_par_transfert(self):
        """L'article vient d'une commande de MAG2 : MAG1 peut pourtant le rendre."""
        article = self._cree_article("Article défectueux")
        achat = self._commande(self.fournisseur, self.mag2, [(article, 10, self.unite, 1000)])
        self._recoit(achat.picking_ids, self.magasinier2)
        expedition, reception = self._demande(article=article)
        self._recoit(expedition, self.magasinier2)
        self._recoit(reception, self.magasinier1)
        fournisseurs = self.env.ref("stock.stock_location_suppliers")

        # Une sortie faite à la main.
        sortie = self._comme(self.env["stock.picking"], self.magasinier1).create({
            "picking_type_id": self.mag1.out_type_id.id, "partner_id": self.fournisseur.id,
            "location_id": self.mag1.lot_stock_id.id, "location_dest_id": fournisseurs.id,
            "move_ids": [Command.create({
                "name": "Retour", "product_id": article.id, "product_uom_qty": 1,
                "location_id": self.mag1.lot_stock_id.id,
                "location_dest_id": fournisseurs.id})]})
        sortie.action_confirm()
        self._recoit(sortie, self.magasinier1)
        # Le bouton « Retour » de la réception, dont on change la destination.
        retour = self._assistant_de_retour(reception, self.magasinier1, 2)
        self._comme(retour, self.magasinier1).write({"location_dest_id": fournisseurs.id})
        self._comme(retour.move_ids, self.magasinier1).write(
            {"location_dest_id": fournisseurs.id})
        self._recoit(retour, self.magasinier1)

        self.assertEqual(self._stocks(article), (5, 0, 2))
        self.assertEqual(article.standard_price, 1000)
        # La commande de l'autre magasin n'est pas touchée.
        self.assertFalse((sortie + retour).move_ids.purchase_line_id)
        self.assertEqual(achat.order_line.qty_received, 10)

    # --- Transit partagé ---

    def test_transfert_entre_deux_autres_magasins_invisible(self):
        depot = self.env["stock.warehouse"].create({
            "name": "Dépôt", "code": "DEP", "company_id": self.company.id,
            "resupply_wh_ids": [Command.link(self.mag2.id)]})
        expedition, reception = self._transfert(
            self.mag2, depot, self.article, 5, self.patron)
        self._recoit(expedition, self.magasinier2)
        bons = expedition + reception
        for utilisateur in (self.magasinier1, self.vendeur1, self.responsable1):
            for modele, champ in (("stock.picking", "id"), ("stock.move", "picking_id"),
                                  ("stock.move.line", "picking_id")):
                self.assertFalse(self._comme(self.env[modele], utilisateur).search(
                    [(champ, "in", bons.ids)]), (utilisateur.login, modele))
            for enregistrements in (bons, bons.move_ids, bons.move_line_ids):
                with self.assertRaises(AccessError):
                    self._comme(enregistrements, utilisateur).read(["display_name"])

    def test_chaine_non_falsifiable(self):
        """Se rattacher au bon d'un autre magasin donnerait prise sur lui :
        l'annuler, ou réserver son stock."""
        expedition, reception = self._demande()
        envoi, attendu = self._transfert(
            self.mag1, self.mag2, self.article, 5, self.magasinier2)
        for lien, utilisateur, magasin, cible in (
                ("move_dest_ids", self.magasinier1, self.mag1, attendu.move_ids),
                ("move_orig_ids", self.magasinier1, self.mag1, expedition.move_ids),
                ("move_dest_ids", self.magasinier2, self.mag2, reception.move_ids),
                ("move_orig_ids", self.magasinier2, self.mag2, envoi.move_ids)):
            source, destination = magasin.lot_stock_id, self.transit
            if lien == "move_orig_ids":
                source, destination = destination, source
            valeurs = {
                "name": "Faux", "product_id": self.article.id, "product_uom_qty": 1,
                "picking_type_id": magasin.int_type_id.id,
                "location_id": source.id, "location_dest_id": destination.id}
            Mouvement = self._comme(self.env["stock.move"], utilisateur)
            with self.subTest(lien=lien, magasin=magasin.code):
                with self.assertRaises(AccessError):
                    Mouvement.create({**valeurs, lien: [Command.link(cible.id)]})
                with self.assertRaises(AccessError):
                    Mouvement.with_context(
                        **{f"default_{lien}": [Command.link(cible.id)]}).create(valeurs)
                faux = Mouvement.create(valeurs)
                with self.assertRaises(AccessError):
                    self._comme(faux, utilisateur).write({lien: [Command.link(cible.id)]})


@tagged("post_install", "-at_install")
class TestReassort(QuincTransfertCommon):
    def _routes(self):
        return self.env["stock.route"].with_context(active_test=False).search(
            [("company_id", "in", (self.company.id, False))])

    def _regles(self):
        return self.env["stock.rule"].with_context(active_test=False).search(
            [("company_id", "=", self.company.id)])

    def test_routes_entre_les_deux_magasins(self):
        for dest, src in ((self.mag1, self.mag2), (self.mag2, self.mag1)):
            self.assertIn(src, dest.resupply_wh_ids)
            route = self._routes().filtered(
                lambda r: r.supplied_wh_id == dest and r.supplier_wh_id == src)
            self.assertEqual(len(route), 1)
            self.assertTrue(route.active)
            self.assertEqual(
                [(r.location_src_id, r.location_dest_id, r.picking_type_id)
                 for r in route.rule_ids.sorted("id")],
                [(src.lot_stock_id, self.transit, src.out_type_id),
                 (self.transit, dest.lot_stock_id, dest.in_type_id)])

    def test_reexecution_sans_doublon(self):
        def etat():
            return [(e._name, e.id, e.with_context(lang=langue).name, e.active)
                    for e in [*self._routes(), *self._regles()] for langue in ("fr_FR", "en_US")]
        avant = etat()
        self.company._quinc_setup_reassort()
        self.company._quinc_setup_reassort()
        self.assertEqual(avant, etat())

    def test_noms_en_francais(self):
        """Mêmes noms pour les deux magasins (règles actives), au nom et au code du magasin près."""
        noms = {}
        for magasin in (self.mag1, self.mag2):
            magasin = magasin.with_context(lang="fr_FR", active_test=False)
            autre = (self.mag1 + self.mag2) - magasin
            objets = (magasin.reception_route_id + magasin.delivery_route_id
                      + magasin.crossdock_route_id + magasin.resupply_route_ids)
            regles = objets.rule_ids + magasin.mto_pull_id + magasin.buy_pull_id
            noms[magasin.code] = sorted(
                nom.replace(magasin.name, "MOI").replace(magasin.code, "MOI")
                   .replace(autre.name, "AUTRE").replace(autre.code, "AUTRE")
                for nom in objets.mapped("name") + regles.filtered("active").mapped("name"))
            self.assertIn("Recevoir en 1 étape", magasin.reception_route_id.name)
            for nom in objets.mapped("name") + regles.mapped("name"):
                for anglais in ("Receive", "Deliver", "Cross", "Supply", "Vendors",
                                "Customers", "Buy", "False", "WH:", "My Company"):
                    self.assertNotIn(anglais, nom)
        self.assertEqual(noms["MAG1"], noms["MAG2"])

    def test_regle_du_proprietaire_non_renommee(self):
        regle = self.env["stock.rule"].create({
            "name": "Ma règle", "route_id": self.env["stock.route"].create({"name": "Ma route"}).id,
            "action": "pull", "picking_type_id": self.mag1.int_type_id.id,
            "warehouse_id": self.mag1.id, "location_dest_id": self.mag1.lot_stock_id.id,
            "location_src_id": self.transit.id})
        self.company._quinc_setup_reassort()
        self.assertEqual((regle.name, regle.route_id.name), ("Ma règle", "Ma route"))

    def test_propre_a_la_societe(self):
        societe = self.env["res.company"].create({"name": "Société d'essai"})
        societe._quinc_setup_shops()
        magasins = self.env["stock.warehouse"].search([("company_id", "=", societe.id)])
        self.assertEqual(magasins.resupply_wh_ids, magasins)
        self.assertEqual(magasins.resupply_route_ids.company_id, societe)
        self.assertEqual((self.mag1 + self.mag2).resupply_wh_ids, self.mag1 + self.mag2)
