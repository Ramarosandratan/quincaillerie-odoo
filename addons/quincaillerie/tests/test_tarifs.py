"""Le tarif du client fait le prix, et chaque rôle accorde les remises qui lui reviennent."""
from importlib.util import module_from_spec, spec_from_file_location

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged
from odoo.tools.misc import file_path

from ..models import sale_order
from .test_security import QuincSecurityCommon


class TarifsCommon(QuincSecurityCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.mag1 = cls._magasin("MAG1")
        cls.responsable2 = cls._cree_utilisateur(
            "r2", "quincaillerie.group_quinc_responsable", ["MAG2"])
        cls.vendeur2 = cls._cree_utilisateur("v2", "quincaillerie.group_quinc_vendeur", ["MAG2"])
        cls.public = cls.company.quinc_tarif_public_id
        cls.pro = cls.company.quinc_tarif_pro_id
        cls.article = cls._cree_article("Ciment")
        cls.client = cls.env["res.partner"].create(
            {"name": "Client de passage", "credit_limit": 10000000})
        cls.client_pro = cls.env["res.partner"].create({
            "name": "Entreprise", "property_product_pricelist": cls.pro.id,
            "credit_limit": 10000000})

    @classmethod
    def _cree_article(cls, nom, **valeurs):
        return cls.env["product.product"].create({
            "name": nom, "is_storable": True, "available_in_pos": True,
            "list_price": 10000, "standard_price": 7301,
            "taxes_id": [Command.clear()], **valeurs})

    def _valeurs(self, client=None, ligne=None, **valeurs):
        return {
            "partner_id": (client or self.client).id,
            "order_line": [Command.create({
                "product_id": self.article.id, "product_uom_qty": 2, **(ligne or {})})],
            **valeurs}

    def _devis(self, utilisateur, client=None, ligne=None, **valeurs):
        return self._comme(self.env["sale.order"], utilisateur).create(
            self._valeurs(client, ligne, **valeurs)).with_env(self.env)

    def _refuse(self, action, message=None):
        """L'action est refusée, et rien n'en reste."""
        with self.assertRaises(AccessError) as refus, self.env.cr.savepoint():
            action()
            self.env.flush_all()
        self.env.invalidate_all()
        if message:
            self.assertRegex(str(refus.exception), message)


@tagged("post_install", "-at_install")
class TestTarifs(TarifsCommon):
    # --- La mise en place ---

    def test_tarifs_en_place(self):
        self.assertEqual((self.public.name, self.pro.name), ("Public", "Professionnel"))
        self.assertFalse(self.public.item_ids)
        self.assertEqual(self.pro.item_ids.base, "list_price")
        self.assertTrue(self.vendeur1.has_group("product.group_product_pricelist"))
        for caisse in ("Caisse Magasin 1", "Caisse Magasin 2"):
            config = self._caisse(caisse)
            self.assertTrue(config.use_pricelist and config.restrict_price_control)
            self.assertEqual(config.pricelist_id, self.public)
            self.assertLessEqual(self.public | self.pro, config.available_pricelist_ids)

    def test_mise_en_place_relancee(self):
        """Rien en double, et les choix du propriétaire restent."""
        self.pro.item_ids.price_discount = 8
        self.pro.name = "Artisans"
        avant = self.env["product.pricelist"].with_context(active_test=False).search([])
        chemin = file_path("quincaillerie/migrations/18.0.1.4.0/post-migration.py")
        spec = spec_from_file_location("quinc_post_migration_tarifs", chemin)
        script = module_from_spec(spec)
        spec.loader.exec_module(script)
        script._installe_les_tarifs(self.env)
        self.company._quinc_setup_tarifs()
        self.assertEqual(
            self.env["product.pricelist"].with_context(active_test=False).search([]), avant)
        self.assertEqual(self.pro.item_ids.price_discount, 8)

    def test_mise_a_jour_garde_les_remises_en_place(self):
        """Les devis d'avant le contrôle gardent leur remise."""
        devis = self._devis(self.responsable1, ligne={"discount": 10})
        self.env.flush_all()
        self.env.cr.execute("UPDATE sale_order_line SET quinc_prix_verifie = NULL")
        self.env.invalidate_all()
        ligne = self._comme(devis.order_line, self.vendeur1)
        self._refuse(lambda: ligne.write({"product_uom_qty": 5}))
        spec = spec_from_file_location("quinc_post_migration_prix", file_path(
            "quincaillerie/migrations/18.0.1.4.0/post-migration.py"))
        script = module_from_spec(spec)
        spec.loader.exec_module(script)
        script._note_les_prix_en_place(self.env)
        ligne.write({"product_uom_qty": 5})
        self.assertEqual(devis.amount_total, 45000)

    # --- Le tarif du client ---

    def test_prix_du_tarif_du_client(self):
        for utilisateur in (self.vendeur1, self.responsable1, self.patron):
            for client, prix in ((self.client_pro, 9500), (self.client, 10000)):
                with self.subTest(utilisateur=utilisateur.login, client=client.name):
                    ligne = self._devis(utilisateur, client).order_line
                    self.assertEqual((ligne.price_unit, ligne.discount), (prix, 0))

    def test_tarif_en_ariary_entiers(self):
        self.article.list_price = 1990
        self.assertEqual(
            self._devis(self.vendeur1, self.client_pro).order_line.price_unit, 1891)

    def test_choisir_le_tarif_d_un_client(self):
        """Responsable et propriétaire le choisissent, les autres le lisent."""
        for utilisateur in (self.responsable1, self.patron):
            for liste in (self.pro, self.public):
                self._comme(self.client, utilisateur).write(
                    {"property_product_pricelist": liste.id})
                self.assertEqual(self.client.property_product_pricelist, liste)
            self.assertTrue(self._comme(self.env["res.partner"], utilisateur).create(
                {"name": "x", "property_product_pricelist": self.pro.id}))
        # Même si on leur ouvre un jour l'écriture des contacts.
        restreints = self.vendeur1 | self.magasinier1
        restreints.groups_id += self.env.ref("base.group_partner_manager")
        for utilisateur in restreints:
            Client = self._comme(self.env["res.partner"], utilisateur)
            self.assertEqual(self._comme(
                self.client_pro, utilisateur).property_product_pricelist.id, self.pro.id)
            for champ in ("property_product_pricelist", "specific_property_product_pricelist"):
                tarif = {champ: self.pro.id}
                with self.subTest(utilisateur=utilisateur.login, champ=champ):
                    self._refuse(lambda: self._comme(self.client, utilisateur).write(tarif))
                    self._refuse(lambda: self._comme(
                        self.client | self.client_pro, utilisateur).write(tarif))
                    self._refuse(lambda: Client.create({"name": "x", **tarif}))
                    self._refuse(lambda: Client.with_context(
                        **{f"default_{champ}": self.pro.id}).create({"name": "x"}))
                    self._refuse(lambda: self._comme(
                        self.client_pro, utilisateur).copy(tarif))
            copie = self._comme(self.client_pro, utilisateur).copy()
            self.assertEqual(copie.sudo().property_product_pricelist, self.public)
            self._comme(self.client_pro, utilisateur).write(
                {"phone": "x", "property_product_pricelist": self.pro.id})
            contact = Client.create({"name": "Contact", "parent_id": self.client_pro.id})
            self.assertEqual(contact.sudo().property_product_pricelist, self.pro)

    def test_tarif_sur_le_cout_refuse(self):
        regle = {"pricelist_id": self.pro.id, "compute_price": "formula",
                 "base": "standard_price", "price_markup": 10}
        for Regle in (self._comme(self.env["product.pricelist.item"], self.patron),
                      self.env["product.pricelist.item"]):
            with self.assertRaisesRegex(UserError, "ne se calcule pas sur le coût"):
                Regle.create(regle)
            with self.assertRaisesRegex(UserError, "ne se calcule pas sur le coût"):
                Regle.with_context(default_base="standard_price").create(
                    {"pricelist_id": self.pro.id})
            with self.assertRaisesRegex(UserError, "ne se calcule pas sur le coût"):
                self.pro.item_ids.with_env(Regle.env).write({"base": "standard_price"})
        with self.assertRaisesRegex(UserError, "ne se calcule pas sur le coût"):
            self._comme(self.env["product.pricelist"], self.patron).create(
                {"name": "x", "item_ids": [Command.create(
                    {"compute_price": "formula", "base": "standard_price"})]})

    # --- Les prix et les remises d'un devis ---

    def test_vendeur_ne_change_ni_prix_ni_remise(self):
        devis = self._devis(self.vendeur1)
        ligne = devis.order_line
        Devis, Ligne = self.env["sale.order"], self.env["sale.order.line"]
        neuve = {"order_id": devis.id, "product_id": self.article.id}
        for champs in ({"price_unit": 9000}, {"price_unit": 11000}, {"discount": 5},
                       {"price_unit": 9000, "technical_price_unit": 9000}):
            defauts = {f"default_{champ}": valeur for champ, valeur in champs.items()}
            vu = self._comme(ligne, self.vendeur1)
            for geste, action in {
                "écriture": lambda: vu.write(champs),
                "à travers le devis": lambda: self._comme(devis, self.vendeur1).write(
                    {"order_line": [Command.update(ligne.id, champs)]}),
                "création": lambda: self._comme(Ligne, self.vendeur1).create(
                    {**neuve, **champs}),
                "lot créé": lambda: self._comme(Ligne, self.vendeur1).create(
                    [neuve, {**neuve, **champs}]),
                "devis neuf": lambda: self._devis(self.vendeur1, ligne=champs),
                "contexte": lambda: self._comme(Ligne, self.vendeur1).with_context(
                    **defauts).create(neuve),
                "marque imitée": lambda: vu.with_context(**{
                    sale_order.CLE_PRIX: str(sale_order.MARQUE_PRIX),
                    "sale_write_from_compute": True}).write(champs),
                "copie de ligne": lambda: vu.copy({**neuve, **champs}),
                "copie de devis": lambda: self._comme(devis, self.vendeur1).copy(
                    {"order_line": [Command.create({**neuve, **champs})]}),
                "acompte": lambda: vu.write({**champs, "is_downpayment": True}),
            }.items():
                if geste == "acompte" and "discount" in champs:
                    continue
                with self.subTest(geste=geste, champs=champs):
                    self._refuse(action)
            # Odoo ne passe pas ces valeurs par défaut du devis à ses lignes.
            neuf = self._comme(Devis, self.vendeur1).with_context(**defauts).create(
                self._valeurs())
            self.assertEqual((neuf.order_line.price_unit, neuf.order_line.discount), (10000, 0))
            with self.subTest(geste="magasinier", champs=champs):
                self._refuse(lambda: self._comme(ligne, self.magasinier1).write(champs))
        self.assertEqual((ligne.price_unit, ligne.discount), (10000, 0))
        self._comme(ligne, self.vendeur1).write(
            {"product_uom_qty": 7, "price_unit": 10000, "discount": 0})
        self.assertEqual((ligne.product_uom_qty, devis.amount_total), (7, 70000))

    def test_vendeur_ne_choisit_pas_le_tarif(self):
        devis = self._devis(self.vendeur1)
        force = {"pricelist_id": self.pro.id}
        vu = self._comme(devis, self.vendeur1)
        Devis = self._comme(self.env["sale.order"], self.vendeur1)
        self._refuse(lambda: vu.write(force), "tarif")
        self._refuse(lambda: vu.write({"pricelist_id": False}), "tarif")
        self._refuse(lambda: vu.copy(force), "tarif")
        self._refuse(lambda: Devis.create(self._valeurs(**force)), "tarif")
        self._refuse(lambda: Devis.with_context(
            default_pricelist_id=self.pro.id).create(self._valeurs()), "tarif")
        self._refuse(lambda: Devis.create(
            [self._valeurs(), self._valeurs(**force)]), "tarif")
        self._refuse(lambda: self._comme(devis, self.magasinier1).write(force), "tarif")
        # Le responsable, si ; une copie faite par le vendeur reprend celui du client.
        self._comme(devis, self.responsable1).write(force)
        self._comme(devis, self.responsable1).action_update_prices()
        self.assertEqual(devis.order_line.price_unit, 9500)
        copie = self._comme(devis, self.vendeur1).copy().sudo()
        self.assertEqual((copie.pricelist_id, copie.order_line.price_unit), (self.public, 10000))

    def test_changer_de_client_change_les_prix(self):
        """Sinon, un devis fait pour un professionnel donnerait son prix à un autre."""
        for etat in ("draft", "sent"):
            devis = self._devis(self.vendeur1, self.client_pro)
            devis.state = etat
            self._comme(devis, self.vendeur1).write({"partner_id": self.client.id})
            with self.subTest(etat=etat):
                self.assertEqual(
                    (devis.pricelist_id, devis.order_line.price_unit), (self.public, 10000))
        # La remise accordée à un client ne passe pas au suivant.
        devis = self._devis(self.responsable1, ligne={"discount": 10})
        autre = self.env["res.partner"].create({"name": "Autre", "credit_limit": 10000000})
        self._comme(devis, self.vendeur1).write({"partner_id": autre.id})
        self.assertEqual(devis.order_line.discount, 0)
        self._comme(devis, self.vendeur1).action_confirm()
        self._refuse(lambda: self._comme(devis, self.vendeur1).write(
            {"partner_id": self.client_pro.id}))

    def test_remise_accordee_gardee(self):
        """Le vendeur modifie le reste de la ligne sans la perdre ni l'étendre."""
        devis = self._devis(self.responsable1, ligne={"discount": 10})
        ligne = devis.order_line
        vue = self._comme(ligne, self.vendeur1)
        vue.write({"product_uom_qty": 5, "name": "Ciment gris"})
        self.assertEqual((ligne.discount, devis.amount_total), (10, 45000))
        self._refuse(lambda: vue.write({"discount": 5}))
        cher = self._cree_article("Perceuse", list_price=90000)
        self._refuse(lambda: vue.write({"product_id": cher.id}))
        # Prix de vente changé depuis : le devis garde le sien, puis suit.
        self.article.list_price = 12000
        self._comme(ligne, self.vendeur1).write({"name": "Ciment"})
        self.assertEqual(ligne.price_unit, 10000)
        self._comme(ligne, self.vendeur1).write({"product_uom_qty": 6})
        self.assertEqual((ligne.price_unit, ligne.discount), (12000, 10))

    def test_prix_de_gros_non_garde(self):
        """Un prix par quantité ne survit pas à la baisse de la quantité."""
        self.env["product.pricelist.item"].create({
            "pricelist_id": self.public.id, "compute_price": "fixed", "fixed_price": 6000,
            "applied_on": "1_product", "product_tmpl_id": self.article.product_tmpl_id.id,
            "min_quantity": 100})
        ligne = self._devis(self.vendeur1, ligne={"product_uom_qty": 100}).order_line
        self.assertEqual(ligne.price_unit, 6000)
        vue = self._comme(ligne, self.vendeur1)
        # Odoo ne recalcule plus un prix qu'il croit saisi à la main.
        vue.write({"price_unit": 6000, "technical_price_unit": 1})
        self._refuse(lambda: vue.write({"product_uom_qty": 1}))

    def test_remise_du_responsable_plafonnee(self):
        for utilisateur, permis, refuses in (
                (self.responsable1, ({"discount": 10}, {"price_unit": 9000},
                                     {"price_unit": 9500, "discount": 5}),
                 ({"discount": 11}, {"price_unit": 8900}, {"price_unit": 9000, "discount": 5},
                  {"price_unit": -1})),
                (self.patron, ({"discount": 30}, {"price_unit": 1}), ())):
            for champs in permis:
                with self.subTest(utilisateur=utilisateur.login, champs=champs):
                    self._devis(utilisateur, ligne=champs)
                    self._comme(self._devis(self.patron, warehouse_id=self.mag1.id).order_line,
                                utilisateur).write(champs)
            for champs in refuses:
                ligne = self._devis(self.responsable1).order_line
                vue = self._comme(ligne, utilisateur)
                with self.subTest(utilisateur=utilisateur.login, champs=champs):
                    self._refuse(lambda: vue.write(champs), "10 %")
                    self._refuse(lambda: self._devis(utilisateur, ligne=champs), "10 %")
                    self._refuse(lambda: vue.with_context(**{
                        f"default_{c}": v for c, v in champs.items()}).create({
                            "order_id": ligne.order_id.id, "product_id": self.article.id}),
                        "10 %")
                    self._refuse(lambda: vue.copy(
                        {"order_id": ligne.order_id.id, **champs}), "10 %")
        # La remise s'ajoute au tarif du client, qui n'en est pas une.
        self._devis(self.responsable1, self.client_pro, ligne={"discount": 10})
        self._refuse(lambda: self._devis(
            self.responsable1, self.client_pro, ligne={"discount": 11}))

    def test_remise_sur_un_lot_des_deux_magasins(self):
        lignes = self._devis(self.vendeur1).order_line | self._devis(self.vendeur2).order_line
        for utilisateur in (self.responsable1, self.responsable2, self.vendeur1):
            self._refuse(lambda: self._comme(lignes, utilisateur).write({"discount": 5}))
        self.assertEqual(lignes.mapped("discount"), [0, 0])

    def test_remise_globale(self):
        """L'assistant d'Odoo : par ligne, le plafond joue ; en ligne négative, refus."""
        devis = self._devis(self.responsable1)
        Assistant = self._comme(self.env["sale.order.discount"], self.responsable1)
        self.company.sale_discount_product_id = self._cree_article(
            "Remise", type="service", is_storable=False, list_price=0)
        for genre, valeurs in (("sol_discount", {"discount_percentage": 0.2}),
                               ("so_discount", {"discount_percentage": 0.05}),
                               ("amount", {"discount_amount": 500})):
            with self.subTest(genre=genre):
                self._refuse(lambda: Assistant.create({
                    "sale_order_id": devis.id, "discount_type": genre, **valeurs}
                ).action_apply_discount())
        Assistant.create({"sale_order_id": devis.id, "discount_type": "sol_discount",
                          "discount_percentage": 0.1}).action_apply_discount()
        self.assertEqual(devis.order_line.discount, 10)

    def test_articles_optionnels(self):
        """Le client les ajoute lui-même au devis, au prix qu'ils portent."""
        devis = self._devis(self.vendeur1)
        valeurs = {"order_id": devis.id, "product_id": self.article.id}
        Option = self.env["sale.order.option"]
        option = self._comme(Option, self.vendeur1).create(valeurs).with_env(self.env)
        self.assertEqual(option.price_unit, 10000)
        for champs in ({"price_unit": 1}, {"discount": 20}):
            for utilisateur in (self.vendeur1, self.responsable1):
                with self.subTest(utilisateur=utilisateur.login, champs=champs):
                    self._refuse(lambda: self._comme(option, utilisateur).write(champs))
                    self._refuse(lambda: self._comme(Option, utilisateur).create(
                        {**valeurs, **champs}))
                    self._refuse(lambda: self._comme(Option, utilisateur).with_context(**{
                        f"default_{c}": v for c, v in champs.items()}).create(valeurs))
                    self._refuse(lambda: self._comme(option, utilisateur).copy(
                        {"order_id": devis.id, **champs}))
        self._comme(option, self.vendeur1).write({"quantity": 3})
        self._comme(option, self.responsable1).write({"discount": 10})
        self._comme(option, self.vendeur1).write({"quantity": 4})
        self.assertEqual(option.discount, 10)
        self._comme(option, self.vendeur1).add_option_to_order()
        self.assertEqual(option.line_id.discount, 10)

    def test_copie_au_tarif_du_jour(self):
        devis = self._devis(self.patron, ligne={"discount": 30}, warehouse_id=self.mag1.id)
        self.article.list_price = 12000
        for utilisateur in (self.vendeur1, self.responsable1):
            ligne = self._comme(devis, utilisateur).copy().sudo().order_line
            self.assertEqual((ligne.price_unit, ligne.discount), (12000, 0))
        ligne = self._comme(devis, self.patron).copy().sudo().order_line
        self.assertEqual((ligne.price_unit, ligne.discount), (10000, 30))

    def test_remise_affichee_par_la_liste(self):
        """Une règle « Remise » du propriétaire se lit dans la ligne si l'option d'Odoo
        est active : ce n'est pas une remise du vendeur."""
        self.pro.item_ids.write({"compute_price": "percentage", "percent_price": 20,
                                 "price_discount": 0, "price_round": 0})
        for option in (False, True):
            if option:
                self.env.ref("base.group_user")._apply_group(
                    self.env.ref("sale.group_discount_per_so_line"))
            devis = self._devis(self.vendeur1, self.client_pro)
            with self.subTest(option=option):
                self.assertEqual(devis.order_line.discount, 20 if option else 0)
                self.assertEqual(devis.amount_total, 16000)
                self._comme(devis.order_line, self.vendeur1).write({"product_uom_qty": 3})
                self._comme(devis, self.vendeur1).action_update_prices()
                self.assertEqual(devis.amount_total, 24000)

    # --- Les acomptes et le prix « déjà accordé » ---

    def test_acompte_transforme_en_article(self):
        """L'article à 1 Ar posé en acompte, puis changé en ligne ordinaire."""
        for utilisateur in (self.vendeur1, self.responsable1):
            devis = self._devis(self.vendeur1)
            Ligne = self._comme(self.env["sale.order.line"], utilisateur)
            piege = {"order_id": devis.id, "product_id": self.article.id,
                     "is_downpayment": True, "product_uom_qty": 0, "price_unit": 1,
                     "technical_price_unit": 77}
            with self.subTest(utilisateur=utilisateur.login):
                self._refuse(lambda: Ligne.create(piege), "acomptes")
                # Même si une telle ligne existe déjà, elle ne devient pas un article.
                ligne = self._comme(self.env["sale.order.line"].create(piege), utilisateur)
                self._refuse(lambda: ligne.write({"product_uom_qty": 10}), "acomptes")
                self._refuse(lambda: ligne.write({"is_downpayment": False}), "acomptes")
                # Ni par une écriture du système : son prix n'a été accordé par personne.
                self.env.cr.execute(
                    "UPDATE sale_order_line SET is_downpayment = false WHERE id = %s",
                    [ligne.id])
                self.env.invalidate_all()
                self.assertFalse(ligne.sudo().quinc_prix_verifie)
                self._refuse(lambda: ligne.write({"product_uom_qty": 10}), "tarif")

    def test_ligne_sans_article(self):
        for utilisateur in (self.vendeur1, self.responsable1):
            devis = self._devis(self.vendeur1)
            Ligne = self._comme(self.env["sale.order.line"], utilisateur)
            for montants in ({"product_uom_qty": 1, "price_unit": -15000},
                             {"product_uom_qty": 1, "price_unit": 500}, {}):
                valeurs = {"is_downpayment": True, "name": "Acompte", **montants}
                with self.subTest(utilisateur=utilisateur.login, montants=montants):
                    self._refuse(lambda: Ligne.create({"order_id": devis.id, **valeurs}),
                                 "acomptes")
                    self._refuse(lambda: self._comme(devis, utilisateur).write(
                        {"order_line": [Command.create(valeurs)]}), "acomptes")
            self.assertEqual(devis.amount_total, 20000)
            Ligne.create({"order_id": devis.id, "display_type": "line_note", "name": "Note"})

    def test_acompte_reserve_au_proprietaire(self):
        """Rôles × création, écriture, copie, valeur par défaut."""
        devis = self._devis(self.vendeur1)
        ligne = devis.order_line
        acompte = self.env["sale.order.line"].create({
            "order_id": devis.id, "name": "Acompte", "is_downpayment": True,
            "product_uom_qty": 0, "price_unit": 3000})
        neuve = {"order_id": devis.id, "product_id": self.article.id}
        for utilisateur in (self.vendeur1, self.responsable1, self.magasinier1):
            Ligne = self._comme(self.env["sale.order.line"], utilisateur)
            for geste, action in {
                "création": lambda: Ligne.create({**neuve, "is_downpayment": True}),
                "écriture": lambda: self._comme(ligne, utilisateur).write(
                    {"is_downpayment": True}),
                "à travers le devis": lambda: self._comme(devis, utilisateur).write(
                    {"order_line": [Command.update(ligne.id, {"is_downpayment": True})]}),
                "copie": lambda: self._comme(ligne, utilisateur).copy(
                    {**neuve, "is_downpayment": True}),
                "copie d'un acompte": lambda: self._comme(acompte, utilisateur).copy(
                    {"order_id": devis.id}),
                "contexte": lambda: Ligne.with_context(
                    default_is_downpayment=True).create(neuve),
                "montant": lambda: self._comme(acompte, utilisateur).write(
                    {"price_unit": -15000}),
                "quantité": lambda: self._comme(acompte, utilisateur).write(
                    {"product_uom_qty": -1}),
                "livré": lambda: self._comme(acompte, utilisateur).write(
                    {"qty_delivered": 1}),
            }.items():
                with self.subTest(utilisateur=utilisateur.login, geste=geste):
                    self._refuse(action)
        self.env["ir.default"].set(
            "sale.order.line", "is_downpayment", True, user_id=self.vendeur1.id)
        self._refuse(lambda: self._devis(self.vendeur1), "acomptes")

    def test_assistant_d_acompte(self):
        for utilisateur in (self.vendeur1, self.responsable1):
            devis = self._devis(self.vendeur1)
            self._comme(devis, self.vendeur1).action_confirm()
            Assistant = self._comme(
                self.env["sale.advance.payment.inv"], utilisateur).with_context(
                    active_model="sale.order", active_ids=devis.ids, active_id=devis.id)
            for mode, valeurs in (("percentage", {"amount": 50}),
                                  ("fixed", {"fixed_amount": 500})):
                with self.subTest(utilisateur=utilisateur.login, mode=mode):
                    self._refuse(lambda: Assistant.create(
                        {"advance_payment_method": mode, **valeurs}).create_invoices(),
                        "Les acomptes se font avec le propriétaire")
            self.assertFalse(devis.invoice_ids)
        self._comme(self.env["sale.advance.payment.inv"], self.patron).with_context(
            active_model="sale.order", active_ids=devis.ids, active_id=devis.id).create(
                {"advance_payment_method": "percentage", "amount": 50}).create_invoices()
        self.assertEqual(devis.invoice_ids.amount_total, 10000)

    def test_note_du_prix_reservee_au_serveur(self):
        """C'est elle qui dit qu'un prix a été accordé, et par qui."""
        devis = self._devis(self.responsable1, ligne={"discount": 10})
        ligne = devis.order_line
        self.assertEqual(ligne.quinc_prix_verifie["par"], self.responsable1.id)
        self._comme(ligne, self.vendeur1).write({"product_uom_qty": 5})
        self.assertEqual(ligne.quinc_prix_verifie["par"], self.responsable1.id)
        note = {**ligne.quinc_prix_verifie, "prix": 1}
        option = self._comme(self.env["sale.order.option"], self.vendeur1).create(
            {"order_id": devis.id, "product_id": self.article.id})
        neuve = {"order_id": devis.id, "product_id": self.article.id}
        for utilisateur in (self.vendeur1, self.responsable1, self.magasinier1):
            for vu in (self._comme(ligne, utilisateur), self._comme(option, utilisateur)):
                with self.subTest(utilisateur=utilisateur.login, modele=vu._name):
                    self._refuse(lambda: vu.write({"quinc_prix_verifie": note}))
                    self._refuse(lambda: vu.create({**neuve, "quinc_prix_verifie": note}))
                    self._refuse(lambda: vu.copy({**neuve, "quinc_prix_verifie": note}))
        for vu in (self._comme(ligne, self.vendeur1), self._comme(option, self.vendeur1)):
            creee = vu.with_context(default_quinc_prix_verifie=note).create(neuve).sudo()
            self.assertEqual(creee.quinc_prix_verifie["prix"], 10000)
        # Un prix posé sans contrôle, même en superutilisateur, n'est accordé par personne.
        neuf = self._devis(self.vendeur1).order_line
        neuf.with_user(self.vendeur1).sudo().write({"price_unit": 1})
        self._refuse(lambda: self._comme(neuf, self.vendeur1).write({"product_uom_qty": 9}))

    def test_ligne_remisee_vers_un_autre_devis(self):
        remisee = self._devis(self.responsable1, ligne={"discount": 10}).order_line
        autre = self._devis(self.vendeur1, self.env["res.partner"].create({"name": "Autre"}))
        self._refuse(lambda: self._comme(remisee, self.vendeur1).write({"order_id": autre.id}))
        option = self._comme(self.env["sale.order.option"], self.responsable1).create({
            "order_id": remisee.order_id.id, "product_id": self.article.id, "discount": 10})
        self._refuse(lambda: self._comme(option, self.vendeur1).write({"order_id": autre.id}))
        self.assertEqual(autre.amount_total, 20000)

    def test_quantite_negative_sur_un_devis(self):
        devis = self._devis(self.vendeur1)
        for utilisateur in (self.vendeur1, self.responsable1):
            self._refuse(lambda: self._comme(devis.order_line, utilisateur).write(
                {"product_uom_qty": -1}), "négative")
            self._refuse(lambda: self._comme(devis.order_line, utilisateur).create({
                "order_id": devis.id, "product_id": self.article.id, "product_uom_qty": -1}),
                "négative")

    def test_date_d_un_devis(self):
        """Une promotion terminée ne revient pas en changeant la date."""
        hier = fields.Datetime.subtract(fields.Datetime.now(), days=1)
        self.env["product.pricelist.item"].create({
            "pricelist_id": self.public.id, "compute_price": "fixed", "fixed_price": 6000,
            "date_end": fields.Datetime.subtract(hier, hours=1)})
        ancienne = fields.Datetime.subtract(hier, days=1)
        devis = self._devis(self.vendeur1)
        for utilisateur in (self.vendeur1, self.responsable1):
            vu = self._comme(devis, utilisateur)
            with self.subTest(utilisateur=utilisateur.login):
                self._refuse(lambda: vu.write({"date_order": ancienne}), "date")
                self._refuse(lambda: vu.copy({"date_order": ancienne}), "date")
                self._refuse(lambda: self._devis(utilisateur, date_order=ancienne), "date")
                self._refuse(lambda: vu.with_context(
                    default_date_order=ancienne).create(self._valeurs()), "date")
        self._comme(devis, self.vendeur1).write({"date_order": devis.date_order})
        self._comme(devis, self.vendeur1).action_confirm()
        self.assertEqual(self._devis(
            self.patron, date_order=ancienne, warehouse_id=self.mag1.id
        ).order_line.price_unit, 6000)

    def test_article_d_un_menu_remplace(self):
        """Une ligne de menu composé dont on change l'article perd le prix du menu."""
        vis = self._cree_article("Vis", list_price=500)
        lot = self.env["product.combo"].create({
            "name": "Vis", "combo_item_ids": [Command.create({"product_id": vis.id})]})
        panier = self._cree_article("Panier", type="combo", is_storable=False, list_price=500,
                                    combo_ids=[Command.set(lot.ids)])
        devis = self._devis(self.vendeur1, ligne={"product_id": panier.id})
        enfant = self._comme(self.env["sale.order.line"], self.vendeur1).create({
            "order_id": devis.id, "product_id": vis.id, "product_uom_qty": 2,
            "combo_item_id": lot.combo_item_ids.id, "linked_line_id": devis.order_line.id})
        self.assertEqual(devis.amount_total, 1000)
        self._refuse(lambda: enfant.write({"product_id": self.article.id}), "tarif")

    # --- Le plafond ---

    def test_plafond_regle_par_le_proprietaire(self):
        self.assertEqual(self.company.quinc_remise_max_responsable, 10)
        assistant = self._comme(self.env["quinc.remise.maximum"], self.patron).create({})
        self.assertEqual((assistant.company_id.id, assistant.remise), (self.company.id, 10))
        assistant.remise = 20
        assistant.action_enregistrer()
        self.assertEqual(self.company.quinc_remise_max_responsable, 20)
        self._devis(self.responsable1, ligne={"discount": 20})
        # Il ne reçoit pas pour autant toute la fiche de la société.
        for valeurs in ({"quinc_remise_max_responsable": 30}, {"name": "x"}):
            self._refuse(lambda: self._comme(self.company, self.patron).write(valeurs))
        for utilisateur in (self.responsable1, self.vendeur1, self.magasinier1):
            self._refuse(lambda: self._comme(
                self.env["quinc.remise.maximum"], utilisateur).create({"remise": 90}))
            # Sans rien enregistrer non plus : l'écran ne lui est pas ouvert.
            self._refuse(lambda: self._comme(
                self.env["quinc.remise.maximum"], utilisateur).onchange({}, [], {"remise": {}}))
            self._refuse(lambda: self._comme(
                self.company, utilisateur)._quinc_change_plafond(90))
        self.responsable1.groups_id += self.env.ref("base.group_erp_manager")
        for utilisateur in (self.responsable1, self.vendeur1):
            self._refuse(lambda: self._comme(self.company, utilisateur).write(
                {"quinc_remise_max_responsable": 90}))
        self._refuse(lambda: self._comme(self.env["res.company"], self.responsable1).create(
            {"name": "x", "quinc_remise_max_responsable": 90}))
        for valeur in (-1, 101):
            with self.assertRaises(ValidationError), self.env.cr.savepoint():
                self.company.quinc_remise_max_responsable = valeur

    def test_ecrans(self):
        """Le vendeur voit le prix et la remise sans pouvoir les changer."""
        for utilisateur, reserves in ((self.vendeur1, True), (self.responsable1, False),
                                      (self.patron, False)):
            vu = self._comme(self._devis(self.vendeur1), utilisateur)
            self.assertEqual(vu.quinc_prix_reserves, reserves)
            arch = vu.get_views([(False, "form")])["views"]["form"]["arch"]
            self.assertIn('name="discount"', arch)
            self.assertIn("quinc_prix_reserves", arch)
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "quincaillerie.action_quinc_remise_maximum")
        ecran = self._comme(self.env[action["res_model"]], self.patron).get_views(
            action["views"])["views"]["form"]["arch"]
        self.assertIn("action_enregistrer", ecran)
        menu = self.env.ref("quincaillerie.menu_quinc_ventes_remise")
        for utilisateur, visible in ((self.patron, True), (self.responsable1, False)):
            self.assertEqual(menu.id in self._comme(
                self.env["ir.ui.menu"], utilisateur)._visible_menu_ids(), visible)

    # --- Le coût ---

    def test_cout_jamais_lisible_par_le_devis(self):
        devis = self._devis(self.vendeur1, self.client_pro)
        self._comme(devis, self.vendeur1).action_confirm()
        cout, quantite = 7301, 2
        secrets = {cout, cout * quantite, 9500 - cout, (9500 - cout) * quantite}
        for utilisateur in (self.vendeur1, self.responsable1, self.magasinier1):
            for enregistrement in (devis, devis.order_line):
                vu = self._comme(enregistrement, utilisateur)
                champs = vu.fields_get(attributes=["type"])
                for nom in champs:
                    self.assertNotRegex(nom, "margin|purchase_price|cost")
                montants = [nom for nom, champ in champs.items()
                            if champ["type"] in ("float", "monetary")]
                self.assertIn("price_unit" if "price_unit" in champs else "amount_total",
                              montants)
                for nom, valeur in vu.read(montants)[0].items():
                    self.assertNotIn(round(abs(valeur)), secrets, nom)
            for chemin in ("product_id.standard_price", "product_template_id.standard_price"):
                with self.assertRaises(AccessError):
                    self._comme(devis.order_line, utilisateur).search([(chemin, "=", cout)])
        self.assertEqual(self._comme(self.article, self.patron).standard_price, cout)


