from contextlib import contextmanager

from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged

from .test_achats import QuincAchatsCommon


class QuincTransfertCommon(QuincAchatsCommon):
    """MAG1 demande de la marchandise à MAG2, qui en a 20 au coût de 1 000."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.responsable2 = cls._cree_utilisateur(
            "r2", "quincaillerie.group_quinc_responsable", ["MAG2"])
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

    @contextmanager
    def _refus(self, message):
        """`assertRaises` d'Odoo annule ce qui a été écrit avant l'erreur ;
        `assertRaisesRegex`, non."""
        with self.assertRaises(UserError) as refus:
            yield
        self.assertIn(message, str(refus.exception))

    def _en_cours(self, bon):
        """Les bons du même transfert qui restent à faire."""
        return self.env["stock.picking"].search([
            ("group_id", "=", bon.group_id.id), ("state", "not in", ("done", "cancel"))])

    def _sans_reliquat(self, bon, quantite, utilisateur):
        """Le bouton « Pas de reliquat » de la confirmation d'Odoo."""
        mouvement = self._comme(bon.move_ids, utilisateur)
        mouvement.quantity = quantite
        mouvement.picked = True
        action = self._comme(bon, utilisateur).button_validate()
        self.assertEqual(action["res_model"], "stock.backorder.confirmation")
        return self.env[action["res_model"]].with_user(utilisateur).with_context(
            action["context"]).create({}).process_cancel_backorder()

    def _saisit(self, bon, quantite, utilisateur):
        """Saisit la quantité et valide, sans reliquat ni confirmation."""
        mouvement = self._comme(bon.move_ids, utilisateur)
        mouvement.quantity = quantite
        mouvement.picked = True
        return self._comme(bon, utilisateur).with_context(
            skip_backorder=True).button_validate()

    def _assistant_de_retour(self, bon, utilisateur, quantite):
        assistant = self._comme(self.env["stock.return.picking"], utilisateur).with_context(
            active_id=bon.id, active_model="stock.picking").create({})
        assistant.product_return_moves.quantity = quantite
        return self.env["stock.picking"].browse(assistant.action_create_returns()["res_id"])


