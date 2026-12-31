from lxml import etree

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tools.safe_eval import safe_eval

from .test_security import QuincSecurityCommon

# Aucun nom de champ de ce genre ne doit sortir d'un écran de réception.
MOTS_DE_PRIX = ("price", "cost", "amount", "margin", "value_svl", "total_value")


class QuincAchatsCommon(QuincSecurityCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.magasinier2 = cls._cree_utilisateur(
            "m2", "quincaillerie.group_quinc_magasinier", ["MAG2"])
        cls.mag1, cls.mag2 = cls._magasin("MAG1"), cls._magasin("MAG2")
        cls.unite = cls.env.ref("uom.product_uom_unit")
        cls.fournisseur = cls.env["res.partner"].create({"name": "Fournisseur test"})
        cls.article = cls._cree_article("Boulon test")

    @classmethod
    def _cree_article(cls, nom, **valeurs):
        return cls.env["product.product"].create({
            "name": nom, "is_storable": True,
            "categ_id": cls.env.ref("quincaillerie.categ_visserie").id, **valeurs})

    def _stock(self, article, magasin):
        return article.with_context(warehouse_id=magasin.id).qty_available


@tagged("post_install", "-at_install")
class TestAchats(QuincAchatsCommon):
    def _categories(self):
        return self.env["product.category"].browse(self.env["ir.model.data"].search([
            ("module", "=", "quincaillerie"), ("model", "=", "product.category"),
        ]).mapped("res_id"))

    def test_cout_moyen_par_defaut(self):
        categories = self._categories()
        self.assertEqual(len(categories), 9)
        for categorie in categories:
            self.assertEqual(categorie.property_cost_method, "average", categorie.name)
            self.assertEqual(categorie.property_valuation, "manual_periodic", categorie.name)
        self.assertEqual(self.article.purchase_method, "receive")

    def test_valorisation_retablie_et_idempotente(self):
        """Relancée, la mise en place rétablit les réglages sans rien revaloriser."""
        self._recoit(self._commande(
            self.fournisseur, self.mag1, [(self.article, 10, self.unite, 1000)]).picking_ids,
            self.magasinier1)
        self.env["ir.default"].set("product.template", "purchase_method", "purchase")
        self.company._quinc_setup_valorisation()
        self.assertEqual(self._cree_article("Écrou test").purchase_method, "receive")
        couches = self.env["stock.valuation.layer"].search_count(
            [("company_id", "=", self.company.id)])
        self.company._quinc_setup_valorisation()
        self.assertEqual(couches, self.env["stock.valuation.layer"].search_count(
            [("company_id", "=", self.company.id)]))

    def test_valorisation_propre_a_la_societe(self):
        """Une autre société garde ses réglages tant qu'elle n'est pas mise en place."""
        societe = self.env["res.company"].create({"name": "Société d'essai"})
        categorie = self.env.ref("quincaillerie.categ_visserie").with_company(societe)
        self.assertEqual(categorie.property_cost_method, "standard")
        societe._quinc_setup_valorisation()
        self.assertEqual(categorie.property_cost_method, "average")

    def test_reception_au_rouleau_stock_au_metre(self):
        rouleau = self.env.ref("quincaillerie.uom_rouleau_100m")
        cable = self._cree_article(
            "Câble test", uom_id=self.env.ref("uom.product_uom_meter").id, uom_po_id=rouleau.id)
        commande = self._commande(self.fournisseur, self.mag1, [(cable, 2, rouleau, 180000)])
        self._recoit(commande.picking_ids, self.magasinier1)
        self.assertEqual(self._stock(cable, self.mag1), 200)
        self.assertEqual(self._stock(cable, self.mag2), 0)
        self.assertEqual(cable.standard_price, 1800)

    def test_cout_moyen_apres_deux_receptions(self):
        for prix in (1000, 2000):
            commande = self._commande(
                self.fournisseur, self.mag1, [(self.article, 10, self.unite, prix)])
            self._recoit(commande.picking_ids, self.magasinier1)
        self.assertEqual(self.article.standard_price, 1500)

    def test_reception_partielle(self):
        premiere = self._commande(
            self.fournisseur, self.mag1, [(self.article, 6, self.unite, 1000)])
        self._recoit(premiere.picking_ids, self.magasinier1)

        commande = self._commande(
            self.fournisseur, self.mag1, [(self.article, 10, self.unite, 2000)])
        reception = self._recoit(commande.picking_ids, self.magasinier1, {self.article: 6})
        self.assertEqual(self._stock(self.article, self.mag1), 12)
        self.assertEqual(commande.order_line.qty_received, 6)
        # 6 à 1 000 et 6 à 2 000 : les 4 qui manquent ne comptent pas.
        self.assertEqual(self.article.standard_price, 1500)

        reliquat = commande.picking_ids - reception
        self.assertEqual(len(reliquat), 1)
        self.assertEqual(reliquat.state, "assigned")
        self.assertEqual(reliquat.picking_type_id, self.mag1.in_type_id)
        self.assertEqual(reliquat.move_ids.product_uom_qty, 4)
        # Le prix d'achat suit le reliquat, sans que le magasinier l'ait vu.
        self.assertEqual(reliquat.sudo().move_ids.price_unit, 2000)
        self._recoit(reliquat, self.magasinier1)
        self.assertEqual(commande.order_line.qty_received, 10)
        self.assertEqual(self.article.standard_price, (6 * 1000 + 10 * 2000) / 16)

    def _specification(self, noeud, modele):
        """Ce que le navigateur demande pour une vue : ses champs et, pour les
        listes imbriquées, ceux de la sous-vue."""
        specification = {}
        for champ in noeud.xpath(
                ".//field[not(ancestor::field[ancestor-or-self::* = $n])]", n=noeud):
            nom = champ.get("name")
            description = modele._fields[nom]
            if description.type in ("one2many", "many2many"):
                sous_vues = champ.xpath("./list | ./form | ./kanban")
                sous_champs = {"display_name": {}}
                for sous_vue in sous_vues:
                    sous_champs.update(self._specification(
                        sous_vue, self.env[description.comodel_name]))
                specification[nom] = {"fields": sous_champs}
            elif description.relational:
                specification[nom] = {"fields": {"display_name": {}}}
            else:
                specification[nom] = {}
        return specification

    def _champs_renvoyes(self, valeur):
        if isinstance(valeur, dict):
            for cle, contenu in valeur.items():
                yield cle
                yield from self._champs_renvoyes(contenu)
        elif isinstance(valeur, (list, tuple)):
            for contenu in valeur:
                yield from self._champs_renvoyes(contenu)

    def test_magasinier_recoit_sans_voir_les_prix(self):
        prix = 98765
        commande = self._commande(
            self.fournisseur, self.mag1, [(self.article, 10, self.unite, prix)])
        reception = commande.picking_ids
        for enregistrement in (reception, reception.move_ids):
            vu = self._comme(enregistrement, self.magasinier1)
            arch = etree.fromstring(vu.get_view(view_type="form")["arch"])
            specification = self._specification(arch, vu)
            self.assertIn("product_id" if vu._name == "stock.move" else "partner_id",
                          specification)
            donnees = vu.web_read(specification)
            champs = set(self._champs_renvoyes(donnees))
            self.assertFalse(
                [c for c in champs if any(mot in c for mot in MOTS_DE_PRIX)], vu._name)
            self.assertNotIn(str(prix), str(donnees))
        # Même en demandant un à un tous les champs que ses droits lui ouvrent.
        for enregistrement in (reception, reception.move_ids, reception.move_line_ids):
            vu = self._comme(enregistrement, self.magasinier1)
            champs = vu.fields_get()
            self.assertNotIn("price_unit", champs)
            lus = 0
            for champ in champs:
                try:
                    valeurs = vu.read([champ])
                except AccessError:
                    continue  # lié à un modèle fermé, la comptabilité par exemple
                lus += 1
                self.assertNotIn(str(prix), str(valeurs), champ)
            self.assertGreater(lus, 30, vu._name)

        for utilisateur in (self.magasinier1, self.responsable1, self.vendeur1):
            with self.subTest(utilisateur=utilisateur.login):
                with self.assertRaises(AccessError):
                    self._comme(reception.move_ids, utilisateur).price_unit
                with self.assertRaises(AccessError):
                    self._comme(reception.move_ids, utilisateur).read(["price_unit"])
                self.assertFalse(self._comme(self.env["purchase.order"], utilisateur).search([]))
        with self.assertRaises(AccessError):
            self._comme(reception.move_ids, self.magasinier1).write({"price_unit": 1})
        self.assertEqual(self._comme(reception.move_ids, self.patron).price_unit, prix)

    def test_nom_de_la_commande_sans_son_montant(self):
        """Odoo ajoute le montant au nom de la commande si le contexte le demande,
        et ce nom se lit depuis la réception."""
        commande = self._commande(
            self.fournisseur, self.mag1, [(self.article, 1, self.unite, 777)])

        def nom(utilisateur):
            vu = self._comme(commande.picking_ids, utilisateur)
            return vu.with_context(show_total_amount=True).read(
                ["purchase_id"])[0]["purchase_id"][1]

        self.assertEqual(nom(self.magasinier1), commande.name)
        self.assertIn("777", nom(self.patron))

    def test_magasinier_corrige_une_demande_par_une_quantite_negative(self):
        """Odoo fusionne les mouvements d'un même transfert en comparant leur
        prix, et recalcule ce prix si l'un d'eux est négatif."""
        reception = self.env["stock.picking"].with_user(self.magasinier1).create({
            "picking_type_id": self.mag1.in_type_id.id,
            "location_id": self.env.ref("stock.stock_location_suppliers").id,
            "location_dest_id": self.mag1.lot_stock_id.id})

        def ajoute(quantite):
            self._comme(reception, self.magasinier1).write({"move_ids": [Command.create({
                "name": "Boulon", "product_id": self.article.id, "product_uom_qty": quantite,
                "location_id": reception.location_id.id,
                "location_dest_id": reception.location_dest_id.id})]})
            self._comme(reception, self.magasinier1).action_confirm()

        ajoute(10)
        ajoute(5)
        self.assertEqual(reception.move_ids.mapped("product_uom_qty"), [15])
        ajoute(-3)
        self.assertEqual(reception.move_ids.mapped("product_uom_qty"), [12])

    def test_reception_de_l_autre_magasin_invisible(self):
        reception = self._commande(
            self.fournisseur, self.mag2, [(self.article, 10, self.unite, 1000)]).picking_ids
        vu = self._comme(reception, self.magasinier1)
        self.assertFalse(vu.search([("id", "=", reception.id)]))
        with self.assertRaises(AccessError):
            vu.read(["name"])
        with self.assertRaises(AccessError):
            self._comme(reception, self.magasinier1).button_validate()
        self.assertEqual(reception.state, "assigned")
        self._recoit(reception, self.magasinier2)
        self.assertEqual(self._stock(self.article, self.mag2), 10)
        self.assertEqual(self._stock(self.article, self.mag1), 0)

    def test_facture_fournisseur_sur_quantites_recues(self):
        commande = self._commande(
            self.fournisseur, self.mag1, [(self.article, 10, self.unite, 1000)])
        self._recoit(commande.picking_ids, self.magasinier1, {self.article: 6})
        self._comme(commande, self.patron).action_create_invoice()
        facture = self._comme(commande.invoice_ids, self.patron)
        self.assertEqual(facture.invoice_line_ids.quantity, 6)
        facture.invoice_date = fields.Date.today()
        facture.action_post()
        self.assertEqual(facture.state, "posted")
        self.assertEqual(facture.amount_total, 6000)


@tagged("post_install", "-at_install")
class TestCoutNonFalsifiable(QuincAchatsCommon):
    """Le magasinier reçoit, mais ne choisit pas le coût d'un article et ne peut
    pas deviner un prix d'achat, même par un appel technique (RPC)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cher = cls._cree_article("Article cher")
        cls.fournisseurs = cls.env.ref("stock.stock_location_suppliers")

    def setUp(self):
        super().setUp()
        self.achat = self._commande(
            self.fournisseur, self.mag1, [(self.article, 10, self.unite, 1000)])
        self._recoit(self.achat.picking_ids, self.magasinier1)
        self.assertEqual(self.article.standard_price, 1000)

    def _valeurs(self, **valeurs):
        return {
            "name": "Boulon", "product_id": self.article.id, "product_uom_qty": 10,
            "location_id": self.fournisseurs.id,
            "location_dest_id": self.mag1.lot_stock_id.id, **valeurs}

    def _bon(self, *mouvements, **contexte):
        """Une réception sans commande, créée par le magasinier de MAG1."""
        return self._comme(self.env["stock.picking"], self.magasinier1).with_context(
            **contexte).create({
                "picking_type_id": self.mag1.in_type_id.id,
                "location_id": self.fournisseurs.id,
                "location_dest_id": self.mag1.lot_stock_id.id,
                "move_ids": [Command.create(valeurs) for valeurs in mouvements]})

    def _recoit_bon(self, bon):
        self._comme(bon, self.magasinier1).action_confirm()
        self._recoit(bon, self.magasinier1)
        return self.article.standard_price

    def test_prix_impose_a_la_creation(self):
        self.assertEqual(self._recoit_bon(self._bon(self._valeurs(price_unit=9000))), 1000)
        bon = self._bon()
        self._comme(self.env["stock.move"], self.magasinier1).create(
            self._valeurs(price_unit=9000, picking_id=bon.id))
        self.assertEqual(self._recoit_bon(bon), 1000)
        # Une valeur par défaut du contexte, ou une copie, n'y changent rien.
        # Odoo retire ces défauts d'une création imbriquée, pas d'une création directe.
        bon = self._bon()
        mouvement = self._comme(self.env["stock.move"], self.magasinier1).with_context(
            default_price_unit=9000).create(self._valeurs(picking_id=bon.id))
        self.assertEqual(mouvement.sudo().price_unit, 0)
        self.assertEqual(self._recoit_bon(bon), 1000)
        origine = self._bon(self._valeurs())
        bon = self._bon()
        self._comme(origine.move_ids, self.magasinier1).copy(
            {"picking_id": bon.id, "price_unit": 9000})
        self.assertEqual(self._recoit_bon(bon), 1000)
        with self.assertRaises(UserError):
            self._comme(self.achat.picking_ids.move_ids, self.magasinier1).copy(
                {"picking_id": self._bon().id, "purchase_line_id": False})

    def test_marque_du_reliquat_non_imitable(self):
        mouvement = self._comme(self.env["stock.move"], self.magasinier1).with_context(
            quinc_flux_reliquat="-".join(["flux", "reliquat"])).create(
                self._valeurs(price_unit=9000))
        self.assertEqual(mouvement.sudo().price_unit, 0)

    def test_proprietaire_choisit_le_prix(self):
        mouvement = self._comme(self.env["stock.move"], self.patron).create(
            self._valeurs(price_unit=9000))
        self.assertEqual(mouvement.price_unit, 9000)

    def test_prix_d_achat_non_devinable(self):
        """Odoo fusionne deux mouvements de même prix : un prix deviné ne doit pas
        se distinguer d'un prix faux."""
        resultats = []
        for devine in (2000, 2001):
            achat = self._commande(
                self.fournisseur, self.mag1, [(self.article, 10, self.unite, 2000)])
            reception = achat.picking_ids
            valeurs = self._valeurs(
                price_unit=devine, description_picking=reception.move_ids.description_picking,
                date_deadline=reception.move_ids.date_deadline)
            technique = {
                "purchase_line_id": achat.order_line.id,
                "location_final_id": reception.move_ids.location_final_id.id,
                "propagate_cancel": reception.move_ids.propagate_cancel}
            with self.assertRaises(AccessError):
                self._comme(reception, self.magasinier1).write(
                    {"move_ids": [Command.create({**valeurs, **technique})]})
            self._comme(reception, self.magasinier1).write({"move_ids": [Command.create(valeurs)]})
            # Même identique en tout point au mouvement de la commande.
            (reception.sudo().move_ids - achat.order_line.move_ids).write(technique)
            self._comme(reception, self.magasinier1).action_confirm()
            resultats.append(len(reception.move_ids))
        self.assertEqual(resultats, [2, 2])

    def test_prix_non_cherchable(self):
        """Un filtre sur le prix le ferait deviner aussi bien qu'une lecture."""
        reception = self.achat.picking_ids
        for modele, champ in (
                ("stock.move", "price_unit"), ("stock.picking", "move_ids.price_unit"),
                ("stock.move", "purchase_line_id.price_unit"),
                ("stock.picking", "purchase_id.amount_total")):
            with self.subTest(modele=modele, champ=champ):
                vus = self._comme(self.env[modele], self.magasinier1)
                try:
                    trouves = vus.search([(champ, ">", 0)])
                except AccessError:
                    continue
                cible = reception if modele == "stock.picking" else reception.move_ids
                self.assertFalse(trouves & cible)

    def test_lien_vers_l_achat_d_un_autre_article(self):
        achat = self._commande(
            self.fournisseur, self.mag1, [(self.cher, 10, self.unite, 50000)])
        self._recoit(achat.picking_ids, self.magasinier1)
        ligne, recu = achat.order_line, achat.picking_ids.move_ids
        for lien in ({"purchase_line_id": ligne.id}, {"origin_returned_move_id": recu.id}):
            with self.subTest(lien=lien, geste="création"), self.assertRaises(AccessError):
                self._bon(self._valeurs(**lien))
            with self.subTest(lien=lien, geste="contexte"):
                mouvement = self._comme(self.env["stock.move"], self.magasinier1).with_context(
                    **{f"default_{c}": v for c, v in lien.items()}).create(self._valeurs())
                self.assertFalse(mouvement.sudo()[next(iter(lien))])
            bon = self._bon(self._valeurs())
            with self.subTest(lien=lien, geste="écriture"), self.assertRaises(AccessError):
                self._comme(bon.move_ids, self.magasinier1).write(lien)
            # Même pour le propriétaire, un lien ne change pas d'article.
            with self.subTest(lien=lien, geste="propriétaire"), \
                    self.assertRaises(ValidationError):
                self._comme(bon.move_ids, self.patron).write(lien)
        bon = self._bon(self._valeurs())
        for utilisateur, erreur in (
                (self.magasinier1, AccessError), (self.patron, ValidationError)):
            with self.assertRaises(erreur):
                self._comme(recu, utilisateur).write(
                    {"returned_move_ids": [Command.link(bon.move_ids.id)]})
        # Lier d'abord au bon article, puis changer d'article.
        bon = self._bon(self._valeurs(product_id=self.cher.id))
        bon.sudo().move_ids.purchase_line_id = ligne
        with self.assertRaises(ValidationError):
            self._comme(bon.move_ids, self.magasinier1).write({"product_id": self.article.id})
        self.assertEqual(self.article.standard_price, 1000)

    def test_lien_vers_l_achat_de_l_autre_magasin(self):
        achat = self._commande(
            self.fournisseur, self.mag2, [(self.article, 10, self.unite, 50000)])
        self._recoit(achat.picking_ids, self.magasinier2)
        for lien in ({"purchase_line_id": achat.order_line.id},
                     {"origin_returned_move_id": achat.picking_ids.move_ids.id}):
            with self.subTest(lien=lien, geste="création"), self.assertRaises(AccessError):
                self._bon(self._valeurs(**lien))
            bon = self._bon(self._valeurs())
            with self.subTest(lien=lien, geste="écriture"), self.assertRaises(AccessError):
                self._comme(bon.move_ids, self.magasinier1).write(lien)

    def test_lien_vers_une_commande_non_confirmee(self):
        """Elle n'a jamais été passée : son prix ne vaut rien."""
        def brouillon():
            return self.env["purchase.order"].with_user(self.patron).create({
                "partner_id": self.fournisseur.id, "picking_type_id": self.mag1.in_type_id.id,
                "order_line": [Command.create({
                    "product_id": self.article.id, "product_qty": 10,
                    "product_uom": self.unite.id, "price_unit": 50000})]})
        annulee, envoyee, a_approuver = brouillon(), brouillon(), brouillon()
        annulee.button_cancel()
        envoyee.state = "sent"
        a_approuver.state = "to approve"
        for commande in (brouillon(), annulee, envoyee, a_approuver):
            lien = {"purchase_line_id": commande.order_line.id}
            for utilisateur in (self.magasinier1, self.responsable1):
                Mouvement = self._comme(self.env["stock.move"], utilisateur)
                infos = {"etat": commande.state, "utilisateur": utilisateur.login}
                with self.subTest(geste="création", **infos), self.assertRaises(UserError):
                    Mouvement.create(self._valeurs(**lien))
                with self.subTest(geste="contexte", **infos):
                    self.assertFalse(Mouvement.with_context(
                        default_purchase_line_id=commande.order_line.id).create(
                            self._valeurs()).sudo().purchase_line_id)
                mouvement = Mouvement.create(self._valeurs())
                with self.subTest(geste="écriture", **infos), self.assertRaises(UserError):
                    self._comme(mouvement, utilisateur).write(lien)
        self._comme(self.env["stock.move"], self.patron).create(
            self._valeurs(purchase_line_id=annulee.order_line.id))
        # On ne se rattache pas soi-même à une commande, même confirmée.
        self.achat.button_done()
        self.assertEqual(self.achat.state, "done")
        for utilisateur in (self.magasinier1, self.responsable1):
            with self.assertRaises(AccessError):
                self._comme(self.env["stock.move"], utilisateur).create(
                    self._valeurs(purchase_line_id=self.achat.order_line.id))

    def test_reception_non_duplicable(self):
        """Reçue de nouveau, la copie fausserait le coût moyen et la commande."""
        achat = self._commande(
            self.fournisseur, self.mag1, [(self.article, 10, self.unite, 3000)])
        self._recoit(achat.picking_ids, self.magasinier1)
        self.assertEqual(self.article.standard_price, 2000)
        bons = self.env["stock.picking"].search_count([])
        for utilisateur in (self.magasinier1, self.responsable1):
            for cible in (self.achat.picking_ids, self.achat.picking_ids.move_ids):
                for defaut in ({}, {"note": "X"} if cible._name == "stock.picking"
                               else {"purchase_line_id": False}):
                    with self.subTest(modele=cible._name, defaut=defaut,
                                      utilisateur=utilisateur.login):
                        with self.assertRaises(UserError) as refus:
                            self._comme(cible, utilisateur).copy(defaut)
                        self.assertIn("Seul le propriétaire duplique", str(refus.exception))
        self.assertEqual(self.env["stock.picking"].search_count([]), bons)
        self.assertEqual(self.achat.order_line.qty_received, 10)
        self.assertEqual(self.article.standard_price, 2000)
        copie = self._comme(self.achat.picking_ids, self.patron).copy()
        self.assertEqual(copie.sudo().move_ids.purchase_line_id, self.achat.order_line)

    def test_lien_de_prix_verifie_pendant_un_retour(self):
        """Odoo recopie lui-même le lien vers la commande : il reste contrôlé."""
        reception = self.achat.picking_ids
        for utilisateur in (self.magasinier1, self.responsable1):
            for valeurs, erreur, message in (
                    ({"state": "cancel"}, UserError, "n'est pas confirmée"),
                    ({"picking_type_id": self.mag2.in_type_id.id}, AccessError,
                     "celle d'un autre magasin")):
                assistant = self._comme(self.env["stock.return.picking"], utilisateur)
                assistant = assistant.with_context(
                    active_id=reception.id, active_model="stock.picking").create({})
                assistant.product_return_moves.quantity = 1
                with self.subTest(message=message, utilisateur=utilisateur.login):
                    with self.assertRaises(erreur) as refus:
                        self.achat.sudo().write(valeurs)
                        assistant.action_create_returns()
                    self.assertIn(message, str(refus.exception))

    def test_retour_et_reliquat_toujours_possibles(self):
        achat = self._commande(
            self.fournisseur, self.mag1, [(self.article, 10, self.unite, 4000)])
        reception = self._recoit(achat.picking_ids, self.magasinier1, {self.article: 5})
        # (10 × 1 000 + 5 × 4 000) / 15
        self.assertEqual(self.article.standard_price, 2000)
        reliquat = achat.picking_ids - reception
        self.assertEqual(reliquat.sudo().move_ids.price_unit, 4000)
        self._recoit(reliquat, self.magasinier1)
        # (10 × 1 000 + 10 × 4 000) / 20
        self.assertEqual(self.article.standard_price, 2500)
        self.assertEqual(achat.order_line.qty_received, 10)

        assistant = self._comme(self.env["stock.return.picking"], self.magasinier1).with_context(
            active_id=reception.id, active_model="stock.picking").create({})
        assistant.product_return_moves.quantity = 2
        retour = self.env["stock.picking"].browse(assistant.action_create_returns()["res_id"])
        self.assertEqual(retour.sudo().move_ids.origin_returned_move_id, reception.sudo().move_ids)
        self.assertEqual(retour.sudo().move_ids.purchase_line_id, achat.order_line.sudo())
        self._recoit(retour, self.magasinier1)
        self.assertEqual(self._stock(self.article, self.mag1), 18)
        self.assertEqual(achat.order_line.qty_received, 8)


@tagged("post_install", "-at_install")
class TestMenusStock(QuincAchatsCommon):
    def test_listes_vides_sans_lignes_d_exemple(self):
        """Une liste vide ne montre pas les bons inventés d'Odoo, à l'écran comme au
        téléphone (cartes)."""
        for xmlid in ("action_quinc_receptions", "action_quinc_expeditions"):
            action = self.env.ref(f"quincaillerie.{xmlid}")
            vues = {mode: vue for vue, mode in action.views}
            for mode in ("list", "kanban"):
                with self.subTest(action=xmlid, mode=mode):
                    arch = self._comme(self.env["stock.picking"], self.magasinier1).get_view(
                        vues[mode], mode)["arch"]
                    self.assertEqual(etree.fromstring(arch).get("sample"), "0")
        arch = self._comme(self.env["stock.quant"], self.magasinier1).get_view(
            self.env.ref("quincaillerie.view_quinc_inventaire").id, "list")["arch"]
        self.assertEqual(etree.fromstring(arch).get("sample"), "0")

    def _menus(self, utilisateur):
        visibles = self._comme(self.env["ir.ui.menu"], utilisateur)._visible_menu_ids()
        return {
            nom for nom in ("racine", "receptions", "expeditions", "inventaire",
                            "a_recommander", "consulter")
            if self.env.ref(f"quincaillerie.menu_quinc_stock_{nom}").id in visibles}

    def _lance(self, nom, utilisateur):
        """L'action du menu, comme la charge le navigateur."""
        action = self._comme(
            self.env.ref(f"quincaillerie.menu_quinc_stock_{nom}").sudo().action, utilisateur)
        if action._name == "ir.actions.server":
            return action.run()
        return action._get_action_dict()

    def _lignes(self, nom, utilisateur):
        action = self._lance(nom, utilisateur)
        domaine = action["domain"] or []
        if isinstance(domaine, str):
            domaine = safe_eval(domaine)
        return self._comme(self.env[action["res_model"]], utilisateur).search(domaine)

    def test_menus_selon_le_role(self):
        tous = {"racine", "receptions", "expeditions", "inventaire", "a_recommander", "consulter"}
        self.assertEqual(self._menus(self.vendeur1), {"racine", "consulter"})
        for utilisateur in (self.magasinier1, self.responsable1, self.patron):
            self.assertEqual(self._menus(utilisateur), tous, utilisateur.login)

    def test_operations_a_faire(self):
        clients = self.env.ref("stock.stock_location_customers")
        receptions, expeditions = {}, {}
        for magasin in (self.mag1, self.mag2):
            receptions[magasin] = self._commande(
                self.fournisseur, magasin, [(self.article, 5, self.unite, 100)]).picking_ids
            expeditions[magasin] = self.env["stock.picking"].create({
                "picking_type_id": magasin.out_type_id.id,
                "location_id": magasin.lot_stock_id.id, "location_dest_id": clients.id,
                "move_ids": [Command.create({
                    "name": "Sortie", "product_id": self.article.id, "product_uom_qty": 1,
                    "location_id": magasin.lot_stock_id.id, "location_dest_id": clients.id})]})
            expeditions[magasin].action_confirm()
        for menu, transferts in (("receptions", receptions), ("expeditions", expeditions)):
            tous = transferts[self.mag1] + transferts[self.mag2]
            self.assertEqual(self._lignes(menu, self.magasinier1) & tous, transferts[self.mag1])
            self.assertEqual(self._lignes(menu, self.patron) & tous, tous)
        self._recoit(receptions[self.mag1], self.magasinier1)
        self.assertNotIn(receptions[self.mag1], self._lignes("receptions", self.magasinier1))

    def test_inventaire_et_seuils_de_ses_magasins(self):
        for magasin in (self.mag1, self.mag2):
            self.env["stock.quant"]._update_available_quantity(
                self.article, magasin.lot_stock_id, 4)
            self.env["stock.warehouse.orderpoint"].create({
                "product_id": self.article.id, "warehouse_id": magasin.id,
                "location_id": magasin.lot_stock_id.id,
                "product_min_qty": 10, "product_max_qty": 30})
        for menu in ("inventaire", "a_recommander"):
            for utilisateur, magasins in (
                    (self.magasinier1, self.mag1), (self.responsable1, self.mag1),
                    (self.patron, self.mag1 + self.mag2)):
                with self.subTest(menu=menu, utilisateur=utilisateur.login):
                    lignes = self._lignes(menu, utilisateur).filtered(
                        lambda l: l.product_id == self.article)
                    self.assertEqual(lignes.location_id.warehouse_id, magasins)
        with self.assertRaises(AccessError):
            self._lance("inventaire", self.vendeur1)

    def test_vendeur_consulte_le_stock_sans_le_modifier(self):
        for magasin, quantite in ((self.mag1, 20), (self.mag2, 7)):
            self.env["stock.quant"]._update_available_quantity(
                self.article, magasin.lot_stock_id, quantite)
        epuise = self._cree_article("Article épuisé")
        action = self._lance("consulter", self.vendeur1)
        # Une liste seule : aucune fiche à ouvrir.
        self.assertEqual([mode for _id, mode in action["views"]], ["list"])
        articles = self._comme(self.env[action["res_model"]], self.vendeur1)
        vue = articles.get_view(action["views"][0][0], "list")
        arch = etree.fromstring(vue["arch"])
        for droit in ("create", "edit", "delete"):
            self.assertIn(arch.get(droit), ("0", "false", "False"), droit)
        noms = [champ.get("name") for champ in arch.xpath("//field")]
        self.assertFalse([n for n in noms if any(mot in n for mot in MOTS_DE_PRIX)])

        specification = {
            nom: {"fields": {"display_name": {}}} if articles._fields[nom].relational else {}
            for nom in noms}
        resultat = articles.web_search_read(
            safe_eval(action["domain"]) + [("id", "in", (self.article + epuise).ids)],
            specification)
        stocks = {ligne["id"]: (ligne["quinc_stock_mag1"], ligne["quinc_stock_mag2"])
                  for ligne in resultat["records"]}
        self.assertEqual(stocks, {self.article.id: (20, 7), epuise.id: (0, 0)})

        for valeurs in ({"quinc_stock_mag1": 99}, {"name": "Autre"}):
            with self.assertRaises(AccessError):
                self._comme(self.article, self.vendeur1).web_save(valeurs, specification)
        self.assertEqual(self._stock(self.article, self.mag1), 20)
