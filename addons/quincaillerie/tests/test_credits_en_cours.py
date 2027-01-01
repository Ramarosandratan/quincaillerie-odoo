"""Les crédits en cours : les factures ouvertes de son magasin, par tranche de retard."""
from datetime import timedelta

from odoo import Command, fields
from odoo.tests import tagged

from .test_facture_reglement import QuincFactureCommon


@tagged("post_install", "-at_install")
class TestCreditsEnCours(QuincFactureCommon):
    TRANCHES = ("tranche_0_30", "tranche_31_60", "tranche_61_90", "tranche_plus_90")

    def _echue_depuis(self, jours, magasin=1):
        facture = self._facture_livree(1, magasin)
        facture.invoice_date_due = self._aujourd_hui() - timedelta(days=jours)
        return facture

    def _aujourd_hui(self):
        return fields.Date.context_today(self.env.user.with_context(tz="Indian/Antananarivo"))

    def _credits(self, utilisateur, factures):
        self.env.flush_all()
        return self._comme(self.env["quinc.credit.en.cours"], utilisateur).search(
            [("move_id", "in", factures.ids)])

    def test_credits_en_cours(self):
        facture, autre = self._echue_depuis(45), self._echue_depuis(45, magasin=2)
        self._regle(facture, 30000)
        toutes = facture | autre
        for utilisateur, vues in (
                (self.responsable1, facture), (self.vendeur1, facture),
                (self.responsable2, autre), (self.responsable12, toutes),
                (self.patron, toutes), (self.vendeur0, toutes.browse())):
            with self.subTest(utilisateur=utilisateur.login):
                self.assertEqual(self._credits(utilisateur, toutes).move_id.ids,
                                 vues.sorted("id").ids)
        credit = self._credits(self.responsable1, toutes)
        self.assertEqual(
            (credit.retard, credit.reste_du, credit.partner_id, credit.quinc_warehouse_id,
             *(credit[tranche] for tranche in self.TRANCHES)),
            (45, 70000, self.client, self.mag1, 0, 70000, 0, 0))
        # L'autre magasin ne se lit pas non plus par son identifiant, ni par un regroupement.
        self._refuse(lambda: self._comme(
            self.env["quinc.credit.en.cours"].browse(autre.id),
            self.responsable1).read(["reste_du"]))
        self.assertEqual(self._comme(
            self.env["quinc.credit.en.cours"], self.responsable1)._read_group(
                [("move_id", "in", toutes.ids)], ["partner_id"],
                ["tranche_31_60:sum"]), [(self.client, 70000)])
        self._refuse(lambda: self._credits(self.magasinier1, toutes))

    def test_tranches(self):
        for jours, retard, tranche in (
                (-10, 0, 0), (0, 0, 0), (30, 30, 0), (31, 31, 1), (60, 60, 1), (61, 61, 2),
                (90, 90, 2), (91, 91, 3)):
            with self.subTest(jours=jours):
                credit = self._credits(self.responsable1, self._echue_depuis(jours))
                self.assertEqual(credit.retard, retard)
                self.assertEqual(
                    [credit[champ] for champ in self.TRANCHES],
                    [100000 if rang == tranche else 0 for rang in range(4)])

    def test_seules_les_factures_ouvertes(self):
        payee, brouillon = self._facture_livree(1), self._livree(1)._create_invoices()
        self._regle(payee, 100000)
        self.assertEqual(brouillon.state, "draft")
        self.assertFalse(self._credits(self.patron, payee | brouillon))

    def test_d_accord_avec_la_dette(self):
        """Un avoir ouvert se déduit : par client, l'écran donne la dette de ce qui est
        facturé."""
        facture, autre = self._echue_depuis(45), self._echue_depuis(5, magasin=2)
        self._regle(facture, 30000)
        avoir = self._manuelle(
            move_type="out_refund", quinc_warehouse_id=self.mag2.id, invoice_line_ids=[
                Command.create({"name": "Rabais", "price_unit": 25000})])
        avoir.action_post()
        self.assertEqual((avoir.move_type, avoir.payment_state), ("out_refund", "not_paid"))
        self.env.invalidate_all()
        for utilisateur, attendu in (
                (self.responsable1, 70000), (self.responsable2, 75000),
                (self.responsable12, 145000), (self.patron, 145000)):
            with self.subTest(utilisateur=utilisateur.login):
                [(client, total, *tranches)] = self._comme(
                    self.env["quinc.credit.en.cours"], utilisateur)._read_group(
                        [("partner_id", "=", self.client.id)], ["partner_id"],
                        ["reste_du:sum", *(f"{t}:sum" for t in self.TRANCHES)])
                self.assertEqual((total, sum(tranches)), (attendu, attendu))
                # La dette compte les deux magasins, pour tous.
                self.assertEqual(client.quinc_dette, 145000)
        credit = self._credits(self.patron, avoir)
        self.assertEqual((credit.retard, credit.tranche_0_30), (0, -25000))

    def test_rien_sans_enregistrer(self):
        autre = self._echue_depuis(5, magasin=2)
        self.env.flush_all()
        Credits = self.env["quinc.credit.en.cours"]
        for utilisateur in (self.vendeur1, self.responsable1, self.magasinier1):
            with self.subTest(utilisateur=utilisateur.login):
                self._refuse(lambda: self._comme(
                    Credits.browse(autre.id), utilisateur).onchange(
                        {}, [], {"reste_du": {}, "currency_id": {}}))
                vu = self._comme(Credits, utilisateur).onchange(
                    {"move_id": autre.id}, ["move_id"], {"reste_du": {}, "partner_id": {}})
                self.assertFalse(any((vu.get("value") or {}).values()))

    def test_ecran_des_credits(self):
        facture = self._echue_depuis(5)
        action = self.env.ref("quincaillerie.action_quinc_credits_en_cours")
        for utilisateur in (self.vendeur1, self.responsable1, self.patron):
            credit = self._credits(utilisateur, facture)
            vues = credit.get_views([(False, "list"), (False, "search")])
            credit.read(list(vues["models"]["quinc.credit.en.cours"]["fields"]))
        self.assertIn("par_client", action.context)