@tagged("post_install", "-at_install")
class TestTransfert(QuincTransfertCommon):
    def test_transfert_nomme_l_autre_magasin(self):
        expedition, reception = self._demande()
        for bon, utilisateur, autre in (
                (expedition, self.magasinier2, self.mag1), (reception, self.magasinier1, self.mag2),
                (expedition, self.responsable2, self.mag1), (reception, self.vendeur1, self.mag2),
                (expedition, self.patron, self.mag1)):
            with self.subTest(bon=bon.name, utilisateur=utilisateur.login):
                self.env.invalidate_all()
                self.assertEqual(
                    self._comme(bon, utilisateur).quinc_autre_magasin, autre.name)
        # Le nom est donné, le bon de l'autre magasin reste fermé.
        self.env.invalidate_all()
        for bon, utilisateur in ((expedition, self.magasinier1), (reception, self.magasinier2)):
            with self.subTest(utilisateur=utilisateur.login), self.assertRaises(AccessError):
                self._comme(bon, utilisateur).read(["quinc_autre_magasin"])

    def test_autre_magasin_sur_reliquat_et_retour(self):
        expedition, reception = self._demande()
        mouvement = self._comme(expedition.move_ids, self.magasinier2)
        mouvement.quantity = 3
        mouvement.picked = True
        self._comme(expedition, self.magasinier2).with_context(
            skip_backorder=True, picking_ids_not_to_backorder=[]).button_validate()
        reliquat = self._en_cours(expedition) - reception
        self.assertEqual(reliquat.quinc_autre_magasin, self.mag1.name)
        retour = self._assistant_de_retour(expedition, self.magasinier2, 1)
        self.assertEqual(retour.quinc_autre_magasin, self.mag1.name)

    def test_autre_magasin_vide_hors_transfert(self):
        livraison = self.env["stock.picking"].create({
            "picking_type_id": self.mag1.out_type_id.id,
            "location_id": self.mag1.lot_stock_id.id,
            "location_dest_id": self.env.ref("stock.stock_location_customers").id,
            "move_ids": [Command.create({
                "name": "Sortie", "product_id": self.article.id, "product_uom_qty": 1,
                "location_id": self.mag1.lot_stock_id.id,
                "location_dest_id": self.env.ref("stock.stock_location_customers").id})]})
        livraison.action_confirm()
        self.assertFalse(self._comme(livraison, self.magasinier1).quinc_autre_magasin)
        # Comme la livraison d'une commande : avec un groupe d'approvisionnement.
        groupe = self.env["procurement.group"].create({"name": "Commande"})
        livraison.move_ids.group_id = groupe
        self.assertEqual(livraison.group_id, groupe)
        self.env.invalidate_all()
        self.assertFalse(self._comme(livraison, self.magasinier1).quinc_autre_magasin)

    def test_autre_magasin_vide_sur_un_brouillon(self):
        """Ce que l'écran envoie avant d'enregistrer ne désigne aucun transfert."""
        _expedition, reception = self._demande()
        brouillon = self._comme(self.env["stock.picking"], self.magasinier1).new({
            "group_id": reception.group_id.id,
            "picking_type_id": self.mag1.in_type_id.id,
            "location_id": self.transit.id,
            "location_dest_id": self.mag1.lot_stock_id.id})
        self.assertEqual(brouillon.group_id, reception.group_id)
        self.assertFalse(brouillon.quinc_autre_magasin)

    def test_contact_de_la_liste(self):
        expedition, reception = self._demande()
        self.assertEqual(
            self._comme(expedition, self.magasinier2).quinc_contact, self.mag1.name)
        self.assertEqual(
            self._comme(reception, self.magasinier1).quinc_contact, self.mag2.name)
        commande = self._commande(self.fournisseur, self.mag1, [
            (self.article, 1, self.unite, 1500)])
        self.assertEqual(
            self._comme(commande.picking_ids, self.magasinier1).quinc_contact,
            self.fournisseur.display_name)

    def test_autre_magasin_sur_les_ecrans(self):
        for xmlid, mode in (
                ("quincaillerie.view_quinc_bons_liste", "list"),
                ("quincaillerie.view_quinc_bons_cartes", "kanban"),
                ("stock.view_picking_form", "form")):
            arch = etree.fromstring(self._comme(
                self.env["stock.picking"], self.magasinier1).get_view(
                    self.env.ref(xmlid).id, mode)["arch"])
            with self.subTest(vue=xmlid):
                self.assertTrue(arch.xpath("//field[@name='quinc_autre_magasin']"))
                self.assertTrue(arch.xpath(
                    "//field[@name='partner_id'][@invisible='quinc_autre_magasin']"))

    def test_une_seule_colonne_contact(self):
        """Sur les listes du magasin, l'autre magasin est à la place du contact."""
        arch = etree.fromstring(self._comme(
            self.env["stock.picking"], self.magasinier1).get_view(
                self.env.ref("quincaillerie.view_quinc_bons_liste").id, "list")["arch"])
        colonnes = [c.get("name") for c in arch.xpath("/list/field")
                    if c.get("column_invisible") not in ("True", "1")]
        self.assertIn("quinc_contact", colonnes)
        self.assertNotIn("partner_id", colonnes)
        self.assertNotIn("quinc_autre_magasin", colonnes)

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
        with self.assertRaises(UserError):
            bon.move_line_ids.location_id = self.transit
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
        mouvement = self._comme(expedition.move_ids, self.magasinier2)
        mouvement.quantity = 3
        mouvement.picked = True
        self._comme(expedition, self.magasinier2).with_context(
            skip_backorder=True, picking_ids_not_to_backorder=expedition.ids).button_validate()
        self.assertEqual(expedition.state, "done")
        # Ce qui n'arrivera jamais n'est plus attendu.
        self.assertEqual(reception.move_ids.product_uom_qty, 3)
        self.assertEqual(reception.move_ids.quantity, 3)
        self._recoit(reception, self.magasinier1)
        self.assertEqual(self._stocks(), (17, 0, 3))
        self.assertFalse(self._en_cours(expedition))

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
                # Une valeur par défaut du contexte est ignorée.
                faux = Mouvement.with_context(
                    **{f"default_{lien}": [Command.link(cible.id)]}).create(valeurs)
                self.assertFalse(faux.sudo()[lien])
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