class TaxesCommon(TarifsCommon):
    """Une taxe de 20 % hors prix sur l'article, et une position fiscale qui la retire."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        pays = cls.env.ref("base.mg").id
        groupe = cls.env["account.tax.group"].create(
            {"name": "Essai", "company_id": cls.company.id, "country_id": pays})
        cls.taxe, cls.autre_taxe = cls.env["account.tax"].create([{
            "name": nom, "type_tax_use": "sale", "amount": taux, "company_id": cls.company.id,
            "country_id": pays, "tax_group_id": groupe.id, "price_include_override": "tax_excluded",
        } for nom, taux in (("Taxe d'essai", 20), ("Petite taxe", 1))])
        cls.article.taxes_id = cls.taxe
        cls.exonere = cls.env["account.fiscal.position"].create({
            "name": "Exonéré", "company_id": cls.company.id,
            "tax_ids": [Command.create({"tax_src_id": cls.taxe.id})]})
        cls.client_exonere = cls.env["res.partner"].create({
            "name": "Ambassade", "credit_limit": 10000000,
            "property_account_position_id": cls.exonere.id})


@tagged("post_install", "-at_install")
class TestTaxesDuDevis(TaxesCommon):
    def test_taxes_non_modifiables(self):
        for utilisateur in (self.vendeur1, self.responsable1):
            devis = self._devis(utilisateur)
            ligne = self._comme(devis.order_line, utilisateur)
            self.assertEqual((ligne.tax_id, devis.amount_total), (self.taxe, 24000))
            Ligne = ligne.browse()
            neuve = {"order_id": devis.id, "product_id": self.article.id}
            for taxes in ([Command.clear()], [Command.set([])],
                          [Command.set(self.autre_taxe.ids)], [Command.unlink(self.taxe.id)]):
                sans = {"tax_id": taxes}
                for geste, action in {
                    "écriture": lambda: ligne.write(sans),
                    "avec la quantité": lambda: ligne.write({**sans, "product_uom_qty": 3}),
                    "à travers le devis": lambda: devis.with_user(utilisateur).write(
                        {"order_line": [Command.update(ligne.id, sans)]}),
                }.items():
                    with self.subTest(qui=utilisateur.login, geste=geste, taxes=taxes):
                        self._refuse(action, "taxes")
            for taxes in ([Command.clear()], [Command.set(self.autre_taxe.ids)]):
                sans = {"tax_id": taxes}
                for geste, action in {
                    "création": lambda: Ligne.create({**neuve, **sans}),
                    "devis neuf": lambda: self._devis(utilisateur, ligne=sans),
                    "contexte": lambda: Ligne.with_context(
                        default_tax_id=taxes).create(neuve),
                    "copie": lambda: ligne.copy({**neuve, **sans}),
                }.items():
                    with self.subTest(qui=utilisateur.login, geste=geste, taxes=taxes):
                        self._refuse(action, "taxes")
            ligne.write({"tax_id": [Command.set(self.taxe.ids)], "product_uom_qty": 3})
            self.assertEqual(devis.amount_total, 36000)
            self._comme(devis, utilisateur).action_confirm()
            self._refuse(lambda: ligne.write({"tax_id": [Command.clear()]}), "taxes")
            ligne.write({"product_uom_qty": 4})
            self.assertEqual((devis.state, devis.amount_total), ("sale", 48000))

    def test_position_fiscale_du_client(self):
        """La choisir à la main reviendrait à retirer les taxes."""
        force = {"fiscal_position_id": self.exonere.id}
        for utilisateur in (self.vendeur1, self.responsable1):
            devis = self._devis(utilisateur)
            vu = self._comme(devis, utilisateur)
            for geste, action in {
                "écriture": lambda: vu.write(force),
                "création": lambda: self._devis(utilisateur, **force),
                "contexte": lambda: vu.browse().with_context(
                    default_fiscal_position_id=self.exonere.id).create(self._valeurs()),
                "copie": lambda: vu.copy(force),
            }.items():
                with self.subTest(qui=utilisateur.login, geste=geste):
                    self._refuse(action, "position fiscale")
            vu.write({"fiscal_position_id": False, "client_order_ref": "x"})
            # Celle du client, elle, s'applique, et part avec lui.
            sans_taxe = self._devis(utilisateur, self.client_exonere)
            self.assertEqual(sans_taxe.amount_total, 20000)
            self._refuse(lambda: self._comme(sans_taxe, utilisateur).write(
                {"fiscal_position_id": False}), "position fiscale")
            self._comme(sans_taxe, utilisateur).write({"partner_id": self.client.id})
            self.assertEqual((sans_taxe.order_line.tax_id, sans_taxe.amount_total),
                             (self.taxe, 24000))
            self._comme(sans_taxe, utilisateur).write({"partner_id": self.client_exonere.id})
            self.assertEqual(sans_taxe.amount_total, 20000)

    def test_adresse_de_livraison_exoneree(self):
        """Celle du client compte ; celle d'un autre ne retire pas les taxes."""
        ailleurs = {"partner_shipping_id": self.client_exonere.id}
        for utilisateur in (self.vendeur1, self.responsable1):
            devis = self._devis(utilisateur)
            vu = self._comme(devis, utilisateur)
            self._refuse(lambda: vu.write(ailleurs), "position fiscale")
            self._refuse(lambda: self._devis(utilisateur, **ailleurs), "position fiscale")
        # Les devis d'abord : ceux d'après seraient livrés au dépôt d'office.
        devis, confirme = self._devis(self.vendeur1), self._devis(self.vendeur1)
        self._comme(confirme, self.vendeur1).action_confirm()
        self.assertEqual((devis | confirme).mapped("amount_total"), [24000, 24000])
        depot = self.env["res.partner"].create({
            "name": "Zone franche", "type": "delivery", "parent_id": self.client.id})
        depot.property_account_position_id = self.exonere
        livre = {"partner_shipping_id": depot.id}
        self._comme(devis, self.vendeur1).write(livre)
        self.assertEqual(devis.amount_total, 20000)
        self._refuse(lambda: self._comme(confirme, self.vendeur1).write(livre), "taxes")
        self.assertEqual(confirme.amount_total, 24000)

    def test_taxes_retirees_par_le_proprietaire(self):
        """Sa décision vaut pour ce devis et ce client, comme une remise."""
        devis = self._devis(self.vendeur1)
        self._comme(devis.order_line, self.patron).write({"tax_id": [Command.clear()]})
        self.assertEqual(devis.amount_total, 20000)
        vu = self._comme(devis, self.vendeur1)
        vu.order_line.write({"product_uom_qty": 3})
        self.assertEqual(devis.amount_total, 30000)
        self.assertEqual(vu.copy().amount_total, 36000)
        vu.write({"partner_id": self.client_pro.id})
        self.assertEqual((devis.order_line.price_unit, devis.amount_total), (9500, 34200))
        # Il choisit aussi la position fiscale ; le vendeur continue le devis.
        self._comme(devis, self.patron).write({"fiscal_position_id": self.exonere.id})
        self._comme(devis, self.patron).action_update_taxes()
        vu.order_line.write({"product_uom_qty": 1})
        self._comme(self.env["sale.order.line"], self.vendeur1).create(
            {"order_id": devis.id, "product_id": self.article.id})
        self.assertEqual(devis.amount_total, 19000)
        self.assertEqual(vu.copy().fiscal_position_id.id, False)

    def test_taxe_ajoutee_a_l_article(self):
        """Un devis d'avant garde ses taxes ; les mettre à jour reste permis."""
        self.article.taxes_id = False
        devis = self._devis(self.vendeur1)
        # Une note d'avant ce contrôle ne dit rien des taxes.
        note = dict(devis.order_line.quinc_prix_verifie)
        note.pop("taxes")
        devis.order_line.quinc_prix_verifie = note
        self.article.taxes_id = self.taxe
        vu = self._comme(devis, self.vendeur1)
        vu.order_line.write({"product_uom_qty": 3})
        self.assertEqual(devis.amount_total, 30000)
        vu.action_update_taxes()
        self.assertEqual(devis.amount_total, 36000)
        self._refuse(lambda: vu.order_line.write({"tax_id": [Command.clear()]}), "taxes")

    def test_article_optionnel_et_menu(self):
        devis = self._devis(self.vendeur1)
        option = self._comme(self.env["sale.order.option"], self.vendeur1).create(
            {"order_id": devis.id, "product_id": self.article.id})
        option.add_option_to_order()
        self.assertEqual(devis.amount_total, 36000)
        lot = self.env["product.combo"].create({
            "name": "x", "combo_item_ids": [Command.create({"product_id": self.article.id})]})
        menu = self._cree_article("Menu", type="combo", is_storable=False, list_price=500,
                                  combo_ids=[Command.set(lot.ids)])
        self.assertFalse(self._devis(
            self.vendeur1, ligne={"product_id": menu.id}).order_line.tax_id)

    def test_ecran_du_devis(self):
        """Par l'écran : les taxes se lisent sans se changer, et suivent l'article."""
        for utilisateur, reservees in (
                (self.vendeur1, True), (self.responsable1, True), (self.patron, False)):
            with self.subTest(qui=utilisateur.login):
                ecran = Form(self._comme(self.env["sale.order"], utilisateur))
                ecran.partner_id = self.client_exonere
                with ecran.order_line.new() as ligne:
                    ligne.product_id = self.article
                    if reservees:
                        with self.assertRaisesRegex(AssertionError, "not editable"):
                            ligne.tax_id.clear()
                # Le client change après la saisie des lignes.
                ecran.partner_id = self.client
                devis = ecran.save().with_env(self.env)
                if reservees:
                    self.assertEqual((devis.order_line.tax_id, devis.amount_total),
                                     (self.taxe, 12000))
                    self.assertFalse(devis.fiscal_position_id)
                ecran = Form(self._comme(devis, utilisateur))
                self.assertEqual(ecran.quinc_taxes_reservees, reservees)
                with ecran.order_line.edit(0) as ligne:
                    ligne.product_uom_qty = 5
                ecran.save()
                self.assertEqual(devis.order_line.product_uom_qty, 5)


