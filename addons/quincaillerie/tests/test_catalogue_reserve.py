"""Ce que le responsable obtenait encore par un appel technique : familles, listes de
prix, taxes, menus composés, calcul des réassorts et comptages de l'autre magasin."""
from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import Form, tagged
from odoo.tools.safe_eval import safe_eval

from .test_decisions_proprietaire import QuincDecisionsCommon
from .test_inventaire import QuincInventaireCommon


@tagged("post_install", "-at_install")
class TestCatalogueReserve(QuincDecisionsCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.fiche = cls.article.product_tmpl_id
        cls.route = cls.env["stock.route"].search([
            ("supplied_wh_id", "=", cls.mag1.id), ("supplier_wh_id", "=", cls.mag2.id)], limit=1)
        cls.taxe_vente = cls._cree_taxe(cls.company, "sale")
        cls.taxe_achat = cls._cree_taxe(cls.company, "purchase")

    @classmethod
    def _cree_taxe(cls, societe, usage):
        pays = cls.env.ref("base.mg").id
        groupe = cls.env["account.tax.group"].create(
            {"name": "Essai", "company_id": societe.id, "country_id": pays})
        return cls.env["account.tax"].create({
            "name": f"Taxe d'essai ({usage})", "type_tax_use": usage, "amount": 20,
            "company_id": societe.id, "country_id": pays, "tax_group_id": groupe.id})

    # --- Familles ---

    def test_famille_reservee(self):
        parente, famille = self.env["product.category"].create(
            [{"name": "Parente"}, {"name": "Famille"}])
        self._refuse(lambda f: f.write({"parent_id": parente.id}), famille)
        # Sur un lot, et à travers la famille parente.
        self._refuse(lambda f: f.write({"parent_id": parente.id}), famille + parente)
        for commandes in ([Command.link(famille.id)], [Command.set(famille.ids)],
                          [Command.update(famille.id, {"parent_id": parente.id})]):
            self._refuse(lambda f, commandes=commandes: f.write(
                {"child_id": commandes}), parente)
            self._refuse(lambda f, commandes=commandes: f.create(
                {"name": "Neuve", "child_id": commandes}), self.env["product.category"])
        for commande in (Command.link(self.route.id),
                         Command.update(self.route.id, {"name": "Détournée"})):
            self._refuse(lambda f, commande=commande: f.write({"route_ids": [commande]}), famille)
        self.assertFalse(famille.parent_id or famille.route_ids)

        valeurs = {"parent_id": parente.id, "route_ids": [Command.set(self.route.ids)]}
        self._comme(famille, self.patron).write(valeurs)
        self.assertEqual((famille.parent_id, famille.route_ids), (parente, self.route))
        # Renvoyer les mêmes valeurs ne change rien.
        self._comme(famille, self.responsable1).write({**valeurs, "name": "Renommée"})
        self.assertEqual(famille.name, "Renommée")
        self._refuse(lambda f: f.write({"parent_id": False}), famille)
        self._refuse(lambda f: f.write({"route_ids": [Command.clear()]}), famille)

    # --- Réglages comptables et de stock ---

    def _comptes(self, modele, *autres):
        """Chaque réglage réservé de ce modèle, avec une valeur qui n'est pas la sienne."""
        compte = self.env["account.account"].create({
            "name": "Compte d'essai", "code": "999998", "account_type": "income"})
        champs = [nom for nom in self.env[modele]._fields if nom.startswith("property_account_")
                  and self.env[modele]._fields[nom].comodel_name == "account.account"]
        # Un module ajouté plus tard en apporterait un autre : il serait vérifié ici.
        self.assertGreaterEqual(len(champs), 2)
        return {**dict.fromkeys(champs, compte.id), **dict(autres)}

    def _refuse_partout(self, fiche, valeurs, creation):
        """Écriture, création, valeur par défaut et copie, champ par champ ; puis le
        propriétaire, et la fiche renvoyée sans changement."""
        for utilisateur in (self.responsable1, self.magasinier1, self.vendeur1):
            utilisateur.groups_id += self.env.ref("base.group_partner_manager")
        for champ, valeur in valeurs.items():
            with self.subTest(modele=fiche._name, champ=champ):
                change = {champ: valeur}
                self._refuse(lambda f: f.write(change), fiche)
                self._refuse(lambda f: f.create({**creation, **change}), fiche.browse())
                self._refuse(lambda f: f.with_context(
                    **{f"default_{champ}": valeur}).create(creation), fiche.browse())
                self._refuse(lambda f: f.copy(change), fiche)
        self._comme(fiche, self.patron).write(valeurs)
        for champ, valeur in valeurs.items():
            self._comme(fiche, self.responsable1).write({champ: valeur, "name": "Renommée"})
            with self.subTest(modele=fiche._name, champ=champ, geste="effacer"):
                self._refuse(lambda f: f.write({champ: False}), fiche)
        self.assertEqual(fiche.name, "Renommée")
        for champ, valeur in valeurs.items():
            vu = fiche[champ]
            self.assertEqual(vu.ids, [valeur] if isinstance(valeur, int) else valeur[0][2])

    def test_reglages_d_une_famille_reserves(self):
        parente, famille = self.env["product.category"].create(
            [{"name": "Parente"}, {"name": "Famille"}])
        sortie = self.env["product.removal"].search([], limit=1)
        self._refuse_partout(famille, self._comptes(
            "product.category", ("removal_strategy_id", sortie.id), ("parent_id", parente.id),
            ("route_ids", [Command.set(self.route.ids)])), {"name": "Neuve"})

    def test_comptes_d_un_article_reserves(self):
        for fiche in (self.fiche, self._cree_article("Écrou")):
            valeurs = self._comptes("product.template")
            self._refuse_partout(fiche, valeurs, {"name": "Neuf"})
            # La copie d'un responsable reprend les comptes de la famille.
            copie = self._comme(fiche, self.responsable1).copy().sudo()
            self.assertFalse(any(copie[champ] for champ in valeurs))
            fiche.write(dict.fromkeys(valeurs, False))
            self.env["account.account"].browse(
                set(valeurs.values())).unlink()

    def test_reglages_comptables_d_un_client_reserves(self):
        Client = self.env["res.partner"]
        client = Client.create({"name": "Client", "is_company": True})
        position = self.env["account.fiscal.position"].create({"name": "Exonéré"})
        delai = self.env["account.payment.term"].create({"name": "60 jours d'essai"})
        compte = self.env["account.account"].create({
            "name": "Clients douteux", "code": "999997", "account_type": "asset_receivable",
            "reconcile": True})
        du = self.env["account.account"].create({
            "name": "Autres fournisseurs", "code": "999996", "account_type": "liability_payable",
            "reconcile": True})
        valeurs = {
            "property_account_receivable_id": compte.id, "property_account_payable_id": du.id,
            "property_account_position_id": position.id, "property_payment_term_id": delai.id,
            "property_supplier_payment_term_id": delai.id}
        self.assertLessEqual(
            {nom for nom in Client._fields if nom.startswith("property_account_")},
            valeurs.keys())
        self._refuse_partout(client, valeurs, {"name": "Neuf"})
        # Un contact prend les réglages de sa société, à la création comme ensuite.
        Responsable = self._comme(Client, self.responsable1)
        contact = Responsable.create({"name": "Acheteur", "parent_id": client.id})
        libre = Responsable.create({"name": "Libre"})
        libre.write({"parent_id": client.id})
        for fiche in (contact, libre):
            self.assertEqual(fiche.sudo().property_payment_term_id, delai)
            self.assertEqual(fiche.sudo().property_account_receivable_id, compte)
        # La copie d'un responsable reprend les réglages de la société.
        copie = self._comme(client, self.responsable1).copy().sudo()
        self.assertFalse(copie.property_payment_term_id or copie.property_account_position_id)
        self.assertNotEqual(copie.property_account_receivable_id, compte)

    def test_fiches_ordinaires_du_responsable(self):
        """Par les écrans, comme le navigateur : créer puis modifier, réglages en place."""
        ecran = Form(self._comme(self.env["res.partner"], self.responsable1))
        ecran.name = "Entreprise Essai"
        ecran.company_type = "company"
        ecran.phone = "020 00 000 00"
        ecran.street = "Lot 1"
        ecran.city = "Antananarivo"
        ecran.property_product_pricelist = self.company.quinc_tarif_pro_id
        client = ecran.save().sudo()
        self.assertEqual(client.property_product_pricelist, self.company.quinc_tarif_pro_id)
        delai = self.env["account.payment.term"].create({"name": "60 jours d'essai"})
        client.write({"property_payment_term_id": delai.id, "credit_limit": 500000})
        ecran = Form(self._comme(client, self.responsable1))
        ecran.phone = "020 11 111 11"
        ecran.street = "Lot 2"
        with ecran.child_ids.new() as contact:
            contact.name = "Acheteur"
        ecran.save()
        self.assertEqual((client.phone, client.street, client.credit_limit),
                         ("020 11 111 11", "Lot 2", 500000))
        self.assertEqual(client.child_ids.property_payment_term_id, delai)

        compte = self.env["account.account"].create({
            "name": "Compte d'essai", "code": "999998", "account_type": "income"})
        ecran = Form(self._comme(self.env["product.template"], self.responsable1),
                     "product.product_template_only_form_view")
        ecran.name = "Marteau"
        ecran.list_price = 12000
        article = ecran.save().with_env(self.env)
        article.property_account_income_id = compte
        ecran = Form(self._comme(article, self.responsable1),
                     "product.product_template_only_form_view")
        ecran.name = "Marteau de charpentier"
        ecran.barcode = "MARTEAU-1"
        ecran.save()
        self.assertEqual((article.name, article.property_account_income_id),
                         ("Marteau de charpentier", compte))

        ecran = Form(self._comme(self.env["product.category"], self.responsable1))
        ecran.name = "Outils à main"
        for champ in ("parent_id", "removal_strategy_id"):
            with self.assertRaisesRegex(AssertionError, "readonly"):
                ecran[champ] = self.env[self.env["product.category"]._fields[
                    champ].comodel_name].search([], limit=1)
        famille = ecran.save().with_env(self.env)
        famille.write({"parent_id": self.article.categ_id.id,
                       "property_account_income_categ_id": compte.id})
        ecran = Form(self._comme(famille, self.responsable1))
        ecran.name = "Petits outils"
        ecran.save()
        self.assertEqual((famille.name, famille.parent_id),
                         ("Petits outils", self.article.categ_id))
        # Le propriétaire, lui, les choisit sur l'écran.
        with Form(self._comme(famille, self.patron)) as ecran:
            ecran.parent_id = self.env["product.category"]
        self.assertFalse(famille.parent_id)

    # --- Prix ---

    def _refuse_tout(self, modele, enregistrement, creation, ecriture):
        self._refuse(lambda m: m.create(creation), self.env[modele])
        self._refuse(lambda e: e.write(ecriture), enregistrement)
        self._refuse(lambda e: e.copy(), enregistrement)
        self._refuse(lambda e: e.unlink(), enregistrement)
        self.assertTrue(enregistrement.exists())
        for utilisateur in (self.responsable1, self.vendeur1):
            self.assertTrue(self._comme(enregistrement, utilisateur).read(["display_name"]))
        self._comme(enregistrement, self.patron).write(ecriture)
        self.assertTrue(self._comme(self.env[modele], self.patron).create(creation))

    def test_liste_de_prix_reservee(self):
        liste = self.env["product.pricelist"].create({"name": "Professionnels"})
        regle = {"compute_price": "fixed", "fixed_price": 900, "applied_on": "1_product",
                 "product_tmpl_id": self.fiche.id}
        ligne = self.env["product.pricelist.item"].create({"pricelist_id": liste.id, **regle})
        self._refuse_tout("product.pricelist", liste, {
            "name": "Neuve", "item_ids": [Command.create(regle)]}, {"name": "Renommée"})
        self._refuse_tout("product.pricelist.item", ligne, {
            "pricelist_id": liste.id, **regle, "fixed_price": 1}, {"fixed_price": 2})
        self._refuse(lambda l: l.with_context(default_name="Par défaut").create({}),
                     self.env["product.pricelist"])

    def test_supplement_de_menu_reserve(self):
        combo = self.env["product.combo"].create({
            "name": "Lot", "combo_item_ids": [Command.create({"product_id": self.article.id})]})
        ligne = combo.combo_item_ids
        autre, encore = self._cree_article("Écrou"), self._cree_article("Rondelle")
        self._refuse(lambda c: c.write({"combo_item_ids": [
            Command.update(ligne.id, {"extra_price": 1})]}), combo)
        self._refuse_tout("product.combo.item", ligne, {
            "combo_id": combo.id, "product_id": autre.id, "extra_price": 5},
            {"extra_price": 500})
        self.assertEqual(ligne.extra_price, 500)
        self._refuse_tout("product.combo", combo, {
            "name": "Neuf", "combo_item_ids": [Command.create({"product_id": encore.id})]},
            {"name": "Renommé"})

    def test_prix_renvoyes_sans_changement(self):
        """Un écran ou une importation peut renvoyer toute la fiche."""
        liste = self.env["product.pricelist"].create({"name": "Pros", "item_ids": [
            Command.create({"compute_price": "fixed", "fixed_price": 900,
                            "applied_on": "1_product", "product_tmpl_id": self.fiche.id})]})
        combo = self.env["product.combo"].create({"name": "Lot", "combo_item_ids": [
            Command.create({"product_id": self.article.id, "extra_price": 5})]})
        ligne, choix = liste.item_ids, combo.combo_item_ids
        self._comme(liste, self.responsable1).write({"name": "Pros", "active": True})
        # Odoo ne lui ouvre pas les lignes ; avec ce droit, notre contrôle joue seul.
        self.responsable1.groups_id += self.env.ref("product.group_product_manager")
        for enregistrement, memes, autres in (
                (liste, {"name": "Pros", "active": True, "currency_id": liste.currency_id.id,
                         "item_ids": [Command.update(ligne.id, {"fixed_price": 900})]},
                 {"name": "Autre", "active": False,
                  "item_ids": [Command.update(ligne.id, {"fixed_price": 1})]}),
                (ligne, {"fixed_price": 900, "compute_price": "fixed",
                         "product_tmpl_id": self.fiche.id, "min_quantity": 0},
                 {"fixed_price": 1, "compute_price": "percentage", "min_quantity": 3}),
                (combo, {"name": "Lot", "combo_item_ids": [
                    Command.update(choix.id, {"extra_price": 5})]},
                 {"name": "Autre", "combo_item_ids": [Command.delete(choix.id)]}),
                (choix, {"extra_price": 5, "product_id": self.article.id},
                 {"extra_price": 6, "product_id": self._cree_article("Écrou").id})):
            with self.subTest(modele=enregistrement._name):
                self._comme(enregistrement, self.responsable1).write(memes)
                for champ, valeur in autres.items():
                    self._refuse(lambda e, champ=champ, valeur=valeur: e.write(
                        {**memes, champ: valeur}), enregistrement)
        self.assertEqual((ligne.fixed_price, choix.extra_price), (900, 5))

    def test_variante_d_un_menu_reservee(self):
        """Odoo supprimerait la ligne de menu avec la variante."""
        taille = self.env["product.attribute"].create({"name": "Taille", "value_ids": [
            Command.create({"name": "S"}), Command.create({"name": "M"})]})
        gant = self.env["product.template"].create({
            "name": "Gant", "attribute_line_ids": [Command.create({
                "attribute_id": taille.id, "value_ids": [Command.set(taille.value_ids.ids)]})]})
        variante = gant.product_variant_ids[1]
        combo = self.env["product.combo"].create({"name": "Lot", "combo_item_ids": [
            Command.create({"product_id": self.article.id}),
            Command.create({"product_id": variante.id})]})
        retrait = {"value_ids": [Command.set(taille.value_ids[0].ids)]}
        with self.assertRaises(AccessError):
            self._comme(gant.attribute_line_ids, self.responsable1).write(retrait)
        self._comme(gant.attribute_line_ids, self.patron).write(retrait)
        self.assertEqual(combo.combo_item_ids.product_id, self.article)

    def test_taxes_reservees(self):
        for champ, taxe in (("taxes_id", self.taxe_vente), ("supplier_taxes_id", self.taxe_achat)):
            for fiche in (self.fiche, self.article):
                with self.subTest(champ=champ, modele=fiche._name):
                    self.fiche[champ] = False
                    self._refuse(lambda f, champ=champ, taxe=taxe: f.write(
                        {champ: [Command.link(taxe.id)]}), fiche)
                    self._comme(fiche, self.patron).write({champ: [Command.set(taxe.ids)]})
                    self.assertEqual(self.fiche[champ], taxe)
                    # Enregistrer une fiche sans changer ses taxes.
                    self._comme(fiche, self.responsable1).write(
                        {champ: [Command.set(taxe.ids)], "name": "Boulon renommé"})
                    self._refuse(lambda f, champ=champ: f.write({champ: [Command.clear()]}), fiche)

    def test_article_cree_ou_copie_avec_ses_taxes(self):
        """Odoo ajoute lui-même, après la création, les taxes des autres sociétés."""
        autre = self.env["res.company"].create({"name": "Société d'essai"})
        autre.account_sale_tax_id = self._cree_taxe(autre, "sale")
        for modele in ("product.template", "product.product"):
            with self.subTest(modele=modele):
                article = self._comme(self.env[modele], self.responsable1).create({
                    "name": "Neuf", "taxes_id": [Command.set(self.taxe_vente.ids)]})
                attendues = self.taxe_vente + autre.account_sale_tax_id
                self.assertEqual(article.sudo().taxes_id, attendues)
                copie = self._comme(article, self.responsable1).copy()
                self.assertEqual(copie.sudo().taxes_id, attendues)
                # Une fois créé, il est protégé comme les autres.
                with self.assertRaises(AccessError):
                    copie.taxes_id = False

    # --- Réassort ---

    def test_calcul_des_reassorts_reserve(self):
        Groupe = self.env["procurement.group"]
        self._refuse(lambda g: g.run_scheduler(company_id=self.company.id), Groupe)
        # Le travail planifié, puis le propriétaire.
        self.assertEqual(Groupe.run_scheduler(company_id=self.company.id), {})
        self.assertEqual(self._comme(Groupe, self.patron).run_scheduler(
            company_id=self.company.id), {})

    # --- Écrans ---

    def _grises(self, vue, enregistrement, utilisateur):
        """Pour chaque champ de la vue : grisé pour cet utilisateur, ou non."""
        enregistrement = self._comme(enregistrement, utilisateur)
        arch = etree.fromstring(enregistrement.get_view(self.env.ref(vue).id, "form")["arch"])
        noeuds = arch.xpath("//field[not(ancestor::field)]")
        valeurs = {n.get("name"): enregistrement[n.get("name")] for n in noeuds}
        return {n.get("name"): bool(safe_eval(n.get("readonly") or "False", dict(valeurs)))
                for n in noeuds if n.get("invisible") not in ("1", "True")}

    def test_champs_reserves_grises(self):
        # Le responsable ne voit pas l'onglet des achats : celui-ci en a les droits.
        acheteur = self._cree_utilisateur(
            "acheteur", "quincaillerie.group_quinc_responsable", ["MAG1"])
        acheteur.groups_id += self.env.ref("purchase.group_purchase_manager")
        communs = {"uom_id", "categ_id", "taxes_id", "supplier_taxes_id", "type", "is_storable"}
        achats = {"uom_po_id", "purchase_method", "route_ids"}
        for vue, enregistrement, attendus in (
                ("product.product_template_only_form_view", self.fiche, communs | {"list_price"}),
                ("product.product_normal_form_view", self.article, communs | {"lst_price"}),
                ("product.product_variant_easy_edit_view", self.article, {"lst_price"}),
                ("product.product_product_view_form_normalized", self.article,
                 {"list_price", "taxes_id", "is_storable"})):
            complets = attendus | achats if communs <= attendus else attendus
            for utilisateur, champs, gris in (
                    (self.responsable1, attendus, True), (acheteur, complets, True),
                    (self.patron, complets, False)):
                with self.subTest(vue=vue, qui=utilisateur.login):
                    etats = self._grises(vue, enregistrement, utilisateur)
                    self.assertEqual({c: etats.get(c) for c in champs}, dict.fromkeys(champs, gris))
                    self.assertFalse(etats["barcode"])

    def test_prix_saisissable_a_la_creation(self):
        for modele, vue, champ in (
                ("product.template", "product.product_template_only_form_view", "list_price"),
                ("product.product", "product.product_normal_form_view", "lst_price"),
                ("product.product", "product.product_product_view_form_normalized",
                 "list_price")):
            with self.subTest(vue=vue):
                ecran = Form(self._comme(self.env[modele], self.responsable1), vue)
                ecran.name = "Neuf"
                ecran[champ] = 2500
                article = ecran.save()
                self.assertEqual(article.list_price, 2500)
                ecran = Form(self._comme(article, self.responsable1), vue)
                ecran.name = "Neuf, renommé"
                with self.assertRaisesRegex(AssertionError, "readonly"):
                    ecran[champ] = 1
                ecran.save()
                self.assertEqual(article.name, "Neuf, renommé")


@tagged("post_install", "-at_install")
class TestComptagesMasques(QuincInventaireCommon):
    """Le magasinier du magasin 2 compte 5 boulons sur 10, celui du magasin 1 en compte 7."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.vides = {
            "inventory_quantity": 0, "inventory_diff_quantity": 0, "inventory_date": False,
            "inventory_quantity_set": False, "user_id": False, "write_uid": False,
            "write_date": False,
            "is_outdated": False, "quinc_ecart_a_valider": False}
        cls.quants = cls.quant1 + cls.quant2
        cls.autres = (cls.vendeur1, cls.magasinier1, cls.responsable1)

    def setUp(self):
        super().setUp()
        self._compte(self.quant2, 5, self.magasinier2)
        self._compte(self.quant1, 7, self.magasinier1)
        # Déplacé depuis le comptage : `is_outdated` le dirait.
        self.env["stock.quant"]._update_available_quantity(
            self.article, self.mag2.lot_stock_id, 1)
        self.env.flush_all()

    def test_comptage_de_l_autre_magasin_masque(self):
        for utilisateur in self.autres:
            with self.subTest(qui=utilisateur.login):
                Quant = self._comme(self.env["stock.quant"], utilisateur)
                domaine = [("id", "in", self.quants.ids)]
                champs = ["quantity", *self.vides]
                spec = {c: {} for c in champs} | {"user_id": {"fields": {"display_name": {}}}}
                for lecture in (
                        lambda: Quant.browse(self.quants.ids).read(champs),
                        lambda: Quant.search_read(domaine, champs),
                        lambda: Quant.browse(self.quants.ids).web_read(spec),
                        lambda: Quant.web_search_read(domaine, spec)["records"]):
                    self.env.invalidate_all()
                    lus = {ligne["id"]: ligne for ligne in lecture()}
                    self.assertEqual(
                        lus[self.quant2.id], {"id": self.quant2.id, "quantity": 11, **self.vides})
                    self.assertEqual(lus[self.quant1.id]["inventory_quantity"], 7)
                    self.assertTrue(lus[self.quant1.id]["user_id"])
                meta, = Quant.browse(self.quant2.id).get_metadata()
                self.assertFalse(meta["write_uid"])
                # À travers l'article.
                article, = self._comme(self.article, utilisateur).web_read(
                    {"stock_quant_ids": {"fields": spec}})
                vu, = (q for q in article["stock_quant_ids"] if q["id"] == self.quant2.id)
                self.assertEqual(vu, {"id": self.quant2.id, "quantity": 11, **self.vides})

    def test_les_siens_et_le_proprietaire(self):
        for utilisateur in (self.magasinier2, self.responsable2, self.patron):
            with self.subTest(qui=utilisateur.login):
                vu, = self._comme(self.quant2, utilisateur).read(list(self.vides))
                self.assertEqual(vu["inventory_quantity"], 5)
                self.assertEqual(vu["inventory_diff_quantity"], -5)
                self.assertEqual(vu["user_id"][0], self.magasinier2.id)
                self.assertEqual(self._comme(self.env["stock.quant"], utilisateur).search([
                    ("inventory_quantity", "=", 5), ("id", "in", self.quants.ids)]), self.quant2)

    def test_lecture_sans_effet_pour_odoo(self):
        """Une lecture masquée ne laisse pas de fausse valeur à la suite de la requête."""
        quant = self._comme(self.quant2, self.magasinier1)
        self.assertFalse(quant.read(["inventory_quantity", "user_id"])[0]["user_id"])
        quant.search_read([("id", "=", quant.id)], ["inventory_quantity"])
        self.assertEqual(quant.sudo().inventory_quantity, 5)
        self.assertEqual(quant.sudo().user_id, self.magasinier2)

    def test_recherche_et_tri_masques(self):
        compteur = self.magasinier2
        for utilisateur in self.autres:
            Quant = self._comme(self.env["stock.quant"], utilisateur)
            siens = [("id", "in", self.quants.ids)]
            for domaine in (
                    [("inventory_quantity", "=", 5)], [("inventory_quantity", ">", 0)],
                    [("inventory_diff_quantity", "<", 0)], [("inventory_quantity_set", "=", True)],
                    [("inventory_date", "!=", False)], [("user_id", "=", compteur.id)],
                    [("user_id", "!=", False)], [("user_id.login", "=", compteur.login)],
                    [("user_id", "ilike", compteur.name)], [("write_uid", "=", compteur.id)],
                    [("is_outdated", "=", True)]):
                with self.subTest(qui=utilisateur.login, domaine=domaine):
                    self.assertNotIn(self.quant2, Quant.search(siens + domaine))
                    self.assertFalse(Quant.search_count(
                        [("id", "=", self.quant2.id)] + domaine))
                    vus = self._comme(self.env["product.product"], utilisateur).search(
                        [("stock_quant_ids", "any", domaine + [("id", "=", self.quant2.id)])])
                    self.assertFalse(vus)
            # Les vraies valeurs mettraient le magasin 2 en tête.
            for tri in ("inventory_quantity ASC", "inventory_diff_quantity ASC", "user_id DESC"):
                with self.subTest(qui=utilisateur.login, tri=tri):
                    self.assertEqual(
                        Quant.search(siens, order=f"{tri} NULLS LAST").ids, self.quants.ids)

    def test_regroupement_masque(self):
        domaine = [("id", "=", self.quant2.id)]
        for utilisateur in self.autres:
            Quant = self._comme(self.env["stock.quant"], utilisateur)
            with self.subTest(qui=utilisateur.login):
                (quantite, *autres), = Quant._read_group(domaine, [], [
                    "quantity:sum", "inventory_quantity:sum", "inventory_quantity:max",
                    "inventory_diff_quantity:sum", "user_id:count_distinct",
                    "inventory_date:max", "inventory_quantity_set:bool_or"])
                self.assertEqual(quantite, 11)
                self.assertFalse(any(autres), autres)
                self.assertFalse(Quant._read_group(
                    domaine, ["location_id"], having=[("inventory_quantity:sum", ">", 0)]))
                for champ in ("user_id", "inventory_date:month", "inventory_quantity_set"):
                    groupe, = Quant.read_group(domaine, ["inventory_quantity:sum"], [champ])
                    self.assertFalse(groupe[champ], champ)
                    self.assertFalse(groupe["inventory_quantity"])

    def test_export_et_copie_masques(self):
        self.magasinier1.groups_id += self.env.ref("base.group_allow_export")
        quants = self._comme(self.quants, self.magasinier1)
        chemins = ["quantity", "inventory_quantity", "inventory_diff_quantity",
                   "user_id/name", "user_id/id", "inventory_date", "product_id/name"]
        compte, masque = quants.export_data(chemins)["datas"]
        self.assertEqual((compte[1], compte[3]), (7, self.magasinier1.name))
        self.assertEqual(masque[0], 11)
        self.assertFalse(any(masque[1:6]), masque)
        self.assertEqual(masque[6], self.article.name)
        lignes = self._comme(self.article, self.magasinier1).export_data([
            "name", "stock_quant_ids/quantity", "stock_quant_ids/inventory_quantity"])["datas"]
        self.assertEqual({ligne[1]: ligne[2] for ligne in lignes if ligne[1] in (10, 11)},
                         {10: 7, 11: ""})
        copie, = self._comme(self.quant2, self.magasinier1).copy_data()
        self.assertFalse(self.vides.keys() & copie.keys())

    def test_comptage_non_devinable_par_essais(self):
        """`onchange` compare aux vraies valeurs : les champs qu'il renvoie les diraient."""
        spec = {c: {} for c in self.vides}
        for utilisateur in self.autres:
            for essai in range(12):
                valeurs = {"inventory_diff_quantity": essai - 1000, "quantity": 1000}
                ligne = [Command.update(self.quant2.id, valeurs)]
                for nom, geste in {
                        "quant": lambda: self._comme(self.quant2, utilisateur).onchange(
                            dict(valeurs), ["quantity"], spec),
                        "compté": lambda: self._comme(self.quant2, utilisateur).onchange(
                            {"inventory_quantity": essai}, ["inventory_quantity"], spec),
                        "article": lambda: self._comme(self.article, utilisateur).onchange(
                            {"stock_quant_ids": ligne}, ["stock_quant_ids"],
                            {"stock_quant_ids": {"fields": spec}}),
                        "assistant": lambda: self._comme(
                            self.env["stock.inventory.conflict"], utilisateur).onchange(
                                {"quant_ids": [Command.link(self.quant2.id), *ligne]},
                                ["quant_ids"], {"quant_ids": {"fields": spec}})}.items():
                    with self.subTest(qui=utilisateur.login, essai=essai, chemin=nom), \
                            self.assertRaises(AccessError):
                        geste()
        # Son propre comptage se saisit comme avant.
        rendu = self._comme(self.quant1, self.magasinier1).onchange(
            {"inventory_quantity": 4}, ["inventory_quantity"], spec)["value"]
        self.assertEqual(rendu["inventory_diff_quantity"], -6)

    def test_comptage_en_cours_non_detectable(self):
        """Compté ou non, un quant de l'autre magasin donne la même réponse."""
        non_compte = self._stocke(self.mag2, 3, self._cree_article("Jamais compté"))
        for modele, methode in (("stock.inventory.adjustment.name", "action_apply"),
                                ("stock.inventory.warning", "action_set")):
            for utilisateur in (self.magasinier1, self.responsable1):
                with self.subTest(modele=modele, qui=utilisateur.login):
                    reponses = [getattr(self._comme(self.env[modele], utilisateur).create(
                        {"quant_ids": [Command.set(quant.ids)]}), methode)()
                        for quant in (self.quant2, non_compte)]
                    self.assertEqual(reponses[0], reponses[1])
        self.assertEqual((self.quant2.quantity, self.quant2.inventory_quantity), (11, 5))
        self.assertFalse(non_compte.inventory_quantity_set)
        # Un lot des deux magasins : seul le sien est appliqué.
        self._comme(self.env["stock.inventory.adjustment.name"], self.responsable1).create(
            {"quant_ids": [Command.set(self.quants.ids)]}).action_apply()
        self.assertEqual((self.quant1.quantity, self.quant2.quantity), (7, 11))

    def test_ecrans_et_feuille_de_comptage_masques(self):
        spec = {"quant_ids": {"fields": {c: {} for c in self.vides}}}
        assistant = self._comme(
            self.env["stock.inventory.conflict"], self.magasinier1).with_context(
                default_quant_ids=self.quant2.ids)
        commande, = assistant.onchange({}, [], spec)["value"]["quant_ids"]
        self.assertEqual(commande[2], {"id": self.quant2.id, **self.vides})

        # Odoo répondrait « déjà compté ».
        with self.assertRaises(AccessError):
            self._comme(self.quant2, self.magasinier1).action_set_inventory_quantity()

        rapport = self.env["ir.actions.report"].with_user(self.magasinier1)
        contexte = rapport._get_rendering_context(
            rapport._get_report("stock.action_report_inventory"), self.quants.ids, {})
        self.assertEqual(contexte["docs"], self.quant1)
        self.assertEqual(self.env["ir.actions.report"].with_user(
            self.patron)._get_rendering_context(
                rapport._get_report("stock.action_report_inventory"), self.quants.ids, {},
            )["docs"], self.quants)
