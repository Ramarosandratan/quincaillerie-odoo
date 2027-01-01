"""Ce que le magasinier fait d'une commande confirmée : préparer, livrer en plusieurs fois,
faire signer. Et ce qui en dépend : la politique de facturation, le trajet et le rebut."""
import re
import threading
from importlib.util import module_from_spec, spec_from_file_location
from unittest.mock import patch

from lxml import etree

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged
from odoo.tools.misc import file_path
from odoo.tools.safe_eval import safe_eval

from .test_etiquettes import _chiffres
from .test_inventaire import QuincInventaireCommon

BON = "quincaillerie.action_report_bon_livraison"
# Valeurs reconnaissables : elles ne doivent pas être imprimées.
COUT = 777123
PRIX = 654321


class QuincLivraisonCommon(QuincInventaireCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.vendeur2 = cls._cree_utilisateur(
            "v2", "quincaillerie.group_quinc_vendeur", ["MAG2"])
        cls.responsable12 = cls._cree_utilisateur(
            "r12", "quincaillerie.group_quinc_responsable", ["MAG1", "MAG2"])
        cls.article.write({"list_price": PRIX, "standard_price": COUT})
        cls.vis = cls._cree_article("Vis test", list_price=PRIX, standard_price=COUT)
        for magasin in (cls.mag1, cls.mag2):
            cls._stocke(magasin, 20)
            cls._stocke(magasin, 30, cls.vis)
        cls.client = cls.env["res.partner"].create(
            {"name": "Entreprise d'essai", "is_company": True, "credit_limit": 1e9})
        cls.livreurs = (cls.magasinier1, cls.responsable1)

    def _vend(self, quantite=10, vendeur=None, vis=0):
        """Une commande de boulons, et de vis si on en demande, confirmée par le vendeur."""
        lignes = {self.article: quantite, self.vis: vis}
        commande = self._comme(self.env["sale.order"], vendeur or self.vendeur1).create({
            "partner_id": self.client.id, "order_line": [Command.create({
                "product_id": article.id, "product_uom_qty": nombre,
            }) for article, nombre in lignes.items() if nombre]})
        commande.action_confirm()
        self.assertEqual(commande.state, "sale")
        return commande.with_env(self.env)

    def _script_de_mise_a_jour(self):
        spec = spec_from_file_location("quinc_post_migration_livraison", file_path(
            "quincaillerie/migrations/18.0.1.4.0/post-migration.py"))
        script = module_from_spec(spec)
        spec.loader.exec_module(script)
        return script

    def _refuse(self, action, erreur=AccessError, message=None):
        """L'action est refusée, et rien n'en reste."""
        with self.assertRaises(erreur) as refus, self.env.cr.savepoint():
            action()
            self.env.flush_all()
        self.env.invalidate_all()
        if message:
            self.assertIn(message, str(refus.exception))


@tagged("post_install", "-at_install")
class TestLivraisonClient(QuincLivraisonCommon):

    # --- Préparer et livrer ---

    def test_livraison_depuis_le_magasin_de_la_commande(self):
        commande = self._vend()
        bon = commande.picking_ids
        self.assertEqual(len(bon), 1)
        self.assertEqual(bon.picking_type_id, self.mag1.out_type_id)
        self.assertEqual(bon.location_id, self.mag1.lot_stock_id)
        action = self.env.ref("quincaillerie.action_quinc_expeditions")
        a_faire = safe_eval(action.domain)
        for utilisateur, vu in ((self.magasinier1, True), (self.responsable1, True),
                                (self.magasinier2, False), (self.responsable2, False)):
            with self.subTest(utilisateur=utilisateur.login):
                bons = self._comme(self.env["stock.picking"], utilisateur).search(a_faire)
                self.assertEqual(bon in bons.with_env(self.env), vu)
                if not vu:
                    self._refuse(lambda: self._comme(bon, utilisateur).button_validate())
        self.assertEqual(self._vend(vendeur=self.vendeur2).picking_ids.picking_type_id,
                         self.mag2.out_type_id)

    def test_livraison_partielle(self):
        for utilisateur in self.livreurs:
            with self.subTest(utilisateur=utilisateur.login):
                commande = self._vend()
                bon, avant = commande.picking_ids, self._stock(self.article, self.mag1)
                self._recoit(bon, utilisateur, {self.article: 6})
                self.env.invalidate_all()
                self.assertEqual(self._stock(self.article, self.mag1), avant - 6)
                self.assertEqual(commande.order_line.qty_delivered, 6)
                reliquat = bon.backorder_ids
                self.assertEqual(
                    (reliquat.move_ids.product_uom_qty, reliquat.state), (4, "assigned"))
                # Le reste, par la même personne : rien ne reste à livrer.
                self._recoit(reliquat, utilisateur)
                self.assertEqual(commande.order_line.qty_delivered, 10)
                self.assertFalse(reliquat.backorder_ids)

    # --- Le bon de livraison ---

    def _bon(self, bons, utilisateur, data=None):
        self.env.flush_all()
        self.env.invalidate_all()
        return self.env["ir.actions.report"].with_user(utilisateur)._render_qweb_html(
            BON, bons.ids, data=data)[0].decode()

    def _quantites(self, html):
        """Les lignes imprimées : article, livré, reste, quelle que soit la langue."""
        lignes = [["".join(case.itertext()).split() for case in ligne]
                  for ligne in etree.HTML(html).xpath("//table[@name='articles']/tbody/tr")]
        return [(" ".join(article), *(float(mots[0].replace(",", ".")) for mots in quantites))
                for article, *quantites in lignes]

    def test_bon_de_livraison_sans_prix(self):
        commande = self._vend(vis=5)
        bon = commande.picking_ids
        bon.note = f"Marge : {COUT}"
        self._recoit(bon, self.magasinier1, {self.article: 6})
        attendu = [("Boulon test", 6, 4), ("Vis test", 0, 5)]
        for utilisateur in (self.magasinier1, self.vendeur1, self.responsable1, self.patron):
            with self.subTest(utilisateur=utilisateur.login):
                html = self._bon(bon, utilisateur)
                self.assertEqual(self._quantites(html), attendu)
                for texte in ("Magasin 1", "Entreprise d", bon.name, commande.name,
                              "Reçu par", "Nom", "Date", "Signature"):
                    self.assertIn(texte, html)
                chiffres = _chiffres(html)
                for montant in (COUT, PRIX, 6 * PRIX, 10 * PRIX, 15 * PRIX):
                    self.assertNotIn(str(montant), chiffres)
                self.assertNotIn("oe_currency_value", html)
                self.assertFalse(re.search(r"total|montant|amount|price|prix|\bAr\b",
                                           "".join(etree.HTML(html).itertext()), re.I))
        # Le reliquat livré, il dit la même chose ; celui du reliquat a soldé la commande.
        reliquat = bon.backorder_ids
        self._recoit(reliquat, self.magasinier1)
        self.assertEqual(self._quantites(self._bon(bon, self.magasinier1)), attendu)
        self.assertCountEqual(self._quantites(self._bon(reliquat, self.magasinier1)), [
            ("Boulon test", 4, 0), ("Vis test", 5, 0)])

    def test_bon_reimprime_apres_un_changement_de_commande(self):
        commande = self._vend()
        bon = commande.picking_ids
        self._recoit(bon, self.magasinier1, {self.article: 6})
        reliquat = bon.backorder_ids
        for quantite, reste in ((15, 9), (8, 2)):
            self._comme(commande, self.vendeur1).order_line.product_uom_qty = quantite
            self.env.flush_all()
            self.assertEqual(sum(commande.picking_ids.filtered(
                lambda b: b.state != "done").move_ids.mapped("product_uom_qty")), reste)
            self.assertEqual(self._quantites(self._bon(bon, self.magasinier1)),
                             [("Boulon test", 6, 4)])
        # Livré en entier, le reliquat ne promet rien, même si la commande augmente ensuite.
        self._recoit(reliquat, self.magasinier1)
        self._comme(commande, self.vendeur1).order_line.product_uom_qty = 20
        self.assertEqual(self._quantites(self._bon(reliquat, self.magasinier1)),
                         [("Boulon test", 2, 0)])

    def test_reste_note_par_odoo_seul(self):
        bon = self._vend().picking_ids
        faux = {"lignes": [[self.article.id, self.unite.id, 99]]}
        self._recoit(bon, self.magasinier1, {self.article: 6})
        for utilisateur in (*self.livreurs, self.vendeur1):
            with self.subTest(utilisateur=utilisateur.login):
                self._refuse(lambda: self._comme(bon, utilisateur).write(
                    {"quinc_reste_a_livrer": faux}))
        for utilisateur in self.livreurs:
            Bons = self._comme(self.env["stock.picking"], utilisateur)
            valeurs = {"picking_type_id": self.mag1.out_type_id.id,
                       "location_id": self.mag1.lot_stock_id.id,
                       "location_dest_id": bon.location_dest_id.id}
            self._refuse(lambda: Bons.create({**valeurs, "quinc_reste_a_livrer": faux}))
            self.assertFalse(Bons.with_context(
                default_quinc_reste_a_livrer=faux).create(valeurs).quinc_reste_a_livrer)
        self.assertFalse(bon.backorder_ids.quinc_reste_a_livrer)
        self.assertEqual(self._quantites(self._bon(bon, self.magasinier1)),
                         [("Boulon test", 6, 4)])

    def test_numero_de_commande_imprime(self):
        commande = self._vend()
        bon = commande.picking_ids
        for utilisateur in self.livreurs:
            with self.subTest(utilisateur=utilisateur.login):
                self._comme(bon, utilisateur).origin = "Payé, rien à réclamer"
                html = self._bon(bon, utilisateur)
                self.assertIn(commande.name, html)
                self.assertNotIn("rien à réclamer", html)
                libre = self._comme(self.env["stock.picking"], utilisateur).create({
                    "picking_type_id": self.mag1.out_type_id.id,
                    "location_id": self.mag1.lot_stock_id.id,
                    "location_dest_id": bon.location_dest_id.id,
                    "origin": commande.name})
                self.assertNotIn(commande.name, self._bon(libre, utilisateur))
        self._refuse(lambda: self._comme(bon, self.magasinier2)._quinc_nom_de_la_commande())

    def test_bon_imprime_avant_la_livraison(self):
        bon = self._vend().picking_ids
        self._comme(bon.move_ids, self.magasinier1).write({"quantity": 7, "picked": True})
        html = self._bon(bon, self.magasinier1)
        self.assertEqual(self._quantites(html), [("Boulon test", 7, 3)])
        self.assertIn("pas encore validée", html)
        self.assertNotIn("Livré<", html)

    def test_bon_abandonne_sans_reliquat(self):
        bon = self._vend().picking_ids
        vu = self._comme(bon, self.magasinier1)
        vu.move_ids.write({"quantity": 6, "picked": True})
        vu.with_context(
            skip_backorder=True, picking_ids_not_to_backorder=bon.ids).button_validate()
        self.assertFalse(bon.backorder_ids)
        self.assertEqual(self._quantites(self._bon(bon, self.magasinier1)),
                         [("Boulon test", 6, 0)])

    def test_bon_de_l_autre_magasin_refuse(self):
        bon, autre = self._vend().picking_ids, self._vend(vendeur=self.vendeur2).picking_ids
        for utilisateur in (self.magasinier1, self.vendeur1, self.responsable1):
            for lot in (autre, bon | autre):
                with self.subTest(utilisateur=utilisateur.login, lot=lot.mapped("name")):
                    self._refuse(lambda: self._bon(lot, utilisateur))
                    self._refuse(lambda: self._bon(lot, utilisateur, {"docs": bon.ids}))
        html = self._bon(bon | autre, self.responsable12)
        self.assertIn(bon.name, html)
        self.assertIn(autre.name, html)

    def test_bon_reserve_aux_livraisons_des_clients(self):
        expedition, reception = self._transfert(
            self.mag1, self.mag2, self.article, 2, self.magasinier2)
        for bon, utilisateur in ((expedition, self.magasinier1), (reception, self.magasinier2)):
            with self.subTest(bon=bon.name):
                self._refuse(lambda: self._bon(bon, utilisateur), UserError, "client")

    def test_bon_dans_les_ecrans(self):
        bon = self._vend().picking_ids
        action = self.env.ref(BON)
        self.assertEqual(action.report_type, "qweb-pdf")
        for utilisateur in (self.magasinier1, self.vendeur1, self.responsable1, self.patron):
            with self.subTest(utilisateur=utilisateur.login):
                vu = self._comme(self.env["ir.actions.actions"], utilisateur)
                self.assertIn(action.id, [
                    a["id"] for a in vu.get_bindings("stock.picking").get("report", [])])
                arch = etree.fromstring(self._comme(
                    bon, utilisateur).get_views([(False, "form")])["views"]["form"]["arch"])
                self.assertTrue(arch.xpath(f"//header/button[@name='{action.id}']"))
                self.assertTrue(arch.xpath("//field[@name='quinc_recu_par']"))

    # --- Qui a reçu la marchandise ---

    def test_recu_par(self):
        recu = {"quinc_recu_par": "Chef de chantier", "quinc_recu_le": "2027-01-04"}
        bon, autre = self._vend().picking_ids, self._vend(vendeur=self.vendeur2).picking_ids
        self._recoit(bon, self.magasinier1)
        self._recoit(autre, self.magasinier2)
        for utilisateur in self.livreurs:
            with self.subTest(utilisateur=utilisateur.login):
                bon.write(dict.fromkeys(recu, False))
                self._comme(bon, utilisateur).write(recu)
                self.assertEqual(
                    (bon.quinc_recu_par, bon.quinc_recu_le),
                    ("Chef de chantier", fields.Date.to_date("2027-01-04")))
                for lot in (autre, bon | autre):
                    self._refuse(lambda: self._comme(lot, utilisateur).write(recu))
        # Le vendeur lit, sans écrire.
        for valeurs in (recu, {"quinc_recu_par": False}):
            self._refuse(lambda: self._comme(bon, self.vendeur1).write(valeurs))
        self.assertEqual(self._comme(bon, self.vendeur1).quinc_recu_par, "Chef de chantier")
        self.assertFalse(autre.quinc_recu_par or autre.quinc_recu_le)
        self.magasinier1.lang = "fr_FR"
        html = self._bon(bon, self.magasinier1)
        self.assertIn("Chef de chantier", html)
        self.assertIn("04/01/2027", html)

    def test_recu_par_a_l_ecran(self):
        bon = self._vend().picking_ids
        self._recoit(bon, self.magasinier1)
        with Form(self._comme(bon, self.magasinier1)) as fiche:
            fiche.quinc_recu_par = "Chef de chantier"
            fiche.quinc_recu_le = "2027-01-04"
        self.assertEqual(bon.quinc_recu_par, "Chef de chantier")

    def test_recu_par_seulement_sur_une_livraison_client(self):
        achat = self._commande(
            self.fournisseur, self.mag1, [(self.article, 2, self.unite, 1000)]).picking_ids
        expedition, _reception = self._transfert(
            self.mag1, self.mag2, self.article, 2, self.magasinier2)
        for bon in (achat, expedition):
            for utilisateur in (*self.livreurs, self.patron):
                with self.subTest(bon=bon.name, utilisateur=utilisateur.login):
                    self._refuse(lambda: self._comme(bon, utilisateur).write(
                        {"quinc_recu_par": "Quelqu'un"}), UserError, "client")
                    self._refuse(lambda: self._comme(self.env["stock.picking"], utilisateur).create({
                        "picking_type_id": bon.picking_type_id.id,
                        "location_id": bon.location_id.id,
                        "location_dest_id": bon.location_dest_id.id,
                        "quinc_recu_par": "Quelqu'un"}), UserError, "client")

    def test_recu_par_ni_copie_ni_par_defaut(self):
        defauts = {"default_quinc_recu_par": "Forgé", "default_quinc_recu_le": "2027-01-04"}
        # La livraison qu'Odoo crée en superutilisateur, avec le contexte du vendeur.
        commande = self._comme(self.env["sale.order"], self.vendeur1).with_context(
            **defauts).create({"partner_id": self.client.id, "order_line": [Command.create(
                {"product_id": self.article.id, "product_uom_qty": 10})]})
        commande.action_confirm()
        bon = commande.with_env(self.env).picking_ids
        self.assertFalse(bon.quinc_recu_par or bon.quinc_recu_le)
        # Le reliquat d'un bon déjà signé reste à signer.
        self._comme(bon, self.magasinier1).write({"quinc_recu_par": "Chef de chantier"})
        self._recoit(bon, self.magasinier1, {self.article: 6})
        self.assertEqual(len(bon.backorder_ids), 1)
        self.assertFalse(bon.backorder_ids.quinc_recu_par)
        for utilisateur in self.livreurs:
            libre = self._comme(self.env["stock.picking"], utilisateur).with_context(
                **defauts).create({
                    "picking_type_id": self.mag1.out_type_id.id,
                    "location_id": self.mag1.lot_stock_id.id,
                    "location_dest_id": bon.location_dest_id.id})
            self.assertFalse(libre.quinc_recu_par or libre.quinc_recu_le)
            libre.write({"quinc_recu_par": "Chef de chantier"})
            self.assertFalse(libre.copy().quinc_recu_par)


@tagged("post_install", "-at_install")
class TestPolitiqueDeFacturation(QuincLivraisonCommon):
    def test_facturation_sur_le_livre(self):
        familles = self.env["product.category"].browse(self.env["ir.model.data"].search([
            ("module", "=", "quincaillerie"), ("model", "=", "product.category")]).mapped("res_id"))
        self.assertTrue(familles)
        for utilisateur in (self.responsable1, self.patron):
            for famille in familles:
                article = self._comme(self.env["product.template"], utilisateur).create(
                    {"name": "Neuf", "is_storable": True, "categ_id": famille.id})
                self.assertEqual(article.invoice_policy, "delivery", famille.name)
            ecran = Form(self._comme(self.env["product.template"], utilisateur))
            ecran.name = "Par l'écran"
            self.assertEqual(ecran.invoice_policy, "delivery")
            self.assertEqual(ecran.save().invoice_policy, "delivery")
            # Un service reste facturé sur la commande, même choisi en cours de saisie.
            ecran = Form(self._comme(self.env["product.template"], utilisateur))
            ecran.name = "Pose"
            ecran.type = "service"
            self.assertEqual(ecran.save().invoice_policy, "order")

    def test_deux_livraisons_deux_factures(self):
        commande = self._vend()
        bon = commande.picking_ids
        self.assertEqual(commande.order_line.qty_to_invoice, 0)
        self._recoit(bon, self.magasinier1, {self.article: 6})
        premiere = commande._create_invoices()
        self.assertEqual(premiere.invoice_line_ids.quantity, 6)
        self._recoit(bon.backorder_ids, self.magasinier1)
        self.assertEqual(commande._create_invoices().invoice_line_ids.quantity, 4)

    def test_politique_reservee_au_proprietaire(self):
        fiche = self.article.product_tmpl_id
        for utilisateur in (self.responsable1, self.magasinier1, self.vendeur1):
            for cible in (fiche, self.article, fiche | self.vis.product_tmpl_id):
                with self.subTest(utilisateur=utilisateur.login, cible=cible._name):
                    self._refuse(lambda: self._comme(cible, utilisateur).write(
                        {"invoice_policy": "order"}))
        self._comme(fiche, self.responsable1).write(
            {"name": "Boulon", "invoice_policy": "delivery"})
        with self.assertRaisesRegex(AssertionError, "readonly"):
            Form(self._comme(fiche, self.responsable1)).invoice_policy = "order"
        self._comme(fiche, self.patron).write({"invoice_policy": "order"})
        self.assertEqual(fiche.invoice_policy, "order")
        # Une copie reprend la règle du projet, et non celle de l'original.
        for modele in (fiche, self.article):
            self.assertEqual(
                self._comme(modele, self.responsable1).copy().invoice_policy, "delivery")
        self.assertEqual(self._comme(fiche, self.patron).copy().invoice_policy, "order")

    def test_politique_imposee_a_la_creation(self):
        contraire = {"name": "Neuf", "invoice_policy": "order"}
        for modele in ("product.template", "product.product"):
            Articles = self.env[modele]
            for geste, action in {
                "création": lambda A: A.create(contraire),
                "lot": lambda A: A.create([{"name": "Bon"}, contraire]),
                "contexte": lambda A: A.with_context(
                    default_invoice_policy="order").create({"name": "Neuf"}),
                "copie": lambda A: A.browse(self.article.product_tmpl_id.id if (
                    modele == "product.template") else self.article.id).copy(
                        {"invoice_policy": "order"}),
            }.items():
                with self.subTest(modele=modele, geste=geste):
                    self._refuse(lambda: action(self._comme(Articles, self.responsable1)))
        self._comme(self.env["ir.default"], self.responsable1).set(
            "product.template", "invoice_policy", "order", user_id=True)
        self._refuse(lambda: self._comme(
            self.env["product.template"], self.responsable1).create({"name": "Neuf"}))
        service = self._comme(self.env["product.template"], self.responsable1).create(
            {"name": "Pose", "type": "service", "invoice_policy": "delivery"})
        self.assertEqual(service.invoice_policy, "delivery")
        self.assertEqual(self._comme(self.env["product.template"], self.patron).create(
            contraire).invoice_policy, "order")

    def test_choix_du_proprietaire_dans_les_reglages(self):
        Reglages = self.env["res.config.settings"]
        self.assertEqual(
            Reglages.default_get(["default_invoice_policy"])["default_invoice_policy"], "delivery")
        self.env["ir.default"].set("product.template", "invoice_policy", "order")
        article = self._comme(self.env["product.template"], self.responsable1).create(
            {"name": "Neuf"})
        self.assertEqual(article.invoice_policy, "order")

    def test_retour_au_livre_dans_les_reglages(self):
        """Commandé, puis livré de nouveau : les services restent facturés sur la commande."""
        # Les réglages demandent aussi les droits d'administration d'Odoo.
        self.patron.groups_id += self.env.ref("base.group_system")

        def choisit(politique):
            self._comme(self.env["res.config.settings"], self.patron).create(
                {"default_invoice_policy": politique}).execute()
            self.env.invalidate_all()
            return self.env["ir.default"]._get("product.template", "invoice_policy")

        self.assertEqual(choisit("order"), "order")
        self.assertIsNone(choisit("delivery"))
        Fiches = self._comme(self.env["product.template"], self.responsable1)
        services = Fiches.create({"name": "Pose", "type": "service"}) | Fiches.with_context(
            default_type="service").create({"name": "Transport"})
        self.assertEqual(services.mapped("invoice_policy"), ["order", "order"])
        self.assertEqual(Fiches.create({"name": "Neuf"}).invoice_policy, "delivery")
        self.assertEqual(self.env["res.config.settings"].default_get(
            ["default_invoice_policy"])["default_invoice_policy"], "delivery")

    def test_mise_a_jour(self):
        script = self._script_de_mise_a_jour()
        archive, service = self.env["product.template"].create([
            {"name": "Ancien", "active": False, "invoice_policy": "order"},
            {"name": "Pose", "type": "service", "invoice_policy": "order"}])
        self.article.invoice_policy = "order"
        self.env["ir.default"].set("product.template", "invoice_policy", "order")
        for _i in range(2):
            script._facture_sur_le_livre(self.env)
            self.env.flush_all()
            self.env.invalidate_all()
            self.assertEqual(self.article.invoice_policy, "delivery")
            self.assertEqual((archive.invoice_policy, service.invoice_policy),
                             ("delivery", "order"))
            self.assertIsNone(self.env["ir.default"]._get("product.template", "invoice_policy"))

    def test_mise_a_jour_des_commandes_en_cours(self):
        script = self._script_de_mise_a_jour()
        articles = self.article | self.vis
        articles.invoice_policy = "order"
        # Livrée en partie ; pas livrée ; facturée en entier d'avance ; facturée puis livrée.
        partielle, attente, avance, soldee = (self._vend() for _i in range(4))
        self._recoit(partielle.picking_ids, self.magasinier1, {self.article: 6})
        (avance | soldee)._create_invoices()
        self._recoit(soldee.picking_ids, self.magasinier1)
        commandes = partielle | attente | avance | soldee
        self.env.flush_all()
        self.assertEqual(commandes.order_line.mapped("qty_to_invoice"), [10, 10, 0, 0])
        for _i in range(2):
            script._facture_sur_le_livre(self.env)
            self.env.flush_all()
            self.env.invalidate_all()
            self.assertEqual(
                [c.order_line.qty_to_invoice for c in commandes], [6, 0, 0, 0])
            self.assertEqual(commandes.mapped("invoice_status"),
                             ["to invoice", "no", "invoiced", "invoiced"])
            self.assertAlmostEqual(partielle.order_line.untaxed_amount_to_invoice,
                                   partielle.order_line.price_reduce_taxexcl * 6)
            self.assertEqual(attente.order_line.untaxed_amount_to_invoice, 0)
        self.assertEqual(partielle._create_invoices().invoice_line_ids.quantity, 6)
        self._recoit(partielle.picking_ids.backorder_ids, self.magasinier1)
        self.assertEqual(partielle._create_invoices().invoice_line_ids.quantity, 4)


@tagged("post_install", "-at_install")
class TestSmsDeLivraison(QuincLivraisonCommon):
    REGLAGES = ("stock_move_sms_validation", "has_received_warning_stock_sms")

    def _reglages(self):
        return tuple(self.env.company[champ] for champ in self.REGLAGES)

    def _valide_hors_test(self, bon):
        """Valide comme hors des tests : Odoo y saute sinon la question et l'envoi. L'envoi est
        remplacé : rien ne part, et l'on sait seulement si Odoo l'a demandé."""
        with patch.object(threading.current_thread(), "testing", False), \
                patch.object(type(self.env.registry), "in_test_mode", lambda registre: False), \
                patch.object(type(self.env["stock.picking"]),
                             "_message_sms_with_template") as envoi:
            return self._comme(bon, self.magasinier1).button_validate(), envoi

    def test_aucun_sms_a_la_livraison(self):
        """Prouve que le magasinier n'est pas interrogé et qu'Odoo ne demande aucun envoi. Ne
        dit rien du service d'envoi lui-même, jamais appelé ici."""
        self.client.phone = "+261 20 00 000 00"
        self.assertEqual(self._reglages(), (False, True))
        bon = self._vend().picking_ids
        resultat, envoi = self._valide_hors_test(bon)
        self.assertIs(resultat, True)
        self.assertEqual(bon.state, "done")
        envoi.assert_not_called()
        # Témoin : avec les réglages d'Odoo, la même livraison pose la question.
        self.env.company.write(dict(zip(self.REGLAGES, (True, False))))
        bon = self._vend().picking_ids
        resultat, envoi = self._valide_hors_test(bon)
        self.assertEqual(resultat["res_model"], "confirm.stock.sms")
        self.assertNotEqual(bon.state, "done")
        # Activés par le propriétaire, ils partent sans rien demander au magasinier.
        self.env.company.write(dict(zip(self.REGLAGES, (True, True))))
        resultat, envoi = self._valide_hors_test(bon)
        self.assertIs(resultat, True)
        envoi.assert_called_once()

    def test_mise_en_place_et_mise_a_jour(self):
        script = self._script_de_mise_a_jour()
        for arrete in (lambda: script._arrete_les_sms(self.env),
                       self.env.company._quinc_setup_shops):
            for avant in ((True, False), (True, True)):
                self.env.company.write(dict(zip(self.REGLAGES, avant)))
                for _i in range(2):
                    arrete()
                    self.assertEqual(self._reglages(), (False, True))


@tagged("post_install", "-at_install")
class TestTrajetsReserves(QuincLivraisonCommon):
    """Par où la marchandise quitterait le stock sans vente."""

    CHAMPS = ("property_stock_customer", "property_stock_supplier")

    def test_emplacements_d_un_contact(self):
        ailleurs = self.env["stock.location"].create(
            {"name": "Ailleurs", "usage": "customer", "company_id": False})
        autre = self.env["res.partner"].create({"name": "Autre"})
        for champ in self.CHAMPS:
            initial = self.client[champ]
            self.assertTrue(initial)
            for utilisateur in (self.responsable1, self.magasinier1, self.vendeur1):
                Contacts = self._comme(self.env["res.partner"], utilisateur)
                fiche = self._comme(self.client, utilisateur)
                vals = {champ: ailleurs.id}
                for geste, action in {
                    "écriture": lambda: fiche.write(vals),
                    "vidé": lambda: fiche.write({champ: False}),
                    "lot": lambda: (fiche | fiche.browse(autre.id)).write(vals),
                    "par la société": lambda: fiche.write(
                        {"child_ids": [Command.create({"name": "x", **vals})]}),
                    "création": lambda: Contacts.create({"name": "x", **vals}),
                    "contexte": lambda: Contacts.with_context(
                        **{f"default_{champ}": ailleurs.id}).create({"name": "x"}),
                    "copie": lambda: fiche.copy(vals),
                    "défaut de la société": lambda: self._comme(
                        self.env["ir.default"], utilisateur).set(
                            "res.partner", champ, ailleurs.id, company_id=self.company.id),
                    "défaut de tous": lambda: self._comme(
                        self.env["ir.default"], utilisateur).set(
                            "res.partner", champ, ailleurs.id),
                }.items():
                    with self.subTest(champ=champ, geste=geste, utilisateur=utilisateur.login):
                        # Les autres rôles n'écrivent aucun contact ; les défauts sont à Odoo.
                        self._refuse(action, message="Seul le propriétaire" if (
                            utilisateur == self.responsable1
                            and not geste.startswith("défaut")) else None)
            # Renvoyer la fiche sans la changer reste permis, et créer un contact aussi.
            self._comme(self.client, self.responsable1).write(
                {"phone": "020", champ: initial.id})
            neuf = self._comme(self.env["res.partner"], self.responsable1).create(
                {"name": "Neuf", champ: initial.id})
            self.assertEqual(neuf.sudo()[champ], initial)
            self._comme(self.client, self.patron).write({champ: ailleurs.id})
            self.assertEqual(self.client[champ], ailleurs)
            self.assertEqual(self._comme(
                self.client, self.responsable1).copy().sudo()[champ], initial)
            # Une valeur par défaut personnelle ne sert à rien.
            self._comme(self.env["ir.default"], self.responsable1).set(
                "res.partner", champ, ailleurs.id, user_id=True)
            self._refuse(lambda: self._comme(
                self.env["res.partner"], self.responsable1).create({"name": "x"}))
            self.env["ir.default"].search([("user_id", "=", self.responsable1.id)]).unlink()

    def test_emplacements_d_un_contact_a_l_ecran(self):
        # Montrés seulement en mode développeur, qu'un test ne peut pas activer.
        arch = self.env.ref("base.view_partner_form")._get_combined_arch()
        for champ in self.CHAMPS:
            self.assertEqual([c.get("groups") for c in arch.xpath(f"//field[@name='{champ}']")],
                             ["quincaillerie.group_quinc_proprietaire"])

    def test_emplacements_d_un_contact_dans_une_autre_societe(self):
        """Le champ a une valeur par société."""
        societe = self.env["res.company"].create({"name": "Seconde société"})
        self.responsable1.company_ids = [Command.link(societe.id)]
        ailleurs = self.env["stock.location"].create(
            {"name": "Ailleurs", "usage": "customer", "company_id": False})
        for champ in self.CHAMPS:
            with self.subTest(champ=champ):
                self._refuse(lambda: self._comme(self.client, self.responsable1).with_company(
                    societe).write({champ: ailleurs.id}))
                self._refuse(lambda: self._comme(
                    self.env["res.partner"], self.responsable1).with_company(
                        societe).create({"name": "x", champ: ailleurs.id}),
                    message="Seul le propriétaire")

    # --- Le rebut ---

    def _rebut(self, utilisateur, destination=None, **valeurs):
        vals = {"product_id": self.article.id, "scrap_qty": 2,
                "location_id": self.mag1.lot_stock_id.id, **valeurs}
        if destination:
            vals["scrap_location_id"] = destination.id
        return self._comme(self.env["stock.scrap"], utilisateur).create(vals)

    def test_rebut_hors_du_rebut(self):
        Emplacement = self.env["stock.location"]
        societe = self.env["res.company"].create({"name": "Seconde société"})
        self.responsable1.company_ids = [Command.link(societe.id)]
        commande = self._vend(2)
        livre = commande.picking_ids
        self._recoit(livre, self.magasinier1)
        avant = self._stock(self.article, self.mag1)
        interdits = {
            "clients": self.env.ref("stock.stock_location_customers"),
            "fournisseurs": self.env.ref("stock.stock_location_suppliers"),
            "client déguisé": Emplacement.create(
                {"name": "Comptoir", "usage": "customer", "scrap_location": True,
                 "company_id": self.company.id}),
            "transit": self.company.internal_transit_location_id,
            "stock": self.mag1.lot_stock_id,
            "rebut de l'autre magasin": Emplacement.create({
                "name": "Casse", "scrap_location": True,
                "location_id": self.mag2.lot_stock_id.id}),
            "rebut d'une autre société": Emplacement.search(
                [("scrap_location", "=", True), ("company_id", "=", societe.id)], limit=1),
        }
        for nom, destination in interdits.items():
            self.assertTrue(destination, nom)
            for utilisateur in self.livreurs:
                brouillon = self._rebut(utilisateur)
                for geste, action in {
                    "création": lambda: self._rebut(utilisateur, destination),
                    "depuis un bon livré": lambda: self._rebut(
                        utilisateur, destination, picking_id=livre.id),
                    "contexte": lambda: self._comme(
                        self.env["stock.scrap"], utilisateur).with_context(
                            default_scrap_location_id=destination.id).create({
                                "product_id": self.article.id, "scrap_qty": 2,
                                "location_id": self.mag1.lot_stock_id.id}),
                    "écriture": lambda: self._comme(brouillon, utilisateur).write(
                        {"scrap_location_id": destination.id}),
                    "copie": lambda: self._comme(brouillon, utilisateur).copy(
                        {"scrap_location_id": destination.id}),
                }.items():
                    with self.subTest(destination=nom, geste=geste,
                                      utilisateur=utilisateur.login):
                        self._refuse(action, UserError)
                # Préparé par un autre, il ne se valide pas davantage.
                if destination.company_id in (self.company, Emplacement.company_id):
                    brouillon.sudo().scrap_location_id = destination
                    for bouton in ("action_validate", "do_scrap"):
                        with self.subTest(destination=nom, bouton=bouton,
                                          utilisateur=utilisateur.login):
                            self._refuse(
                                getattr(self._comme(brouillon, utilisateur), bouton), UserError)
        self.env.invalidate_all()
        self.assertEqual(self._stock(self.article, self.mag1), avant)

    def test_rebut_permis(self):
        casse = self.env["stock.location"].create({
            "name": "Casse", "scrap_location": True, "location_id": self.mag1.lot_stock_id.id})
        for utilisateur in self.livreurs:
            for destination in (None, casse):
                with self.subTest(utilisateur=utilisateur.login, destination=destination):
                    rebut = self._rebut(utilisateur, destination)
                    rebut.action_validate()
                    self.assertEqual(rebut.state, "done")
        clients = self.env.ref("stock.stock_location_customers")
        rebut = self._rebut(self.patron, clients)
        rebut.action_validate()
        self.assertEqual(rebut.state, "done")