@tagged("post_install", "-at_install")
class TestRemisesCaisse(TarifsCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.config = cls._caisse("Caisse Magasin 1")
        cls.session = cls.env["pos.session"].create({"config_id": cls.config.id})
        cls.session.set_opening_control(0, "")
        cls.especes = cls.config.payment_method_ids.filtered("is_cash_count")

    def _ligne(self, prix=10000, quantite=1, remise=0, **valeurs):
        total = round(prix * quantite * (1 - remise / 100))
        return {"product_id": self.article.id, "qty": quantite, "price_unit": prix,
                "discount": remise, "price_subtotal": total, "price_subtotal_incl": total,
                **valeurs}

    def _commande(self, *lignes, etat="paid", **valeurs):
        total = sum(ligne["price_subtotal_incl"] for ligne in lignes)
        self.numero = getattr(self, "numero", 0) + 1
        nom = f"quinc-tarif-{self.numero}"
        return {
            "uuid": nom, "name": nom, "session_id": self.session.id,
            "date_order": fields.Datetime.to_string(fields.Datetime.now()),
            "state": etat, "amount_tax": 0, "amount_total": total, "amount_paid": total,
            "amount_return": 0, "lines": [Command.create(ligne) for ligne in lignes],
            "payment_ids": [Command.create(
                {"amount": total, "payment_method_id": self.especes.id})], **valeurs}

    def _envoie(self, utilisateur, commande):
        self._comme(self.env["pos.order"], utilisateur).sync_from_ui([commande])
        return self.env["pos.order"].search([("uuid", "=", commande["uuid"])])

    def _refuse_envoi(self, utilisateur, commande, message=None):
        self._refuse(lambda: self._envoie(utilisateur, commande), message)
        self.assertFalse(self.env["pos.order"].search([("uuid", "=", commande["uuid"])]))

    def test_remise_a_la_caisse_verifiee_par_le_serveur(self):
        for utilisateur, remise in (
                (self.vendeur1, 20), (self.vendeur1, 1), (self.responsable1, 11)):
            with self.subTest(utilisateur=utilisateur.login, remise=remise):
                self._refuse_envoi(utilisateur, self._commande(self._ligne(remise=remise)))
        for utilisateur, remise in (
                (self.vendeur1, 0), (self.responsable1, 10), (self.patron, 40)):
            with self.subTest(utilisateur=utilisateur.login, remise=remise):
                vente = self._envoie(utilisateur, self._commande(self._ligne(remise=remise)))
                self.assertEqual(vente.state, "paid")

    def test_c_est_l_utilisateur_connecte_qui_compte(self):
        """Pas le nom que la caisse met sur la commande."""
        self._refuse_envoi(self.vendeur1, self._commande(
            self._ligne(remise=10), user_id=self.responsable1.id))

    def test_remise_deguisee(self):
        juste = self._ligne()
        for nom, commande in {
            "prix": self._commande(self._ligne(9000)),
            "sous-total": self._commande({**juste, "price_subtotal_incl": 100}),
            "total": self._commande(juste, amount_total=100, payment_ids=[Command.create(
                {"amount": 100, "payment_method_id": self.especes.id})]),
            "tarif choisi": self._commande(self._ligne(9500), pricelist_id=self.pro.id),
            "ligne négative": self._commande(juste, self._ligne(-5000)),
            "retour trop cher": self._commande(juste, self._ligne(50000, -1)),
            "marque": self._commande(self._ligne(9000, price_type="automatic")),
        }.items():
            with self.subTest(nom=nom):
                self._refuse_envoi(self.vendeur1, commande)
        self._refuse_envoi(self.responsable1, self._commande(self._ligne(8000)), "10 %")
        self._envoie(self.responsable1, self._commande(self._ligne(9000)))

    def test_ecritures_directes(self):
        """La même vente, sans passer par l'écran de caisse."""
        valeurs = {"session_id": self.session.id, "company_id": self.company.id,
                   "amount_tax": 0, "amount_total": 8000, "amount_paid": 8000,
                   "amount_return": 0,
                   "lines": [Command.create(self._ligne(remise=20))]}
        Commande = self._comme(self.env["pos.order"], self.vendeur1)
        # Une commande en cours n'est pas une vente : le contrôle est à l'encaissement.
        brouillon = Commande.create(valeurs)
        self._refuse(brouillon.action_pos_order_paid)
        for etat in ("paid", "done", "invoiced"):
            self._refuse(lambda: brouillon.write({"state": etat}))
            self._refuse(lambda: Commande.create({**valeurs, "state": etat}))
            self._refuse(lambda: Commande.with_context(default_state=etat).create(valeurs))
        payee = self._envoie(self.vendeur1, self._commande(self._ligne()))
        ligne = self._comme(payee.lines, self.vendeur1)
        for champs in ({"discount": 20}, {"price_unit": 1}, {"price_subtotal_incl": 1}):
            self._refuse(lambda: ligne.write(champs))
        self._refuse(lambda: ligne.create({"order_id": payee.id, **self._ligne(remise=20)}))
        self._refuse(lambda: ligne.copy({"order_id": payee.id, "discount": 20}))
        ligne.write({"customer_note": "Fragile"})

    def test_lot_de_commandes(self):
        """Une commande refusée annule son envoi ; la caisse les envoie une à une."""
        bonne, mauvaise = (self._commande(self._ligne(remise=r)) for r in (0, 20))
        self._refuse(lambda: self._comme(self.env["pos.order"], self.vendeur1).sync_from_ui(
            [bonne, mauvaise]))
        self.assertTrue(self._envoie(self.vendeur1, bonne))

    def test_tarif_du_client_a_la_caisse(self):
        """Un prix de liste n'est pas une remise ; il vaut pour ce client seulement."""
        vente = self._envoie(self.vendeur1, self._commande(
            self._ligne(9500), partner_id=self.client_pro.id, pricelist_id=self.pro.id))
        self.assertEqual(vente.state, "paid")
        self._refuse_envoi(self.vendeur1, self._commande(
            self._ligne(9500), partner_id=self.client.id, pricelist_id=self.pro.id))
        # Le responsable choisit le tarif, et remise dessus.
        self._envoie(self.responsable1, self._commande(
            self._ligne(9500, remise=10), pricelist_id=self.pro.id))

    def test_devis_encaisse(self):
        """Le prix convenu sur le devis vaut à la caisse, pour les quantités du devis."""
        devis = self._devis(self.responsable1, ligne={"discount": 10, "product_uom_qty": 2})
        ligne = devis.order_line
        lien = {"sale_order_origin_id": devis.id, "sale_order_line_id": ligne.id}
        self._refuse_envoi(self.vendeur1, self._commande(
            self._ligne(quantite=2, remise=15, **lien)))
        self._refuse_envoi(self.vendeur1, self._commande(
            self._ligne(quantite=3, remise=10, **lien)))
        autre = self._cree_article("Perceuse")
        self._refuse_envoi(self.vendeur1, self._commande(
            self._ligne(remise=10, **{**lien, "product_id": autre.id})))
        self._envoie(self.vendeur1, self._commande(self._ligne(quantite=2, remise=10, **lien)))
        self.assertEqual((devis.state, ligne.qty_invoiced), ("sale", 2))
        # Le même devis ne sert pas deux fois.
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne(remise=10, **lien)))

    def test_devis_en_carton_encaisse(self):
        """La caisse vend à l'unité ce que le devis compte par douzaine."""
        self.article.list_price = 833
        devis = self._devis(self.responsable1, ligne={
            "product_uom": self.env.ref("uom.product_uom_dozen").id,
            "product_uom_qty": 1, "price_unit": 9100})
        self._envoie(self.vendeur1, self._commande(self._ligne(
            758.33, 12, sale_order_origin_id=devis.id,
            sale_order_line_id=devis.order_line.id)))
        self.assertEqual(devis.order_line.qty_invoiced, 1)

    def test_retour_au_prix_paye(self):
        vente = self._envoie(self.responsable1, self._commande(self._ligne(remise=10)))
        lien = {"refunded_orderline_id": vente.lines.id}
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne(10000, -1, **lien)))
        self._envoie(self.vendeur1, self._commande(
            self._ligne(10000, -1, remise=10, **lien)))

    def _lien_d_acompte(self):
        acompte = self._cree_article("Acompte", type="service", is_storable=False, list_price=0)
        self.config.sudo().down_payment_product_id = acompte
        devis = self._devis(self.vendeur1)
        return {"product_id": acompte.id, "sale_order_origin_id": devis.id}

    def test_acompte(self):
        """Il se prend, se déduit et se rend avec le propriétaire."""
        lien = self._lien_d_acompte()
        devis = self.env["sale.order"].browse(lien["sale_order_origin_id"])
        self._envoie(self.patron, self._commande(self._ligne(3000, **lien)))
        ligne = devis.order_line.filtered("is_downpayment").filtered("product_id")
        self.assertEqual(ligne.price_unit, 3000)
        deduit = {**lien, "sale_order_line_id": ligne.id}
        vente = self._ligne(quantite=2, sale_order_origin_id=devis.id,
                            sale_order_line_id=devis.order_line[0].id)
        for utilisateur in (self.vendeur1, self.responsable1):
            for commande in (
                    self._commande(self._ligne(3000, **lien)),
                    self._commande(self._ligne(3000, **lien), etat="draft"),
                    self._commande(self._ligne(-3000, **lien)),
                    self._commande(vente, self._ligne(3000, -1, **deduit)),
                    # Un article ordinaire rattaché à l'acompte.
                    self._commande(self._ligne(sale_order_line_id=ligne.id))):
                self._refuse_envoi(utilisateur, commande,
                                   "Les acomptes se font avec le propriétaire")
        self._envoie(self.patron, self._commande(vente, self._ligne(3000, -1, **deduit)))

    # --- Les réglages de la caisse et la session ---

    def test_reglages_de_caisse_reserves(self):
        """Les réglages dont dépendent les prix, puis tous les autres."""
        for utilisateur in (self.vendeur1, self.responsable1, self.magasinier1):
            Config = self._comme(self.env["pos.config"], utilisateur)
            vue = self._comme(self.config, utilisateur)
            for champs in ({"down_payment_product_id": self.article.id},
                           {"tip_product_id": self.article.id}, {"iface_tipproduct": True},
                           {"pricelist_id": self.pro.id}, {"restrict_price_control": False},
                           {"use_pricelist": False}, {"cash_rounding": True}, {"name": "x"},
                           {"active": False},
                           {"available_pricelist_ids": [Command.clear()]},
                           {"session_ids": [Command.update(
                               self.session.id, {"start_at": "2020-01-01 00:00:00"})]}):
                with self.subTest(utilisateur=utilisateur.login, champs=champs):
                    self._refuse(lambda: vue.write(champs))
            with self.subTest(utilisateur=utilisateur.login):
                self._refuse(lambda: Config.create({"name": "Caisse pirate"}))
                self._refuse(lambda: Config.with_context(
                    default_restrict_price_control=False).create({"name": "Caisse pirate"}))
                self._refuse(vue.copy)
                self._refuse(vue.unlink)
        # Donc l'article à 1 Ar « d'acompte » et le professionnel d'office restent refusés.
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne(1)))
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne(9500)))
        self._comme(self.config, self.patron).write({"name": "Comptoir"})

    def test_moyens_de_paiement_reserves(self):
        """Un moyen de paiement désigne lui-même ses caisses ; coupures et imprimantes aussi
        se règlent hors de la fiche de la caisse."""
        self.session.sudo().action_pos_session_closing_control()
        avant = self.config.payment_method_ids
        lien = [Command.link(self.config.id)]
        fiches = (
            (self.especes, {"name": "Compte client", "split_transactions": True,
                            "config_ids": lien},
             ({"split_transactions": True}, {"journal_id": False}, {"active": False},
              {"config_ids": [Command.clear()]})),
            (self.env["pos.bill"].create({"name": "500", "value": 500}),
             {"name": "20000", "value": 1, "pos_config_ids": lien}, ({"value": 1},)),
            (self.env["pos.printer"].create({"name": "Cuisine"}), {"name": "x"},
             ({"name": "x"},)))
        for utilisateur in (self.responsable1, self.vendeur1, self.magasinier1):
            for fiche, neuve, ecritures in fiches:
                vue = self._comme(fiche, utilisateur)
                with self.subTest(utilisateur=utilisateur.login, modele=fiche._name):
                    self._refuse(lambda: vue.create(neuve))
                    self._refuse(lambda: vue.with_context(**{
                        f"default_{nom}": valeur for nom, valeur in neuve.items()
                        if nom != "name"}).create({"name": "x", "value": 1}
                                                  if fiche._name == "pos.bill"
                                                  else {"name": "x"}))
                    self._refuse(lambda: vue.copy(neuve))
                    self._refuse(vue.unlink)
                    for champs in ecritures:
                        self._refuse(lambda: vue.write(champs))
            self._refuse(lambda: self._comme(
                self.env["pos.bill"], utilisateur).name_create("5"))
        self.assertEqual(self.config.payment_method_ids, avant)
        self.assertNotIn("pay_later", avant.mapped("type"))
        self._comme(self.especes, self.patron).write({"name": "Liquide"})

    def test_caisse_reglee_depuis_une_autre_fiche(self):
        """Les autres modèles qui écrivent dans la caisse par une relation."""
        equipe = self.env["crm.team"].create({"name": "Comptoir"})
        vente = self._envoie(self.vendeur1, self._commande(self._ligne()))
        autre = self._caisse("Caisse Magasin 2")
        for utilisateur in (self.vendeur1, self.responsable1, self.magasinier1):
            with self.subTest(utilisateur=utilisateur.login):
                for commande in (
                        Command.link(self.config.id), Command.create({"name": "x"}),
                        Command.set(self.config.ids),
                        Command.update(self.config.id, {"pricelist_id": self.pro.id})):
                    self._refuse(lambda: self._comme(equipe, utilisateur).write(
                        {"pos_config_ids": [commande]}))
                self._refuse(lambda: self._comme(vente, utilisateur).write(
                    {"config_id": autre.id}))
        self.assertEqual(self.session.config_id, self.config)

    def test_caisse_sans_jeton(self):
        """Odoo en donne un à l'usage, quel que soit le vendeur."""
        self.env.cr.execute("UPDATE pos_config SET access_token = NULL")
        self.env.invalidate_all()
        self._comme(self.config, self.vendeur1)._notify("STATUS", {})
        self.assertTrue(self.config.access_token)

    def test_session_reservee_aux_boutons(self):
        pro = {"partner_id": self.client_pro.id, "pricelist_id": self.pro.id}
        for utilisateur in (self.vendeur1, self.responsable1, self.magasinier1):
            vue = self._comme(self.session, utilisateur)
            Session = self._comme(self.env["pos.session"], utilisateur)
            for champs in ({"start_at": "2020-01-01 00:00:00"}, {"state": "closed"},
                           {"config_id": self._caisse("Caisse Magasin 2").id},
                           {"stop_at": "2020-01-01 00:00:00"}, {"name": "x"},
                           {"user_id": self.patron.id}, {"cash_register_balance_start": 5}):
                with self.subTest(utilisateur=utilisateur.login, champs=champs):
                    self._refuse(lambda: vue.write(champs))
                    if "config_id" not in champs and "user_id" not in champs:
                        self._refuse(lambda: Session.create(
                            {"config_id": self.config.id, **champs}))
                    self._refuse(lambda: vue.copy(champs))
        self.assertGreater(self.session.start_at.year, 2020)
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne(1), **pro))

    def test_session_sans_valeur_par_defaut_du_client(self):
        self.session.sudo().action_pos_session_closing_control()
        self.assertEqual(self.session.state, "closed")
        self.env["ir.default"].set(
            "pos.session", "start_at", "2020-01-01 00:00:00", user_id=self.vendeur1.id)
        session = self._comme(self.env["pos.session"], self.vendeur1).with_context(
            default_start_at="2020-01-01 00:00:00", default_state="opened").create(
                {"config_id": self.config.id})
        self.assertEqual((session.state, session.start_at), ("opening_control", False))

    def test_ouverture_et_cloture(self):
        """Par les boutons, chaque rôle de vente ouvre, vend et clôture."""
        self.session.sudo().action_pos_session_closing_control()
        for utilisateur in (self.vendeur1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                self._comme(self.config, utilisateur).open_ui()
                self.session = self.config.current_session_id
                vue = self._comme(self.session, utilisateur)
                vue.set_opening_control(0, "Fond de caisse")
                self.assertEqual(
                    (vue.state, vue.opening_notes), ("opened", "Fond de caisse"))
                self._envoie(utilisateur, self._commande(self._ligne()))
                vue.post_closing_cash_details(vue.cash_register_balance_end)
                vue.update_closing_control_state_session("Rien à signaler")
                self.assertTrue(vue.close_session_from_ui()["successful"])
                self.assertEqual(self.session.state, "closed")

    def test_ventes_dans_une_session_cloturee(self):
        """Une vieille session donnerait ses vieux prix."""
        vieille = self.session
        vieille.sudo().action_pos_session_closing_control()
        valeurs = {"session_id": vieille.id, "company_id": self.company.id, "amount_tax": 0,
                   "amount_total": 10000, "amount_paid": 10000, "amount_return": 0,
                   "state": "paid", "lines": [Command.create(self._ligne())]}
        self._refuse(lambda: self._comme(
            self.env["pos.order"], self.vendeur1).create(valeurs), "clôturée")

    def test_pourboire(self):
        """Ce projet n'en a pas : la ligne se contrôle comme une autre."""
        pourboire = self._cree_article(
            "Pourboire", type="service", is_storable=False, list_price=0)
        self.config.sudo().write(
            {"iface_tipproduct": True, "tip_product_id": pourboire.id})
        for utilisateur in (self.vendeur1, self.responsable1):
            for prix, quantite in ((9000, -1), (-9000, 1)):
                self._refuse_envoi(utilisateur, self._commande(
                    self._ligne(), self._ligne(prix, quantite, product_id=pourboire.id)))
        self._refuse_envoi(self.vendeur1, self._commande(
            self._ligne(), self._ligne(500, product_id=pourboire.id)))

    def test_retour_d_un_service_sans_ticket(self):
        """Rien ne le montrerait dans le stock."""
        livraison = self._cree_article(
            "Livraison", type="service", is_storable=False, list_price=8000)
        for utilisateur in (self.vendeur1, self.responsable1):
            self._refuse_envoi(utilisateur, self._commande(
                self._ligne(8000, -1, product_id=livraison.id)), "stock")
        vente = self._envoie(self.vendeur1, self._commande(
            self._ligne(8000, product_id=livraison.id)))
        self._envoie(self.vendeur1, self._commande(self._ligne(
            8000, -1, product_id=livraison.id, refunded_orderline_id=vente.lines.id)))

    def test_retour_sans_ticket_avec_une_vente(self):
        """Il ferait baisser le ticket : 10 000 moins une peinture « rendue » à 9 000."""
        peinture = self._cree_article("Peinture", list_price=9000)
        rendu = {"product_id": peinture.id}
        for utilisateur in (self.vendeur1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                self._refuse_envoi(utilisateur, self._commande(
                    self._ligne(), self._ligne(9000, -1, **rendu)), "ne se mélange pas")
                # Seul, il reste permis ; on n'y ajoute pas une vente après coup.
                retour = self._envoie(utilisateur, self._commande(
                    self._ligne(9000, -1, **rendu)))
                self.assertEqual(retour.state, "paid")
                self._refuse(lambda: self._comme(retour.lines, utilisateur).create(
                    {"order_id": retour.id, **self._ligne()}))
                # Avec son ticket, il se mélange comme Odoo le permet.
                vente = self._envoie(utilisateur, self._commande(self._ligne(9000, **rendu)))
                rendu_lie = {**rendu, "refunded_orderline_id": vente.lines.id}
                self._refuse_envoi(utilisateur, self._commande(
                    self._ligne(), self._ligne(9000, -2, **rendu_lie)), "ne se mélange pas")
                echange = self._envoie(utilisateur, self._commande(
                    self._ligne(), self._ligne(9000, -1, **rendu_lie)))
                self.assertEqual((echange.state, echange.amount_total), ("paid", 1000))
        self._envoie(self.patron, self._commande(self._ligne(), self._ligne(9000, -1, **rendu)))

    def test_retour_sur_un_faux_ticket(self):
        """Le prix payé vient d'une vente encaissée, et ne se rembourse qu'une fois."""
        Commande = self._comme(self.env["pos.order"], self.vendeur1)
        cher = self._commande(self._ligne(900000), etat="draft", payment_ids=[], amount_paid=0)
        Commande.sync_from_ui([cher])
        fausse = self.env["pos.order"].search([("uuid", "=", cher["uuid"])])
        self.assertEqual(fausse.state, "draft")
        self._refuse_envoi(self.vendeur1, self._commande(
            self._ligne(900000, -1, refunded_orderline_id=fausse.lines.id)))
        chere = self._envoie(self.patron, self._commande(self._ligne(20000)))
        rendu = {"refunded_orderline_id": chere.lines.id}
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne(20000, -2, **rendu)))
        retour = self._envoie(self.vendeur1, self._commande(self._ligne(20000, -1, **rendu)))
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne(20000, -1, **rendu)))
        self._refuse(lambda: self._comme(retour.lines, self.vendeur1).write(
            {"refunded_orderline_id": False}), "ticket")

    def test_devis_detache_apres_l_encaissement(self):
        """Il servirait une seconde fois."""
        devis = self._devis(self.responsable1, ligne={"discount": 10, "product_uom_qty": 1})
        vente = self._envoie(self.vendeur1, self._commande(self._ligne(
            remise=10, sale_order_origin_id=devis.id, sale_order_line_id=devis.order_line.id)))
        for champ in ("sale_order_line_id", "sale_order_origin_id"):
            self._refuse(lambda: self._comme(vente.lines, self.vendeur1).write({champ: False}))
        self._refuse(lambda: self._comme(vente, self.vendeur1).write({"amount_total": 1}))

    def test_devis_au_prix_non_controle(self):
        devis = self._devis(self.vendeur1, ligne={"product_uom_qty": 1})
        self.env.cr.execute("UPDATE sale_order_line SET price_unit = 1 WHERE id = %s",
                            [devis.order_line.id])
        self.env.invalidate_all()
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne(
            1, sale_order_origin_id=devis.id, sale_order_line_id=devis.order_line.id)))

    def test_vendeur_au_prix_juste(self):
        """Ni moins cher, ni plus cher."""
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne(12000)))
        self._envoie(self.responsable1, self._commande(self._ligne(12000)))

    def test_prix_change_pendant_la_session(self):
        """La caisse garde les prix de son ouverture : la vente est acceptée et signalée."""
        self.session.start_at = fields.Datetime.subtract(fields.Datetime.now(), hours=2)
        hier = fields.Datetime.subtract(fields.Datetime.now(), days=1)
        self.env.cr.execute("UPDATE product_pricelist_item SET write_date = %s", [hier])
        self.env.invalidate_all()
        vente = self._envoie(self.vendeur1, self._commande(self._ligne()))
        self.assertFalse(vente.message_ids.filtered(lambda m: "ancien prix" in m.body))
        self._comme(self.article, self.patron).write({"list_price": 14000})
        # Un vendeur sans adresse e-mail ne peut pas envoyer de message : il vend quand même.
        self.vendeur1.partner_id.email = False
        self.env.flush_all()
        self.env.cr.precommit.run()
        vente = self._envoie(self.vendeur1, self._commande(self._ligne()))
        self.assertEqual(vente.state, "paid")
        self.assertEqual(
            len(vente.message_ids.filtered(lambda m: "ancien prix" in m.body)), 1)
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne(9000)))
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne(remise=20)))
        # Le nouveau prix vaut aussi, pour une caisse rechargée depuis.
        vente = self._envoie(self.vendeur1, self._commande(self._ligne(14000)))
        self.assertFalse(vente.message_ids.filtered(lambda m: "ancien prix" in m.body))
        # Une session ouverte après le changement n'a plus d'excuse.
        self.session.start_at = fields.Datetime.add(fields.Datetime.now(), hours=2)
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne()))

    def _recule_l_ouverture(self):
        """La session a ouvert il y a deux heures, après la création des tarifs."""
        self.session.start_at = fields.Datetime.subtract(fields.Datetime.now(), hours=2)
        self.env.cr.execute("UPDATE product_pricelist_item SET create_date = %s",
                            [fields.Datetime.subtract(fields.Datetime.now(), days=1)])
        self.env.invalidate_all()

    def test_tarif_change_pendant_la_session(self):
        """Le prix de l'ouverture est admis et signalé, le nouveau aussi, et aucun autre."""
        self._recule_l_ouverture()
        pro = {"partner_id": self.client_pro.id, "pricelist_id": self.pro.id}
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne(9300), **pro))
        # Deux changements : c'est l'état à l'ouverture qui compte, pas l'intermédiaire.
        for remise in (50, 3):
            self._comme(self.pro.item_ids, self.patron).write({"price_discount": remise})
        for prix in (1, 5000, 9499, 9600):
            for client in (pro, {}):
                with self.subTest(prix=prix, client=client):
                    self._refuse_envoi(self.vendeur1, self._commande(
                        self._ligne(prix), **client))
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne(9500)))
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne(remise=6), **pro))
        self._refuse_envoi(self.responsable1, self._commande(self._ligne(8500), **pro))
        for prix, ancien in ((9500, 1), (9700, 0)):
            vente = self._envoie(self.vendeur1, self._commande(self._ligne(prix), **pro))
            self.assertEqual(len(vente.message_ids.filtered(
                lambda m: "ancien prix" in m.body)), ancien)
        # La session suivante ne connaît plus que le nouveau.
        self.session.start_at = fields.Datetime.add(fields.Datetime.now(), hours=2)
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne(9500), **pro))

    def test_regle_ajoutee_ou_supprimee_pendant_la_session(self):
        self._recule_l_ouverture()
        pro = {"partner_id": self.client_pro.id, "pricelist_id": self.pro.id}
        self._comme(self.pro.item_ids, self.patron).unlink()
        self._comme(self.env["product.pricelist.item"], self.patron).create({
            "pricelist_id": self.pro.id, "compute_price": "fixed", "fixed_price": 8000,
            "applied_on": "1_product", "product_tmpl_id": self.article.product_tmpl_id.id})
        for prix in (8000, 9500):
            self._envoie(self.vendeur1, self._commande(self._ligne(prix), **pro))
        for prix in (1, 7600, 9000):
            self._refuse_envoi(self.vendeur1, self._commande(self._ligne(prix), **pro))

    def test_prix_et_tarif_changes_ensemble(self):
        """Les deux retrouvent leur valeur de l'ouverture."""
        self._recule_l_ouverture()
        self.env.flush_all()
        self.env.cr.precommit.run()
        self._comme(self.article, self.patron).write({"list_price": 20000})
        self._comme(self.pro.item_ids, self.patron).write({"price_discount": 10})
        self.env.flush_all()
        self.env.cr.precommit.run()
        pro = {"partner_id": self.client_pro.id, "pricelist_id": self.pro.id}
        for prix in (9500, 18000):
            self._envoie(self.vendeur1, self._commande(self._ligne(prix), **pro))
        self._refuse_envoi(self.vendeur1, self._commande(self._ligne(9000), **pro))

    def test_promotion_finie_et_date_de_vente(self):
        """La date que la caisse met sur la vente ne rouvre pas une promotion."""
        self._recule_l_ouverture()
        fin = fields.Datetime.subtract(fields.Datetime.now(), hours=5)
        promotion = self.env["product.pricelist.item"].create({
            "pricelist_id": self.public.id, "compute_price": "fixed", "fixed_price": 6000,
            "date_end": fin})
        self.env.cr.execute("UPDATE product_pricelist_item SET create_date = %s WHERE id = %s",
                            [fields.Datetime.subtract(fin, days=9), promotion.id])
        self.env.invalidate_all()
        self._refuse_envoi(self.vendeur1, self._commande(
            self._ligne(6000), date_order=fields.Datetime.to_string(
                fields.Datetime.subtract(fin, hours=1))))

    def test_historique_des_regles_ferme(self):
        self._comme(self.pro.item_ids, self.patron).write({"price_discount": 3})
        garde = self.env["quinc.regle.ancienne"].search([("regle", "=", self.pro.item_ids.id)])
        self.assertEqual(
            (garde[-1].valeurs["price_discount"], garde[-1].create_uid), (5, self.patron))
        for utilisateur in (self.vendeur1, self.responsable1, self.magasinier1, self.patron):
            vue = self._comme(garde, utilisateur)
            self._refuse(lambda: vue.write({"valeurs": {}}))
            self._refuse(lambda: vue.create(
                {"regle": 1, "pricelist_id": self.pro.id, "valeurs": {}}))
            self._refuse(vue.unlink)

    def test_supplement_d_un_menu_compose(self):
        """L'article à supplément ne se glisse pas dans un menu au prix de base."""
        vis = self._cree_article("Vis", list_price=6000)
        lot = self.env["product.combo"].create({
            "name": "Vis", "combo_item_ids": [
                Command.create({"product_id": vis.id}),
                Command.create({"product_id": self.article.id, "extra_price": 4000})]})
        panier = self._cree_article(
            "Panier", type="combo", is_storable=False, list_price=5000,
            combo_ids=[Command.set(lot.ids)])
        for article, prix, admis in ((vis, 5000, True), (self.article, 5000, False),
                                     (self.article, 9000, True)):
            cle = f"{article.id}-{prix}"
            commande = self._commande(
                {**self._ligne(0), "product_id": panier.id, "uuid": f"lot-{cle}",
                 "id": f"lot-{cle}", "combo_line_ids": [prix]},
                {**self._ligne(prix), "product_id": article.id, "uuid": f"art-{cle}",
                 "id": prix})
            if admis:
                self.assertEqual(self._envoie(self.vendeur1, commande).state, "paid")
            else:
                self._refuse_envoi(self.vendeur1, commande)

    def test_menu_compose(self):
        """Le prix d'un lot est réparti sur ses articles : c'est leur somme qui compte."""
        vis = self._cree_article("Vis", list_price=6000)
        lot = self.env["product.combo"].create({
            "name": "Vis", "combo_item_ids": [Command.create({"product_id": vis.id})]})
        panier = self._cree_article(
            "Panier", type="combo", is_storable=False, list_price=5000,
            combo_ids=[Command.set(lot.ids)])
        for prix, admis in ((5000, True), (4000, False)):
            parent = {**self._ligne(0), "product_id": panier.id, "uuid": f"lot-{prix}",
                      "id": f"pos.order.line_{prix}", "combo_line_ids": [prix]}
            enfant = {**self._ligne(prix), "product_id": vis.id, "uuid": f"vis-{prix}",
                      "id": prix}
            commande = self._commande(parent, enfant)
            if admis:
                self.assertEqual(self._envoie(self.vendeur1, commande).state, "paid")
            else:
                self._refuse_envoi(self.vendeur1, commande)

    def test_cloture_par_un_autre(self):
        """Le responsable clôture une caisse où le propriétaire a accordé plus que lui."""
        self._envoie(self.patron, self._commande(self._ligne(remise=40)))
        session = self._comme(self.session, self.responsable1)
        session.post_closing_cash_details(6000)
        self.assertTrue(session.close_session_from_ui()["successful"])

    def test_plafond_envoye_a_la_caisse(self):
        for utilisateur, plafond in (
                (self.vendeur1, 0), (self.responsable1, 10), (self.patron, 100)):
            donnees = self._comme(self.session, utilisateur).load_data([])
            self.assertEqual(
                donnees["pos.config"]["data"][0]["_quinc_remise_max"], plafond)