@tagged("post_install", "-at_install")
class TestTransitProtege(QuincTransfertCommon):
    """La marchandise en transit ne sort que par le transfert qui l'y a mise."""

    def setUp(self):
        super().setUp()
        # 5 unités sont en route vers MAG1.
        self.expedition, self.reception = self._demande()
        self._recoit(self.expedition, self.magasinier2)
        self.assertEqual(self._stocks(), (15, 5, 0))

    def _bon(self, magasin, source, destination, utilisateur, **valeurs):
        bon = self._comme(self.env["stock.picking"], utilisateur).create({
            "picking_type_id": magasin.out_type_id.id,
            "location_id": source.id, "location_dest_id": destination.id,
            "move_ids": [Command.create({
                "name": "Sortie", "product_id": self.article.id, "product_uom_qty": 5,
                "location_id": source.id, "location_dest_id": destination.id, **valeurs})]})
        bon.action_confirm()
        return bon

    def _verifie_intact(self):
        self.assertEqual(self._stocks(), (15, 5, 0))
        self.assertEqual(self.reception.move_ids.quantity, 5)

    def test_sortie_du_transit_refusee(self):
        rebut = self.env["stock.location"].search([
            ("scrap_location", "=", True), ("company_id", "=", self.company.id)], limit=1)
        self.assertTrue(rebut)
        for destination in (self.env.ref("stock.stock_location_customers"),
                            self.env.ref("stock.stock_location_suppliers"), rebut):
            for utilisateur, magasin in ((self.magasinier1, self.mag1),
                                         (self.magasinier2, self.mag2),
                                         (self.responsable1, self.mag1)):
                with self.subTest(destination=destination.name, utilisateur=utilisateur.login):
                    with self.assertRaises(UserError):
                        self._saisit(
                            self._bon(magasin, self.transit, destination, utilisateur),
                            5, utilisateur)
        self._verifie_intact()

    def test_sortie_deguisee_en_inventaire(self):
        clients = self.env.ref("stock.stock_location_customers")
        with self.assertRaises(UserError):
            self._saisit(self._bon(self.mag2, self.transit, clients, self.magasinier2,
                                   is_inventory=True), 5, self.magasinier2)
        self._verifie_intact()

    def test_livraison_melangee(self):
        """Une livraison normale dont une ligne est prise au transit."""
        clients = self.env.ref("stock.stock_location_customers")
        bon = self._bon(self.mag2, self.mag2.lot_stock_id, clients, self.magasinier2)
        with self.assertRaises(UserError):
            ligne = self._comme(bon.move_line_ids, self.magasinier2)
            ligne.write({"quantity": 3})
            self._comme(self.env["stock.move.line"], self.magasinier2).create({
                "move_id": bon.move_ids.id, "picking_id": bon.id,
                "product_id": self.article.id, "quantity": 2,
                "location_id": self.transit.id, "location_dest_id": clients.id})
            bon.move_ids.picked = True
            self._comme(bon, self.magasinier2).button_validate()
        self._verifie_intact()

    def test_transit_choisi_a_lecran(self):
        self.env.invalidate_all()
        ecran = Form(self.env["stock.picking"].with_user(self.magasinier2).with_context(
            default_picking_type_id=self.mag2.out_type_id.id))
        ecran.location_id = self.transit
        with ecran.move_ids_without_package.new() as mouvement:
            mouvement.product_id = self.article
            mouvement.product_uom_qty = 5
        bon = ecran.save()
        bon.action_confirm()
        with self.assertRaises(UserError):
            self._saisit(bon, 5, self.magasinier2)
        self._verifie_intact()

    def test_reprise_par_le_magasin_qui_donne(self):
        """« Retour » sur son expédition, pendant que l'autre l'attend."""
        reprise = self._assistant_de_retour(self.expedition, self.magasinier2, 2)
        self._recoit(reprise, self.magasinier2)
        self.assertEqual(self._stocks(), (17, 3, 0))
        self.assertEqual(self.reception.move_ids.quantity, 3)
        self._sans_reliquat(self.reception, 3, self.magasinier1)
        self.assertEqual(self._stocks(), (17, 0, 3))
        self.assertFalse(self._en_cours(self.expedition))

    def test_entree_dans_le_transit_hors_transfert(self):
        """Personne n'attendrait cette marchandise."""
        clients = self.env.ref("stock.stock_location_customers")
        for utilisateur in (self.magasinier2, self.responsable2):
            with self.subTest(geste="bon", utilisateur=utilisateur.login), self._refus("transit"):
                self._saisit(self._bon(
                    self.mag2, self.mag2.lot_stock_id, self.transit, utilisateur), 5, utilisateur)
            with self.subTest(geste="ligne", utilisateur=utilisateur.login), self._refus("transit"):
                bon = self._bon(self.mag2, self.mag2.lot_stock_id, clients, utilisateur)
                self._comme(bon.move_line_ids, utilisateur).write(
                    {"location_dest_id": self.transit.id})
                self._saisit(bon, 5, utilisateur)
            # Rattaché à un autre mouvement de son propre magasin : l'utilisateur ne
            # peut pas écrire ce lien, et il ne suffirait pas.
            with self.subTest(geste="chaîne", utilisateur=utilisateur.login), \
                    self._refus("transit"):
                suite = self._bon(self.mag2, self.mag2.lot_stock_id, clients, utilisateur)
                lien = {"move_dest_ids": [Command.link(suite.move_ids.id)]}
                bon = self._bon(self.mag2, self.mag2.lot_stock_id, self.transit, utilisateur)
                with self.assertRaises(AccessError):
                    bon.move_ids.write(lien)
                bon.sudo().move_ids.write(lien)
                self._saisit(bon, 5, utilisateur)
            # Du stock, puis depuis un bon déjà validé.
            for bon in (self.env["stock.picking"], self.expedition):
                with self.subTest(geste="rebut", bon=bon.name, utilisateur=utilisateur.login), \
                        self._refus("transit"):
                    self._comme(self.env["stock.scrap"], utilisateur).create({
                        "product_id": self.article.id, "scrap_qty": 2, "picking_id": bon.id,
                        "location_id": self.mag2.lot_stock_id.id,
                        "scrap_location_id": self.transit.id}).action_validate()
        self._verifie_intact()

    def test_le_proprietaire_met_en_transit(self):
        self._saisit(self._bon(
            self.mag2, self.mag2.lot_stock_id, self.transit, self.patron), 5, self.patron)
        self.assertEqual(self._stocks(), (10, 10, 0))


