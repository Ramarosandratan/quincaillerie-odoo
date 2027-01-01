"""Le responsable facture ce qui est livré et encaisse les règlements de son magasin, sans autre
accès à la comptabilité ; chaque magasin ne voit que ses factures et ses paiements."""
import json

from lxml import etree

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged
from odoo.tools.safe_eval import safe_eval

from .test_livraison_client import COUT, QuincLivraisonCommon

FACTURE = "account.account_invoices"


class QuincFactureCommon(QuincLivraisonCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.article.list_price = 100000
        cls.responsables = (cls.responsable1, cls.responsable12)
        cls.restreints = (cls.vendeur1, cls.magasinier1, cls.responsable1)
        cls.journal1, cls.journal2 = (cls._journal(m) for m in (cls.mag1, cls.mag2))

    @classmethod
    def _journal(cls, magasin):
        return cls.env["account.journal"].search([("quinc_warehouse_id", "=", magasin.id)])

    def _livree(self, quantite=3, magasin=1):
        """Une commande d'articles à 100 000 Ar, livrée en entier."""
        vendeur, livreur = (
            (self.vendeur1, self.magasinier1) if magasin == 1
            else (self.vendeur2, self.magasinier2))
        commande = self._vend(quantite, vendeur)
        self._recoit(commande.picking_ids, livreur)
        return commande

    def _facture(self, commandes, utilisateur=None):
        avant = commandes.invoice_ids
        self._comme(commandes, utilisateur or self.responsable1).action_quinc_creer_facture()
        self.env.invalidate_all()
        return commandes.invoice_ids - avant

    def _facture_livree(self, quantite=3, magasin=1):
        return self._facture(
            self._livree(quantite, magasin),
            self.responsable1 if magasin == 1 else self.responsable2)

    def _manuelle(self, **valeurs):
        facture = self.env["account.move"].with_user(self.patron).create({
            "move_type": "out_invoice", "partner_id": self.client.id,
            "invoice_line_ids": [Command.create({"name": "Vente", "price_unit": 1000})],
            **valeurs})
        return facture.with_env(self.env)

    def _regle(self, facture, montant, utilisateur=None, reference=None):
        paiement = self._comme(
            facture, utilisateur or self.responsable1).action_quinc_enregistrer_reglement(
                montant, reference)
        self.env.flush_all()
        self.env.invalidate_all()
        return paiement.with_env(self.env)

    def _dette(self):
        return self._comme(self.client, self.vendeur1).quinc_dette

    def _ouvre_caisse(self, magasin=1):
        utilisateur = self.responsable1 if magasin == 1 else self.responsable2
        session = self.env["pos.session"].with_user(utilisateur).create(
            {"config_id": self._caisse(f"Caisse Magasin {magasin}").id})
        self._comme(session, utilisateur).set_opening_control(0, "")
        return session.with_env(self.env)

    def _vente_de_caisse(self, session, uuid, paiements, utilisateur=None, facture=False,
                         contexte=None, devis=None):
        """`paiements` : {moyen de paiement: montant}, par tranches de 100 000 Ar."""
        total = sum(paiements.values())
        self._comme(self.env["pos.order"], utilisateur or session.user_id).with_context(
            **contexte or {}).sync_from_ui([{
                "uuid": uuid, "name": uuid, "session_id": session.id,
                "user_id": session.user_id.id,
                "partner_id": self.client.id if facture else False, "to_invoice": facture,
                "date_order": fields.Datetime.to_string(fields.Datetime.now()),
                "state": "paid", "amount_tax": 0, "amount_total": total,
                "amount_paid": total, "amount_return": 0,
                "lines": [Command.create({
                    "product_id": self.article.id, "qty": total / 100000, "price_unit": 100000,
                    "price_subtotal": total, "price_subtotal_incl": total,
                    **({"sale_order_origin_id": devis.id,
                        "sale_order_line_id": devis.order_line.id} if devis else {})})],
                "payment_ids": [Command.create({
                    "amount": montant, "payment_method_id": moyen.id,
                }) for moyen, montant in paiements.items()]}])
        self.env.invalidate_all()
        return self.env["pos.order"].search([("uuid", "=", uuid)])

    def _especes(self, session):
        return session.config_id.payment_method_ids.filtered("is_cash_count")

    def _cloture(self, session, compte, ecarts=None):
        utilisateur = session.user_id
        self._comme(session, utilisateur).post_closing_cash_details(compte)
        resultat = self._comme(session, utilisateur).close_session_from_ui(ecarts or [])
        self.assertTrue(resultat["successful"], resultat)
        self.env.invalidate_all()
        self.assertEqual(session.state, "closed")


@tagged("post_install", "-at_install")
class TestFacture(QuincFactureCommon):

    # --- Mise en place ---

    def test_un_journal_de_reglements_par_magasin(self):
        for nom, journal, magasin in (("Magasin 1", self.journal1, self.mag1),
                                      ("Magasin 2", self.journal2, self.mag2)):
            self.assertEqual(
                (len(journal), journal.type, journal.name),
                (1, "cash", f"Règlements clients – {nom}"))
            self.assertEqual(
                journal.inbound_payment_method_line_ids.payment_account_id,
                journal.default_account_id)
            self.assertFalse(journal.pos_payment_method_ids)
        # Relancer la mise en place ne crée rien, même après un changement de nom.
        self.journal1.write({"name": "Crédits", "active": False})
        Journal = self.env["account.journal"].with_context(active_test=False)
        avant = Journal.search_count([])
        self.company._quinc_setup_reglements()
        self.assertEqual(Journal.search_count([]), avant)

    # --- Créer la facture ---

    def test_facture_de_ce_qui_est_livre(self):
        for utilisateur in self.responsables:
            with self.subTest(utilisateur=utilisateur.login):
                commande = self._vend(10)
                bon = commande.picking_ids
                self._refuse(lambda: self._facture(commande, utilisateur), UserError)
                self._recoit(bon, self.magasinier1, {self.article: 6})
                premiere = self._facture(commande, utilisateur)
                self.assertEqual(premiere.invoice_line_ids.quantity, 6)
                self.assertEqual(
                    (premiere.state, premiere.amount_total, premiere.create_uid,
                     premiere.invoice_user_id),
                    ("posted", 600000, utilisateur, self.vendeur1))
                self._refuse(lambda: self._facture(commande, utilisateur), UserError)
                self._recoit(bon.backorder_ids, self.magasinier1)
                seconde = self._facture(commande, utilisateur)
                self.assertEqual(seconde.invoice_line_ids.quantity, 4)

    def test_creer_la_facture_est_reserve(self):
        siennes, autres = self._livree(), self._livree(magasin=2)
        for utilisateur, commandes in (
                (self.vendeur1, siennes), (self.magasinier1, siennes),
                (self.responsable1, autres), (self.responsable1, siennes | autres)):
            with self.subTest(utilisateur=utilisateur.login, commandes=len(commandes)):
                self._refuse(lambda: self._comme(
                    commandes, utilisateur).action_quinc_creer_facture())
        self.assertFalse((siennes | autres).invoice_ids)
        self._refuse(self._comme(
            self.env["sale.order"], self.responsable1).action_quinc_creer_facture)
        devis = self._comme(self.env["sale.order"], self.responsable1).create({
            "partner_id": self.client.id, "order_line": [
                Command.create({"product_id": self.article.id, "product_uom_qty": 1})]})
        self._refuse(devis.action_quinc_creer_facture, UserError, "commande confirmée")
        self.assertEqual(self._facture(autres, self.patron).quinc_warehouse_id, self.mag2)

    def test_une_facture_un_magasin(self):
        """Même client, deux magasins : deux factures, même pour le propriétaire."""
        for utilisateur in (self.responsable12, self.patron):
            with self.subTest(utilisateur=utilisateur.login):
                une, autre = self._livree(), self._livree(magasin=2)
                factures = self._facture(une | autre, utilisateur)
                self.assertEqual(
                    {f.quinc_warehouse_id: f.line_ids.sale_line_ids.order_id for f in factures},
                    {self.mag1: une, self.mag2: autre})
                self.assertEqual(len(factures), 2)

    def test_facture_sans_rien_du_contexte(self):
        """Ni valeurs par défaut, ni clés qui changent ce qu'Odoo enregistre."""
        commande = self._livree()
        self._comme(commande, self.responsable1).with_context(
            default_quinc_warehouse_id=self.mag2.id, default_move_type="in_invoice",
            default_invoice_date="2020-01-01", default_narration="x", tz="Pacific/Auckland",
            skip_invoice_sync=True, check_move_validity=False,
            raise_if_nothing_to_invoice=False).action_quinc_creer_facture()
        facture = commande.invoice_ids
        jour = fields.Date.context_today(facture.with_context(tz="Indian/Antananarivo"))
        self.assertEqual(
            (facture.move_type, facture.quinc_warehouse_id, facture.invoice_date,
             facture.amount_residual), ("out_invoice", self.mag1, jour, 300000))
        self.assertNotIn("x", facture.narration or "")

    def test_marchandise_revenue(self):
        """Ce qui revient avant la facture suivante en est déduit ; un avoir, lui, se demande au
        propriétaire."""
        commande = self._vend(5)
        bon = commande.picking_ids
        self._recoit(bon, self.magasinier1, {self.article: 2})
        self._facture(commande)
        retour = self._comme(self.env["stock.return.picking"], self.magasinier1).with_context(
            active_model="stock.picking", active_id=bon.id).create({})
        retour.product_return_moves.quantity = 1
        self._recoit(self.env["stock.picking"].browse(
            retour.action_create_returns()["res_id"]), self.magasinier1)
        self.assertEqual(commande.order_line.qty_to_invoice, -1)
        self._refuse(lambda: self._facture(commande), UserError, "propriétaire")
        self.assertEqual(len(commande.invoice_ids), 1)

    def test_assistant_de_facturation_reserve(self):
        commande = self._livree()
        for utilisateur in (self.vendeur1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                self._refuse(lambda: self._comme(
                    self.env["sale.advance.payment.inv"], utilisateur).with_context(
                        active_model="sale.order", active_ids=commande.ids).create(
                            {}).create_invoices(), message="Créer la facture")
        self.assertFalse(commande.invoice_ids)
        self._comme(self.env["sale.advance.payment.inv"], self.patron).with_context(
            active_model="sale.order", active_ids=commande.ids).create({}).create_invoices()
        self.assertEqual(commande.invoice_ids.quinc_warehouse_id, self.mag1)

    # --- Qui voit quoi ---

    def test_magasin_de_la_facture(self):
        commande = self._livree()
        facture = self._facture(commande)
        self.assertEqual(facture.quinc_warehouse_id, self.mag1)
        # Le collègue d'un autre vendeur la voit aussi.
        collegue = self._cree_utilisateur("v1b", "quincaillerie.group_quinc_vendeur", ["MAG1"])
        for utilisateur, vue in (
                (self.vendeur1, True), (collegue, True), (self.responsable1, True),
                (self.responsable12, True), (self.patron, True),
                (self.vendeur2, False), (self.responsable2, False), (self.vendeur0, False),
                (self.magasinier1, False)):
            with self.subTest(utilisateur=utilisateur.login):
                for fiches in (facture, facture.invoice_line_ids):
                    vues = self._comme(fiches, utilisateur)
                    if utilisateur != self.magasinier1:
                        self.assertEqual(
                            bool(vues.search([("id", "in", fiches.ids)])), vue)
                    if vue:
                        vues.read(["quinc_warehouse_id", "amount_total"]
                                  if fiches == facture else ["quantity"])
                    else:
                        self._refuse(lambda: vues.read(["display_name"]))

    def test_rien_d_autre_que_les_factures_du_magasin(self):
        """Ni écritures, ni factures des fournisseurs, ni facture sans magasin, ni ce que la
        vente a coûté."""
        facture = self._facture_livree()
        ecriture = self._ecriture()
        fournisseur = self.env["account.move"].create({
            "move_type": "in_invoice", "partner_id": self.client.id,
            "invoice_date": fields.Date.today(), "quinc_warehouse_id": self.mag1.id,
            "invoice_line_ids": [Command.create({"name": "Achat", "price_unit": COUT})]})
        sans = self._manuelle()
        cout = self.env["account.move.line"].create([{
            "move_id": facture.id, "display_type": "cogs", "name": "Coût", "balance": montant,
            "account_id": self.journal1.default_account_id.id} for montant in (COUT, -COUT)])
        reglement = self._regle(facture, 1000)
        for utilisateur in (self.vendeur1, self.responsable1):
            for cachee in (ecriture, fournisseur, sans, reglement.move_id,
                           ecriture.line_ids, fournisseur.line_ids, cout):
                with self.subTest(utilisateur=utilisateur.login, fiche=cachee):
                    self._refuse(lambda: self._comme(cachee, utilisateur).read(["name"]))
                    self.assertFalse(self._comme(cachee, utilisateur).search(
                        [("id", "in", cachee.ids)]))

    def test_factures_de_caisse_de_l_autre_magasin_invisibles(self):
        session = self._ouvre_caisse(2)
        vente = self._vente_de_caisse(
            session, "quinc-t7-facture", {self._especes(session): 100000}, facture=True,
            contexte={"default_quinc_warehouse_id": self.mag1.id, "default_line_ids": [
                Command.create({"name": "x", "account_id": 1, "balance": 5})]})
        facture = vente.account_move
        self.assertEqual(
            (facture.quinc_warehouse_id, facture.payment_state), (self.mag2, "paid"))
        self._cloture(session, 100000)
        for utilisateur in self.restreints:
            for fiches in (facture, facture.line_ids, session.statement_line_ids):
                with self.subTest(utilisateur=utilisateur.login, modele=fiches._name):
                    self.assertTrue(fiches)
                    self._refuse(lambda: self._comme(fiches, utilisateur).read(["display_name"]))
        self._comme(facture, self.vendeur2).read(["name", "amount_total"])

    def test_solde_des_journaux_reserve(self):
        """Odoo le calcule sans règle d'accès, et la caisse fait lire tous les journaux."""
        for utilisateur in (self.vendeur1, self.responsable1):
            for champ in ("kanban_dashboard", "kanban_dashboard_graph",
                          "current_statement_balance"):
                with self.subTest(utilisateur=utilisateur.login, champ=champ):
                    self._refuse(lambda: self._comme(self.journal2, utilisateur).read([champ]))
        self.assertTrue(json.loads(self._comme(self.journal2, self.patron).kanban_dashboard))

    def _ecriture(self):
        compte = self.journal1.default_account_id.id
        return self.env["account.move"].create({
            "move_type": "entry", "line_ids": [
                Command.create({"name": "x", "account_id": compte, "balance": montant})
                for montant in (1000, -1000)]})

    # --- L'imprimer ---

    def test_imprimer_la_facture_de_son_magasin(self):
        une, autre = self._facture_livree(), self._facture_livree(magasin=2)
        for utilisateur in (self.vendeur1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                action = self._comme(une, utilisateur).action_print_pdf()
                self.assertEqual(
                    action["report_name"], self.env.ref(FACTURE).report_name)

                def imprime(facture):
                    self.env.invalidate_all()
                    return self.env["ir.actions.report"].with_user(
                        utilisateur)._render_qweb_html(FACTURE, facture.ids)[0].decode()

                html = imprime(une)
                self.assertIn(une.name, html)
                chiffres = "".join(c for c in html if c.isdigit())
                self.assertNotIn(str(COUT), chiffres)
                self._refuse(lambda: imprime(autre))
                self._refuse(lambda: imprime(une | autre))

    def test_ecrans_par_role(self):
        """Chaque champ de chaque écran se lit, et seuls les boutons permis s'y trouvent."""
        commande = self._livree()
        facture = self._facture(commande)
        self._regle(facture, 1000)
        fiches = {
            "action_quinc_factures": facture,
            "action_quinc_reglements": facture.matched_payment_ids}
        for utilisateur in (self.vendeur1, self.responsable1, self.patron):
            for action, fiche in fiches.items():
                action = self.env.ref(f"quincaillerie.{action}")
                with self.subTest(utilisateur=utilisateur.login, action=action.name):
                    vues = self._comme(fiche, utilisateur).get_views(action.views)
                    self._comme(fiche, utilisateur).read(
                        list(vues["models"][fiche._name]["fields"]))
                    self.assertIn(fiche, self._comme(fiche, utilisateur).search(
                        safe_eval(action.domain)).with_env(self.env))
            fiche = self._comme(facture, utilisateur).get_views(
                [(False, "form")])["views"]["form"]["arch"]
            commande_vue = self._comme(commande, utilisateur).get_views(
                [(False, "form")])["views"]["form"]["arch"]
            with self.subTest(utilisateur=utilisateur.login, ecran="boutons"):
                reglement = self.env.ref("quincaillerie.action_quinc_reglement").id
                assistant = self.env.ref("sale.action_view_sale_advance_payment_inv").id
                est_patron = utilisateur == self.patron
                self.assertEqual(
                    f'name="{reglement}"' in fiche, utilisateur != self.vendeur1)
                self.assertEqual("action_invoice_sent" in fiche, est_patron)
                self.assertIn("action_print_pdf", fiche)
                self.assertEqual("action_quinc_creer_facture" in commande_vue,
                                 utilisateur == self.responsable1)
                self.assertEqual(f'name="{assistant}"' in commande_vue, est_patron)

    # --- Le règlement ---

    def test_la_somme_se_lit_sur_un_telephone(self):
        """Un écran de 375 px montre les trois premières colonnes d'une liste."""
        for vue, modele, somme in (
                ("credit_en_cours", "quinc.credit.en.cours", "reste_du"),
                ("facture", "account.move", "amount_residual_signed"),
                ("paiement", "account.payment", "amount_company_currency_signed")):
            with self.subTest(vue=vue):
                arch = etree.fromstring(self.env[modele].get_view(
                    self.env.ref(f"quincaillerie.view_quinc_{vue}_liste").id, "list")["arch"])
                self.assertIn(somme, [champ.get("name") for champ in arch.findall("field")[:3]])

    def test_partager_est_au_proprietaire(self):
        for modele in ("account.move", "sale.order", "purchase.order"):
            for utilisateur, attendu in ((self.vendeur1, False), (self.responsable1, False),
                                         (self.patron, True)):
                with self.subTest(modele=modele, utilisateur=utilisateur.login):
                    actions = self._comme(self.env["ir.actions.actions"], utilisateur)
                    ids = [a["id"] for a in actions.get_bindings(modele).get("action", [])]
                    partager = self.env.ref(
                        f"{'account' if modele == 'account.move' else modele.split('.')[0]}"
                        f".model_{modele.replace('.', '_')}_action_share")
                    self.assertEqual(partager.id in ids, attendu)

    def test_reglement_en_plusieurs_fois(self):
        ailleurs = self._facture_livree(1, magasin=2)
        facture = self._facture_livree(3)
        self.assertEqual(self._dette(), 400000)
        for reste in (200000, 100000):
            paiement = self._regle(facture, 100000, reference=" Chèque 12 ")
            self.assertEqual(
                (facture.amount_residual, facture.payment_state), (reste, "partial"))
            # La dette est commune : elle baisse d'autant, vue des deux magasins.
            self.assertEqual(self._dette(), reste + 100000)
            self.assertEqual(
                self._comme(self.client, self.vendeur2).quinc_dette, reste + 100000)
            self.assertEqual(
                (paiement.journal_id, paiement.quinc_warehouse_id, paiement.amount,
                 paiement.currency_id.name, paiement.state, paiement.create_uid,
                 paiement.partner_id, paiement.payment_type),
                (self.journal1, self.mag1, 100000, "MGA", "paid", self.responsable1,
                 self.client, "inbound"))
            self.assertEqual(paiement.memo, f"{facture.name} - Chèque 12")
        self._regle(facture, 100000)
        self.assertEqual((facture.amount_residual, facture.payment_state), (0, "paid"))
        self.assertEqual(self._dette(), ailleurs.amount_residual)
        self._refuse(lambda: self._regle(facture, 1), UserError)

    def test_montant_refuse(self):
        facture = self._facture_livree(1)
        for montant in (0, -5000, 0.4, 100001, 1e30, float("nan"), float("inf"), True, None,
                        "50000", [50000]):
            for utilisateur in (self.responsable1, self.patron):
                with self.subTest(montant=montant, utilisateur=utilisateur.login):
                    self._refuse(
                        lambda: self._regle(facture, montant, utilisateur), UserError)
        self._refuse(lambda: self._regle(facture, 10, reference=[1]), UserError)
        self.assertEqual(facture.amount_residual, 100000)
        self.assertFalse(facture.matched_payment_ids)

    def test_reglement_reserve_au_responsable_du_magasin(self):
        une, autre = self._facture_livree(), self._facture_livree(magasin=2)
        for utilisateur, facture in (
                (self.vendeur1, une), (self.magasinier1, une), (self.vendeur2, autre),
                (self.responsable1, autre), (self.responsable2, une)):
            with self.subTest(utilisateur=utilisateur.login, facture=facture.name):
                self._refuse(lambda: self._regle(facture, 1000, utilisateur))
        # Une ligne à la fois : un lot est refusé.
        self._refuse(lambda: self._regle(une | autre, 1000, self.responsable12), ValueError)
        self.assertFalse((une | autre).matched_payment_ids)
        self.assertEqual(
            self._regle(autre, 1000, self.responsable12).journal_id, self.journal2)
        self.assertEqual(self._regle(une, 1000, self.patron).journal_id, self.journal1)

    def test_reglement_dans_un_autre_journal_refuse(self):
        """Le serveur choisit le journal, la date et la monnaie : rien ne les change."""
        facture = self._facture_livree()
        banque = self.env["account.journal"].search([("name", "=", "MVola")])
        comptoir = self._caisse("Caisse Magasin 1").payment_method_ids.filtered(
            "is_cash_count").journal_id
        for journal in (self.journal2, banque, comptoir):
            with self.subTest(journal=journal.name):
                self._refuse(lambda: self._comme(
                    self.env["account.payment.register"], self.responsable1).with_context(
                        active_model="account.move", active_ids=facture.ids).create(
                            {"journal_id": journal.id}))
                contexte = {
                    "default_journal_id": journal.id, "default_payment_date": "2020-01-01",
                    "default_currency_id": self.env.ref("base.EUR").id,
                    "default_payment_type": "outbound", "default_partner_id": self.patron.id,
                    "active_ids": [], "tz": "Pacific/Auckland"}
                self._comme(facture, self.responsable1).with_context(
                    **contexte).action_quinc_enregistrer_reglement(1000)
                paiement = facture.matched_payment_ids.sorted("id")[-1]
                self.assertEqual(
                    (paiement.journal_id, paiement.currency_id.name, paiement.payment_type,
                     paiement.partner_id, paiement.date),
                    (self.journal1, "MGA", "inbound", self.client, fields.Date.context_today(
                        facture.with_context(tz="Indian/Antananarivo"))))
        self.journal1.active = False
        self._refuse(lambda: self._regle(facture, 1000), UserError, "journal")

    def test_factures_qui_ne_se_reglent_pas(self):
        euro = self.env.ref("base.EUR")
        euro.active = True
        brouillon = self._manuelle(quinc_warehouse_id=self.mag1.id)
        etrangere = self._manuelle(quinc_warehouse_id=self.mag1.id, currency_id=euro.id)
        avoir = self._manuelle(quinc_warehouse_id=self.mag1.id, move_type="out_refund")
        sans = self._manuelle()
        (etrangere | avoir | sans).action_post()
        for facture, erreur in ((brouillon, UserError), (etrangere, UserError),
                                (avoir, UserError), (sans, AccessError)):
            with self.subTest(facture=facture.name):
                self._refuse(lambda: self._regle(facture, 10), erreur)
        self._refuse(lambda: self._regle(sans, 10, self.patron), UserError, "magasin")
        # Le propriétaire n'est pas renvoyé vers lui-même.
        self._refuse(lambda: self._regle(etrangere, 10, self.patron), UserError, "« Payer »")

    def test_ecran_du_reglement(self):
        une, autre = self._facture_livree(), self._facture_livree(magasin=2)
        action = self.env.ref("quincaillerie.action_quinc_reglement")
        contexte = safe_eval(action.context, {"active_id": une.id})
        with Form(self._comme(
                self.env["quinc.reglement"], self.responsable1).with_context(**contexte)) as ecran:
            self.assertEqual((ecran.reste_du, ecran.montant), (300000, 300000))
            ecran.montant = 120000
            ecran.reference = "MVola 77"
        saisie = ecran.record
        self._comme(saisie, self.responsable1).action_enregistrer()
        self.env.invalidate_all()
        self.assertEqual(une.amount_residual, 180000)
        # Ni la facture de l'autre magasin, ni la saisie d'un autre.
        Saisies = self._comme(self.env["quinc.reglement"], self.responsable1)
        for geste, action in {
            "création": lambda: Saisies.create({"move_id": autre.id, "montant": 1}),
            "contexte": lambda: Saisies.with_context(
                default_move_id=autre.id).create({"montant": 1}),
            "écriture": lambda: self._comme(saisie, self.responsable1).write(
                {"move_id": autre.id}),
            "copie": lambda: self._comme(saisie, self.responsable1).copy({"move_id": autre.id}),
            "celle d'un autre": lambda: self._comme(saisie, self.responsable2).read(["montant"]),
            "vendeur": lambda: self._comme(self.env["quinc.reglement"], self.vendeur1).create(
                {"move_id": une.id, "montant": 1}),
        }.items():
            with self.subTest(geste=geste):
                self._refuse(action)

    def test_montant_avant_enregistrement(self):
        """`onchange` n'enregistre rien et ne contrôle aucun droit sur l'écran : il ne donne pas
        pour autant le reste dû d'une facture que l'on ne lit pas."""
        autre = self._facture_livree(magasin=2)
        fournisseur = self.env["account.move"].create({
            "move_type": "in_invoice", "partner_id": self.client.id,
            "invoice_date": fields.Date.today(),
            "invoice_line_ids": [Command.create({"name": "Achat", "price_unit": COUT})]})
        fournisseur.action_post()
        champs = {"montant": {}, "reste_du": {}}
        for utilisateur in self.restreints:
            Saisies = self._comme(self.env["quinc.reglement"], utilisateur)
            for facture in (autre, fournisseur):
                for champ in champs:
                    for geste, action in {
                        "changement": lambda: Saisies.onchange(
                            {"move_id": facture.id}, ["move_id"], {champ: {}}),
                        "ouverture": lambda: Saisies.with_context(
                            default_move_id=facture.id).onchange(
                                {}, [], {"move_id": {}, champ: {}}),
                    }.items():
                        with self.subTest(utilisateur=utilisateur.login, facture=facture.name,
                                          champ=champ, geste=geste):
                            self._refuse(action)
        vu = self._comme(self.env["quinc.reglement"], self.responsable2).onchange(
            {"move_id": autre.id}, ["move_id"], {"montant": {}})
        self.assertEqual(vu["value"]["montant"], 300000)

    def test_paiements_par_magasin(self):
        une, autre = self._facture_livree(), self._facture_livree(magasin=2)
        paye1, paye2 = self._regle(une, 1000), self._regle(autre, 2000, self.responsable2)
        session = self._ouvre_caisse(2)
        mvola = session.config_id.payment_method_ids.filtered(lambda m: m.name == "MVola")
        self._vente_de_caisse(session, "quinc-t7-mvola", {mvola: 100000})
        self._cloture(session, 0)
        caisse2 = session.bank_payment_ids
        self.assertEqual(caisse2.quinc_warehouse_id, self.mag2)
        tous = paye1 | paye2 | caisse2
        rapprochements = (une | autre).line_ids.matched_credit_ids
        self.assertEqual(len(rapprochements), 2)
        for utilisateur, vus in ((self.vendeur1, paye1), (self.responsable1, paye1),
                                 (self.vendeur2, paye2 | caisse2),
                                 (self.responsable2, paye2 | caisse2), (self.patron, tous)):
            with self.subTest(utilisateur=utilisateur.login):
                trouves = self._comme(tous, utilisateur).search([("id", "in", tous.ids)])
                self.assertEqual(trouves.with_env(self.env), vus)
                trouves.read(["name", "amount", "state"])
                if vus != tous:
                    self._refuse(lambda: self._comme(
                        tous - vus, utilisateur).read(["display_name"]))
                lus = self._comme(rapprochements, utilisateur).search(
                    [("id", "in", rapprochements.ids)])
                self.assertEqual(len(lus), 2 if utilisateur == self.patron else 1)
        self._refuse(lambda: self._comme(paye1, self.magasinier1).read(["amount"]))


@tagged("post_install", "-at_install")
class TestComptabiliteReservee(QuincFactureCommon):
    """Aucun appel d'un rôle de magasin n'écrit dans la comptabilité, sauf par les deux
    boutons."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.compte = cls.journal1.default_account_id

    def setUp(self):
        super().setUp()
        self.une, self.autre = self._facture_livree(), self._facture_livree(magasin=2)
        self.paiement = self._regle(self.une, 1000)
        self._regle(self.autre, 1000, self.responsable2)

    def _fiches(self):
        """Une fiche du magasin 1 par modèle, et de quoi la changer et en créer une autre."""
        une, paiement = self.une, self.paiement
        rapprochement = une.line_ids.matched_credit_ids
        session = self._ouvre_caisse()
        entree = self.env["account.bank.statement.line"].create({
            "journal_id": session.cash_journal_id.id, "pos_session_id": session.id,
            "amount": 1, "payment_ref": "x"})
        releve = self.env["account.bank.statement"].create(
            {"name": "x", "line_ids": [Command.set(entree.ids)]})
        groupe = self.env["account.tax.group"].create({"name": "Essai"})
        taxe = self.env["account.tax"].create(
            {"name": "Essai", "amount": 20, "tax_group_id": groupe.id})
        return [
            (une, {"ref": "x"}, {"move_type": "out_invoice", "partner_id": self.client.id}),
            (une.invoice_line_ids, {"price_unit": 1},
             {"move_id": une.id, "name": "x", "price_unit": 1}),
            (paiement, {"memo": "x"},
             {"journal_id": self.journal1.id, "amount": 1, "payment_type": "inbound"}),
            (rapprochement, {"amount": 1}, {
                "debit_move_id": rapprochement.debit_move_id.id,
                "credit_move_id": rapprochement.credit_move_id.id, "amount": 1}),
            (entree, {"amount": 2}, {
                "journal_id": entree.journal_id.id, "pos_session_id": session.id, "amount": 1}),
            (releve, {"name": "y"}, {"name": "y"}),
            (self.journal1, {"name": "x"}, {"name": "x", "type": "cash", "code": "XX"}),
            (self.compte, {"name": "x"},
             {"name": "x", "code": "999999", "account_type": "asset_cash"}),
            (taxe, {"amount": 0}, {"name": "x", "amount": 0, "tax_group_id": groupe.id}),
        ]

    def test_aucune_ecriture_directe(self):
        """Par rôle, puis avec le groupe comptable d'Odoo donné par erreur : c'est notre
        contrôle qui refuse, et non l'absence d'un droit."""
        fiches = self._fiches()
        comptable = self._cree_utilisateur(
            "r1c", "quincaillerie.group_quinc_responsable", ["MAG1"])
        comptable.groups_id |= self.env.ref("account.group_account_manager")
        for utilisateur in (*self.restreints, comptable):
            for fiche, change, neuve in fiches:
                Modele = self._comme(fiche.browse(), utilisateur)
                vue = self._comme(fiche, utilisateur)
                message = ("Seul le propriétaire écrit dans la comptabilité"
                           if utilisateur == comptable else None)
                defauts = {f"default_{champ}": valeur for champ, valeur in neuve.items()}
                for geste, action in {
                    "écriture": lambda: vue.write(change),
                    "création": lambda: Modele.create(neuve),
                    "contexte": lambda: Modele.with_context(**defauts).create({}),
                    "suppression": lambda: vue.unlink(),
                    "marque imitée": lambda: vue.with_context(
                        quinc_traitement="traitement-odoo").write(change),
                }.items():
                    with self.subTest(
                            utilisateur=utilisateur.login, modele=fiche._name, geste=geste):
                        self._refuse(action, message=message)
                if fiche._name not in ("account.partial.reconcile", "account.bank.statement"):
                    with self.subTest(
                            utilisateur=utilisateur.login, modele=fiche._name, geste="copie"):
                        self._refuse(lambda: vue.copy())
                with self.subTest(utilisateur=utilisateur.login, geste="importation"):
                    champ, valeur = next(iter(change.items()))
                    try:
                        with self.env.cr.savepoint():
                            resultat = Modele.load([".id", champ], [[str(fiche.id), str(valeur)]])
                        self.assertFalse(resultat["ids"])
                    except AccessError:
                        pass

    def test_lot_de_deux_magasins_et_changement_de_magasin(self):
        for utilisateur in (*self.restreints, self.responsable12):
            for geste, action in {
                "lot": lambda: self._comme(
                    self.une | self.autre, utilisateur).write({"ref": "x"}),
                "magasin": lambda: self._comme(self.une, utilisateur).write(
                    {"quinc_warehouse_id": self.mag2.id}),
                "magasin d'un paiement": lambda: self._comme(
                    self.paiement, utilisateur).write({"quinc_warehouse_id": self.mag2.id}),
                "magasin d'un journal": lambda: self._comme(
                    self.journal2, utilisateur).write({"quinc_warehouse_id": False}),
            }.items():
                with self.subTest(utilisateur=utilisateur.login, geste=geste):
                    self._refuse(action)
        # Le propriétaire, lui, peut rattacher une facture.
        self._comme(self.une, self.patron).write({"quinc_warehouse_id": self.mag2.id})
        self.assertEqual(self.une.quinc_warehouse_id, self.mag2)

    def test_ni_annulation_ni_avoir(self):
        """Une erreur se corrige avec le propriétaire (R-7C)."""
        ligne = self.une.line_ids.filtered(lambda l: l.account_type == "asset_receivable")
        for utilisateur in self.restreints:
            facture = self._comme(self.une, utilisateur)
            paiement = self._comme(self.paiement, utilisateur)
            for geste, action in {
                "brouillon": facture.button_draft,
                "annulation": facture.button_cancel,
                "validation": facture.action_post,
                "suppression forcée": facture.with_context(force_delete=True).unlink,
                "paiement en brouillon": paiement.action_draft,
                "paiement annulé": paiement.action_cancel,
                "paiement refusé": paiement.action_reject,
                "paiement supprimé": paiement.unlink,
                "rapprochement défait": lambda: self._comme(
                    ligne, utilisateur).remove_move_reconcile(),
                "rapprochement retiré": lambda: facture.js_remove_outstanding_partial(
                    self.une.line_ids.matched_credit_ids.id),
                "avoir": lambda: self._comme(
                    self.env["account.move.reversal"], utilisateur).with_context(
                        active_model="account.move", active_ids=self.une.ids).create(
                            {"journal_id": self.une.journal_id.id}).refund_moves(),
            }.items():
                with self.subTest(utilisateur=utilisateur.login, geste=geste):
                    self._refuse(action)
        self.assertEqual(
            (self.une.state, self.une.amount_residual, self.paiement.state),
            ("posted", 299000, "paid"))
        # Le propriétaire corrige un règlement saisi par erreur : la dette remonte.
        avant = self._dette()
        self._comme(self.paiement, self.patron).action_draft()
        self._comme(self.paiement, self.patron).action_cancel()
        self.assertEqual((self.une.amount_residual, self._dette()), (300000, avant + 1000))

    def test_avoir_du_proprietaire_dans_le_magasin(self):
        action = self._comme(self.env["account.move.reversal"], self.patron).with_context(
            active_model="account.move", active_ids=self.une.ids).create(
                {"journal_id": self.une.journal_id.id}).refund_moves()
        avoir = self.env["account.move"].browse(action["res_id"])
        self.assertEqual((avoir.move_type, avoir.quinc_warehouse_id), ("out_refund", self.mag1))
        self._comme(avoir, self.vendeur1).read(["name"])

    def test_assistants_d_odoo_refuses(self):
        # Un envoi préparé par le propriétaire, que les règles d'Odoo montrent au vendeur.
        self.une.invoice_user_id = False
        contexte = {"active_model": "account.move", "active_ids": self.une.ids}
        Envoi, Envois = (self.env[nom].with_context(**contexte) for nom in (
            "account.move.send.wizard", "account.move.send.batch.wizard"))
        envoi = Envoi.with_user(self.patron).create({"move_id": self.une.id})
        envois = Envois.with_user(self.patron).create({"move_ids": [Command.set(self.une.ids)]})
        for utilisateur in self.restreints:
            for geste, action in {
                "règlement": lambda: self._comme(
                    self.env["account.payment.register"], utilisateur).with_context(
                        **contexte).create({}),
                "envoi": lambda: self._comme(Envoi, utilisateur).create(
                    {"move_id": self.une.id}),
                "envois": lambda: self._comme(Envois, utilisateur).create(
                    {"move_ids": [Command.set(self.une.ids)]}),
                "envoi d'un autre": lambda: self._comme(
                    envoi, utilisateur).action_send_and_print(),
                "envois d'un autre": lambda: self._comme(
                    envois, utilisateur).action_send_and_print(),
                # Sans rien enregistrer : Odoo n'y contrôle aucun droit.
                "règlement, à l'écran": lambda: self._comme(
                    self.env["account.payment.register"], utilisateur).onchange(
                        {"line_ids": [Command.set(self.autre.line_ids.ids)]}, ["line_ids"],
                        {"source_amount": {}, "amount": {}}),
                "facture, à l'écran": lambda: self._comme(
                    self.env["account.move"], utilisateur).onchange({}, [], {"name": {}}),
                "validation": lambda: self._comme(
                    self.env["validate.account.move"], utilisateur).with_context(
                        **contexte).create({}),
                "document": lambda: self._comme(
                    self.journal1, utilisateur).create_document_from_attachment(
                        self._comme(self.env["ir.attachment"], utilisateur).create(
                            {"name": "x.txt", "raw": b"x"}).ids),
            }.items():
                with self.subTest(utilisateur=utilisateur.login, geste=geste):
                    self._refuse(action)

    # --- La caisse ---

    def test_caisse_facture_et_cloture(self):
        """La caisse écrit encore dans la comptabilité, pour un vendeur comme un responsable."""
        for utilisateur in (self.vendeur1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                session = self.env["pos.session"].with_user(utilisateur).create(
                    {"config_id": self._caisse("Caisse Magasin 1").id})
                self._comme(session, utilisateur).set_opening_control(0, "")
                session = session.with_env(self.env)
                mvola = session.config_id.payment_method_ids.filtered(
                    lambda m: m.name == "MVola")
                vente = self._vente_de_caisse(
                    session, f"quinc-t7-{utilisateur.login}",
                    {self._especes(session): 100000, mvola: 100000}, facture=True)
                self._vente_de_caisse(
                    session, f"quinc-t7-{utilisateur.login}-2", {self._especes(session): 100000})
                # Il manque 500 Ar à la clôture.
                self._cloture(session, 199500)
                self.assertEqual(vente.account_move.quinc_warehouse_id, self.mag1)
                self.assertEqual(session.move_id.state, "posted")
                self.assertEqual(sum(session.statement_line_ids.mapped("amount")), 199500)
                self._comme(vente.account_move, utilisateur).read(["name", "amount_total"])

    def test_cloture_sans_valeur_par_defaut_personnelle(self):
        """Odoo écrit la clôture en superutilisateur, mais au nom du vendeur. Une valeur restée
        en base, celle d'un ancien propriétaire par exemple, n'y entre pas."""
        euro = self.env.ref("base.EUR")
        for utilisateur in (self.vendeur1, self.responsable1):
            defauts = {"partner_id": self.client.id, "narration": "INJECTE",
                       "foreign_currency_id": euro.id}
            for champ, valeur in defauts.items():
                with self.subTest(utilisateur=utilisateur.login, champ=champ):
                    self._refuse(lambda: self._comme(self.env["ir.default"], utilisateur).set(
                        "account.bank.statement.line", champ, valeur, user_id=True))
                self.env["ir.default"].set(
                    "account.bank.statement.line", champ, valeur, user_id=utilisateur.id)
            with self.subTest(utilisateur=utilisateur.login):
                session = self.env["pos.session"].with_user(utilisateur).create(
                    {"config_id": self._caisse("Caisse Magasin 1").id})
                self._comme(session, utilisateur).set_opening_control(0, "")
                session = session.with_env(self.env)
                self._vente_de_caisse(session, f"quinc-t7-defaut-{utilisateur.login}",
                                      {self._especes(session): 100000})
                self._cloture(session, 99500)
                lignes = session.statement_line_ids
                self.assertEqual(sorted(lignes.mapped("amount")), [-500, 100000])
                self.assertFalse(lignes.partner_id | lignes.move_id.partner_id)
                self.assertNotIn("INJECTE", str(lignes.mapped("narration")))

    def test_ticket_d_une_caisse_cloturee(self):
        session = self._ouvre_caisse()
        vente = self._vente_de_caisse(
            session, "quinc-t7-tard", {self._especes(session): 100000})
        vente.partner_id = self.client
        self._cloture(session, 100000)
        for utilisateur in (self.vendeur1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                self._refuse(lambda: self._comme(
                    vente, utilisateur).action_pos_order_invoice(), message="caisse de ce ticket")
        self._comme(vente, self.patron).action_pos_order_invoice()
        self.assertEqual(vente.account_move.quinc_warehouse_id, self.mag1)

    # --- Mise à jour d'une base ---

    def test_mise_a_jour_des_valeurs_par_defaut(self):
        Defaut = self.env["ir.default"]
        for utilisateur in (self.vendeur1, self.responsable1, self.patron):
            Defaut.set("res.partner", "comment", "x", user_id=utilisateur.id)
        Defaut.set("res.partner", "comment", "pour tous")
        script = self._script_de_mise_a_jour()
        for _essai in range(2):
            script._retire_les_defauts_personnels(self.env)
            restants = Defaut.search([("field_id.name", "=", "comment"),
                                      ("field_id.model", "=", "res.partner")])
            self.assertEqual(
                set(restants.mapped("user_id.id")), {self.patron.id})
            self.assertEqual(len(restants), 2)

    def test_mise_a_jour(self):
        session = self._ouvre_caisse(2)
        vente = self._vente_de_caisse(
            session, "quinc-t7-avant", {self._especes(session): 100000}, facture=True)
        manuelle, orpheline = self._manuelle_de(self.vendeur1), self._manuelle_de(self.patron)
        factures = self.une | self.autre | vente.account_move | manuelle | orpheline
        factures.quinc_warehouse_id = False
        script = self._script_de_mise_a_jour()
        for _essai in range(2):
            with self.assertLogs(script._logger, "WARNING") as journal:
                script._installe_les_reglements(self.env)
                script._rattache_les_factures(self.env)
            self.assertEqual(
                factures.mapped(lambda f: f.quinc_warehouse_id.code),
                ["MAG1", "MAG2", "MAG2", "MAG1", False])
            self.assertEqual(
                len([ligne for ligne in journal.output if orpheline.name in ligne]), 1)
        self._comme(manuelle, self.vendeur1).read(["name"])

    def _manuelle_de(self, utilisateur):
        facture = self.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": self.client.id,
            "invoice_user_id": utilisateur.id,
            "invoice_line_ids": [Command.create({"name": "Vente", "price_unit": 1000})]})
        facture.action_post()
        return facture
