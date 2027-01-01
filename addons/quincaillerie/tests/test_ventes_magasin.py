"""Devis et commandes : chaque magasin ne voit et ne modifie que les siens."""
from importlib.util import module_from_spec, spec_from_file_location

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form, tagged
from odoo.tools.misc import file_path
from odoo.tools.safe_eval import safe_eval

from .test_security import QuincSecurityCommon


@tagged("post_install", "-at_install")
class TestVentesMagasin(QuincSecurityCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.mag1, cls.mag2 = cls._magasin("MAG1"), cls._magasin("MAG2")
        vendeur, magasinier, responsable = (
            f"quincaillerie.group_quinc_{role}"
            for role in ("vendeur", "magasinier", "responsable"))
        cls.vendeur1b = cls._cree_utilisateur("v1b", vendeur, ["MAG1"])
        cls.vendeur2 = cls._cree_utilisateur("v2", vendeur, ["MAG2"])
        cls.magasinier2 = cls._cree_utilisateur("m2", magasinier, ["MAG2"])
        cls.responsable12 = cls._cree_utilisateur("r12", responsable, ["MAG1", "MAG2"])
        cls.vendeurs1 = cls.vendeur1 | cls.responsable1
        cls.restreints1 = cls.vendeurs1 | cls.magasinier1
        cls.client = cls.env["res.partner"].create(
            {"name": "Client commun", "credit_limit": 10000000})
        cls.article = cls.env["product.product"].create({
            "name": "Vis test", "is_storable": True, "available_in_pos": True,
            "list_price": 500, "standard_price": 300, "taxes_id": [Command.clear()]})
        for magasin in (cls.mag1, cls.mag2):
            cls.env["stock.quant"]._update_available_quantity(
                cls.article, magasin.lot_stock_id, 20)
        cls.devis1 = cls._cree_devis(cls.vendeur1)
        cls.devis2 = cls._cree_devis(cls.vendeur2)

    @classmethod
    def _valeurs(cls, **valeurs):
        return {
            "partner_id": cls.client.id,
            "order_line": [Command.create(
                {"product_id": cls.article.id, "product_uom_qty": 5})],
            **valeurs}

    @classmethod
    def _cree_devis(cls, utilisateur, **valeurs):
        """Un devis de 5 articles, fait par l'utilisateur ; renvoyé sans restriction."""
        return cls.env["sale.order"].with_user(utilisateur).create(
            cls._valeurs(**valeurs)).with_env(cls.env)

    def _stock(self, magasin):
        self.env.invalidate_all()
        return self.article.with_context(warehouse_id=magasin.id).qty_available

    def _ouvre_caisse(self, utilisateur):
        session = self.env["pos.session"].with_user(utilisateur).create(
            {"config_id": self._caisse("Caisse Magasin 1").id})
        self._comme(session, utilisateur).set_opening_control(0, "")
        return session

    def _encaisse(self, session, utilisateur, ligne_devis, quantite=5):
        especes = session.sudo().config_id.payment_method_ids.filtered("is_cash_count")
        total = 500 * quantite
        uuid = f"quinc-devis-{ligne_devis.id}-{quantite}"
        self._comme(self.env["pos.order"], utilisateur).sync_from_ui([{
            "uuid": uuid, "name": uuid, "session_id": session.id,
            "user_id": utilisateur.id, "partner_id": self.client.id,
            "date_order": fields.Datetime.to_string(fields.Datetime.now()),
            "state": "paid", "amount_tax": 0, "amount_total": total,
            "amount_paid": total, "amount_return": 0,
            "lines": [Command.create({
                "product_id": self.article.id, "qty": quantite, "price_unit": 500,
                "price_subtotal": total, "price_subtotal_incl": total,
                "sale_order_origin_id": ligne_devis.order_id.id,
                "sale_order_line_id": ligne_devis.id})],
            "payment_ids": [Command.create(
                {"amount": total, "payment_method_id": especes.id})],
        }])

    # --- Le magasin par défaut ---

    def test_magasin_par_defaut(self):
        self.assertEqual(self.devis1.warehouse_id, self.mag1)
        self.assertEqual(self.devis2.warehouse_id, self.mag2)

    def test_magasin_par_defaut_a_l_ecran(self):
        self.client.user_id = self.vendeur2
        with Form(self._comme(self.env["sale.order"], self.vendeur1)) as devis:
            devis.partner_id = self.client
            self.assertEqual(devis.warehouse_id, self.mag1)
        with Form(self.responsable12, view="base.view_users_form") as fiche:
            fiche.quinc_magasin_defaut_id = self.mag2
            fiche.quinc_warehouse_ids.remove(id=self.mag2.id)
            self.assertEqual(fiche.quinc_magasin_defaut_id, self.mag1)

    def test_magasin_par_defaut_de_l_utilisateur(self):
        """Pris parmi ses magasins, et suivi quand ils changent."""
        responsable = self.responsable12
        self.assertEqual(responsable.quinc_magasin_defaut_id, self.mag1)
        responsable.quinc_magasin_defaut_id = self.mag2
        self.assertEqual(self._cree_devis(responsable).warehouse_id, self.mag2)
        responsable.quinc_warehouse_ids = [Command.set(self.mag1.ids)]
        self.assertEqual(responsable.quinc_magasin_defaut_id, self.mag1)
        with self.assertRaises(ValidationError):
            responsable.quinc_magasin_defaut_id = self.mag2
        self.assertFalse(self.vendeur0.quinc_magasin_defaut_id)

    def test_client_suivi_par_un_vendeur_de_l_autre_magasin(self):
        """Odoo donne au devis le vendeur du client. Le magasin reste celui où l'on
        se trouve, à la création comme au changement de vendeur."""
        self.client.user_id = self.vendeur2
        devis = self._cree_devis(self.vendeur1)
        self.assertEqual((devis.user_id, devis.warehouse_id), (self.vendeur2, self.mag1))
        self._comme(self.devis1, self.vendeur1).write({"user_id": self.vendeur2.id})
        self.assertEqual(self.devis1.warehouse_id, self.mag1)
        # Le propriétaire prépare un devis pour un vendeur : c'est le magasin du vendeur.
        self.assertEqual(self._cree_devis(self.patron).warehouse_id, self.mag2)

    def test_vendeur_sans_magasin(self):
        with self.assertRaises(AccessError):
            self._comme(self.env["sale.order"], self.vendeur0).create(self._valeurs())

    # --- Ce que chacun voit ---

    def test_devis_de_l_autre_magasin_invisible(self):
        option = self.env["sale.order.option"].create({
            "order_id": self.devis2.id, "product_id": self.article.id})
        # Un devis sans vendeur : les règles d'Odoo le montreraient à tous.
        orphelin = self._cree_devis(self.vendeur2, user_id=False)
        tout_voir = self.env.ref("sales_team.group_sale_salesman_all_leads")
        for tous_les_documents in (False, True):
            if tous_les_documents:
                self.restreints1.groups_id = [Command.link(tout_voir.id)]
            for utilisateur in self.restreints1:
                for enregistrement in (self.devis2, self.devis2.order_line, orphelin,
                                       orphelin.order_line, option):
                    if (enregistrement == option
                            and not utilisateur.has_group("sales_team.group_sale_salesman")):
                        continue
                    with self.subTest(utilisateur=utilisateur.login, tout=tous_les_documents,
                                      modele=enregistrement._name, id=enregistrement.id):
                        vu = self._comme(enregistrement, utilisateur)
                        self.assertFalse(vu.search([("id", "=", enregistrement.id)]))
                        with self.assertRaises(AccessError):
                            vu.read(["display_name"])
                        with self.assertRaises(AccessError):
                            vu.write({"sequence": 3} if "sequence" in vu._fields
                                     else {"note": "x"})
                        self.assertFalse(vu.has_access("unlink"))
        for enregistrement in (self.devis2, self.devis2.order_line, orphelin, option):
            vu = self._comme(enregistrement, self.patron)
            self.assertEqual(vu.search([("id", "=", enregistrement.id)]), enregistrement)

    def test_devis_de_son_magasin_visibles(self):
        """Ceux de tous les vendeurs du magasin, en lecture et en écriture."""
        for utilisateur in self.vendeur1b | self.restreints1:
            with self.subTest(utilisateur=utilisateur.login):
                self._comme(self.devis1, utilisateur).read(["name", "amount_total"])
                self._comme(self.devis1, utilisateur).write({"client_order_ref": "Vu"})
                self._comme(self.devis1.order_line, utilisateur).read(["price_unit"])

    def test_analyse_des_ventes_par_magasin(self):
        self.env.flush_all()
        lignes = [("product_id", "=", self.article.id)]
        for utilisateur, magasins in (
                (self.vendeur1, self.mag1), (self.vendeur1b, self.mag1),
                (self.responsable1, self.mag1), (self.patron, self.mag1 | self.mag2)):
            with self.subTest(utilisateur=utilisateur.login):
                vues = self._comme(self.env["sale.report"], utilisateur).search(lignes)
                self.assertEqual(vues.sudo().warehouse_id, magasins)
                self.assertEqual(sum(vues.mapped("product_uom_qty")), 5 * len(magasins))

    def test_client_et_dette_communs(self):
        journal = self.env["account.journal"].search(
            [("type", "=", "sale"), ("company_id", "=", self.company.id)], limit=1)
        facture = self.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": self.client.id,
            "journal_id": journal.id, "invoice_user_id": self.vendeur2.id,
            "invoice_line_ids": [Command.create({
                "name": "Vente du magasin 2", "quantity": 1, "price_unit": 800000,
                "tax_ids": [Command.clear()]})]})
        facture.action_post()
        for utilisateur in self.vendeurs1:
            with self.subTest(utilisateur=utilisateur.login):
                vu = self._comme(self.client, utilisateur).read(["name", "credit"])[0]
                self.assertEqual((vu["name"], vu["credit"]), ("Client commun", 800000))
                vues = self._comme(self.env["res.partner"], utilisateur).get_views(
                    [(False, "form"), (False, "list"), (False, "kanban")])
                self._comme(self.client, utilisateur).read(
                    list(vues["models"]["res.partner"]["fields"]))
        # Ce que l'on doit au même contact, s'il est aussi fournisseur, reste réservé.
        with self.assertRaises(AccessError):
            self._comme(self.client, self.vendeur1).read(["debit"])

    # --- Ce que chacun écrit ---

    def test_devis_dans_l_autre_magasin_refuse(self):
        vers2 = {"warehouse_id": self.mag2.id}
        for utilisateur in self.vendeurs1:
            devis = self._comme(self.env["sale.order"], utilisateur)
            sien = self._comme(self.devis1, utilisateur)
            defaut = self.env["ir.default"].create({
                "field_id": self.env["ir.model.fields"]._get("sale.order", "warehouse_id").id,
                "user_id": utilisateur.id, "json_value": str(self.mag2.id)})
            self.env.registry.clear_cache()
            with self.subTest(utilisateur=utilisateur.login, geste="ir.default"), \
                    self.assertRaises(AccessError):
                devis.create(self._valeurs())
            defaut.unlink()
            gestes = {
                "création": lambda: devis.create(self._valeurs(**vers2)),
                "contexte": lambda: devis.with_context(
                    default_warehouse_id=self.mag2.id).create(self._valeurs()),
                "sans magasin": lambda: devis.create(self._valeurs(warehouse_id=False)),
                "écriture": lambda: sien.write(vers2),
                "vidage": lambda: sien.write({"warehouse_id": False}),
                "copie": lambda: sien.copy(vers2),
                "copie d'un devis de l'autre magasin": lambda: self._comme(
                    self.devis2, utilisateur).copy({"warehouse_id": self.mag1.id}),
                "lot créé": lambda: devis.create([self._valeurs(), self._valeurs(**vers2)]),
                "lot écrit": lambda: self._comme(
                    self.devis1 | self.devis2, utilisateur).write({"client_order_ref": "x"}),
                "lot ramené chez soi": lambda: self._comme(
                    self.devis1 | self.devis2, utilisateur).write(
                        {"warehouse_id": self.mag1.id}),
                "lot confirmé": lambda: self._comme(
                    self.devis1 | self.devis2, utilisateur).action_confirm(),
            }
            avant = self.env["sale.order"].search_count([])
            for geste, action in gestes.items():
                with self.subTest(utilisateur=utilisateur.login, geste=geste), \
                        self.assertRaises(AccessError):
                    action()
                self.env.invalidate_all()
                self.assertEqual(
                    (self.devis1.warehouse_id, self.devis2.warehouse_id, self.devis1.state),
                    (self.mag1, self.mag2, "draft"))
            self.assertEqual(self.env["sale.order"].search_count([]), avant)
            self.assertEqual(sien.copy().sudo().warehouse_id, self.mag1)

    def test_lignes_et_options_dans_l_autre_magasin_refusees(self):
        valeurs = {"product_id": self.article.id}
        option = self.env["sale.order.option"].create(
            {**valeurs, "order_id": self.devis1.id})
        vers2 = {"order_id": self.devis2.id}
        for utilisateur in self.vendeurs1:
            for modele, sien, autre in (
                    ("sale.order.line", self.devis1.order_line, self.devis2.order_line),
                    ("sale.order.option", option, self.env["sale.order.option"].create(
                        {**valeurs, **vers2}))):
                Modele = self._comme(self.env[modele], utilisateur)
                champ = "order_line" if modele == "sale.order.line" else (
                    "sale_order_option_ids")
                gestes = {
                    "création": lambda: Modele.create({**valeurs, **vers2}),
                    "contexte": lambda: Modele.with_context(
                        default_order_id=self.devis2.id).create(valeurs),
                    "écriture": lambda: self._comme(sien, utilisateur).write(vers2),
                    "copie": lambda: self._comme(sien, utilisateur).copy(vers2),
                    "rattachement": lambda: self._comme(self.devis1, utilisateur).write(
                        {champ: [Command.link(autre.id)]}),
                    "à travers son devis": lambda: self._comme(
                        self.devis1, utilisateur).write(
                            {champ: [Command.update(autre.id, {"name": "x"})]}),
                    "lot": lambda: Modele.create(
                        [{**valeurs, "order_id": self.devis1.id}, {**valeurs, **vers2}]),
                }
                for geste, action in gestes.items():
                    with self.subTest(utilisateur=utilisateur.login, modele=modele,
                                      geste=geste), self.assertRaises(AccessError):
                        action()
        self.env.invalidate_all()
        self.assertEqual(len(self.devis1.order_line), 1)
        self.assertEqual(len(self.devis2.order_line), 1)

    def test_ecritures_du_magasinier_refusees(self):
        """Odoo lui laisse écrire les devis et leurs lignes, sans en créer."""
        ligne, lignes = self.devis1.order_line, (self.devis1 | self.devis2).order_line
        for geste, enregistrements, valeurs in (
                ("magasin", self.devis1, {"warehouse_id": self.mag2.id}),
                ("magasin vidé", self.devis1, {"warehouse_id": False}),
                ("devis d'à côté", self.devis2, {"client_order_ref": "x"}),
                ("lot de devis", self.devis1 | self.devis2, {"warehouse_id": self.mag1.id}),
                ("ligne déplacée", ligne, {"order_id": self.devis2.id}),
                ("ligne d'à côté", self.devis2.order_line, {"order_id": self.devis1.id}),
                ("lot de lignes", lignes, {"name": "x"}),
                ("route", ligne, {"route_id": self.mag2.delivery_route_id.id})):
            with self.subTest(geste=geste), self.assertRaises(AccessError):
                self._comme(enregistrements, self.magasinier1).write(valeurs)
        self.env.invalidate_all()
        self.assertEqual(
            (self.devis1.warehouse_id, self.devis2.warehouse_id), (self.mag1, self.mag2))
        self.assertEqual((ligne.order_id, ligne.route_id.ids), (self.devis1, []))
        self._comme(ligne, self.magasinier1).write(
            {"route_id": self.mag1.delivery_route_id.id})

    def test_choix_du_magasin_sur_le_devis(self):
        """L'écran ne propose que les magasins de l'utilisateur."""
        for utilisateur, magasins in (
                (self.vendeur1, self.mag1), (self.vendeur2, self.mag2),
                (self.responsable12, self.mag1 | self.mag2),
                (self.patron, self.mag1 | self.mag2)):
            with self.subTest(utilisateur=utilisateur.login):
                champ = self._comme(self.env["sale.order"], utilisateur).get_views(
                    [(False, "form")])["models"]["sale.order"]["fields"]["warehouse_id"]
                proposes = self._comme(self.env["stock.warehouse"], utilisateur).search(
                    safe_eval(champ["domain"], {"company_id": self.company.id}))
                self.assertEqual(proposes & (self.mag1 | self.mag2), magasins)

    # --- Le groupe qui relie une commande à ses livraisons ---

    def test_groupe_de_livraison_d_un_autre_devis_refuse(self):
        """Il mêlerait les livraisons de ce devis à celles de l'autre magasin."""
        self._comme(self.devis2, self.vendeur2).action_confirm()
        transfert = self.env["procurement.group"].create({"name": "Transfert"})
        self.assertTrue(self.devis2.procurement_group_id)
        for utilisateur in self.restreints1:
            for groupe in self.devis2.procurement_group_id | transfert:
                with self.subTest(utilisateur=utilisateur.login, groupe=groupe.name), \
                        self.assertRaises(AccessError):
                    self._comme(self.devis1, utilisateur).write(
                        {"procurement_group_id": groupe.id})

    def test_groupe_de_livraison_detourne(self):
        """Le même détournement, par l'autre bout : le groupe change de commande."""
        self._comme(self.devis1, self.vendeur1).action_confirm()
        self._comme(self.devis2, self.vendeur2).action_confirm()
        sien, autre = self.devis1.procurement_group_id, self.devis2.procurement_group_id
        vers1, vers2 = {"sale_id": self.devis1.id}, {"sale_id": self.devis2.id}
        sans_commande = self.env["procurement.group"].create({"name": "Transfert"})
        ligne_achat = self.env["purchase.order"].create({
            "partner_id": self.client.id, "order_line": [Command.create(
                {"product_id": self.article.id})]}).order_line
        for utilisateur in self.restreints1:
            Groupe = self._comme(self.env["procurement.group"], utilisateur)
            siens, autres = self._comme(sien, utilisateur), self._comme(autre, utilisateur)
            gestes = {
                "pris": lambda: autres.write(vers1),
                "vidé": lambda: autres.write({"sale_id": False}),
                "donné": lambda: siens.write(vers2),
                "le sien vidé": lambda: siens.write({"sale_id": False}),
                "lot": lambda: (siens | autres).write(vers1),
                "lot, autre champ": lambda: (siens | autres).write({"move_type": "one"}),
                "client": lambda: autres.write({"partner_id": self.client.id}),
                "envoi": lambda: autres.write({"move_type": "one"}),
                "nom": lambda: siens.write({"name": self.devis2.name}),
                "sans commande": lambda: self._comme(sans_commande, utilisateur).write(vers1),
                "transfert": lambda: self._comme(sans_commande, utilisateur).write(
                    {"move_type": "one"}),
                "création": lambda: Groupe.create({"name": "x", **vers2}),
                "lot créé": lambda: Groupe.create([{**vers1}, {**vers2}]),
                "copie": lambda: autres.copy(),
                "copie vers l'autre": lambda: siens.copy(vers2),
                "mouvements": lambda: siens.write({"stock_move_ids": [
                    Command.link(self.devis2.picking_ids.move_ids.id)]}),
                "mouvements à la création": lambda: Groupe.create({"stock_move_ids": [
                    Command.link(self.devis2.picking_ids.move_ids.id)]}),
                "achats": lambda: Groupe.create({"purchase_line_ids": [
                    Command.link(ligne_achat.id)]}),
                "livraison": lambda: self._comme(
                    self.devis1.picking_ids, utilisateur).write(vers2),
                "livraison vidée": lambda: self._comme(
                    self.devis1.picking_ids, utilisateur).write({"sale_id": False}),
                "groupe de la livraison": lambda: self._comme(
                    self.devis1.picking_ids, utilisateur).write({"group_id": autre.id}),
                "groupe du mouvement": lambda: self._comme(
                    self.devis1.picking_ids.move_ids, utilisateur).write(
                        {"group_id": autre.id}),
            }
            for geste, action in gestes.items():
                with self.subTest(utilisateur=utilisateur.login, geste=geste), \
                        self.assertRaises(AccessError):
                    action()
                self.env.invalidate_all()
                self.assertEqual(
                    (sien.sale_id, autre.sale_id, sans_commande.sale_id.ids),
                    (self.devis1, self.devis2, []))
            # Par le contexte, le lien est ignoré, même quand Odoo crée pour l'utilisateur.
            for Modele in (Groupe, Groupe.sudo()):
                with self.subTest(utilisateur=utilisateur.login, su=Modele.env.su):
                    self.assertFalse(Modele.with_context(
                        default_sale_id=self.devis2.id).create({}).sudo().sale_id)
            # Ce qu'Odoo écrit avec les droits de l'utilisateur.
            siens.write({"move_type": "one", "partner_id": self.client.id})
            self.assertEqual(Groupe.create({"name": "x", **vers1}).sale_id, self.devis1)

    def test_groupe_d_un_devis_reconfirme(self):
        """Odoo réécrit l'adresse et l'envoi du groupe quand un devis annulé repart."""
        adresse = self.env["res.partner"].create(
            {"name": "Chantier", "parent_id": self.client.id, "type": "delivery"})
        for utilisateur in self.restreints1:
            devis = self._comme(self._cree_devis(self.vendeur1), utilisateur)
            with self.subTest(utilisateur=utilisateur.login):
                devis.action_confirm()
                groupe = devis.sudo().procurement_group_id
                self.assertEqual(groupe.sale_id, devis.sudo())
                devis.with_context(disable_cancel_warning=True).action_cancel()
                devis.action_draft()
                devis.write({"partner_shipping_id": adresse.id, "picking_policy": "one"})
                devis.action_confirm()
                self.assertEqual(devis.sudo().procurement_group_id, groupe)
                self.assertEqual((groupe.partner_id, groupe.move_type), (adresse, "one"))
                devis.order_line.write({"product_uom_qty": 6})
                ouverte = devis.sudo().picking_ids.filtered(lambda t: t.state != "cancel")
                self.assertEqual(sum(ouverte.move_ids.mapped("product_uom_qty")), 6)

    def test_groupe_de_livraison_par_la_caisse(self):
        """Une vente à livrer plus tard s'ajouterait à la livraison de l'autre magasin."""
        self._comme(self.devis2, self.vendeur2).action_confirm()
        session = self._ouvre_caisse(self.vendeur1)
        valeurs = {
            "session_id": session.id, "company_id": self.company.id,
            "amount_tax": 0, "amount_total": 0, "amount_paid": 0, "amount_return": 0}
        lien = {"procurement_group_id": self.devis2.procurement_group_id.id}
        for utilisateur in self.vendeurs1:
            Commande = self._comme(self.env["pos.order"], utilisateur)
            with self.subTest(utilisateur=utilisateur.login):
                with self.assertRaises(AccessError):
                    Commande.create({**valeurs, **lien})
                with self.assertRaises(AccessError):
                    Commande.with_context(
                        default_procurement_group_id=lien["procurement_group_id"]
                    ).create(valeurs)
                commande = Commande.create(valeurs)
                with self.assertRaises(AccessError):
                    commande.write(lien)

    def test_route_de_l_autre_magasin_refusee(self):
        """Une route sur la ligne ferait partir la marchandise de l'autre magasin."""
        route = self.mag2.delivery_route_id
        for utilisateur in self.vendeurs1:
            for geste, action in {
                "écriture": lambda: self._comme(
                    self.devis1.order_line, utilisateur).write({"route_id": route.id}),
                "création": lambda: self._comme(self.env["sale.order.line"], utilisateur).create({
                    "order_id": self.devis1.id, "product_id": self.article.id,
                    "route_id": route.id}),
                "contexte": lambda: self._comme(
                    self.env["sale.order.line"], utilisateur).with_context(
                        default_route_id=route.id).create({
                            "order_id": self.devis1.id, "product_id": self.article.id}),
            }.items():
                with self.subTest(utilisateur=utilisateur.login, geste=geste), \
                        self.assertRaises(AccessError):
                    action()
            self._comme(self.devis1.order_line, utilisateur).write(
                {"route_id": self.mag1.delivery_route_id.id})
        self._comme(self.devis1.order_line, self.patron).write({"route_id": route.id})
        self.assertEqual(self.devis1.order_line.warehouse_id, self.mag2)
        for utilisateur in self.restreints1:
            with self.subTest(utilisateur=utilisateur.login, geste="confirmation"):
                with self.assertRaises(AccessError) as refus:
                    self._comme(self.devis1, utilisateur).action_confirm()
                self.assertRegex(str(refus.exception), "Vis test.*propriétaire")
        self._comme(self.devis1, self.patron).action_confirm()
        self.assertEqual(
            self.devis1.picking_ids.picking_type_id.warehouse_id, self.mag2)
        # Toute quantité ajoutée partirait aussi de l'autre magasin.
        with self.assertRaises(AccessError) as refus:
            self._comme(self.devis1.order_line, self.vendeur1).write({"product_uom_qty": 6})
        self.assertRegex(str(refus.exception), "Vis test.*propriétaire")

    def test_proprietaire_et_responsable_des_deux_magasins(self):
        for utilisateur in self.patron | self.responsable12:
            with self.subTest(utilisateur=utilisateur.login):
                devis = self._cree_devis(utilisateur, warehouse_id=self.mag2.id)
                self._comme(devis, utilisateur).write({"warehouse_id": self.mag1.id})
                self.assertEqual(devis.warehouse_id, self.mag1)
                self._comme(self.devis1 | self.devis2, utilisateur).write(
                    {"client_order_ref": "Les deux"})

    def test_magasin_fige_apres_confirmation(self):
        responsable, vers2 = self.responsable12, {"warehouse_id": self.mag2.id}
        self._comme(self.devis1, responsable).action_confirm()
        for geste, valeurs in {
                "seul": vers2, "remis en devis": {**vers2, "state": "draft"},
                "vidé": {"warehouse_id": False}}.items():
            with self.subTest(geste=geste), self.assertRaises(AccessError):
                self._comme(self.devis1, responsable).write(valeurs)
        with self.assertRaises(AccessError):
            self._comme(self.devis1 | self.devis2, responsable).write(vers2)
        # La livraison est prête : changer l'état à la main n'y change rien.
        self._comme(self.devis1, responsable).write({"state": "draft"})
        with self.assertRaises(AccessError):
            self._comme(self.devis1, responsable).write(vers2)
        self._comme(self.devis1, responsable).write({"state": "sale"})
        # Renvoyer le même magasin reste permis : l'écran le fait.
        self._comme(self.devis1, responsable).write({"warehouse_id": self.mag1.id})
        self._comme(self.devis1, self.patron).write(vers2)
        self.assertEqual(self.devis1.warehouse_id, self.mag2)

    def test_magasin_libre_apres_annulation(self):
        responsable = self.responsable12
        self._comme(self.devis1, responsable).action_confirm()
        self._comme(self.devis1, responsable).with_context(
            disable_cancel_warning=True).action_cancel()
        self._comme(self.devis1, responsable).action_draft()
        self._comme(self.devis1, responsable).write({"warehouse_id": self.mag2.id})
        self._comme(self.devis1, responsable).action_confirm()
        ouverte = self.devis1.picking_ids.filtered(lambda t: t.state != "cancel")
        self.assertEqual(ouverte.picking_type_id.warehouse_id, self.mag2)

    def test_mise_a_jour_rattache_les_devis(self):
        chemin = file_path("quincaillerie/migrations/18.0.1.4.0/post-migration.py")
        spec = spec_from_file_location("quinc_post_migration", chemin)
        script = module_from_spec(spec)
        spec.loader.exec_module(script)
        vendeur0 = self.vendeur0
        self.assertFalse(vendeur0.quinc_warehouse_ids)
        sans_magasin, deplace, confirme = (
            self._cree_devis(self.patron, warehouse_id=self.mag1.id, user_id=vendeur.id)
            for vendeur in (vendeur0, self.vendeur2, self.vendeur2))
        # Dans l'un des siens, mais pas celui par défaut.
        second = self._cree_devis(
            self.responsable12, warehouse_id=self.mag2.id, user_id=self.responsable12.id)
        self.assertEqual(self.responsable12.quinc_magasin_defaut_id, self.mag1)
        self._comme(confirme, self.patron).action_confirm()
        with self.assertLogs(script._logger, "INFO") as journal:
            script._rattache_les_devis(self.env)
        self.assertEqual(
            (sans_magasin.warehouse_id, second.warehouse_id, confirme.warehouse_id,
             deplace.warehouse_id), (self.mag1, self.mag2, self.mag1, self.mag2))
        niveaux = {
            devis: [r.levelname for r in journal.records if devis.name in r.getMessage()]
            for devis in (sans_magasin, second, confirme, deplace)}
        self.assertEqual(niveaux, {
            sans_magasin: [], second: [], confirme: ["WARNING"], deplace: ["INFO"]})

    # --- La caisse ---

    def test_vendeur_encaisse_le_devis_d_un_collegue(self):
        for confirme in (False, True):
            with self.subTest(confirme=confirme):
                avant = self._stock(self.mag1)
                devis = self._cree_devis(self.vendeur1b)
                self.assertEqual(devis.user_id, self.vendeur1b)
                if confirme:
                    self._comme(devis, self.vendeur1b).action_confirm()
                session = self.env["pos.session"].search(
                    [("config_id", "=", self._caisse("Caisse Magasin 1").id),
                     ("state", "=", "opened")]) or self._ouvre_caisse(self.vendeur1)
                # Ce que lit la caisse pour charger un devis.
                Devis = self._comme(self.env["sale.order"], self.vendeur1)
                vu = Devis.search([("id", "=", devis.id)])
                vu.read(Devis._load_pos_data_fields(session.config_id.id))
                self.assertEqual(vu.order_line.read_converted()[0]["product_uom_qty"], 5)
                self._encaisse(session, self.vendeur1, devis.order_line)
                self.env.invalidate_all()
                self.assertEqual(devis.state, "sale")
                self.assertEqual(devis.order_line.qty_delivered, 5)
                self.assertEqual(devis.picking_ids.mapped("state"), ["cancel"])
                self.assertEqual(self._stock(self.mag1), avant - 5)
        self.assertEqual(self._stock(self.mag2), 20)

    def test_encaisser_un_devis_de_l_autre_magasin_refuse(self):
        self._comme(self.devis2, self.vendeur2).action_confirm()
        ligne = self.devis2.order_line
        session = self._ouvre_caisse(self.vendeur1)
        with self.assertRaises(AccessError):
            self._encaisse(session, self.vendeur1, ligne)
        valeurs = {
            "session_id": session.id, "company_id": self.company.id,
            "amount_tax": 0, "amount_total": 500, "amount_paid": 0, "amount_return": 0}
        vente = {"product_id": self.article.id, "qty": 1, "price_unit": 500,
                 "price_subtotal": 500, "price_subtotal_incl": 500}
        for lien in ({"sale_order_line_id": ligne.id},
                     {"sale_order_origin_id": self.devis2.id}):
            with self.subTest(lien=lien, geste="création"), self.assertRaises(AccessError):
                self._comme(self.env["pos.order"], self.vendeur1).create(
                    {**valeurs, "lines": [Command.create({**vente, **lien})]})
            commande = self._comme(self.env["pos.order"], self.vendeur1).create(
                {**valeurs, "lines": [Command.create(vente)]})
            with self.subTest(lien=lien, geste="écriture"), self.assertRaises(AccessError):
                commande.lines.write(lien)
        self.env.invalidate_all()
        self.assertEqual(self.devis2.picking_ids.state, "assigned")
        self.assertEqual((ligne.qty_delivered, ligne.qty_invoiced), (0, 0))

    # --- La livraison ---

    def test_livraison_du_devis_d_un_collegue(self):
        """Elle suit le devis, que tout vendeur du magasin modifie ; elle ne se touche
        pas directement, et l'autre magasin n'y a pas accès."""
        self._comme(self.devis1, self.vendeur1).action_confirm()
        livraison = self.devis1.picking_ids
        self._comme(livraison, self.vendeur1b).read(["name", "state"])
        with self.assertRaises(AccessError):
            self._comme(livraison, self.vendeur2).read(["name"])
        for methode in ("action_cancel", "button_validate", "action_assign"):
            if methode == "action_assign":
                livraison.do_unreserve()
            with self.subTest(methode=methode), self.assertRaises(AccessError):
                getattr(self._comme(livraison, self.vendeur1b), methode)()
        self._comme(self.devis1.order_line, self.vendeur1b).write({"product_uom_qty": 3})
        self.assertEqual(livraison.move_ids.product_uom_qty, 3)
        self._comme(self.devis1, self.vendeur1b).with_context(
            disable_cancel_warning=True).action_cancel()
        self.assertEqual((self.devis1.state, livraison.state), ("cancel", "cancel"))

    def test_flux_existants_intacts(self):
        """Devis encaissé à la caisse, devis annulé, livraison puis retour."""
        encaisse, annule, livre = (self._cree_devis(self.vendeur1) for _i in range(3))
        for devis in (encaisse, annule, livre):
            self._comme(devis, self.vendeur1).action_confirm()
        self._encaisse(
            self._ouvre_caisse(self.vendeur1), self.vendeur1, encaisse.order_line)
        self.assertEqual(encaisse.picking_ids.state, "cancel")
        self.assertEqual(self._stock(self.mag1), 15)

        self._comme(annule, self.vendeur1).with_context(
            disable_cancel_warning=True).action_cancel()
        self.assertEqual((annule.state, annule.picking_ids.state), ("cancel", "cancel"))

        sortie = self._recoit(livre.picking_ids, self.magasinier1)
        self.assertEqual((livre.order_line.qty_delivered, self._stock(self.mag1)), (5, 10))
        assistant = self._comme(self.env["stock.return.picking"], self.magasinier1).with_context(
            active_id=sortie.id, active_model="stock.picking").create({})
        assistant.product_return_moves.write({"quantity": 2, "to_refund": True})
        retour = self.env["stock.picking"].browse(assistant.action_create_returns()["res_id"])
        self._recoit(retour, self.magasinier1)
        self.env.invalidate_all()
        self.assertEqual((livre.order_line.qty_delivered, self._stock(self.mag1)), (3, 12))

    # --- Les menus ---

    def test_menus_des_ventes(self):
        """Les devis et les commandes à livrer de tous les vendeurs du magasin."""
        self._comme(self.devis1, self.vendeur1).action_confirm()
        devis = self._cree_devis(self.vendeur1b)
        racine = self.env.ref("quincaillerie.menu_quinc_ventes_racine")
        for utilisateur in self.vendeurs1 | self.vendeur1b | self.patron:
            self.assertIn(racine.id, self._comme(
                self.env["ir.ui.menu"], utilisateur)._visible_menu_ids())
            for action, attendu in (("devis", devis), ("commandes_a_livrer", self.devis1)):
                with self.subTest(utilisateur=utilisateur.login, action=action):
                    fiche = self.env.ref(f"quincaillerie.action_quinc_{action}")
                    Devis = self._comme(self.env["sale.order"], utilisateur)
                    trouves = Devis.search([
                        *safe_eval(fiche.domain), ("partner_id", "=", self.client.id)])
                    self.assertEqual(
                        trouves.sudo().filtered(lambda d: d.warehouse_id == self.mag1), attendu)
                    vues = Devis.get_views(fiche.views)
                    for vue in vues["views"].values():
                        self.assertNotIn('sample="1"', vue["arch"])
        self.assertNotIn(racine.id, self._comme(
            self.env["ir.ui.menu"], self.magasinier1)._visible_menu_ids())