@tagged("post_install", "-at_install")
class TestEmplacementsDuTransfert(QuincTransfertCommon):
    """Changer d'où vient ou où va un transfert en contournerait les règles."""

    def _gestes(self, bon, champ, emplacement):
        magasin = bon.picking_type_id.warehouse_id
        autre_bon = self.env["stock.picking"].create({
            "picking_type_id": magasin.in_type_id.id,
            "location_id": self.env.ref("stock.stock_location_suppliers").id,
            "location_dest_id": magasin.lot_stock_id.id})
        gestes = {
            "mouvement": lambda u: self._comme(bon.move_ids, u).write({champ: emplacement.id}),
            "bon": lambda u: self._comme(bon, u).write({champ: emplacement.id}),
            "mouvement du bon": lambda u: self._comme(bon, u).write({"move_ids": [
                Command.update(bon.move_ids.id, {champ: emplacement.id})]}),
        }
        if champ == "location_dest_id":
            # Odoo reprend la destination du bon, pas son origine.
            autre_bon.location_dest_id = emplacement
            gestes["autre bon"] = lambda u: self._comme(bon.move_ids, u).write(
                {"picking_id": autre_bon.id})
        return gestes

    def _verifie_refus(self, bon, champ, emplacement, utilisateurs):
        avant = (bon.move_ids.location_id, bon.move_ids.location_dest_id,
                 bon.move_ids.move_orig_ids, bon.move_ids.move_dest_ids)
        for utilisateur in utilisateurs:
            for geste, action in self._gestes(bon, champ, emplacement).items():
                # Un mouvement ne change jamais de bon, transfert ou non.
                message = "(picking_id)" if geste == "autre bon" else "transfert entre magasins"
                with self.subTest(geste=geste, champ=champ, utilisateur=utilisateur.login), \
                        self._refus(message):
                    action(utilisateur)
        self.env.invalidate_all()
        self.assertEqual(avant, (bon.move_ids.location_id, bon.move_ids.location_dest_id,
                                 bon.move_ids.move_orig_ids, bon.move_ids.move_dest_ids))

    def test_emplacements_verrouilles(self):
        expedition, reception = self._demande()
        fournisseurs = self.env.ref("stock.stock_location_suppliers")
        clients = self.env.ref("stock.stock_location_customers")
        rayon = self.env["stock.location"].create(
            {"name": "Rayon", "location_id": self.mag1.lot_stock_id.id})
        receveurs = (self.magasinier1, self.responsable1)
        donneurs = (self.magasinier2, self.responsable2)
        self._verifie_refus(expedition, "location_dest_id", clients, donneurs)
        self._verifie_refus(reception, "location_id", fournisseurs, receveurs)
        self._recoit(expedition, self.magasinier2)
        self._verifie_refus(reception, "location_id", fournisseurs, receveurs)
        self._verifie_refus(reception, "location_dest_id", rayon, receveurs)
        # La réception reste impossible à abandonner, et possible à valider.
        with self._refus("transit"):
            self._comme(reception, self.magasinier1).action_cancel()
        # Enregistrer sans rien changer reste possible.
        self._comme(reception, self.magasinier1).write({"location_id": self.transit.id})
        self._comme(reception.move_ids, self.magasinier1).write(
            {"location_id": self.transit.id})
        self._recoit(reception, self.magasinier1)
        self.assertEqual(self._stocks(), (15, 0, 5))

    def test_liens_verrouilles(self):
        """Une réception détachée de son expédition s'annulerait comme une autre."""
        polyvalent = self._cree_utilisateur(
            "m12", "quincaillerie.group_quinc_magasinier", ["MAG1", "MAG2"])
        expedition, reception = self._demande()
        self._recoit(expedition, self.magasinier2)
        for commande in (Command.clear(), Command.unlink(expedition.move_ids.id)):
            for utilisateur in (self.magasinier1, self.responsable1, polyvalent):
                with self._refus("(move_orig_ids)"):
                    self._comme(reception.move_ids, utilisateur).write(
                        {"move_orig_ids": [commande]})
        self.env.invalidate_all()
        self.assertEqual(reception.move_ids.move_orig_ids, expedition.move_ids)
        with self._refus("transit"):
            self._comme(reception, self.magasinier1).action_cancel()

    def test_reliquat_verrouille(self):
        expedition, reception = self._demande()
        self._recoit(expedition, self.magasinier2)
        self._recoit(reception, self.magasinier1, {self.article: 3})
        self._verifie_refus(
            self._en_cours(expedition), "location_id",
            self.env.ref("stock.stock_location_suppliers"),
            (self.magasinier1, self.responsable1))

    def test_le_proprietaire_les_change(self):
        _expedition, reception = self._demande()
        fournisseurs = self.env.ref("stock.stock_location_suppliers")
        self._comme(reception.move_ids, self.patron).write({"location_id": fournisseurs.id})
        self.assertEqual(reception.move_ids.location_id, fournisseurs)

    def test_reception_ordinaire_modifiable(self):
        achat = self._commande(self.fournisseur, self.mag1, [(self.article, 2, self.unite, 1000)])
        rayon = self.env["stock.location"].create(
            {"name": "Rayon", "location_id": self.mag1.lot_stock_id.id})
        self._comme(achat.picking_ids.move_ids, self.magasinier1).write(
            {"location_dest_id": rayon.id})
        self.assertEqual(achat.picking_ids.move_ids.location_dest_id, rayon)