@tagged("post_install", "-at_install")
class TestTaxesALaCaisse(TaxesCommon):
    """Les taxes et la position fiscale d'une vente viennent du navigateur."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.config = cls._caisse("Caisse Magasin 1")
        cls.session = cls.env["pos.session"].create({"config_id": cls.config.id})
        cls.session.set_opening_control(0, "")
        cls.especes = cls.config.payment_method_ids.filtered("is_cash_count")

    _commande = TestRemisesCaisse._commande
    _envoie = TestRemisesCaisse._envoie
    _refuse_envoi = TestRemisesCaisse._refuse_envoi

    def _ligne(self, taxes=None, taux=20, quantite=1, **valeurs):
        """`taxes` : celles qu'envoie la caisse ; `taux` : ce qu'elle fait payer."""
        taxes = self.taxe if taxes is None else taxes
        total = 10000 * quantite
        return {"product_id": self.article.id, "qty": quantite, "price_unit": 10000,
                "discount": 0, "tax_ids": [Command.set(taxes.ids)], "price_subtotal": total,
                "price_subtotal_incl": total * (1 + taux / 100), **valeurs}

    def test_taxes_de_l_article(self):
        aucune = self.env["account.tax"]
        for utilisateur in (self.vendeur1, self.responsable1):
            vente = self._envoie(utilisateur, self._commande(self._ligne()))
            self.assertEqual(vente.amount_total, 12000)
            for nom, commande in {
                "sans taxe": self._commande(self._ligne(aucune, 0)),
                "autre taxe": self._commande(self._ligne(self.autre_taxe, 1)),
                "position choisie": self._commande(
                    self._ligne(taux=0), fiscal_position_id=self.exonere.id),
            }.items():
                with self.subTest(qui=utilisateur.login, nom=nom):
                    self._refuse_envoi(utilisateur, commande, "taxes")
            # Après coup, la clôture passerait d'autres taxes en comptabilité.
            self._refuse(lambda: self._comme(vente, utilisateur).write(
                {"fiscal_position_id": self.exonere.id}))
        self.assertTrue(self._envoie(self.patron, self._commande(self._ligne(aucune, 0))))

    def test_position_fiscale_du_client(self):
        vente = {"partner_id": self.client_exonere.id, "fiscal_position_id": self.exonere.id}
        self.assertTrue(self._envoie(self.vendeur1, self._commande(self._ligne(taux=0), **vente)))
        # Si la caisse ne connaît pas cette position, elle vend avec les taxes de l'article.
        self.assertTrue(self._envoie(self.vendeur1, self._commande(
            self._ligne(), partner_id=self.client_exonere.id)))
        self._refuse_envoi(self.vendeur1, self._commande(
            self._ligne(taux=0), **{**vente, "partner_id": self.client.id}), "taxes")

    def test_retour_avec_les_taxes_payees(self):
        vente = self._envoie(self.vendeur1, self._commande(self._ligne()))
        lien = {"refunded_orderline_id": vente.lines.id}
        self.article.taxes_id = self.autre_taxe
        self._refuse_envoi(self.vendeur1, self._commande(
            self._ligne(self.autre_taxe, 1, -1, **lien)), "taxes")
        self.assertEqual(self._envoie(self.vendeur1, self._commande(
            self._ligne(quantite=-1, **lien))).amount_total, -12000)

    def test_devis_encaisse_avec_ses_taxes(self):
        aucune = self.env["account.tax"]
        devis = self._devis(self.vendeur1, ligne={"product_uom_qty": 1})
        lien = {"sale_order_origin_id": devis.id, "sale_order_line_id": devis.order_line.id}
        self._refuse_envoi(
            self.vendeur1, self._commande(self._ligne(aucune, 0, **lien)), "taxes")
        self._comme(devis.order_line, self.patron).write({"tax_id": [Command.clear()]})
        # Un autre article du même ticket garde les siennes.
        self._refuse_envoi(self.vendeur1, self._commande(
            self._ligne(aucune, 0, **lien), self._ligne(aucune, 0)), "taxes")
        self.assertEqual(self._envoie(self.vendeur1, self._commande(
            self._ligne(aucune, 0, **lien), self._ligne())).amount_total, 22000)
        self.assertEqual(devis.state, "sale")
