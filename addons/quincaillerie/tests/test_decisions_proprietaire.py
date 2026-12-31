"""Ce que seul le propriétaire décide sur les fiches communes aux deux magasins :
unités de mesure, prix de vente, réglages de stock et d'achat des articles."""
from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import Form, tagged

from .test_achats import QuincAchatsCommon

REFUS = "Seul le propriétaire"


class QuincDecisionsCommon(QuincAchatsCommon):
    def _refuse(self, geste, enregistrements, utilisateur=None):
        """Le geste est refusé au responsable, avec notre message, et aux deux autres."""
        for qui in [utilisateur] if utilisateur else [
                self.responsable1, self.magasinier1, self.vendeur1]:
            with self.subTest(qui=qui.login), self.assertRaises(AccessError) as refus:
                geste(self._comme(enregistrements, qui))
                self.env.flush_all()
            if qui == self.responsable1 and hasattr(refus, "exception"):
                self.assertIn(REFUS, str(refus.exception))


@tagged("post_install", "-at_install")
class TestUnites(QuincDecisionsCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.metre = cls.env.ref("uom.product_uom_meter")
        cls.rouleau = cls.env.ref("quincaillerie.uom_rouleau_100m")

    def test_unite_modifiee_ne_cree_pas_de_stock(self):
        """Un rouleau de 1 000 m au lieu de 100 créait 900 m et divisait le coût."""
        cable = self._cree_article(
            "Câble test", uom_id=self.metre.id, uom_po_id=self.rouleau.id, standard_price=520)
        self.env["stock.quant"]._update_available_quantity(cable, self.mag1.lot_stock_id, 126)
        self._refuse(lambda u: u.write({"factor_inv": 1000}), self.rouleau)
        achat = self._commande(self.fournisseur, self.mag1, [(cable, 1, self.rouleau, 52000)])
        self._recoit(achat.picking_ids, self.magasinier1)
        self.assertEqual(self._stock(cable, self.mag1), 226)
        self.assertEqual(cable.standard_price, 520)

    def test_unites_reservees_au_proprietaire(self):
        valeurs = {"name": "Rouleau 25 m", "category_id": self.metre.category_id.id,
                   "uom_type": "bigger", "factor_inv": 25}
        libre = self.env["uom.uom"].create({**valeurs, "name": "Rouleau 30 m"})
        self._refuse(lambda u: u.write({"rounding": 1}), self.metre)
        self._refuse(lambda u: u.write({"active": False}), libre)
        self._refuse(lambda u: u.create(valeurs), self.env["uom.uom"])
        self._refuse(lambda u: u.unlink(), libre)

        categorie = self.env["uom.category"].create({"name": "Essai"})
        self._refuse(lambda c: c.write({"name": "Autre"}), categorie)
        self._refuse(lambda c: c.write({"uom_ids": [Command.update(
            self.rouleau.id, {"factor_inv": 1000})]}), self.metre.category_id)
        self._refuse(lambda c: c.create({"name": "Autre"}), self.env["uom.category"])
        self._refuse(lambda c: c.unlink(), categorie)

    def test_proprietaire_gere_les_unites(self):
        categorie = self._comme(self.env["uom.category"], self.patron).create({"name": "Essai"})
        unite = self._comme(self.env["uom.uom"], self.patron).create({
            "name": "Pièce d'essai", "category_id": categorie.id, "uom_type": "reference"})
        unite.write({"rounding": 1})
        categorie.write({"name": "Essai 2"})
        unite.unlink()
        categorie.unlink()


@tagged("post_install", "-at_install")
class TestFicheArticle(QuincDecisionsCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.metre = cls.env.ref("uom.product_uom_meter")
        cls.millimetre = cls.env.ref("uom.product_uom_millimeter")
        cls.visserie = cls.env.ref("quincaillerie.categ_visserie")
        cls.standard = cls.env["product.category"].create({
            "name": "Au coût standard", "property_cost_method": "standard"})
        cls.route = cls.env["stock.route"].search([
            ("supplied_wh_id", "=", cls.mag1.id), ("supplier_wh_id", "=", cls.mag2.id)], limit=1)
        # Sans mouvement ni stock : rien d'autre que notre règle ne refuse.
        cls.neuf = cls._cree_article(
            "Câble test", uom_id=cls.metre.id, uom_po_id=cls.metre.id, list_price=1500)
        cls.interdits = {
            "list_price": 1, "uom_po_id": cls.millimetre.id, "uom_id": cls.millimetre.id,
            "tracking": "serial", "purchase_method": "purchase",
            "route_ids": [Command.link(cls.route.id)], "is_storable": False, "type": "service",
            "categ_id": cls.standard.id}

    def test_champs_refuses(self):
        for champ, valeur in self.interdits.items():
            for fiche in (self.neuf, self.neuf.product_tmpl_id):
                with self.subTest(champ=champ, modele=fiche._name):
                    self._refuse(
                        lambda f, champ=champ, valeur=valeur: f.write({champ: valeur}), fiche)
        self._refuse(lambda f: f.write({"lst_price": 2}), self.neuf)
        self.assertEqual(self.neuf.list_price, 1500)

    def test_article_en_stock(self):
        self.article.standard_price = 1000
        self.env["stock.quant"]._update_available_quantity(
            self.article, self.mag1.lot_stock_id, 10)
        fiche = self.article.product_tmpl_id
        # Vers une famille au coût standard, comme vers une autre au coût moyen.
        for famille in (self.standard, self.env.ref("quincaillerie.categ_outillage")):
            self._refuse(lambda f, famille=famille: f.write({"categ_id": famille.id}), fiche)
        self.assertEqual(self.article.standard_price, 1000)

    def test_message_nomme_le_champ(self):
        with self.assertRaises(AccessError) as refus:
            self._comme(self.neuf, self.responsable1).with_context(lang="fr_FR").write(
                {"list_price": 1})
        libelle = self.neuf.product_tmpl_id.with_context(lang="fr_FR").fields_get(
            ["list_price"])["list_price"]["string"]
        self.assertIn(f"« {libelle} »", str(refus.exception))

    def test_par_la_fiche(self):
        fiche = Form(self._comme(self.neuf.product_tmpl_id, self.responsable1))
        fiche.name = "Câble renommé"
        fiche.save()
        self.assertEqual(self.neuf.name, "Câble renommé")
        # Grisé à l'écran ; l'écriture directe est refusée par `test_champs_refuses`.
        with self.assertRaisesRegex(AssertionError, "readonly"):
            fiche.list_price = 1

    def test_plusieurs_articles_dont_un_seul_change(self):
        autre = self._cree_article("Autre", list_price=1)
        self._refuse(lambda f: f.write({"list_price": 1}), autre + self.neuf)

    def test_responsable_modifie_le_reste(self):
        famille = self.env.ref("quincaillerie.pos_categ_visserie")
        for fiche in (self.neuf, self.neuf.product_tmpl_id):
            self._comme(fiche, self.responsable1).write({
                "name": "Câble souple", "barcode": "ESSAI-1", "description_sale": "Au mètre",
                "pos_categ_ids": [Command.set(famille.ids)]})
        self.assertEqual(self.neuf.barcode, "ESSAI-1")

    def test_valeurs_inchangees_acceptees(self):
        """Un écran ou une importation peut renvoyer toute la fiche."""
        fiche = self.neuf.product_tmpl_id
        fiche.route_ids = self.route
        inchangees = {
            "name": "Câble souple", "list_price": 1500, "uom_po_id": self.metre.id,
            "uom_id": self.metre.id, "tracking": "none", "purchase_method": "receive",
            "route_ids": [Command.set(self.route.ids)], "is_storable": True, "type": "consu",
            "categ_id": self.visserie.id}
        for cible, valeurs in ((fiche, inchangees),
                               (self.neuf, {**inchangees, "lst_price": 1500})):
            self._comme(cible, self.responsable1).write(valeurs)
        self.assertEqual(fiche.name, "Câble souple")
        # Modifier une route à travers l'article n'est pas « ne rien changer ».
        self._refuse(lambda f: f.write({"route_ids": [
            Command.update(self.route.id, {"name": "Détournée"})]}), fiche)
        self.assertNotEqual(self.route.name, "Détournée")

    def test_responsable_cree_un_article_avec_son_prix(self):
        for modele, champ in (("product.template", "list_price"),
                              ("product.product", "list_price"),
                              ("product.product", "lst_price")):
            with self.subTest(modele=modele, champ=champ):
                article = self._comme(self.env[modele], self.responsable1).create({
                    "name": "Nouveau", "is_storable": True, champ: 2500,
                    "categ_id": self.visserie.id, "uom_id": self.metre.id,
                    "purchase_method": "purchase", "route_ids": [Command.link(self.route.id)]})
                self.assertEqual(article.list_price, 2500)
                self._refuse(lambda a: a.write({"list_price": 1}), article)
                # La création rend l'article avec les droits ordinaires.
                with self.assertRaises(AccessError):
                    article.list_price = 1
        ecran = Form(self._comme(self.env["product.product"], self.responsable1),
                     "product.product_normal_form_view")
        ecran.name = "Nouveau par l'écran"
        ecran.lst_price = 3500
        self.assertEqual(ecran.save().list_price, 3500)

    def test_creer_une_variante_ne_change_pas_le_prix(self):
        # Un article dont les variantes ne sont créées qu'à la demande : aucune n'existe.
        attribut = self.env["product.attribute"].create({
            "name": "Teinte", "create_variant": "dynamic",
            "value_ids": [Command.create({"name": "Ocre"}), Command.create({"name": "Gris"})]})
        modele = self.env["product.template"].create({
            "name": "Peinture", "list_price": 1500, "attribute_line_ids": [Command.create({
                "attribute_id": attribut.id,
                "value_ids": [Command.set(attribut.value_ids.ids)]})]})
        self.assertFalse(modele.product_variant_ids)
        for champ in ("list_price", "lst_price"):
            with self.subTest(champ=champ):
                self._refuse(lambda a, champ=champ: a.create({
                    "product_tmpl_id": modele.id, champ: 1}),
                    self.env["product.product"], self.responsable1)

    def test_variante_en_stock_reste_sur_sa_fiche(self):
        """Rattachée à une fiche neuve, elle en prendrait le prix et l'unité, avec son
        stock et son coût."""
        cable = self._cree_article(
            "Câble en stock", uom_id=self.metre.id, uom_po_id=self.metre.id, list_price=1500,
            standard_price=520)
        self.env["stock.quant"]._update_available_quantity(cable, self.mag1.lot_stock_id, 324)
        fiche = cable.product_tmpl_id
        valeurs = {"name": "Vide", "list_price": 1, "uom_id": self.millimetre.id,
                   "uom_po_id": self.millimetre.id, "is_storable": True}
        vide = self._comme(self.env["product.template"], self.responsable1).with_context(
            create_product_product=False).create(valeurs)
        self.assertFalse(vide.product_variant_ids)

        self._refuse(lambda v: v.write({"product_tmpl_id": vide.id}), cable)
        for commande in (Command.link(cable.id), Command.set(cable.ids),
                         Command.update(cable.id, {"product_tmpl_id": vide.id})):
            with self.subTest(commande=commande):
                self._refuse(lambda f, commande=commande: f.write(
                    {"product_variant_ids": [commande]}), vide)
                self._refuse(lambda f, commande=commande: f.create(
                    {**valeurs, "product_variant_ids": [commande]}),
                    self.env["product.template"])
                self._refuse(lambda f, commande=commande: f.copy(
                    {"product_variant_ids": [commande]}), vide)
        self.env.invalidate_all()
        self.assertEqual(cable.product_tmpl_id, fiche)
        self.assertEqual((cable.list_price, cable.uom_id, cable.standard_price),
                         (1500, self.metre, 520))
        self.assertEqual(self._stock(cable, self.mag1), 324)

        # Renvoyer la même fiche ne change rien ; le propriétaire, lui, décide.
        self._comme(cable, self.responsable1).write({"product_tmpl_id": fiche.id})
        self._comme(cable, self.patron).write({"product_tmpl_id": vide.id})
        self.assertEqual(cable.product_tmpl_id, vide)

    def test_proprietaire_modifie_tout(self):
        for champ, valeur in self.interdits.items():
            # « Suivi par numéro de série » n'a de sens que pour un article stocké.
            article = self._cree_article(
                f"Pour {champ}", uom_id=self.metre.id, uom_po_id=self.metre.id)
            with self.subTest(champ=champ):
                self._comme(article.product_tmpl_id, self.patron).write({champ: valeur})
        self._comme(self.neuf, self.patron).write({"lst_price": 2})
        self.assertEqual(self.neuf.list_price, 2)

    # --- Suppléments de prix des variantes ---

    def _modele_a_supplement(self):
        taille = self.env["product.attribute"].create({
            "name": "Diamètre", "value_ids": [
                Command.create({"name": "14 mm"}),
                Command.create({"name": "20 mm", "default_extra_price": 300})]})
        modele = self.env["product.template"].create({
            "name": "Tube", "list_price": 5000, "attribute_line_ids": [Command.create({
                "attribute_id": taille.id,
                "value_ids": [Command.set(taille.value_ids.ids)]})]})
        return taille, modele

    def test_supplement_de_prix(self):
        taille, modele = self._modele_a_supplement()
        supplements = modele.attribute_line_ids.product_template_value_ids
        self.assertEqual(supplements.mapped("price_extra"), [0, 300])
        petit, grand = supplements
        self._refuse(lambda s: s.write({"price_extra": -4000}), grand)
        self._refuse(lambda f: f.write({"attribute_line_ids": [Command.update(
            modele.attribute_line_ids.id, {"product_template_value_ids": [
                Command.update(petit.id, {"price_extra": 1})]})]}), modele)
        # Repris par les articles qui reçoivent ensuite cette valeur.
        self._refuse(lambda v: v.write({"default_extra_price": 1}), taille.value_ids[1])
        self._refuse(lambda v: v.create({
            "name": "32 mm", "attribute_id": taille.id, "default_extra_price": 1}),
            self.env["product.attribute.value"])
        self._refuse(lambda v: v.with_context(default_default_extra_price=1).create({
            "name": "32 mm", "attribute_id": taille.id}), self.env["product.attribute.value"])

        taille.value_ids[1].default_extra_price = 900
        assistant = self._comme(
            self.env["update.product.attribute.value"], self.responsable1).create({
                "attribute_value_id": taille.value_ids[1].id, "mode": "update_extra_price"})
        with self.assertRaises(AccessError):
            assistant.action_confirm()
        self.assertEqual(grand.price_extra, 300)
        self._comme(grand, self.patron).write({"price_extra": 400})
        self.assertEqual(grand.price_extra, 400)

    def test_responsable_cree_et_copie_des_variantes(self):
        taille, modele = self._modele_a_supplement()
        modele.attribute_line_ids.product_template_value_ids[1].price_extra = 450
        copie = self._comme(modele, self.responsable1).copy()
        self.assertEqual(
            copie.attribute_line_ids.product_template_value_ids.mapped("price_extra"), [0, 450])
        with self.assertRaises(AccessError):
            copie.list_price = 1
        # Une copie ne sert pas à modifier un autre article.
        with self.assertRaises(AccessError):
            self._comme(modele, self.responsable1).copy({"optional_product_ids": [
                Command.update(self.neuf.product_tmpl_id.id, {"list_price": 1})]})
        with self.assertRaises(AccessError):
            self._comme(modele, self.responsable1).copy({"attribute_line_ids": [Command.create({
                "attribute_id": taille.id, "value_ids": [Command.update(
                    taille.value_ids[1].id, {"default_extra_price": 1})]})]})
        self._comme(self.env["product.attribute.value"], self.responsable1).create(
            {"name": "32 mm", "attribute_id": taille.id})
        nouveau = self._comme(self.env["product.template"], self.responsable1).create({
            "name": "Coude", "list_price": 900, "attribute_line_ids": [Command.create({
                "attribute_id": taille.id,
                "value_ids": [Command.set(taille.value_ids[:2].ids)]})]})
        self.assertEqual(
            nouveau.attribute_line_ids.product_template_value_ids.mapped("price_extra"),
            [0, 300])

    def test_lignes_des_listes_de_prix(self):
        """Fermées par les droits standard, y compris à travers la liste."""
        liste = self.env["product.pricelist"].create({
            "name": "Essai", "item_ids": [Command.create({
                "compute_price": "fixed", "fixed_price": 900, "applied_on": "1_product",
                "product_tmpl_id": self.neuf.product_tmpl_id.id})]})
        ligne = liste.item_ids
        for utilisateur in (self.responsable1, self.magasinier1, self.vendeur1):
            for geste in (
                    lambda: self._comme(ligne, utilisateur).write({"fixed_price": 1}),
                    lambda: self._comme(ligne, utilisateur).unlink(),
                    lambda: self._comme(ligne, utilisateur).create(
                        {"pricelist_id": liste.id, "fixed_price": 1}),
                    lambda: self._comme(liste, utilisateur).write(
                        {"item_ids": [Command.update(ligne.id, {"fixed_price": 1})]})):
                with self.subTest(qui=utilisateur.login), self.assertRaises(AccessError):
                    geste()

    # --- Familles d'articles ---

    def test_valorisation_des_familles(self):
        compte = self.env["account.account"].search(
            [("company_ids", "in", self.company.ids)], limit=1)
        journal = self.env["account.journal"].search(
            [("company_id", "=", self.company.id), ("type", "=", "general")], limit=1)
        # Une famille vide : Odoo n'y touche à aucune valorisation.
        vide = self.env["product.category"].create({
            "name": "Vide", "property_cost_method": "average"})
        valeurs = {
            "property_cost_method": "standard", "property_valuation": "real_time",
            "property_stock_journal": journal.id,
            "property_stock_account_input_categ_id": compte.id,
            "property_stock_account_output_categ_id": compte.id,
            "property_stock_valuation_account_id": compte.id}
        # Les comptes et le journal ont pu être repris des réglages de la société.
        vide.write(dict.fromkeys(list(valeurs)[2:], False))
        for champ, valeur in valeurs.items():
            for famille in vide, self.visserie:
                with self.subTest(champ=champ, famille=famille.name):
                    self._refuse(lambda f, champ=champ, valeur=valeur: f.write(
                        {champ: valeur}), famille)
        Famille = self.env["product.category"]
        self._refuse(lambda f: f.create(
            {"name": "Neuve", "property_cost_method": "fifo"}), Famille)
        self._refuse(lambda f: f.with_context(default_property_cost_method="fifo").create(
            {"name": "Neuve"}), Famille)

    def test_responsable_renomme_et_cree_une_famille(self):
        famille = self._comme(self.env["product.category"], self.responsable1).create({
            "name": "Neuve", "property_cost_method": "standard",
            "property_valuation": "manual_periodic"})
        famille.write({"name": "Renommée", "property_cost_method": "standard"})
        self._comme(famille, self.patron).write({"property_cost_method": "average"})
        self.assertEqual(famille.property_cost_method, "average")
