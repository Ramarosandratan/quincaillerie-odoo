from lxml import etree

from odoo.exceptions import AccessError, UserError
from odoo.osv import expression
from odoo.tests import Form, tagged
from odoo.tools.safe_eval import safe_eval

from .test_achats import QuincAchatsCommon

A_VALIDER = "Écart à faire valider par le responsable"


class QuincInventaireCommon(QuincAchatsCommon):
    """10 boulons dans chaque magasin."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.responsable2 = cls._cree_utilisateur(
            "r2", "quincaillerie.group_quinc_responsable", ["MAG2"])
        cls.article.standard_price = 1000
        cls.quant1, cls.quant2 = cls._stocke(cls.mag1, 10), cls._stocke(cls.mag2, 10)

    @classmethod
    def _stocke(cls, magasin, quantite, article=None):
        article = article or cls.article
        cls.env["stock.quant"]._update_available_quantity(
            article, magasin.lot_stock_id, quantite)
        return cls.env["stock.quant"].search([
            ("product_id", "=", article.id), ("location_id", "=", magasin.lot_stock_id.id)])

    def _inventorie(self, enregistrements, utilisateur):
        return self._comme(enregistrements, utilisateur).with_context(inventory_mode=True)

    def _compte(self, quant, quantite, utilisateur):
        """Saisie dans la colonne « Compté »."""
        self._inventorie(quant, utilisateur).write({"inventory_quantity": quantite})
        # Fin de la requête du navigateur : Odoo calcule l'écart à ce moment.
        self.env.flush_all()

    def _applique(self, quant, utilisateur):
        return self._inventorie(quant, utilisateur).action_apply_inventory()

    def _mouvements(self, article=None):
        return self.env["stock.move"].search([
            ("product_id", "=", (article or self.article).id), ("is_inventory", "=", True)])


@tagged("post_install", "-at_install")
class TestInventaire(QuincInventaireCommon):
    def test_magasinier_saisit_mais_n_applique_pas_un_ecart(self):
        self._compte(self.quant1, 8, self.magasinier1)
        self.assertEqual(self.quant1.inventory_quantity, 8)
        self.assertEqual(self.quant1.quantity, 10)
        with self.assertRaises(UserError) as refus:
            self._applique(self.quant1, self.magasinier1)
        self.assertIn(A_VALIDER, str(refus.exception))
        self.assertEqual(self.quant1.quantity, 10)
        # Le comptage reste à valider.
        self.assertTrue(self.quant1.inventory_quantity_set)
        self.assertEqual(self.quant1.inventory_diff_quantity, -2)

    def test_ecart_refuse_par_les_autres_chemins(self):
        """Tout ce qui, dans Odoo, applique un comptage pour un magasinier."""
        self._compte(self.quant1, 8, self.magasinier1)
        contexte = {"default_quant_ids": self.quant1.ids}
        chemins = {
            "Tout appliquer": lambda: self._comme(
                self.env["stock.inventory.adjustment.name"], self.magasinier1).with_context(
                    **contexte).create({}).action_apply(),
            "suivi par lot": lambda: self._comme(
                self.env["stock.track.confirmation"], self.magasinier1).with_context(
                    **contexte).create({}).action_confirm(),
            "quantité en stock": lambda: self._inventorie(
                self.quant1, self.magasinier1).write({"inventory_quantity_auto_apply": 8}),
            "quantité en stock, par création": lambda: self._inventorie(
                self.env["stock.quant"], self.magasinier1).create({
                    "product_id": self.article.id, "inventory_quantity_auto_apply": 8,
                    "location_id": self.mag1.lot_stock_id.id}),
            "mise à jour depuis l'article": lambda: self._comme(
                self.env["stock.change.product.qty"], self.magasinier1).create({
                    "product_id": self.article.id, "new_quantity": 8,
                    "product_tmpl_id": self.article.product_tmpl_id.id}).change_product_qty(),
        }
        for chemin, action in chemins.items():
            with self.subTest(chemin=chemin):
                with self.assertRaises(UserError) as refus:
                    action()
                self.assertIn(A_VALIDER, str(refus.exception))
        self.assertEqual(self.quant1.quantity, 10)

    def test_article_non_compte_non_applicable(self):
        """Sans comptage, l'écart vaut tout le stock : l'appliquer le viderait."""
        self.env["stock.quant"].flush_model()
        self.quant1.inventory_diff_quantity = -10
        with self.assertRaises(UserError):
            self._applique(self.quant1, self.magasinier1)
        self.assertEqual(self.quant1.quantity, 10)

    def test_magasinier_applique_un_comptage_sans_ecart(self):
        self._compte(self.quant1, 10, self.magasinier1)
        self._applique(self.quant1, self.magasinier1)
        self.assertEqual(self.quant1.quantity, 10)
        self.assertFalse(self.quant1.inventory_quantity_set)

    def test_responsable_valide_l_ecart(self):
        for compte, ecart in ((8, 2), (11, 3)):  # un manquant, puis un surplus
            with self.subTest(compte=compte):
                avant = self._mouvements()
                self._compte(self.quant1, compte, self.magasinier1)
                self.assertEqual(self.quant1.user_id, self.magasinier1)
                self._applique(self.quant1, self.responsable1)
                self.assertEqual(self.quant1.quantity, compte)
                mouvement = self._mouvements() - avant
                self.assertEqual((mouvement.state, mouvement.quantity), ("done", ecart))
                # Le nom du compteur, pas celui de qui valide.
                self.assertIn(self.magasinier1.name, mouvement.name)
                self.assertNotIn(self.responsable1.name, mouvement.name)
        self.assertEqual(self.article.standard_price, 1000)

    def test_proprietaire_valide_l_ecart(self):
        self._compte(self.quant2, 8, self.magasinier2)
        self._applique(self.quant2, self.patron)
        self.assertEqual(self.quant2.quantity, 8)

    def test_compteur_du_dernier_comptage(self):
        self._compte(self.quant1, 8, self.magasinier1)
        self._compte(self.quant1, 9, self.responsable1)
        self.assertEqual(self.quant1.user_id, self.responsable1)

    def _vend(self, quantite):
        self._sortir(self.article, self.mag1, quantite, self.unite)

    def _conflit(self, utilisateur):
        """Odoo signale que le stock a bougé depuis le comptage."""
        action = self._applique(self.quant1, utilisateur)
        self.assertEqual(action["res_model"], "stock.inventory.conflict")
        self.assertEqual(self.quant1.quantity, 9)
        return self._comme(self.env[action["res_model"]], utilisateur).with_context(
            action["context"]).create({})

    def test_vente_entre_comptage_et_validation(self):
        self._compte(self.quant1, 8, self.magasinier1)
        self._vend(1)
        self.assertEqual(self.quant1.inventory_diff_quantity, -2)
        self._conflit(self.responsable1).action_keep_difference()
        self.assertEqual(self.quant1.quantity, 7)
        self.assertIn(self.magasinier1.name, self._mouvements().name)

    def test_vente_avant_le_comptage_mais_saisie_apres(self):
        """L'autre choix d'Odoo : la quantité comptée tient déjà compte de la vente."""
        self._compte(self.quant1, 8, self.magasinier1)
        self._vend(1)
        self._conflit(self.responsable1).action_keep_counted_quantity()
        self.assertEqual(self.quant1.quantity, 8)

    def test_vente_apres_un_comptage_juste(self):
        """Le magasinier confirme l'absence d'écart, mais n'en crée pas un."""
        self._compte(self.quant1, 10, self.magasinier1)
        self._vend(1)
        with self.assertRaises(UserError) as refus:
            self._conflit(self.magasinier1).action_keep_counted_quantity()
        self.assertIn(A_VALIDER, str(refus.exception))
        self._conflit(self.magasinier1).action_keep_difference()
        self.assertEqual(self.quant1.quantity, 9)
        self.assertFalse(self.quant1.inventory_quantity_set)

    def test_inventaire_de_l_autre_magasin(self):
        self._compte(self.quant2, 8, self.magasinier2)
        for utilisateur in (self.magasinier1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                with self.assertRaises(AccessError):
                    self._compte(self.quant2, 5, utilisateur)
                with self.assertRaises(AccessError):
                    self._applique(self.quant2, utilisateur)
        self.assertEqual((self.quant2.quantity, self.quant2.inventory_quantity), (10, 8))

    def test_article_jamais_stocke(self):
        for utilisateur, responsable in ((self.magasinier1, self.responsable1),
                                         (self.responsable1, self.responsable1)):
            article = self._cree_article(f"Article neuf {utilisateur.login}")
            valeurs = {"product_id": article.id, "inventory_quantity": 4}
            with self.subTest(utilisateur=utilisateur.login):
                with self.assertRaises(AccessError):
                    self._inventorie(self.env["stock.quant"], utilisateur).create(
                        {**valeurs, "location_id": self.mag2.lot_stock_id.id})
                quant = self._inventorie(self.env["stock.quant"], utilisateur).create(
                    {**valeurs, "location_id": self.mag1.lot_stock_id.id})
                self.assertEqual((quant.quantity, quant.inventory_quantity), (0, 4))
                self.assertEqual(quant.user_id, utilisateur)
                self._applique(quant, responsable)
                self.assertEqual(self._stock(article, self.mag1), 4)

    def test_ecriture_hors_mode_inventaire_refusee(self):
        Quant = self.env["stock.quant"]
        neuf = self._cree_article("Article sans mouvement")
        ailleurs = {
            "clients": self.env.ref("stock.stock_location_customers"),
            "pertes": self.article.property_stock_inventory,
            "transit": self.company.internal_transit_location_id,
            # Même rangé sous un magasin.
            "rebut du magasin": self.env["stock.location"].create({
                "name": "Casse", "usage": "inventory",
                "location_id": self.mag1.view_location_id.id})}
        for utilisateur in (self.vendeur1, self.magasinier1, self.responsable1):
            for mode in (False, True):
                vu = lambda e: self._comme(e, utilisateur).with_context(inventory_mode=mode)
                base = {"product_id": neuf.id, "location_id": self.mag1.lot_stock_id.id}
                gestes = {
                    "quantité": lambda: vu(self.quant1).write({"quantity": 99}),
                    "réservation": lambda: vu(self.quant1).write({"reserved_quantity": 9}),
                    "article": lambda: vu(self.quant1).write({"product_id": neuf.id}),
                    "création": lambda: vu(Quant).create({**base, "quantity": 99}),
                }
                for nom, emplacement in ailleurs.items():
                    gestes[f"déplacé vers {nom}"] = lambda e=emplacement: vu(
                        self.quant1).write({"location_id": e.id})
                    gestes[f"créé dans {nom}"] = lambda e=emplacement: vu(Quant).create(
                        {**base, "location_id": e.id, "inventory_quantity": 3})
                for geste, action in gestes.items():
                    with self.subTest(geste=geste, utilisateur=utilisateur.login, mode=mode):
                        with self.assertRaises(UserError):
                            action()
        self.assertEqual(self.quant1.quantity, 10)
        self.assertEqual(self.quant1.location_id, self.mag1.lot_stock_id)
        self.assertFalse(neuf.qty_available)

    def test_quantite_par_defaut_du_contexte_ignoree(self):
        for utilisateur in (self.magasinier1, self.responsable1):
            for mode in (False, True):
                article = self._cree_article(f"Article neuf {utilisateur.login} {mode}")
                quant = self._comme(self.env["stock.quant"], utilisateur).with_context(
                    inventory_mode=mode, default_quantity=99).create({
                        "product_id": article.id, "location_id": self.mag1.lot_stock_id.id})
                with self.subTest(utilisateur=utilisateur.login, mode=mode):
                    self.assertEqual(quant.quantity, 0)

    def test_quantite_par_defaut_personnelle_ignoree(self):
        """Ce défaut créerait du stock sans mouvement."""
        for utilisateur in (self.magasinier1, self.responsable1):
            for champ, valeur in (("quantity", 99), ("reserved_quantity", 9)):
                self.env["ir.default"].set(
                    "stock.quant", champ, valeur, user_id=utilisateur.id)
            for mode in (False, True):
                for valeurs in ({}, {"inventory_quantity": 4}):
                    article = self._cree_article(f"Neuf {utilisateur.login} {mode} {valeurs}")
                    quant = self._comme(self.env["stock.quant"], utilisateur).with_context(
                        inventory_mode=mode).create({
                            "product_id": article.id, **valeurs,
                            "location_id": self.mag1.lot_stock_id.id})
                    with self.subTest(utilisateur=utilisateur.login, mode=mode, valeurs=valeurs):
                        self.assertEqual((quant.quantity, quant.reserved_quantity), (0, 0))
                        self.assertEqual(article.qty_available, 0)

    def test_nom_par_defaut_personnel_ignore(self):
        for mode in (False, True):
            self.env["ir.default"].set("stock.quant", "user_id", self.responsable1.id,
                                       user_id=self.magasinier1.id)
            for valeurs in ({}, {"inventory_quantity": 4}):
                article = self._cree_article(f"Neuf {mode} {valeurs}")
                quant = self._comme(self.env["stock.quant"], self.magasinier1).with_context(
                    inventory_mode=mode).create({
                        "product_id": article.id, "location_id": self.mag1.lot_stock_id.id,
                        **valeurs})
                with self.subTest(mode=mode, valeurs=valeurs):
                    self.assertNotEqual(quant.sudo().user_id, self.responsable1)

    def test_comptage_par_defaut_porte_le_nom(self):
        for utilisateur in (self.magasinier1, self.responsable1):
            for mode in (False, True):
                for source in ("contexte", "ir.default"):
                    for valeur in (4, 0):
                        article = self._cree_article(
                            f"Neuf {utilisateur.login} {mode} {source} {valeur}")
                        Quant = self._comme(self.env["stock.quant"], utilisateur).with_context(
                            inventory_mode=mode)
                        if source == "contexte":
                            Quant = Quant.with_context(default_inventory_quantity=valeur)
                        else:
                            self.env["ir.default"].set("stock.quant", "inventory_quantity",
                                                       valeur, user_id=utilisateur.id)
                        quant = Quant.create({
                            "product_id": article.id, "location_id": self.mag1.lot_stock_id.id})
                        with self.subTest(utilisateur=utilisateur.login, mode=mode,
                                          source=source, valeur=valeur):
                            self.assertEqual(quant.inventory_quantity, valeur)
                            self.assertEqual(quant.sudo().user_id, utilisateur)
                    self.env["ir.default"].search([("user_id", "=", utilisateur.id)]).unlink()

    def test_stock_deplace_sans_bon_reserve_au_proprietaire(self):
        """`move_quants`, appelable à distance, crée un mouvement d'inventaire."""
        rayon = self.env["stock.location"].create(
            {"name": "Rayon", "location_id": self.mag1.lot_stock_id.id})
        for utilisateur in (self.magasinier1, self.responsable1):
            for destination in (rayon, self.article.property_stock_inventory):
                with self.subTest(utilisateur=utilisateur.login, vers=destination.name), \
                        self.assertRaises(AccessError):
                    self._comme(self.quant1, utilisateur).move_quants(destination)
        self.assertEqual(self.quant1.quantity, 10)

    def test_nom_du_compteur_non_falsifiable(self):
        """Sous le nom du responsable, un comptage du magasinier passerait inaperçu."""
        self._compte(self.quant1, 8, self.responsable1)
        self.assertEqual(self.quant1.user_id, self.responsable1)
        for mode in (False, True):
            quant = self._comme(self.quant1, self.magasinier1).with_context(inventory_mode=mode)
            for faux in (self.responsable1.id, False):
                with self.subTest(mode=mode, faux=faux):
                    self.quant1.user_id = self.responsable1
                    quant.write({"inventory_quantity": 3, "user_id": faux})
                    self.assertEqual(self.quant1.user_id, self.magasinier1)
                    with self.assertRaises(AccessError):
                        quant.write({"user_id": faux})
            with self.subTest(mode=mode, geste="sans nom"):
                self.quant1.user_id = self.responsable1
                quant.write({"inventory_quantity": 4})
                self.assertEqual(self.quant1.user_id, self.magasinier1)
            for geste, valeurs, contexte in (
                    ("création", {"user_id": self.responsable1.id}, {}),
                    ("contexte", {}, {"default_user_id": self.responsable1.id})):
                article = self._cree_article(f"Article neuf {geste} {mode}")
                with self.subTest(mode=mode, geste=geste):
                    neuf = self._comme(self.env["stock.quant"], self.magasinier1).with_context(
                        inventory_mode=mode, **contexte).create({
                            "product_id": article.id, "inventory_quantity": 4,
                            "location_id": self.mag1.lot_stock_id.id, **valeurs})
                    self.assertEqual(neuf.sudo().user_id, self.magasinier1)

    def test_boutons_du_comptage(self):
        """« Définir » et « Effacer » écrivent eux-mêmes le nom."""
        for utilisateur in (self.magasinier1, self.responsable1):
            quant = self._inventorie(self.quant1, utilisateur)
            quant.action_set_inventory_quantity()
            self.assertEqual((quant.inventory_quantity, quant.user_id), (10, utilisateur))
            quant.action_clear_inventory_quantity()
            self.assertFalse(quant.inventory_quantity_set or quant.user_id)

    def test_annuler_un_ajustement_reserve_au_proprietaire(self):
        """Ce bouton d'Odoo changerait le stock sans comptage ni validation."""
        self._compte(self.quant1, 8, self.magasinier1)
        self._applique(self.quant1, self.responsable1)
        lignes = self._mouvements().move_line_ids
        for utilisateur in (self.magasinier1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login), self.assertRaises(AccessError):
                self._comme(lignes, utilisateur).action_revert_inventory()
        self.assertEqual(self.quant1.quantity, 8)
        self._comme(lignes, self.patron).action_revert_inventory()
        self.assertEqual(self.quant1.quantity, 10)

    def test_proprietaire_ecrit_la_quantite(self):
        self._comme(self.quant1, self.patron).write({"quantity": 12})
        self.assertEqual(self.quant1.quantity, 12)


@tagged("post_install", "-at_install")
class TestEcranInventaire(QuincInventaireCommon):
    """L'action du menu, avec ses filtres par défaut."""

    def _action(self, utilisateur):
        return self._comme(
            self.env.ref("quincaillerie.menu_quinc_stock_inventaire").sudo().action,
            utilisateur).run()

    def _filtres(self, utilisateur):
        Quant = self._comme(self.env["stock.quant"], utilisateur)
        arch = etree.fromstring(Quant.get_view(False, "search")["arch"])
        return {f.get("name"): f for f in arch.xpath("//filter[@name]")}

    def _domaine_du_filtre(self, nom, utilisateur):
        return safe_eval(self._filtres(utilisateur)[nom].get("domain") or "[]",
                         {"uid": utilisateur.id})

    def _affiche(self, utilisateur):
        """(lignes, regroupements) à l'ouverture : domaine de l'action et filtres
        que son contexte active."""
        action = self._action(utilisateur)
        domaine, groupes = action["domain"], []
        filtres = self._filtres(utilisateur)
        for cle, valeur in action["context"].items():
            if cle.startswith("search_default_") and valeur:
                filtre = filtres[cle.removeprefix("search_default_")]
                domaine = expression.AND(
                    [domaine, safe_eval(filtre.get("domain") or "[]", {"uid": utilisateur.id})])
                groupe = safe_eval(filtre.get("context") or "{}").get("group_by")
                groupes += [groupe] if groupe else []
        lignes = self._comme(self.env["stock.quant"], utilisateur).with_context(
            action["context"]).search(domaine)
        return lignes, groupes

    def test_tout_le_stock_de_ses_magasins(self):
        """Compté ou non, attribué à quelqu'un ou à personne."""
        attribue = self._stocke(self.mag1, 3, self._cree_article("Article attribué"))
        attribue.user_id = self.responsable1
        tous = self.quant1 + self.quant2 + attribue
        for utilisateur, attendus in (
                (self.magasinier1, self.quant1 + attribue),
                (self.responsable1, self.quant1 + attribue),
                (self.magasinier2, self.quant2), (self.patron, tous)):
            with self.subTest(utilisateur=utilisateur.login):
                lignes, groupes = self._affiche(utilisateur)
                self.assertEqual(lignes & tous, attendus)
                self.assertEqual(groupes, ["product_categ_id"])

    def test_groupe_par_famille(self):
        action = self._action(self.magasinier1)
        groupes = self._comme(self.env["stock.quant"], self.magasinier1).with_context(
            action["context"]).web_read_group(
                action["domain"] + [("product_id", "=", self.article.id)],
                ["quantity:sum"], ["product_categ_id"])["groups"]
        self.assertEqual([g["product_categ_id"][0] for g in groupes], self.article.categ_id.ids)

    def test_total_des_ecarts_sans_les_non_comptes(self):
        """Pour Odoo, un article non compté manque en entier."""
        non_compte = self._stocke(self.mag1, 3, self._cree_article("Article non compté"))
        self._compte(self.quant1, 8, self.magasinier1)
        groupe, = self._comme(self.env["stock.quant"], self.magasinier1).read_group(
            [("id", "in", (self.quant1 + non_compte).ids)],
            ["inventory_diff_quantity:sum"], ["product_categ_id"])
        self.assertEqual(groupe["inventory_diff_quantity"], -2)

    def test_bouton_nouveau(self):
        """La liste étant groupée, il ouvre une fiche : elle doit permettre de compter."""
        article = self._cree_article("Article neuf")
        action = self._action(self.magasinier2)
        vue, mode = action["views"][1]
        self.assertEqual(mode, "form")
        self.env.invalidate_all()
        fiche = Form(self.env["stock.quant"].with_user(self.magasinier2).with_context(
            action["context"]), vue)
        self.assertEqual(fiche.location_id, self.mag2.lot_stock_id)
        fiche.product_id = article
        fiche.inventory_quantity = 4
        quant = fiche.save()
        self.assertEqual((quant.inventory_quantity, quant.quantity), (4, 0))
        self.assertEqual(quant.location_id, self.mag2.lot_stock_id)
        self.assertEqual(quant.user_id, self.magasinier2)

    def test_ecarts_a_valider(self):
        juste = self._stocke(self.mag1, 3, self._cree_article("Article juste"))
        self._stocke(self.mag1, 3, self._cree_article("Article non compté"))
        self._compte(self.quant1, 8, self.magasinier1)
        self._compte(juste, 3, self.magasinier1)
        action = self._action(self.responsable1)
        domaine = action["domain"] + self._domaine_du_filtre(
            "quinc_ecarts_a_valider", self.responsable1)
        self.assertEqual(
            self._comme(self.env["stock.quant"], self.responsable1).search(domaine), self.quant1)

    def test_appliquer_reserve_au_responsable(self):
        """Le bouton est caché au magasinier quand il lui serait refusé."""
        juste = self._stocke(self.mag1, 3, self._cree_article("Article juste"))
        self._compte(self.quant1, 8, self.magasinier1)
        self._compte(juste, 3, self.magasinier1)
        for utilisateur, caches in ((self.magasinier1, self.quant1),
                                    (self.responsable1, self.env["stock.quant"]),
                                    (self.patron, self.env["stock.quant"])):
            vue = self._action(utilisateur)["views"][0][0]
            arch = etree.fromstring(self._comme(
                self.env["stock.quant"], utilisateur).get_view(vue, "list")["arch"])
            bouton, = arch.xpath("//button[@name='action_apply_inventory']")
            visibles = self.env["stock.quant"].union(*(
                q for q in self.quant1 + juste if not safe_eval(bouton.get("invisible"), {
                    c: self._comme(q, utilisateur)[c]
                    for c in ("inventory_quantity_set", "quinc_ecart_a_valider")})))
            with self.subTest(utilisateur=utilisateur.login):
                self.assertEqual(visibles, self.quant1 + juste - caches)

    def test_colonnes(self):
        for utilisateur in (self.magasinier1, self.responsable1):
            action = self._action(utilisateur)
            vue, mode = action["views"][0]
            self.assertEqual(mode, "list")
            arch = etree.fromstring(self._comme(
                self.env["stock.quant"], utilisateur).get_view(vue, "list")["arch"])
            self.assertEqual(arch.get("editable"), "bottom")
            colonnes = {c.get("name"): c for c in arch.xpath("//field")}
            for nom in ("product_id", "product_categ_id", "location_id", "quantity",
                        "inventory_quantity", "inventory_diff_quantity", "user_id"):
                self.assertIn(nom, colonnes)
                self.assertNotIn(colonnes[nom].get("optional"), ("hide", "hidden"), nom)
                self.assertNotIn(colonnes[nom].get("column_invisible"), ("True", "1"), nom)
            self.assertEqual(colonnes["quantity"].get("optional"), "show")
            self.assertFalse(action["context"].get("hide_location"))

    def test_inventaire_en_cartes(self):
        for utilisateur in (self.magasinier1, self.responsable1):
            action = self._action(utilisateur)
            self.assertIn("kanban", action["view_mode"].split(","))
            self.assertEqual(action["mobile_view_mode"], "kanban")
            vue, = [v for v, mode in action["views"] if mode == "kanban"]
            arch = etree.fromstring(self._comme(
                self.env["stock.quant"], utilisateur).get_view(vue, "kanban")["arch"])
            self.assertEqual(arch.get("sample"), "0")
            carte, = arch.xpath("//t[@t-name='card']")
            champs = {c.get("name"): c for c in carte.xpath(".//field")}
            for nom in ("product_id", "quantity", "inventory_quantity"):
                self.assertIn(nom, champs)
            # Vide tant que rien n'est compté, et non 0.
            self.assertEqual(champs["inventory_quantity"].get("widget"), "quinc_compte")
            self.assertTrue(carte.xpath(".//button[@name='action_quinc_compter']"))

    def test_saisie_depuis_une_carte(self):
        action = self._comme(self.quant1, self.magasinier1).with_context(
            self._action(self.magasinier1)["context"]).action_quinc_compter()
        self.assertEqual((action["res_model"], action["res_id"], action["target"]),
                         ("stock.quant", self.quant1.id, "new"))
        vue, mode = action["views"][0]
        self.assertEqual(mode, "form")
        self.env.invalidate_all()
        fiche = Form(self.quant1.with_user(self.magasinier1).with_context(action["context"]), vue)
        fiche.inventory_quantity = 8
        fiche.save()
        self.env.flush_all()
        self.assertEqual(
            (self.quant1.inventory_quantity, self.quant1.inventory_diff_quantity,
             self.quant1.quantity, self.quant1.user_id),
            (8, -2, 10, self.magasinier1))

    def test_saisie_depuis_une_carte_de_l_autre_magasin(self):
        self._compte(self.quant2, 8, self.magasinier2)
        for utilisateur in (self.magasinier1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login), self.assertRaises(AccessError):
                self._comme(self.quant2, utilisateur).action_quinc_compter()

    def test_nouvelle_ligne_dans_son_magasin(self):
        """Odoo proposerait toujours le stock du premier magasin."""
        for utilisateur, magasin in ((self.magasinier1, self.mag1), (self.magasinier2, self.mag2),
                                     (self.responsable2, self.mag2)):
            contexte = self._action(utilisateur)["context"]
            defauts = self._comme(self.env["stock.quant"], utilisateur).with_context(
                contexte).default_get(["location_id"])
            self.assertEqual(defauts.get("location_id"), magasin.lot_stock_id.id)


@tagged("post_install", "-at_install")
class TestValeurDuStock(QuincInventaireCommon):
    """La valeur du stock est au coût : divisée par la quantité, elle le donnerait."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cher = cls._cree_article("Perceuse reçue")

    def setUp(self):
        super().setUp()
        self._recoit(self._commande(
            self.fournisseur, self.mag1, [(self.cher, 10, self.unite, 700)]).picking_ids,
            self.magasinier1)
        self.domaine = [("product_id", "=", self.cher.id), ("location_id.usage", "=", "internal")]

    def _regroupements(self, Quant):
        """Tous les appels qui rendent la valeur d'un groupe, ou s'en servent."""
        domaine = self.domaine
        groupes = ["product_id", "location_id"]
        return {
            "read_group": lambda: Quant.read_group(
                domaine, ["value:sum", "quantity:sum"], groupes, lazy=False),
            "autre nom": lambda: Quant.read_group(domaine, ["v:sum(value)"], groupes),
            "web_read_group": lambda: Quant.web_read_group(domaine, ["value:sum"], groupes),
            "total": lambda: Quant._read_group(domaine, [], ["value:sum"]),
            "par emplacement": lambda: Quant._read_group(
                [("location_id.usage", "=", "internal")], ["location_id"], ["value:sum"]),
        }

    def test_valeur_refusee_hors_proprietaire(self):
        for utilisateur in (self.vendeur1, self.magasinier1, self.responsable1):
            Quant = self._comme(self.env["stock.quant"], utilisateur)
            gestes = {
                **self._regroupements(Quant),
                "condition": lambda: Quant._read_group(
                    self.domaine, ["location_id"], having=[("value:sum", ">", 0)]),
                "tri": lambda: Quant._read_group(
                    self.domaine, ["location_id"], order="value:sum"),
            }
            for nom, geste in gestes.items():
                with self.subTest(qui=utilisateur.login, appel=nom), \
                        self.assertRaisesRegex(AccessError, "valeur du stock"):
                    geste()
            # La quantité, elle, se regroupe toujours.
            (_lieu, quantite), = Quant._read_group(
                self.domaine, ["location_id"], ["quantity:sum"])
            self.assertEqual(quantite, 10)

    def test_valeur_lue_par_le_proprietaire(self):
        Quant = self._comme(self.env["stock.quant"], self.patron)
        appels = self._regroupements(Quant)
        groupe, = appels["read_group"]()
        self.assertEqual((groupe["value"], groupe["quantity"]), (7000, 10))
        self.assertEqual(appels["web_read_group"]()["groups"][0]["value"], 7000)
        self.assertEqual(appels["total"](), [(7000,)])

    def test_ecrans_du_stock_sans_la_valeur(self):
        """Une liste groupée demande le total de chacune de ses colonnes : aucun écran de
        quants ne doit demander celui de la valeur."""
        vues = self.env["ir.ui.view"].search([
            ("model", "=", "stock.quant"), ("type", "in", ("list", "kanban", "pivot", "graph"))])
        inventaire = self.env.ref("quincaillerie.view_quinc_inventaire")
        self.assertIn(inventaire, vues)
        for utilisateur in (self.vendeur1, self.magasinier1, self.responsable1, self.patron):
            Quant = self._comme(self.env["stock.quant"], utilisateur)
            totaux = Quant.fields_get(attributes=["aggregator"])
            self.assertEqual("value" in totaux, utilisateur == self.patron)
            for vue in vues:
                with self.subTest(qui=utilisateur.login, vue=vue.name):
                    arch = etree.fromstring(Quant.get_view(vue.id, vue.type)["arch"])
                    champs = {n.get("name") for n in arch.xpath("//field")}
                    demandes = [
                        f"{champ}:{totaux[champ]['aggregator']}" for champ in sorted(champs)
                        if Quant._fields[champ].store and totaux[champ].get("aggregator")]
                    if "value" in champs:
                        self.assertEqual(utilisateur, self.patron)
                        demandes.append("value:sum")
                    groupes = Quant.web_read_group(
                        self.domaine, demandes, ["product_categ_id"])["groups"]
                    self.assertEqual(len(groupes), 1)