@tagged("post_install", "-at_install")
class TestTransfertJamaisPerdu(QuincTransfertCommon):
    """Rien ne reste en transit sans que quelqu'un ait à le recevoir."""

    def test_reception_annulee_avant_lexpedition(self):
        expedition, reception = self._demande()
        self._comme(reception, self.magasinier1).action_cancel()
        self.assertEqual((expedition.state, reception.state), ("cancel", "cancel"))
        note = "".join(self._comme(expedition, self.magasinier2).message_ids.mapped("body"))
        self.assertIn(self.magasinier1.name, note)
        quant = self.env["stock.quant"].search([
            ("product_id", "=", self.article.id),
            ("location_id", "=", self.mag2.lot_stock_id.id)])
        self.assertEqual(quant.reserved_quantity, 0)
        self.assertEqual(self._stocks(), (20, 0, 0))

    def test_expedition_annulee_seulement_par_qui_recoit(self):
        """Le passage en superutilisateur ne s'ouvre pas à un autre."""
        expedition, reception = self._demande()
        for utilisateur in (self.magasinier2, self.vendeur1):
            with self.assertRaises(AccessError):
                self._comme(reception, utilisateur).action_cancel()
            with self.assertRaises(AccessError):
                self._comme(reception.move_ids, utilisateur)._action_cancel()
        self.assertEqual((expedition.state, reception.state), ("assigned", "waiting"))

    def test_reception_annulee_apres_lexpedition(self):
        expedition, reception = self._demande()
        self._recoit(expedition, self.magasinier2)
        with self._refus("transit"):
            self._comme(reception, self.magasinier1).action_cancel()
        self.assertEqual(reception.state, "assigned")
        reprise = self._assistant_de_retour(expedition, self.magasinier2, 5)
        with self._refus("transit"):
            self._comme(reception, self.magasinier1).action_cancel()
        self._recoit(reprise, self.magasinier2)
        self._comme(reception, self.magasinier1).action_cancel()
        self.assertEqual(reception.state, "cancel")
        self.assertEqual(self._stocks(), (20, 0, 0))

    def test_reliquat_de_reception_obligatoire(self):
        expedition, reception = self._demande()
        self._recoit(expedition, self.magasinier2)
        with self._refus("transit"):
            self._sans_reliquat(reception, 3, self.magasinier1)
        # Baisser la demande n'y change rien.
        with self._refus("transit"):
            self._comme(reception.move_ids, self.magasinier1).product_uom_qty = 3
            self._saisit(reception, 3, self.magasinier1)
        self.assertEqual(self._stocks(), (15, 5, 0))
        self._recoit(reception, self.magasinier1, {self.article: 3})
        self.assertEqual(self._stocks(), (15, 2, 3))
        self._recoit(self._en_cours(expedition), self.magasinier1)
        self.assertEqual(self._stocks(), (15, 0, 5))

    def test_reception_close_avant_le_reste_de_lexpedition(self):
        """3 sur 5 expédiés, le reste à venir : MAG1 n'en veut plus."""
        expedition, reception = self._demande()
        self._recoit(expedition, self.magasinier2, {self.article: 3})
        reste = self._en_cours(expedition) - reception
        self.assertEqual(reste.picking_type_id, self.mag2.out_type_id)
        self._sans_reliquat(reception, 3, self.magasinier1)
        self.assertEqual(reste.state, "cancel")
        self.assertIn(self.magasinier1.name, "".join(reste.message_ids.mapped("body")))
        self.assertEqual(self._stocks(), (17, 0, 3))
        self.assertFalse(self._en_cours(expedition))

    def test_reste_de_lexpedition_annule(self):
        """MAG1 a déjà reçu ce qui est parti ; MAG2 annule le reste."""
        expedition, reception = self._demande()
        self._recoit(expedition, self.magasinier2, {self.article: 3})
        self._recoit(reception, self.magasinier1, {self.article: 3})
        envoi = self._en_cours(expedition).filtered(
            lambda t: t.picking_type_id == self.mag2.out_type_id)
        self._comme(envoi, self.magasinier2).action_cancel()
        self.assertFalse(self._en_cours(expedition))
        self.assertEqual(self._stocks(), (17, 0, 3))

    def test_expedition_superieure_a_la_demande(self):
        expedition, reception = self._demande()
        self._saisit(expedition, 7, self.magasinier2)
        self.assertEqual(self._stocks(), (13, 7, 0))
        self.assertEqual(reception.move_ids.quantity, 7)
        self._recoit(reception, self.magasinier1)
        self.assertEqual(self._stocks(), (13, 0, 7))

    def test_plusieurs_articles(self):
        """Un article envoyé, l'autre refusé : seul le second est annulé."""
        autre = self._cree_article("Écrou test")
        self.env["stock.quant"]._update_available_quantity(autre, self.mag2.lot_stock_id, 9)
        demande = self.env["quinc.transfert.demande"].with_user(self.magasinier1).create({
            "warehouse_dest_id": self.mag1.id, "warehouse_src_id": self.mag2.id,
            "line_ids": [Command.create({"product_id": a.id, "quantity": 5})
                         for a in (self.article, autre)]})
        reception = self.env["stock.picking"].browse(demande.action_demander()["res_id"])
        expedition = self._en_cours(reception) - reception
        envoye = expedition.move_ids.filtered(lambda m: m.product_id == self.article)
        refuse = expedition.move_ids - envoye
        self._comme(refuse, self.magasinier2).quantity = 0
        self._comme(envoye, self.magasinier2).picked = True
        self._comme(expedition, self.magasinier2).with_context(
            skip_backorder=True, picking_ids_not_to_backorder=expedition.ids).button_validate()
        etats = {m.product_id: m.state for m in reception.move_ids}
        self.assertEqual(etats, {self.article: "assigned", autre: "cancel"})
        self._recoit_attendu(reception)
        self.assertEqual(self._stocks(), (15, 0, 5))
        self.assertEqual(self._stocks(autre), (9, 0, 0))

    def _recoit_attendu(self, reception):
        self._comme(reception.move_ids.filtered(lambda m: m.state == "assigned"),
                    self.magasinier1).picked = True
        self._comme(reception, self.magasinier1).with_context(
            skip_backorder=True).button_validate()
        self.assertEqual(reception.state, "done")

    def test_retour_en_route_ne_bloque_pas_le_reste(self):
        """Ce que MAG1 a renvoyé n'est pas attendu par MAG1."""
        expedition, reception = self._demande()
        self._recoit(expedition, self.magasinier2, {self.article: 3})
        self._recoit(reception, self.magasinier1, {self.article: 3})
        self._recoit(self._assistant_de_retour(reception, self.magasinier1, 1),
                     self.magasinier1)
        self.assertEqual(self._stocks(), (17, 1, 2))
        arrivee = self._en_cours(expedition).filtered(
            lambda t: t.picking_type_id == self.mag1.in_type_id)
        self.assertEqual(arrivee.move_ids.product_uom_qty, 2)
        self._comme(arrivee, self.magasinier1).action_cancel()
        self.assertFalse(self._en_cours(expedition))
        self._recoit(self._assistant_de_retour(expedition, self.magasinier2, 1),
                     self.magasinier2)
        self.assertEqual(self._stocks(), (18, 0, 2))


