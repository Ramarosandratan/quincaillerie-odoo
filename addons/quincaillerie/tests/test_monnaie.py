"""Les ventes se font en ariary : le tarif en dollars d'Odoo est retiré, et un devis dans une
autre monnaie ne se confirme pas."""
from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_facture_reglement import QuincFactureCommon


@tagged("post_install", "-at_install")
class TestMonnaie(QuincFactureCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.dollar = cls.env.ref("base.USD")
        cls.dollar.active = True
        cls.etranger = cls._tarif("Default")
        cls.public = cls.company.quinc_tarif_public_id

    @classmethod
    def _tarif(cls, nom, **valeurs):
        """Comme celui qu'Odoo installe : actif, commun, et le premier de la liste."""
        return cls.env["product.pricelist"].create({
            "name": nom, "currency_id": cls.dollar.id, "company_id": False, "sequence": -100,
            **valeurs})

    def _devis(self, utilisateur, **valeurs):
        return self._comme(self.env["sale.order"], utilisateur).create({
            "partner_id": self.client.id, "order_line": [Command.create(
                {"product_id": self.article.id, "product_uom_qty": 1})], **valeurs})

    def test_aucun_tarif_etranger_actif(self):
        """Après l'installation, avant ce que ces tests ajoutent."""
        actifs = self.env["product.pricelist"].search([("id", "!=", self.etranger.id)])
        self.assertEqual(actifs.currency_id, self.company.currency_id)

    def test_mise_en_place(self):
        servi = self._tarif("Ancien")
        commande = self.env["sale.order"].create({
            "partner_id": self.client.id, "pricelist_id": servi.id, "order_line": [
                Command.create({"product_id": self.article.id, "product_uom_qty": 1})]})
        commande.action_confirm()
        en_devis = self._tarif("Devis seulement")
        self.env["sale.order"].create(
            {"partner_id": self.client.id, "pricelist_id": en_devis.id})
        d_une_autre = self._tarif("Autre société", company_id=self.env["res.company"].create(
            {"name": "Ailleurs"}).id)
        for _essai in range(2):
            self.company._quinc_setup_tarifs()
            self.assertEqual(
                (self.etranger | servi | en_devis | d_une_autre).mapped("active"),
                [False, True, False, True])
            self.assertTrue(self.public.active)

    def test_tarif_de_chaque_client(self):
        """Même avec un tarif en dollars actif : premier de la liste, de son pays ou choisi sur
        sa fiche."""
        pays = self.env["res.country.group"].create(
            {"name": "Madagascar", "country_ids": [Command.set(self.env.ref("base.mg").ids)]})
        self._tarif("Du pays", country_group_ids=[Command.set(pays.ids)])
        neuf = self.env["res.partner"].create({"name": "Neuf"})
        du_pays = self.env["res.partner"].create(
            {"name": "Du pays", "country_id": self.env.ref("base.mg").id})
        choisi = self.env["res.partner"].create({"name": "Choisi"})
        choisi.specific_property_product_pricelist = self.etranger
        self.env.invalidate_all()
        for client in (neuf, du_pays, choisi):
            with self.subTest(client=client.name):
                self.assertEqual(client.property_product_pricelist, self.public)
                devis = self._devis(self.vendeur1, partner_id=client.id)
                self.assertEqual(devis.currency_id, self.company.currency_id)

    def test_devis_dans_une_autre_monnaie_refuse(self):
        for utilisateur in (self.vendeur1, self.responsable1):
            sien = self._devis(utilisateur)
            # La monnaie vient du tarif : Odoo ignore celle que l'on donne.
            impose = self._devis(utilisateur, currency_id=self.dollar.id)
            self.env.flush_all()
            self.env.invalidate_all()
            self.assertEqual(impose.currency_id, self.company.currency_id)
            ancien = self.env["sale.order"].create({
                "partner_id": self.client.id, "warehouse_id": self.mag1.id,
                "user_id": self.vendeur1.id, "pricelist_id": self.etranger.id,
                "order_line": [Command.create(
                    {"product_id": self.article.id, "product_uom_qty": 1})]})
            self.assertEqual(ancien.currency_id, self.dollar)
            autre = {"pricelist_id": self.etranger.id}
            Devis = self._comme(self.env["sale.order"], utilisateur)
            for geste, action in {
                "création": lambda: self._devis(utilisateur, **autre),
                "contexte": lambda: Devis.with_context(
                    default_pricelist_id=self.etranger.id).create(
                        {"partner_id": self.client.id}),
                "écriture": lambda: sien.write(autre),
                "monnaie écrite": lambda: sien.write({"currency_id": self.dollar.id}),
                "copie": lambda: sien.copy(autre),
                "confirmation": lambda: self._comme(ancien, utilisateur).action_confirm(),
                "état écrit": lambda: self._comme(ancien, utilisateur).write({"state": "sale"}),
                "lot": lambda: self._comme(
                    ancien | sien.with_env(self.env), utilisateur).action_confirm(),
                "signature du client": lambda: self._comme(
                    ancien, utilisateur).sudo().action_confirm(),
            }.items():
                with self.subTest(utilisateur=utilisateur.login, geste=geste):
                    # Un tarif choisi par le vendeur est déjà refusé : AccessError en est une.
                    self._refuse(action, UserError)
            self.assertEqual(ancien.state, "draft")
        # Le responsable remet l'ancien devis au tarif, puis le vendeur le confirme.
        self._comme(ancien, self.responsable1).write({"pricelist_id": self.public.id})
        self.assertEqual(ancien.order_line.price_unit, 100000)
        self._comme(ancien, self.vendeur1).action_confirm()
        self.assertEqual((ancien.state, ancien.currency_id), ("sale", self.company.currency_id))

    def test_ancien_devis_paye_a_la_caisse(self):
        """L'argent est reçu : la vente passe, et confirme le devis comme avant."""
        ancien = self.env["sale.order"].create({
            "partner_id": self.client.id, "warehouse_id": self.mag1.id,
            "user_id": self.vendeur1.id, "pricelist_id": self.etranger.id, "order_line": [
                Command.create({"product_id": self.article.id, "product_uom_qty": 1})]})
        session = self._ouvre_caisse()
        vente = self._vente_de_caisse(
            session, "quinc-t7-dollar", {self._especes(session): 100000},
            utilisateur=self.vendeur1, devis=ancien)
        self.assertEqual((vente.state, ancien.state), ("paid", "sale"))

    def test_le_proprietaire_decide(self):
        devis = self._devis(self.patron, pricelist_id=self.etranger.id)
        devis.action_confirm()
        self.assertEqual((devis.state, devis.currency_id.name), ("sale", "USD"))
