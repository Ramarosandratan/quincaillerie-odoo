from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from odoo.addons.quincaillerie.tests.test_achats import MOTS_DE_PRIX
from odoo.addons.quincaillerie.tests.test_inventaire import A_VALIDER, QuincInventaireCommon

ASSISTANTS = (
    "wiz.stock.barcodes.read.picking", "wiz.stock.barcodes.read.todo",
    "wiz.stock.barcodes.read.inventory", "wiz.stock.barcodes.product.info",
    "wiz.stock.barcodes.product.info.location", "wiz.stock.barcodes.new.lot",
    "wiz.stock.barcodes.new.packaging")


@tagged("post_install", "-at_install")
class TestScan(QuincInventaireCommon):
    """Les écrans de scan de l'OCA, joués comme le fait le navigateur."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.article.barcode = "SCAN-BOULON"
        cls.vis = cls._cree_article("Vis test", barcode="SCAN-VIS")
        cls.clients = cls.env.ref("stock.stock_location_customers")

    # --- Gestes ---

    def _scanner(self, bon, utilisateur):
        """Le bouton « Scanner » d'un bon."""
        action = self._comme(bon, utilisateur).action_barcode_scan()
        self.assertEqual(action["res_model"], "wiz.stock.barcodes.read.picking")
        return self.env[action["res_model"]].with_user(utilisateur).browse(action["res_id"])

    def _lit(self, ecran, code, fois=1):
        """Une douchette envoie le code, puis l'écran le traite."""
        for _i in range(fois):
            ecran = self._comme(ecran, ecran.env.user)
            ecran.on_barcode_scanned(code)
            ecran.dummy_on_barcode_scanned()
        self.env.flush_all()
        return ecran

    def _valide(self, ecran):
        """« Valider » ; renvoie la confirmation du reliquat, si Odoo la demande."""
        action = self._comme(ecran, ecran.env.user).action_validate_picking()
        if action.get("res_model") != "stock.backorder.confirmation":
            return None
        return self.env[action["res_model"]].with_user(ecran.env.user).with_context(
            action["context"]).create({})

    def _reception(self, magasin=None, lignes=None):
        return self._commande(self.fournisseur, magasin or self.mag1, lignes or [
            (self.article, 3, self.unite, 1500), (self.vis, 2, self.unite, 700)]).picking_ids

    def _sortie(self, magasin, utilisateur, quantite=3):
        bon = self._comme(self.env["stock.picking"], utilisateur).create({
            "picking_type_id": magasin.out_type_id.id,
            "location_id": magasin.lot_stock_id.id, "location_dest_id": self.clients.id,
            "move_ids": [Command.create({
                "name": "Sortie", "product_id": self.article.id, "product_uom_qty": quantite,
                "location_id": magasin.lot_stock_id.id,
                "location_dest_id": self.clients.id})]})
        bon.action_confirm()
        bon.action_assign()
        return bon

    def _comptage(self, utilisateur):
        """L'entrée « Inventaire » du menu de scan."""
        action = self._comme(
            self.env.ref("stock_barcodes.stock_barcodes_action_inventory"),
            utilisateur).open_action()
        return self.env[action["res_model"]].with_user(utilisateur).browse(action["res_id"])

    # --- Le parcours ---

    def test_modules_installes(self):
        noms = ["stock_barcodes", "stock_move_line_qty_picked", "web_widget_numeric_step",
                "quincaillerie_scan"]
        modules = self.env["ir.module.module"].search([("name", "in", noms)])
        self.assertEqual(
            {m.name: m.state for m in modules}, dict.fromkeys(noms, "installed"))
        self.assertEqual(set(modules.mapped("license")), {"AGPL-3"})
        # Le module principal reste installable sans eux.
        principal = self.env["ir.module.module"].search([("name", "=", "quincaillerie")])
        self.assertFalse(set(principal.dependencies_id.mapped("name")) & set(noms))

    def test_reception_par_scan(self):
        for utilisateur in (self.magasinier1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                avant = self._stock(self.article, self.mag1), self._stock(self.vis, self.mag1)
                reception = self._reception()
                ecran = self._scanner(reception, utilisateur)
                self._lit(ecran, self.vis.barcode, 2)
                self._lit(ecran, self.article.barcode, 3)
                self.assertFalse(ecran.pending_move_ids)
                self.assertIsNone(self._valide(ecran))
                self.assertEqual(reception.state, "done")
                self.assertFalse(reception.move_line_ids.result_package_id)
                self.env.invalidate_all()
                self.assertEqual(
                    (self._stock(self.article, self.mag1), self._stock(self.vis, self.mag1)),
                    (avant[0] + 3, avant[1] + 2))

    def test_reception_partielle_par_scan(self):
        reception = self._reception()
        ecran = self._scanner(reception, self.magasinier1)
        self._lit(ecran, self.article.barcode, 2)
        self._valide(ecran).process()
        self.assertEqual(reception.state, "done")
        self.env.invalidate_all()
        self.assertEqual(self._stock(self.article, self.mag1), 12)
        self.assertEqual(self._stock(self.vis, self.mag1), 0)
        reliquat = reception.backorder_ids
        self.assertEqual(
            {m.product_id: m.product_uom_qty for m in reliquat.move_ids},
            {self.article: 1, self.vis: 2})
        # Le coût ne compte que les 2 reçus.
        couches = reception.move_ids.stock_valuation_layer_ids
        self.assertEqual((sum(couches.mapped("quantity")), sum(couches.mapped("value"))), (2, 3000))

    def test_reste_au_rouleau_recu_au_metre(self):
        """Le bouton « + reste » évite de lire 200 fois un code."""
        rouleau = self.env.ref("quincaillerie.uom_rouleau_100m")
        cable = self._cree_article(
            "Câble test", barcode="SCAN-CABLE",
            uom_id=self.env.ref("uom.product_uom_meter").id, uom_po_id=rouleau.id)
        reception = self._reception(lignes=[(cable, 2, rouleau, 50000)])
        ecran = self._scanner(reception, self.magasinier1)
        self._comme(ecran.pending_move_ids, self.magasinier1).operation_quantities()
        self._valide(ecran)
        self.assertEqual(reception.state, "done")
        self.env.invalidate_all()
        self.assertEqual(self._stock(cable, self.mag1), 200)
        self.assertAlmostEqual(cable.standard_price, 500)

    def test_quantite_tapee_au_crayon(self):
        reception = self._reception()
        ecran = self._scanner(reception, self.magasinier1)
        ligne = self._comme(ecran.pending_move_ids, self.magasinier1).filtered(
            lambda t: t.product_id == self.article)
        ligne.with_context(wiz_barcode_id=ecran.id).action_barcode_inventory_quant_edit()
        self.assertTrue(ecran.manual_entry)
        self.assertEqual(ecran.product_id, self.article)
        ecran.product_qty = 2
        self._comme(ecran, self.magasinier1).action_confirm()
        lignes = reception.move_line_ids.filtered(lambda l: l.product_id == self.article)
        self.assertEqual(sum(lignes.mapped("qty_picked")), 2)

    def test_annuler_ce_qui_a_ete_lu(self):
        reception = self._reception()
        ecran = self._scanner(reception, self.magasinier1)
        self._lit(ecran, self.article.barcode, 2)
        lignes = reception.move_line_ids.filtered(lambda l: l.product_id == self.article)
        self.assertEqual(sum(lignes.mapped("qty_picked")), 2)
        self._comme(ecran.todo_line_ids.filtered(
            lambda t: t.product_id == self.article), self.magasinier1).action_reset_lines()
        self.assertEqual(sum(lignes.mapped("qty_picked")), 0)

    def test_corbeille_des_operations_detaillees(self):
        """Un article entièrement lu quitte la liste à faire : cette corbeille est alors
        le seul moyen de corriger une lecture en trop."""
        for utilisateur in (self.magasinier1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                reception = self._reception()
                mouvement = reception.move_ids.filtered(lambda m: m.product_id == self.article)
                ecran = self._scanner(reception, utilisateur)
                self._lit(ecran, self.article.barcode, 3)
                self.assertNotIn(self.article, ecran.pending_move_ids.product_id)
                self._comme(mouvement.move_line_ids, utilisateur).with_context(
                    wiz_barcode_id=ecran.id).action_barcode_detailed_operation_unlink()
                self.env.flush_all()
                self.env.invalidate_all()
                self.assertEqual(sum(mouvement.move_line_ids.mapped("qty_picked")), 0)
                self.assertIn(self.article, ecran.pending_move_ids.product_id)
                self.assertEqual((mouvement.product_uom_qty, mouvement.state), (3, "assigned"))
                # La lecture reprend, et la réception ne compte que la dernière.
                self._lit(ecran, self.article.barcode, 2)
                self._valide(ecran).process()
                self.assertEqual(mouvement.quantity, 2)

    def test_corbeille_refusee_sur_l_autre_magasin(self):
        reception = self._reception(self.mag2)
        lignes = reception.move_line_ids
        for utilisateur in (self.magasinier1, self.responsable1, self.vendeur1):
            with self.subTest(utilisateur=utilisateur.login), self.assertRaises(AccessError):
                self._comme(lignes, utilisateur).action_barcode_detailed_operation_unlink()
        self.assertEqual(reception.move_line_ids, lignes)

    def test_quantite_en_trop_a_confirmer(self):
        reception = self._reception()
        ecran = self._scanner(reception, self.magasinier1)
        self._lit(ecran, self.vis.barcode, 3)
        lignes = reception.move_line_ids.filtered(lambda l: l.product_id == self.vis)
        self.assertEqual(sum(lignes.mapped("qty_picked")), 2)
        self.assertTrue(ecran.visible_force_done)
        self._comme(ecran, self.magasinier1).action_force_done()
        lignes = reception.move_line_ids.filtered(lambda l: l.product_id == self.vis)
        self.assertEqual(sum(lignes.mapped("qty_picked")), 3)

    def test_article_non_attendu_refuse(self):
        autre = self._cree_article("Autre test", barcode="SCAN-AUTRE")
        reception = self._reception()
        ecran = self._scanner(reception, self.magasinier1)
        self._lit(ecran, autre.barcode)
        self.assertEqual(ecran.message_type, "not_found")
        self.assertNotIn(autre, reception.move_line_ids.product_id)

    def test_messages_du_scan_en_francais(self):
        self.magasinier1.lang = "fr_FR"
        autre = self._cree_article("Autre test", barcode="SCAN-AUTRE")
        for code, fois, message in (
                (autre.barcode, 1, "Article non prévu sur ce bon"),
                (self.vis.barcode, 3, "Quantité lue supérieure à la quantité attendue")):
            with self.subTest(code=code):
                ecran = self._lit(self._scanner(self._reception(), self.magasinier1), code, fois)
                self.assertIn(message, ecran.message)

    def test_expedition_par_scan(self):
        bon = self._sortie(self.mag1, self.magasinier1)
        ecran = self._scanner(bon, self.magasinier1)
        self._lit(ecran, self.article.barcode, 3)
        self._valide(ecran)
        self.assertEqual(bon.state, "done")
        self.env.invalidate_all()
        self.assertEqual(self._stock(self.article, self.mag1), 7)

    def test_preparation_au_scan(self):
        """Une commande de trois articles, livrée en deux fois."""
        clou = self._cree_article("Clou test", barcode="SCAN-CLOU")
        self._stocke(self.mag1, 10, self.vis)
        self._stocke(self.mag1, 10, clou)
        client = self.env["res.partner"].create(
            {"name": "Client", "is_company": True, "credit_limit": 1e9})
        commande = self._comme(self.env["sale.order"], self.vendeur1).create({
            "partner_id": client.id, "order_line": [Command.create(
                {"product_id": article.id, "product_uom_qty": quantite})
                for article, quantite in ((self.article, 3), (self.vis, 2), (clou, 4))]})
        commande.action_confirm()
        commande = commande.with_env(self.env)
        bon = commande.picking_ids
        self.assertEqual(len(bon.move_ids), 3)

        def livre():
            self.env.invalidate_all()
            return {ligne.product_id: ligne.qty_delivered for ligne in commande.order_line}

        ecran = self._scanner(bon, self.magasinier1)
        self._lit(ecran, self.article.barcode, 3)
        self._lit(ecran, self.vis.barcode, 2)
        self._lit(ecran, clou.barcode, 1)
        self.assertEqual(
            {m.product_id: sum(m.move_line_ids.mapped("qty_picked")) for m in bon.move_ids},
            {self.article: 3, self.vis: 2, clou: 1})
        self.assertEqual(ecran.pending_move_ids.product_id, clou)
        confirmation = self._valide(ecran)
        self.assertTrue(confirmation)
        confirmation.process()
        self.assertEqual(bon.state, "done")
        self.assertEqual(livre(), {self.article: 3, self.vis: 2, clou: 1})
        reliquat = bon.backorder_ids
        self.assertEqual((reliquat.move_ids.product_id, reliquat.move_ids.product_uom_qty),
                         (clou, 3))
        ecran = self._scanner(reliquat, self.magasinier1)
        self._lit(ecran, clou.barcode, 3)
        self.assertIsNone(self._valide(ecran))
        self.assertEqual(reliquat.state, "done")
        self.assertEqual(livre(), {self.article: 3, self.vis: 2, clou: 4})

    def test_transfert_entre_magasins_par_scan(self):
        expedition, reception = self._transfert(
            self.mag2, self.mag1, self.article, 4, self.magasinier1)
        # Rien n'est encore parti : la réception ne se valide pas.
        ecran = self._scanner(reception, self.magasinier1)
        with self.assertRaises(UserError):
            self._lit(ecran, self.article.barcode, 1)
            ecran.action_force_done()
            self._valide(ecran)
        self.assertNotEqual(reception.state, "done")
        ecran = self._scanner(expedition, self.magasinier2)
        self._lit(ecran, self.article.barcode, 4)
        self._valide(ecran)
        self.assertEqual(expedition.state, "done")
        ecran = self._scanner(reception, self.magasinier1)
        self._lit(ecran, self.article.barcode, 4)
        self._valide(ecran)
        self.assertEqual(reception.state, "done")
        self.env.invalidate_all()
        self.assertEqual(
            (self._stock(self.article, self.mag1), self._stock(self.article, self.mag2)), (14, 6))

    # --- L'autre magasin ---

    def test_scan_refuse_sur_l_autre_magasin(self):
        reception = self._reception(self.mag2)
        for utilisateur in (self.magasinier1, self.responsable1):
            Lecture = self._comme(self.env["wiz.stock.barcodes.read.picking"], utilisateur)
            A_faire = self.env["wiz.stock.barcodes.read.todo"].with_user(utilisateur)
            options = self.env.ref("stock_barcodes.stock_barcodes_option_group_operation")
            champs = ["picking_state", "partner_id", "partner_name", "picking_location_id",
                      "picking_location_dest_id", "company_id", "picking_note",
                      "total_product_uom_qty"]
            gestes = {
                "ouvrir": lambda: self._scanner(reception, utilisateur),
                "assistant": lambda: Lecture.create({
                    "picking_id": reception.id, "option_group_id": options.id,
                }).fill_pending_moves(),
                "valider": lambda: Lecture.create(
                    {"picking_id": reception.id}).action_validate_picking(),
                "quantités à faire": lambda: A_faire.create({
                    "uom_id": self.unite.id, "line_ids": [Command.set(
                        reception.move_line_ids.ids)]}).read(["product_qty_reserved"]),
                "demande à faire": lambda: A_faire.create({
                    "uom_id": self.unite.id, "stock_move_ids": [Command.set(
                        reception.move_ids.ids)]}).read(["product_uom_qty"]),
                "remplir": lambda: A_faire.create({
                    "uom_id": self.unite.id, "line_ids": [Command.set(
                        reception.move_line_ids.ids)]}).operation_quantities(),
                "à l'écran": lambda: Lecture.onchange(
                    {"picking_id": reception.id}, ["picking_id"],
                    {"picking_state": {}, "partner_name": {}}),
            }
            for champ in champs:
                gestes[f"lire {champ}"] = lambda champ=champ: Lecture.create(
                    {"picking_id": reception.id}).read([champ])
            for geste, action in gestes.items():
                with self.subTest(geste=geste, utilisateur=utilisateur.login), \
                        self.assertRaises(AccessError):
                    action()
                    self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual(reception.state, "assigned")
        self.assertFalse(any(reception.move_line_ids.mapped("qty_picked")))

    def test_ranger_dans_l_autre_magasin_refuse(self):
        reception = self._reception()
        ecran = self._scanner(reception, self.magasinier1)
        ecran.location_dest_id = self.mag2.lot_stock_id
        with self.assertRaises(AccessError):
            self._lit(ecran, self.article.barcode)

    # --- Inventaire ---

    def test_inventaire_par_scan_respecte_la_validation(self):
        ecran = self._comptage(self.magasinier1)
        self.assertEqual(ecran.location_id, self.mag1.lot_stock_id)
        self._lit(ecran, self.article.barcode, 8)
        self.assertEqual(self.quant1.inventory_quantity, 8)
        self.assertEqual(self.quant1.user_id, self.magasinier1)
        self.assertEqual(self.quant1.quantity, 10)
        # Les deux boutons de l'écran, puis l'appel direct.
        action = self._comme(ecran, self.magasinier1).apply_inventory()
        self.assertEqual(action["context"]["default_quant_ids"], self.quant1.ids)
        chemins = {
            "Appliquer": lambda: self._comme(
                self.env[action["res_model"]], self.magasinier1).with_context(
                    **action["context"]).create({}).action_apply(),
            "directement": lambda: self._comme(self.quant1, self.magasinier1).with_context(
                barcode_apply_inventory=True, inventory_mode=True).action_apply_inventory(),
        }
        for chemin, geste in chemins.items():
            with self.subTest(chemin=chemin):
                with self.assertRaises(UserError) as refus:
                    geste()
                self.assertIn(A_VALIDER, str(refus.exception))
        self.assertEqual(self.quant1.quantity, 10)
        # Le responsable valide depuis l'écran « Inventaire ».
        self._applique(self.quant1, self.responsable1)
        self.assertEqual(self.quant1.quantity, 8)

    def test_inventaire_par_scan_dans_son_magasin(self):
        self.assertEqual(
            self._comptage(self.magasinier2).location_id, self.mag2.lot_stock_id)
        ecran = self._comptage(self.magasinier1)
        ecran.location_id = self.mag2.lot_stock_id
        with self.assertRaises(AccessError):
            self._lit(ecran, self.article.barcode)
        self.assertFalse(self.quant2.inventory_quantity_set)

    def test_boutons_de_comptage(self):
        """« +1 », « -1 » et le déplacement d'un stock vers un autre propriétaire."""
        for utilisateur in (self.magasinier1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                with self.assertRaises(AccessError):
                    self._comme(self.quant2, utilisateur).operation_quantities()
                with self.assertRaises(AccessError):
                    self._comme(self.quant1, utilisateur).with_context(
                        allow_edit_owner=True).write({"owner_id": self.fournisseur.id})
                self._comme(self.quant1, utilisateur).operation_quantities()
                self.assertEqual(self.quant1.user_id, utilisateur)
                self.assertEqual(self.quant1.quantity, 10)

    # --- Ce qu'un écran de scan n'ouvre pas ---

    def test_scan_sans_voir_les_prix(self):
        reception = self._reception()
        ecran = self._scanner(reception, self.magasinier1)
        self._lit(ecran, self.article.barcode)
        info = self._comme(ecran, self.magasinier1)
        info.product_id = self.article
        action = info.action_open_product_info()
        assistants = {
            ecran, ecran.todo_line_ids,
            self.env[action["res_model"]].with_user(self.magasinier1).browse(action["res_id"]),
            self._comptage(self.magasinier1)}
        for assistant in assistants:
            assistant = self._comme(assistant, self.magasinier1)
            with self.subTest(modele=assistant._name):
                valeurs = assistant.read()
                self.assertTrue(valeurs)
                for nom in valeurs[0]:
                    self.assertFalse([m for m in MOTS_DE_PRIX if m in nom], nom)
                arch = etree.fromstring(assistant.get_view(view_type="form")["arch"])
                for champ in arch.iter("field"):
                    nom = champ.get("name")
                    self.assertFalse([m for m in MOTS_DE_PRIX if m in nom], nom)
        for champ in ("price_unit", "purchase_line_id"):
            with self.subTest(champ=champ), self.assertRaises(AccessError):
                valeur = self._comme(
                    reception.move_ids[:1], self.magasinier1).read([champ])[0][champ]
                # La ligne d'achat n'est pas masquée, mais elle n'est pas lisible.
                self.env["purchase.order.line"].with_user(self.magasinier1).browse(
                    valeur[0]).read(["price_unit"])

    def test_vendeur_n_a_rien(self):
        for modele in ASSISTANTS:
            for droit in ("read", "write", "create", "unlink"):
                with self.subTest(modele=modele, droit=droit):
                    self.assertFalse(
                        self.env[modele].with_user(self.vendeur1).has_access(droit))
        menus = self.env["ir.ui.menu"]
        scanner = self.env.ref("quincaillerie_scan.menu_quinc_scan")
        self.assertEqual(scanner.parent_id, self.env.ref("quincaillerie.menu_quinc_stock_racine"))
        self.assertNotIn(scanner.id, menus.with_user(self.vendeur1)._visible_menu_ids())
        # L'écran de scan masque le menu : l'application ne doit pas s'ouvrir dessus.
        entrees = menus.with_context(**{"ir.ui.menu.full_list": True}).search(
            [("parent_id", "=", scanner.parent_id.id)])
        self.assertGreater(len(entrees), 1)
        self.assertEqual(entrees[-1], scanner)
        for utilisateur in (self.magasinier1, self.responsable1, self.patron):
            self.assertIn(scanner.id, menus.with_user(utilisateur)._visible_menu_ids())
        for vue in ("form", "kanban"):
            for utilisateur, visible in ((self.vendeur1, False), (self.magasinier1, True)):
                with self.subTest(vue=vue, utilisateur=utilisateur.login):
                    arch = self.env["stock.picking"].with_user(utilisateur).get_view(
                        view_type=vue)["arch"]
                    self.assertEqual('name="action_barcode_scan"' in arch, visible)
        # Les cartes propres aux listes « à faire » gardent le bouton de scan.
        for xmlid in ("action_quinc_receptions", "action_quinc_expeditions"):
            vues = {mode: ident for ident, mode in
                    self.env.ref(f"quincaillerie.{xmlid}").views}
            arch = self.env["stock.picking"].with_user(self.magasinier1).get_view(
                vues["kanban"], "kanban")["arch"]
            self.assertIn('name="action_barcode_scan"', arch, xmlid)

    def test_options_de_scan_reservees_a_l_administrateur(self):
        """`group_key_for_todo_records` est du code Python exécuté avec les droits de
        qui scanne : l'écrire reviendrait à agir à sa place."""
        groupe = self.env.ref("stock_barcodes.stock_barcodes_option_group_operation")
        for utilisateur in (self.vendeur1, self.magasinier1, self.responsable1, self.patron):
            for enregistrement in (groupe, groupe.option_ids[:1]):
                for droit in ("write", "create", "unlink"):
                    with self.subTest(
                            modele=enregistrement._name, droit=droit, qui=utilisateur.login):
                        self.assertFalse(
                            enregistrement.with_user(utilisateur).has_access(droit))

    def test_ecran_de_scan_personnel(self):
        """Odoo 18 ne réserve pas un assistant à qui l'a ouvert."""
        ecran = self._scanner(self._reception(), self.patron)
        comptage = self._comptage(self.patron)
        for enregistrement in (ecran, ecran.todo_line_ids[:1], comptage):
            for droit in ("read", "write", "unlink"):
                with self.subTest(modele=enregistrement._name, droit=droit), \
                        self.assertRaises(AccessError):
                    self._comme(enregistrement, self.magasinier1).check_access(droit)

    def test_champs_techniques_refuses_par_l_ecran(self):
        """Tout champ d'un assistant s'écrit par RPC, même masqué à l'écran."""
        lot = self.env["stock.lot"].create({
            "name": "L1", "product_id": self.article.id, "company_id": self.company.id})
        colis = self.env["stock.quant.package"].create({"name": "C1"})
        for utilisateur in (self.magasinier1, self.responsable1):
            for champ, valeur in {
                    "owner_id": self.fournisseur.id, "lot_id": lot.id, "lot_name": "L1",
                    "package_id": colis.id, "result_package_id": colis.id}.items():
                reception = self._reception()
                ecran = self._scanner(reception, utilisateur)
                with self.subTest(champ=champ, utilisateur=utilisateur.login):
                    ecran.write({
                        "product_id": self.article.id, "product_uom_id": self.unite.id,
                        "product_qty": 1, champ: valeur})
                    try:
                        self._comme(ecran, utilisateur).with_context(
                            force_create_move=True).action_confirm()
                    except AccessError:
                        pass
                    self.env.invalidate_all()
                    self.assertFalse(any(reception.move_line_ids.mapped(champ)))

    def test_document_valide_intouchable_par_le_scan(self):
        for utilisateur in (self.magasinier1, self.responsable1):
            reception = self._reception()
            ecran = self._scanner(reception, utilisateur)
            self._lit(ecran, self.article.barcode, 3)
            self._lit(ecran, self.vis.barcode, 2)
            a_faire = ecran.todo_line_ids
            self._valide(ecran)
            avant = self._stock(self.article, self.mag1)
            faite = reception.move_line_ids.filtered(lambda l: l.product_id == self.article)
            Todo = self.env["wiz.stock.barcodes.read.todo"].with_user(utilisateur)
            gestes = {
                "quantité lue": lambda: self._comme(faite, utilisateur).write({"qty_picked": 9}),
                "par le bon": lambda: self._comme(reception, utilisateur).write({"move_ids": [
                    Command.update(faite.move_id.id, {"move_line_ids": [
                        Command.update(faite.id, {"qty_picked": 9})]})]}),
                "remise à zéro": lambda: self._comme(a_faire[:1], utilisateur).action_reset_lines(),
                "retirer": lambda: self._comme(
                    faite, utilisateur).action_barcode_detailed_operation_unlink(),
                "assistant neuf": lambda: Todo.create({
                    "uom_id": self.unite.id, "line_ids": [Command.set(faite.ids)],
                    "stock_move_ids": [Command.set(faite.move_id.ids)],
                    "wiz_barcode_id": ecran.id}).action_reset_lines(),
                "validation forcée": lambda: self._comme(reception, utilisateur).with_context(
                    stock_barcodes_read_picking_id=ecran.id).set_quantity_from_picked(),
            }
            for geste, action in gestes.items():
                with self.subTest(geste=geste, utilisateur=utilisateur.login), \
                        self.assertRaises(UserError):
                    action()
            self.env.invalidate_all()
            self.assertEqual((faite.quantity, faite.qty_picked, faite.state), (3, 3, "done"))
            self.assertEqual(self._stock(self.article, self.mag1), avant)

    def test_marques_de_scan_du_mouvement_refusees(self):
        """« Sans reliquat » se demande à la validation, pas en écrivant un champ."""
        reception = self._reception()
        for utilisateur in (self.magasinier1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login), self.assertRaises(AccessError):
                self._comme(reception.move_ids, utilisateur).write(
                    {"barcode_backorder_action": "skip_backorder"})

    def test_sans_reliquat_au_scan_garde_les_controles(self):
        """Le module de l'OCA ne renvoie pas les mouvements soldés sans reliquat : les
        contrôles d'après validation ne les verraient pas."""
        expedition, reception = self._transfert(
            self.mag2, self.mag1, self.article, 5, self.magasinier1)
        expedition.move_ids.barcode_backorder_action = "skip_backorder"
        expedition.move_ids.quantity = 3
        expedition.move_ids.picked = True
        self.assertIn(expedition.move_ids, self._comme(
            expedition.move_ids, self.patron)._action_done())
        self.env.invalidate_all()
        # Le magasin qui reçoit n'attend plus que ce qui est parti.
        self.assertEqual(reception.move_ids.product_uom_qty, 3)

    # --- L'écran standard, une fois les modules de l'OCA installés ---

    def test_corriger_une_quantite_deja_cochee(self):
        """Le module `stock_move_line_qty_picked` validerait la première quantité."""
        for utilisateur in (self.magasinier1, self.responsable1, self.patron):
            for quantite in (1, 5):
                for modele in ("stock.move", "stock.move.line"):
                    with self.subTest(modele=modele, quantite=quantite, qui=utilisateur.login):
                        reception = self._reception(
                            lignes=[(self.article, 3, self.unite, 1000)])
                        mouvement = self._comme(reception.move_ids, utilisateur)
                        mouvement.write({"quantity": 3, "picked": True})
                        cible = mouvement if modele == "stock.move" else mouvement.move_line_ids
                        cible.write({"quantity": quantite})
                        self._comme(reception, utilisateur).with_context(
                            skip_backorder=True).button_validate()
                        self.assertEqual(reception.state, "done")
                        # L'augmentation d'une ligne par le propriétaire fait exception :
                        # Odoo réserve de la même façon (voir README).
                        attendue = (3 if utilisateur == self.patron and quantite == 5
                                    and modele == "stock.move.line" else quantite)
                        self.assertEqual(
                            sum(reception.move_line_ids.mapped("quantity")), attendue)

    def test_quantite_lue_jamais_par_defaut(self):
        for utilisateur in (self.magasinier1, self.responsable1):
            Ligne = self._comme(self.env["stock.move.line"], utilisateur).with_context(
                default_qty_picked=7)
            self.assertFalse(Ligne.default_get(["qty_picked"]).get("qty_picked"))

    def test_quantite_lue_modifiable_dans_le_detail(self):
        """La colonne ajoutée par l'OCA à la fenêtre des opérations détaillées."""
        reception = self._reception(lignes=[(self.article, 3, self.unite, 1000)])
        ligne = self._comme(reception.move_line_ids, self.magasinier1)
        self._comme(reception, self.magasinier1).write({"move_ids": [
            Command.update(reception.move_ids.id, {"move_line_ids": [
                Command.update(ligne.id, {"qty_picked": 2})]})]})
        self.assertEqual((ligne.qty_picked, ligne.picked), (2, True))

    def test_crayon_ne_donne_pas_le_comptage_de_l_autre_magasin(self):
        """L'écran recopie la quantité comptée dans l'assistant."""
        self._compte(self.quant2, 5, self.magasinier2)
        self._compte(self.quant1, 7, self.magasinier1)
        for utilisateur in (self.magasinier1, self.responsable1):
            for quants in (self.quant2, self.quant1 + self.quant2, self.quant2 + self.quant1):
                ecran = self._comptage(utilisateur)
                with self.subTest(qui=utilisateur.login, quants=quants.ids):
                    with self.assertRaises(AccessError):
                        self._comme(quants, utilisateur).with_context(
                            wiz_barcode_id=ecran.id).action_barcode_inventory_quant_edit()
                    self.assertEqual(ecran.product_qty, 0)
            self._comme(self.quant1, utilisateur).with_context(
                wiz_barcode_id=ecran.id).action_barcode_inventory_quant_edit()
            self.assertEqual(ecran.product_qty, 7)