@tagged("post_install", "-at_install")
class TestMouvementValide(QuincTransfertCommon):
    """Seul le propriétaire corrige un mouvement déjà validé."""

    def _gestes(self, bon):
        mouvement, ligne = bon.move_ids, bon.move_line_ids
        Ligne = self.env["stock.move.line"]
        nouvelle = {
            "picking_id": bon.id, "product_id": mouvement.product_id.id, "quantity": 4,
            "location_id": bon.location_id.id, "location_dest_id": bon.location_dest_id.id}
        autre = self.env["stock.location"].create(
            {"name": "Rayon", "location_id": bon.picking_type_id.warehouse_id.lot_stock_id.id})
        return {
            "quantité du mouvement": lambda u: self._comme(mouvement, u).write({"quantity": 6}),
            "mouvement à zéro": lambda u: self._comme(mouvement, u).write({"quantity": 0}),
            "quantité de la ligne": lambda u: self._comme(ligne, u).write({"quantity": 6}),
            "ligne du mouvement": lambda u: self._comme(mouvement, u).write(
                {"move_line_ids": [Command.update(ligne.id, {"quantity": 6})]}),
            "ligne ajoutée au mouvement": lambda u: self._comme(Ligne, u).create(
                {**nouvelle, "move_id": mouvement.id}),
            "ligne ajoutée au bon": lambda u: self._comme(Ligne, u).create(nouvelle),
            "ligne supprimée": lambda u: self._comme(ligne, u).unlink(),
            "unité de la ligne": lambda u: self._comme(ligne, u).write(
                {"product_uom_id": self.env.ref("uom.product_uom_dozen").id}),
            "emplacement de la ligne": lambda u: self._comme(ligne, u).write(
                {"location_dest_id": autre.id}),
            "état du mouvement": lambda u: self._comme(mouvement, u).write({"state": "draft"}),
            "état de la ligne": lambda u: self._comme(ligne, u).write({"state": "assigned"}),
        }

    def _verifie_refus(self, bon, utilisateurs):
        avant = self._stocks()
        for utilisateur in utilisateurs:
            for geste, action in self._gestes(bon).items():
                with self.subTest(geste=geste, utilisateur=utilisateur.login, bon=bon.name), \
                        self._refus("Seul le propriétaire"):
                    action(utilisateur)
        self.assertEqual(self._stocks(), avant)

    def test_reception_et_expedition_d_un_transfert(self):
        expedition, reception = self._demande(2)
        self._recoit(expedition, self.magasinier2)
        self._recoit(reception, self.magasinier1)
        self._verifie_refus(reception, (self.magasinier1, self.responsable1))
        self._verifie_refus(expedition, (self.magasinier2, self.responsable2))
        self.assertEqual(self._stocks(), (18, 0, 2))

    def test_reception_ordinaire(self):
        achat = self._commande(self.fournisseur, self.mag1, [(self.article, 2, self.unite, 1000)])
        reception = self._recoit(achat.picking_ids, self.magasinier1).sudo()
        self._verifie_refus(reception, (self.magasinier1, self.responsable1))
        self.assertEqual(achat.order_line.qty_received, 2)

    def test_livraison_ordinaire(self):
        """Corrigée puis rendue pour plus que livré, elle fausserait le coût."""
        clients = self.env.ref("stock.stock_location_customers")
        livraison = self._comme(self.env["stock.picking"], self.magasinier2).create({
            "picking_type_id": self.mag2.out_type_id.id,
            "location_id": self.mag2.lot_stock_id.id, "location_dest_id": clients.id,
            "move_ids": [Command.create({
                "name": "Livraison", "product_id": self.article.id, "product_uom_qty": 2,
                "location_id": self.mag2.lot_stock_id.id, "location_dest_id": clients.id})]})
        livraison.action_confirm()
        self._recoit(livraison, self.magasinier2)
        self._verifie_refus(livraison.sudo(), (self.magasinier2, self.responsable2))

    def test_a_lecran(self):
        _expedition, reception = self._demande(2)
        self._recoit(_expedition, self.magasinier2)
        self._recoit(reception, self.magasinier1)
        # Le bouton « Déverrouiller » est offert à tous.
        self._comme(reception, self.magasinier1).action_toggle_is_locked()
        self.env.invalidate_all()
        with self._refus("Seul le propriétaire"):
            with Form(reception.with_user(self.magasinier1)) as ecran:
                with ecran.move_ids_without_package.edit(0) as mouvement:
                    mouvement.quantity = 6
        self.assertEqual(self._stocks(), (18, 0, 2))

    def test_etat_fait_non_imitable(self):
        """Déclarer « fait » sans valider, ou imiter la marque de la validation."""
        expedition, _reception = self._demande(2)
        mouvement, ligne = expedition.move_ids, expedition.move_line_ids
        marque = {"quinc_flux_validation": "-".join(["flux", "validation"])}
        valeurs = {
            "move_id": mouvement.id, "picking_id": expedition.id, "state": "done",
            "product_id": self.article.id, "quantity": 3,
            "location_id": expedition.location_id.id,
            "location_dest_id": expedition.location_dest_id.id}
        for contexte in ({}, marque):
            with self._refus("Seul le propriétaire"):
                self._comme(mouvement, self.magasinier2).with_context(
                    **contexte).write({"state": "done"})
            with self._refus("Seul le propriétaire"):
                self._comme(ligne, self.magasinier2).with_context(
                    **contexte).write({"state": "done"})
            with self._refus("Seul le propriétaire"):
                self._comme(self.env["stock.move.line"], self.magasinier2).with_context(
                    **contexte).create(valeurs)
        self.assertEqual(self._stocks(), (20, 0, 0))

    def test_le_proprietaire_corrige(self):
        expedition, reception = self._demande(2)
        self._recoit(expedition, self.magasinier2)
        self._recoit(reception, self.magasinier1)
        self._comme(expedition.move_ids, self.patron).quantity = 3
        self._comme(reception.move_line_ids, self.patron).quantity = 3
        self.assertEqual(self._stocks(), (17, 0, 3))
        achat = self._commande(self.fournisseur, self.mag1, [(self.article, 2, self.unite, 1000)])
        self._recoit(achat.picking_ids, self.magasinier1)
        self._comme(achat.picking_ids.move_ids, self.patron).quantity = 4
        self.assertEqual(self._stocks(), (17, 0, 7))

    def test_mise_au_rebut(self):
        """Depuis le stock, puis depuis un bon déjà validé : dans ce cas, Odoo crée
        d'emblée un mouvement fait."""
        expedition, reception = self._demande(5)
        self._recoit(expedition, self.magasinier2)
        self._recoit(reception, self.magasinier1)
        for utilisateur, bon in ((self.magasinier1, False), (self.responsable1, False),
                                 (self.magasinier1, reception), (self.responsable1, reception)):
            avant = self._stocks()[2]
            rebut = self._comme(self.env["stock.scrap"], utilisateur).create({
                "product_id": self.article.id, "scrap_qty": 1,
                "location_id": self.mag1.lot_stock_id.id,
                "picking_id": bon and bon.id})
            rebut.action_validate()
            self.assertEqual(rebut.state, "done")
            self.assertEqual(self._stocks()[2], avant - 1)

    def test_rebut_du_transit_refuse(self):
        """Depuis un bon déjà validé, il échapperait au contrôle de la validation."""
        expedition, _reception = self._demande(5)
        self._recoit(expedition, self.magasinier2)
        for utilisateur in (self.magasinier2, self.responsable2):
            with self.assertRaises(AccessError):
                self._comme(self.env["stock.scrap"], utilisateur).create({
                    "product_id": self.article.id, "scrap_qty": 5,
                    "location_id": self.transit.id, "picking_id": expedition.id})
        self.assertEqual(self._stocks(), (15, 5, 0))
