"""La fin de journée d'un magasin : ce que son responsable doit trouver, et à lui seul."""
from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import Form, freeze_time, tagged

from .test_facture_reglement import QuincFactureCommon


@tagged("post_install", "-at_install")
class TestFinDeJournee(QuincFactureCommon):
    MONTANTS = ("caisse", "ecarts", "reglements", "total_a_trouver", "nouveaux_credits")

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Les ventes de la démonstration datent du jour de son installation : on les écarte.
        paiements = cls.env["account.payment"].search([
            ("journal_id.quinc_warehouse_id", "!=", False)])
        paiements.action_draft()
        paiements.action_cancel()
        cls.env["sale.order"].search([]).date_order = "2020-01-01"

    def _fiche(self, utilisateur, **valeurs):
        fiche = self._comme(self.env["quinc.fin.de.journee"], utilisateur).create(valeurs)
        self.env.flush_all()
        self.env.invalidate_all()
        return fiche

    def _montants(self, fiche):
        return tuple(fiche[champ] for champ in self.MONTANTS)

    def _journee(self, magasin=1):
        """50 000 en espèces et 20 000 par MVola à la caisse, 100 000 de règlement, et une
        commande à crédit de 300 000."""
        self.article.list_price = 100000
        session = self._ouvre_caisse(magasin)
        mvola = session.config_id.payment_method_ids.filtered(lambda m: m.name == "MVola")
        self._vente_de_caisse(session, f"quinc-t7-jour-{magasin}", {
            self._especes(session): 50000, mvola: 20000}, utilisateur=self.responsable1
            if magasin == 1 else self.responsable2)
        self._regle(self._facture_livree(3, magasin), 100000,
                    self.responsable1 if magasin == 1 else self.responsable2)
        return session

    def test_total_a_trouver(self):
        session = self._journee()
        for utilisateur in (self.responsable1, self.patron):
            with self.subTest(utilisateur=utilisateur.login):
                fiche = self._fiche(utilisateur, warehouse_id=self.mag1.id)
                self.assertEqual(self._montants(fiche), (70000, 0, 100000, 170000, 300000))
                detail = "".join(str(fiche.detail).split()).replace("&nbsp;", "")
                for texte in ("MVola", "20000", "50000", "encoreouverte"):
                    self.assertIn(texte, detail)
        # À la clôture il manque 500 Ar : l'écart se lit à part.
        self._cloture(session, 49500)
        fiche = self._fiche(self.responsable1)
        self.assertEqual(fiche.warehouse_id, self.mag1)
        self.assertEqual(self._montants(fiche), (70000, -500, 100000, 170000, 300000))
        self.assertNotIn("encore ouverte", fiche.detail)

    def test_mouvements_d_especes(self):
        session = self._journee()
        vue = self._comme(session, self.patron)
        vue.try_cash_in_out("in", 30000, "Monnaie", {"translatedType": "Entrée"})
        vue.try_cash_in_out("out", 12000, "Transport", {"translatedType": "Sortie"})
        for _etat in ("ouverte", "clôturée"):
            for utilisateur in (self.responsable1, self.patron):
                fiche = self._fiche(utilisateur, warehouse_id=self.mag1.id)
                with self.subTest(etat=_etat, utilisateur=utilisateur.login):
                    self.assertEqual(fiche.mouvements, 18000)
                    self.assertEqual((fiche.caisse, fiche.total_a_trouver), (70000, 188000))
            self.assertEqual(
                self._fiche(self.patron, warehouse_id=self.mag2.id).mouvements, 0)
            if session.state != "closed":
                # 50 000 de ventes et 18 000 de mouvements ; il manque 500 Ar.
                self._cloture(session, 67500)
        self.assertEqual(fiche.ecarts, -500)

    def test_fin_de_journee_par_magasin(self):
        self._journee()
        self._journee(2)
        Fiches = self.env["quinc.fin.de.journee"]
        sienne = self._fiche(self.responsable1, warehouse_id=self.mag1.id)
        autre = self._fiche(self.responsable2, warehouse_id=self.mag2.id)
        du_patron = self._fiche(self.patron, warehouse_id=self.mag2.id)
        for fiche in (autre, du_patron):
            self.assertEqual(self._montants(fiche), (70000, 0, 100000, 170000, 300000))
        for geste, action in {
            "création": lambda: self._fiche(self.responsable1, warehouse_id=self.mag2.id),
            "contexte": lambda: self._comme(Fiches, self.responsable1).with_context(
                default_warehouse_id=self.mag2.id).create({}),
            "écriture": lambda: self._comme(sienne, self.responsable1).write(
                {"warehouse_id": self.mag2.id, "jour": "2020-01-01"}),
            "copie": lambda: self._comme(sienne, self.responsable1).copy(
                {"warehouse_id": self.mag2.id}),
            "écran": lambda: self._comme(Fiches, self.responsable1).onchange(
                {"warehouse_id": self.mag2.id, "jour": str(sienne.jour)}, ["warehouse_id"],
                {"warehouse_id": {}, "jour": {}, "caisse": {}, "total_a_trouver": {}}),
            "celle d'un autre": lambda: self._comme(autre, self.responsable1).read(["caisse"]),
            "celle du propriétaire": lambda: self._comme(
                du_patron, self.responsable1).read(["caisse"]),
            "lot": lambda: self._comme(
                autre | sienne, self.responsable1).read(["total_a_trouver"]),
            "écran du vendeur": lambda: self._comme(Fiches, self.vendeur1).onchange(
                {"warehouse_id": self.mag1.id, "jour": str(sienne.jour)}, ["warehouse_id"],
                {"caisse": {}}),
            "écran du magasinier": lambda: self._comme(Fiches, self.magasinier1).onchange(
                {"warehouse_id": self.mag1.id, "jour": str(sienne.jour)}, ["warehouse_id"],
                {"reglements": {}}),
            "vendeur": lambda: self._fiche(self.vendeur1, warehouse_id=self.mag1.id),
            "magasinier": lambda: self._fiche(self.magasinier1, warehouse_id=self.mag1.id),
            "lue par le vendeur": lambda: self._comme(sienne, self.vendeur1).read(["caisse"]),
        }.items():
            with self.subTest(geste=geste):
                self._refuse(action)
        # Un magasin retiré à un responsable lui cache aussi la fiche déjà ouverte.
        self.responsable1.quinc_warehouse_ids = [Command.set(self.mag2.ids)]
        self._refuse(lambda: self._comme(sienne, self.responsable1).read(["caisse"]))

    def test_le_jour_est_celui_de_madagascar(self):
        """À 22 h en temps universel, il est déjà 1 h le lendemain à Madagascar."""
        with freeze_time("2026-03-10 22:00:00"):
            self._journee()
            fiche = self._fiche(self.responsable1)
            self.assertEqual(str(fiche.jour), "2026-03-11")
            self.assertEqual(self._montants(fiche), (70000, 0, 100000, 170000, 300000))
            for jour in ("2026-03-10", "2026-03-12"):
                self.assertEqual(
                    self._montants(self._fiche(self.responsable1, jour=jour)), (0, 0, 0, 0, 0))

    def test_ni_annule_ni_paye_au_comptoir(self):
        """Un règlement annulé par le propriétaire n'est plus à trouver ; une commande payée à
        la caisse n'est pas un crédit."""
        facture = self._facture_livree(1)
        paiement = self._regle(facture, 5000)
        self._comme(paiement, self.patron).action_draft()
        self._comme(paiement, self.patron).action_cancel()
        session = self._ouvre_caisse()
        commande = self._vend(1)
        ligne = commande.order_line
        self._vente_de_caisse(session, "quinc-t7-devis", {self._especes(session): 100000})
        self.env["pos.order.line"].search([("order_id.uuid", "=", "quinc-t7-devis")]).write(
            {"sale_order_origin_id": commande.id, "sale_order_line_id": ligne.id})
        self.env.flush_all()
        fiche = self._fiche(self.responsable1)
        self.assertEqual(self._montants(fiche), (100000, 0, 0, 100000, 100000))

    def test_ecran_de_fin_de_journee(self):
        self._journee()
        with Form(self._comme(self.env["quinc.fin.de.journee"], self.responsable1)) as ecran:
            self.assertEqual(ecran.total_a_trouver, 170000)
            ecran.jour = "2020-01-01"
            self.assertEqual(ecran.total_a_trouver, 0)
        self.assertNotIn(
            self.env.ref("quincaillerie.menu_quinc_ventes_fin_de_journee").id,
            self.env["ir.ui.menu"].with_user(self.vendeur1)._visible_menu_ids())
        with self.assertRaises(AccessError):
            self._comme(self.env["quinc.fin.de.journee"], self.vendeur1).new(
                {"warehouse_id": self.mag1.id, "jour": fields.Date.today()}).caisse
