"""Une commande à crédit tient dans le plafond du client, ou un responsable la valide."""
from importlib.util import module_from_spec, spec_from_file_location

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, tagged
from odoo.tools import mute_logger
from odoo.tools.misc import file_path

from .test_security import QuincSecurityCommon

MESSAGE = "Plafond de crédit dépassé : à faire valider par le responsable"


@tagged("post_install", "-at_install")
class TestCredit(QuincSecurityCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.mag1, cls.mag2 = cls._magasin("MAG1"), cls._magasin("MAG2")
        vendeur, responsable = (
            f"quincaillerie.group_quinc_{role}" for role in ("vendeur", "responsable"))
        cls.vendeur2 = cls._cree_utilisateur("v2", vendeur, ["MAG2"])
        cls.responsable2 = cls._cree_utilisateur("r2", responsable, ["MAG2"])
        cls.responsable12 = cls._cree_utilisateur("r12", responsable, ["MAG1", "MAG2"])
        cls.restreints1 = cls.vendeur1 | cls.magasinier1 | cls.responsable1
        cls.article = cls._cree_article("Tôle", 100000)
        cls.vis = cls._cree_article("Vis", 1000)
        for magasin in (cls.mag1, cls.mag2):
            cls.env["stock.quant"]._update_available_quantity(
                cls.article, magasin.lot_stock_id, 100)
        cls.client = cls._cree_client("Entreprise", 1000000)
        cls.autre = cls._cree_client("Autre entreprise", 5000000)
        cls.sans_plafond = cls._cree_client("Sans plafond")

    @classmethod
    def _cree_article(cls, nom, prix):
        return cls.env["product.product"].create({
            "name": nom, "is_storable": True, "available_in_pos": True, "list_price": prix,
            "taxes_id": [Command.clear()]})

    @classmethod
    def _cree_client(cls, nom, plafond=0, **valeurs):
        return cls.env["res.partner"].create(
            {"name": nom, "is_company": True, "credit_limit": plafond, **valeurs})

    def _valeurs(self, quantite=3, client=None, **valeurs):
        """`quantite` articles à 100 000 Ar."""
        return {"partner_id": (client or self.client).id, "order_line": [Command.create(
            {"product_id": self.article.id, "product_uom_qty": quantite})], **valeurs}

    def _devis(self, utilisateur, quantite=3, client=None, **valeurs):
        return self._comme(self.env["sale.order"], utilisateur).create(
            self._valeurs(quantite, client, **valeurs)).with_env(self.env)

    def _confirme(self, utilisateur, quantite=3, client=None, **valeurs):
        devis = self._devis(utilisateur, quantite, client, **valeurs)
        self._comme(devis, utilisateur).action_confirm()
        self.assertEqual(devis.state, "sale")
        return devis

    def _facture(self, montant, client=None):
        journal = self.env["account.journal"].search(
            [("type", "=", "sale"), ("company_id", "=", self.company.id)], limit=1)
        facture = self.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": (client or self.client).id,
            "journal_id": journal.id, "invoice_line_ids": [Command.create({
                "name": "Vente", "quantity": 1, "price_unit": montant,
                "tax_ids": [Command.clear()]})]})
        facture.action_post()
        return facture

    def _dette(self, client=None, utilisateur=None):
        return self._comme(client or self.client, utilisateur or self.vendeur1).quinc_dette

    def _refuse(self, action, erreur=UserError, message=MESSAGE):
        """L'action est refusée, et rien n'en reste."""
        with self.assertRaises(erreur) as refus, self.env.cr.savepoint():
            action()
            self.env.flush_all()
        self.env.invalidate_all()
        if erreur is UserError:
            self.assertNotIsInstance(refus.exception, AccessError)
        if message:
            self.assertIn(message, str(refus.exception))

    def _refuse_l_acces(self, action, message=None):
        self._refuse(action, AccessError, message)

    # --- Le plafond ---

    def test_sous_le_plafond(self):
        devis = self._devis(self.vendeur1)
        self.assertFalse(self._comme(devis, self.vendeur1).quinc_depasse_plafond)
        self._comme(devis, self.vendeur1).action_confirm()
        self.assertEqual(devis.state, "sale")
        self.assertFalse(devis.quinc_credit_valide_par)

    def test_jusqu_au_plafond_inclus(self):
        self._confirme(self.vendeur1, 10)
        self._refuse(lambda: self._confirme(self.vendeur1, 1))

    def test_blocage_au_depassement(self):
        self._facture(800000)
        devis = self._devis(self.vendeur1)
        # Chacun est arrêté, et renvoyé au bouton : personne ne dépasse sans le savoir.
        for utilisateur in self.restreints1 | self.patron:
            with self.subTest(utilisateur=utilisateur.login):
                self.assertTrue(self._comme(devis, utilisateur).quinc_depasse_plafond)
                self._refuse(self._comme(devis, utilisateur).action_confirm)
                self.assertEqual(devis.state, "draft")
                self.assertFalse(devis.picking_ids)

    def test_dette_commune_aux_deux_magasins(self):
        autre = self._confirme(self.vendeur2, 8)
        devis = self._devis(self.vendeur1)
        self.assertFalse(self._comme(self.env["sale.order"], self.vendeur1).search(
            [("id", "=", autre.id)]))
        self.assertEqual(self._dette(), 800000)
        self._refuse(self._comme(devis, self.vendeur1).action_confirm)
        # Une facture ouverte compte de même.
        self._facture(150000)
        self.assertEqual(self._dette(), 950000)

    def test_sans_plafond_pas_de_credit(self):
        devis = self._devis(self.vendeur1, 1, self.sans_plafond)
        self._refuse(self._comme(devis, self.vendeur1).action_confirm)
        self._comme(devis, self.responsable1).action_quinc_valider_credit()
        self.assertEqual(devis.state, "sale")

    def test_dette_lue_par_les_roles(self):
        self._confirme(self.vendeur2, 4)
        contact = self.env["res.partner"].create(
            {"name": "Acheteur", "parent_id": self.client.id})
        for utilisateur in self.restreints1 | self.patron:
            with self.subTest(utilisateur=utilisateur.login):
                for fiche in (self.client, contact):
                    vu = self._comme(fiche, utilisateur).read(["quinc_dette", "credit_limit"])[0]
                    self.assertEqual((vu["quinc_dette"], vu["credit_limit"]), (400000, 1000000))
                vues = self._comme(self.client, utilisateur).get_views([(False, "form")])
                self.assertIn("quinc_dette", vues["views"]["form"]["arch"])
        interne = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Interne", "login": "quinc_interne",
            "groups_id": [Command.set(self.env.ref("base.group_user").ids)]})
        for champ in ("quinc_dette", "credit_limit"):
            with self.assertRaises(AccessError):
                self._comme(self.client, interne).read([champ])

    # --- La validation ---

    def test_validation_par_le_responsable(self):
        self._facture(800000)
        devis = self._devis(self.vendeur1)
        for utilisateur in (self.vendeur1, self.magasinier1, self.vendeur2, self.responsable2):
            with self.subTest(utilisateur=utilisateur.login):
                self._refuse_l_acces(
                    lambda: self._comme(devis, utilisateur).action_quinc_valider_credit())
        self._comme(devis, self.responsable1).action_quinc_valider_credit()
        self.assertEqual((devis.state, devis.quinc_credit_valide_par),
                         ("sale", self.responsable1))
        self.assertTrue(devis.quinc_credit_valide_le)
        self.assertTrue(devis.picking_ids)
        # Le propriétaire aussi, dans tout magasin.
        second = self._devis(self.vendeur2)
        self._comme(second, self.patron).action_quinc_valider_credit()
        self.assertEqual((second.state, second.quinc_credit_valide_par), ("sale", self.patron))

    def test_validation_d_un_lot_des_deux_magasins(self):
        lot = self._devis(self.vendeur1, 15) | self._devis(self.vendeur2, 15)
        self._refuse_l_acces(
            lambda: self._comme(lot, self.responsable1).action_quinc_valider_credit())
        self.assertEqual(set(lot.mapped("state")), {"draft"})
        self._comme(lot, self.responsable12).action_quinc_valider_credit()
        self.assertEqual(lot.quinc_credit_valide_par, self.responsable12)

    def test_validation_ecrite_par_le_serveur_seul(self):
        """Le propriétaire non plus : il signerait au nom d'un autre."""
        devis = self._devis(self.vendeur1, 15)
        fausse = {
            "quinc_credit_valide_par": self.responsable1.id,
            "quinc_credit_valide_le": fields.Datetime.now(),
            "quinc_credit_valide_note": {
                "client": self.client.id, "payeur": self.client.id, "montant": 9e9}}
        for utilisateur in self.restreints1 | self.patron:
            for champ, valeur in fausse.items():
                with self.subTest(utilisateur=utilisateur.login, champ=champ):
                    self._refuse_l_acces(
                        lambda: self._comme(devis, utilisateur).write({champ: valeur}))
                    if utilisateur != self.magasinier1:
                        self._refuse_l_acces(lambda: self._comme(
                            devis, utilisateur).copy({champ: valeur}))
                        self._refuse_l_acces(lambda: self._devis(
                            utilisateur, warehouse_id=self.mag1.id, **{champ: valeur}))
        # L'effacer non plus : la commande garderait son crédit, sans personne pour en répondre.
        valide = self._devis(self.vendeur1, 15)
        self._comme(valide, self.responsable1).action_quinc_valider_credit()
        autre = self._devis(self.vendeur1, 1)
        for utilisateur in self.restreints1 | self.patron:
            for champ in fausse:
                with self.subTest(utilisateur=utilisateur.login, efface=champ):
                    self._refuse_l_acces(
                        lambda: self._comme(valide, utilisateur).write({champ: False}))
                    self._refuse_l_acces(
                        lambda: self._comme(autre | valide, utilisateur).write({champ: False}))
            self._comme(valide, utilisateur).write(
                {"quinc_credit_valide_par": self.responsable1.id})
        self.assertEqual(valide.quinc_credit_valide_par, self.responsable1)
        contexte = {f"default_{champ}": valeur for champ, valeur in fausse.items()}
        neuf = self._comme(self.env["sale.order"], self.vendeur1).with_context(
            **contexte).create(self._valeurs(15))
        self.assertFalse(neuf.sudo().quinc_credit_valide_par)
        self._refuse(lambda: self._comme(neuf, self.vendeur1).action_confirm())
        self._refuse(lambda: self._comme(neuf, self.vendeur1).with_context(
            **contexte).action_confirm())

    def _note_une_validation(self, devis):
        """La validation, sans la confirmation qui la suit aussitôt."""
        devis.write({
            "quinc_credit_valide_par": self.responsable1.id,
            "quinc_credit_valide_le": fields.Datetime.now(),
            "quinc_credit_valide_note": {
                **devis._quinc_etat_du_credit(), "montant": devis._quinc_montant_total()}})
        self.assertTrue(devis._quinc_credit_est_valide())

    def test_validation_perdue_si_le_devis_grossit(self):
        gestes = {
            "ligne ajoutée": lambda devis: devis.write({"order_line": [Command.create(
                {"product_id": self.vis.id, "product_uom_qty": 1})]}),
            "ligne créée": lambda devis: devis.order_line.create(
                {"order_id": devis.id, "product_id": self.vis.id}),
            "quantité": lambda devis: devis.order_line.write({"product_uom_qty": 16}),
            "client": lambda devis: devis.write({"partner_id": self.sans_plafond.id}),
            "client facturé": lambda devis: devis.write(
                {"partner_invoice_id": self.sans_plafond.id}),
        }
        for geste, action in gestes.items():
            with self.subTest(geste=geste):
                devis = self._devis(self.vendeur1, 15)
                self._note_une_validation(devis)
                action(self._comme(devis, self.vendeur1))
                self.assertFalse(devis.quinc_credit_valide_par or devis.quinc_credit_valide_le)
                self._refuse(self._comme(devis, self.vendeur1).action_confirm)
        # Plus petit, il reste validé.
        devis = self._devis(self.vendeur1, 15)
        self._note_une_validation(devis)
        self._comme(devis.order_line, self.vendeur1).write({"product_uom_qty": 14})
        self._comme(devis, self.vendeur1).action_confirm()
        self.assertEqual((devis.state, devis.quinc_credit_valide_par),
                         ("sale", self.responsable1))

    def test_validation_perdue_par_annulation_ou_copie(self):
        devis = self._devis(self.vendeur1, 15)
        self._comme(devis, self.responsable1).action_quinc_valider_credit()
        copie = self._comme(devis, self.vendeur1).copy()
        self.assertFalse(copie.sudo().quinc_credit_valide_par)
        self._refuse(lambda: self._comme(copie, self.vendeur1).action_confirm())
        self._comme(devis, self.vendeur1).with_context(
            disable_cancel_warning=True).action_cancel()
        self._comme(devis, self.vendeur1).action_draft()
        self.assertFalse(devis.quinc_credit_valide_par)
        self._refuse(self._comme(devis, self.vendeur1).action_confirm)

    # --- Les autres chemins vers une commande confirmée ---

    def test_etat_ecrit_directement(self):
        devis = self._devis(self.vendeur1, 15)
        for utilisateur in self.restreints1:
            with self.subTest(utilisateur=utilisateur.login):
                self._refuse(lambda: self._comme(devis, utilisateur).write({"state": "sale"}))
                if utilisateur == self.magasinier1:
                    continue
                Devis = self._comme(self.env["sale.order"], utilisateur)
                confirme = {"state": "sale", "date_order": fields.Datetime.now()}
                self._refuse(lambda: Devis.create(self._valeurs(15, **confirme)))
                self._refuse(lambda: Devis.with_context(
                    default_state="sale").create(self._valeurs(15)))
                self._refuse(lambda: self._comme(devis, utilisateur).copy(confirme))
        self.assertEqual(devis.state, "draft")

    def test_signature_du_client(self):
        """La page du client confirme en superutilisateur, pour un visiteur anonyme."""
        devis = self._devis(self.vendeur1, 15)
        self._refuse(
            devis.with_user(self.env.ref("base.public_user")).sudo()._validate_order)

    def test_contexte_imite(self):
        devis = self._devis(self.vendeur1, 15)
        for cle, valeur in (
                ("quinc_encaissement", "encaissement"), ("quinc_encaissement", True),
                ("quinc_suivi_credit", [devis.id]), ("quinc_flux_devis", "flux-devis")):
            with self.subTest(cle=cle, valeur=valeur):
                self._refuse(lambda: self._comme(devis, self.vendeur1).with_context(
                    **{cle: valeur}).action_confirm())

    def test_lot_confirme_ensemble(self):
        grand, petit = self._devis(self.vendeur1, 15), self._devis(self.vendeur1, 1)
        self._refuse(self._comme(grand | petit, self.vendeur1).action_confirm)
        self.assertEqual(set((grand | petit).mapped("state")), {"draft"})
        # Chacun tient dans le plafond, pas les deux.
        lot = self._devis(self.vendeur1, 6) | self._devis(self.vendeur1, 6)
        self._refuse(self._comme(lot, self.vendeur1).action_confirm)
        self._comme(lot[0], self.vendeur1).action_confirm()
        # Des deux magasins, et de deux clients.
        lot = self._devis(self.vendeur2, 5) | self._devis(self.vendeur1, 2, self.autre)
        self._refuse(self._comme(lot, self.responsable12).action_confirm)

    def test_petits_devis(self):
        for _i in range(5):
            self._confirme(self.vendeur1, 2)
        self._refuse(lambda: self._confirme(self.vendeur1, 2))
        self._refuse(lambda: self._confirme(self.vendeur2, 1))

    def test_commande_confirmee_qui_grossit(self):
        devis = self._confirme(self.vendeur1, 8)
        ajout = {"product_id": self.article.id, "product_uom_qty": 3}
        petit = self._devis(self.vendeur1, 3)
        for utilisateur in self.restreints1:
            vu, ligne = self._comme(devis, utilisateur), self._comme(
                devis.order_line, utilisateur)
            gestes = {
                "quantité": lambda: ligne.write({"product_uom_qty": 11}),
                "à travers le devis": lambda: vu.write({"order_line": [
                    Command.update(devis.order_line.id, {"product_uom_qty": 11})]}),
                "à travers un autre devis": lambda: self._comme(petit, utilisateur).write({
                    "order_line": [Command.update(
                        devis.order_line.id, {"product_uom_qty": 11})]}),
            }
            if utilisateur != self.magasinier1:
                gestes.update({
                    "ligne": lambda: ligne.create({**ajout, "order_id": devis.id}),
                    "ligne à travers le devis": lambda: vu.write(
                        {"order_line": [Command.create(ajout)]}),
                    "ligne déplacée": lambda: self._comme(
                        petit.order_line, utilisateur).write({"order_id": devis.id}),
                })
            for geste, action in gestes.items():
                with self.subTest(utilisateur=utilisateur.login, geste=geste):
                    self._refuse(action)
        self._comme(devis.order_line, self.vendeur1).write({"product_uom_qty": 10})
        self.assertEqual(self._dette(), 1000000)
        # Une hausse et une baisse dans le même enregistrement.
        self._comme(devis, self.vendeur1).write({"order_line": [
            Command.create(ajout),
            Command.update(devis.order_line.id, {"product_uom_qty": 7})]})
        self.assertEqual(self._dette(), 1000000)

    def test_article_optionnel(self):
        devis = self._devis(self.vendeur1, 10)
        option = self._comme(self.env["sale.order.option"], self.vendeur1).create(
            {"order_id": devis.id, "product_id": self.vis.id, "name": "Vis"})
        self.assertFalse(self._comme(devis, self.vendeur1).quinc_depasse_plafond)
        self._comme(option, self.vendeur1).add_option_to_order()
        self.assertTrue(self._comme(devis, self.vendeur1).quinc_depasse_plafond)
        self._refuse(self._comme(devis, self.vendeur1).action_confirm)

    def test_modele_de_devis(self):
        modele = self.env["sale.order.template"].create({
            "name": "Chantier", "sale_order_template_line_ids": [Command.create(
                {"product_id": self.article.id, "product_uom_qty": 15})]})
        self.vendeur1.groups_id += self.env.ref("sale_management.group_sale_order_template")
        ecran = Form(self._comme(self.env["sale.order"], self.vendeur1))
        ecran.partner_id = self.client
        ecran.sale_order_template_id = modele
        self.assertTrue(ecran.quinc_depasse_plafond)
        devis = ecran.save()
        self._refuse(lambda: self._comme(devis, self.vendeur1).action_confirm())

    def test_facture_a_un_autre_client(self):
        """La dette d'un client ne se met pas au compte d'un autre qui a de la place."""
        devis = self._devis(self.vendeur1, 15, partner_invoice_id=self.autre.id)
        self.assertTrue(self._comme(devis, self.vendeur1).quinc_depasse_plafond)
        self._refuse(self._comme(devis, self.vendeur1).action_confirm)
        self._comme(devis, self.responsable1).action_quinc_valider_credit()
        self.assertEqual((self._dette(), self._dette(self.autre)), (0, 1500000))
        # À un contact de la même société, si.
        contact = self.env["res.partner"].create(
            {"name": "Comptable", "parent_id": self.client.id, "type": "invoice"})
        self._confirme(self.vendeur1, 2, partner_invoice_id=contact.id)
        contact.active = False
        self.assertEqual(self._dette(), 200000)

    def test_commande_confirmee_garde_son_client(self):
        devis = self._confirme(self.vendeur1, 10)
        for utilisateur in self.restreints1:
            for champ in ("partner_id", "partner_invoice_id"):
                with self.subTest(utilisateur=utilisateur.login, champ=champ):
                    self._refuse_l_acces(lambda: self._comme(devis, utilisateur).write(
                        {champ: self.autre.id}))
        self._comme(devis, self.vendeur1).write(
            {"partner_id": self.client.id, "partner_invoice_id": self.client.id})

    # --- La dette ne disparaît pas ---

    def test_dette_apres_livraison(self):
        """Annulée, remise en devis ou réduite, une commande livrée reste due."""
        devis = self._confirme(self.vendeur1, 10)
        self._recoit(devis.picking_ids, self.magasinier1, {self.article: 6})
        self.assertEqual(self._dette(), 1000000)
        ligne, neuf = devis.order_line, self._devis(self.vendeur1, 1)
        for utilisateur in self.restreints1:
            vue = self._comme(ligne, utilisateur)
            for valeurs in ({"qty_delivered": 0}, {"qty_delivered_method": "manual"},
                            {"product_id": self.vis.id}, {"order_id": neuf.id}):
                with self.subTest(utilisateur=utilisateur.login, valeurs=valeurs):
                    self._refuse_l_acces(lambda: vue.write(valeurs))
        self._comme(ligne, self.vendeur1).write({"product_uom_qty": 6})
        self.assertEqual(self._dette(), 600000)
        self._comme(ligne, self.vendeur1).write({"product_uom_qty": 10})
        self._comme(devis, self.vendeur1).write({"state": "draft"})
        self._refuse_l_acces(lambda: self._comme(ligne, self.vendeur1).unlink())
        self.assertGreaterEqual(self._dette(), 600000)
        self._comme(devis, self.vendeur1).write({"state": "sale"})
        self._comme(devis, self.vendeur1).with_context(
            disable_cancel_warning=True).action_cancel()
        self.assertEqual((devis.state, self._dette()), ("cancel", 600000))
        # Et la commande annulée laisse la place de ce qui n'est pas parti.
        self._confirme(self.vendeur1, 4)
        self._refuse(lambda: self._confirme(self.vendeur1, 1))

    def test_quantite_livree_reservee_aux_livraisons(self):
        """Elle fait la dette autant que la quantité commandée."""
        service = self._cree_article("Pose", 100000)
        service.write({"type": "service", "is_storable": False})
        devis = self._confirme(self.vendeur1, 1)
        autre = self._devis(self.vendeur1, 1)
        ligne = self.env["sale.order.line"].create(
            {"order_id": devis.id, "product_id": service.id, "product_uom_qty": 1})
        self.assertEqual(ligne.qty_delivered_method, "manual")
        neuve = {"order_id": devis.id, "product_id": service.id}
        for utilisateur in self.restreints1:
            vue, Lignes = self._comme(ligne, utilisateur), self._comme(
                self.env["sale.order.line"], utilisateur)
            for champ, valeur in (
                    ("qty_delivered", 50), ("qty_invoiced", 50),
                    ("qty_delivered_method", "stock_move")):
                gestes = {
                    "écriture": lambda: vue.write({champ: valeur}),
                    "à travers le devis": lambda: self._comme(devis, utilisateur).write(
                        {"order_line": [Command.update(ligne.id, {champ: valeur})]}),
                    "à travers un autre devis": lambda: self._comme(autre, utilisateur).write(
                        {"order_line": [Command.update(ligne.id, {champ: valeur})]}),
                    "lot": lambda: (self._comme(autre.order_line, utilisateur) | vue).write(
                        {champ: valeur}),
                }
                if champ == "qty_delivered_method" and utilisateur != self.magasinier1:
                    # Odoo ignore la valeur reçue à la création.
                    with self.env.cr.savepoint() as retour:
                        for creee in (
                                Lignes.create({**neuve, champ: valeur}),
                                Lignes.with_context(
                                    **{f"default_{champ}": valeur}).create(neuve)):
                            self.assertEqual(creee.qty_delivered_method, "manual")
                        retour.rollback()
                    self.env.invalidate_all()
                elif utilisateur != self.magasinier1:
                    gestes.update({
                        "création": lambda: Lignes.create({**neuve, champ: valeur}),
                        "contexte": lambda: Lignes.with_context(
                            **{f"default_{champ}": valeur}).create(neuve),
                        "copie": lambda: vue.copy({**neuve, champ: valeur}),
                    })
                for geste, action in gestes.items():
                    with self.subTest(
                            utilisateur=utilisateur.login, champ=champ, geste=geste):
                        self._refuse_l_acces(action)
            vue.write({"qty_delivered": 0, "qty_delivered_method": "manual"})
        self.assertEqual(self._dette(), 200000)
        self._comme(ligne, self.patron).write({"qty_delivered": 2})
        self.assertEqual(self._dette(), 300000)

    # --- Livrer plus que la commande ---

    TROP_LIVRE = "La livraison dépasse la commande : faites augmenter la commande"

    def _livre(self, bon, utilisateur, quantite):
        """Valide la livraison avec cette quantité ; le reste fait un reliquat."""
        vu = self._comme(bon, utilisateur)
        for mouvement in vu.move_ids:
            mouvement.write({"quantity": quantite, "picked": True})
        vu.with_context(skip_backorder=True).button_validate()
        self.assertEqual(bon.state, "done")

    def test_livraison_plus_grande_que_la_commande(self):
        for utilisateur in self.magasinier1 | self.responsable1:
            with self.subTest(utilisateur=utilisateur.login):
                devis = self._confirme(self.vendeur1, 5)
                self._refuse(lambda: self._livre(devis.picking_ids, utilisateur, 30),
                             message=self.TROP_LIVRE)
                # En partie, puis trop sur le reliquat.
                self._livre(devis.picking_ids, utilisateur, 2)
                reliquat = devis.picking_ids.filtered(lambda t: t.state != "done")
                self._refuse(lambda: self._livre(reliquat, utilisateur, 4),
                             message=self.TROP_LIVRE)
                # Le vendeur augmente la commande, le crédit est contrôlé, puis on livre.
                ligne = self._comme(devis.order_line, self.vendeur1)
                self._refuse(lambda: ligne.write({"product_uom_qty": 11}))
                ligne.write({"product_uom_qty": 6})
                self._livre(reliquat, utilisateur, 4)
                self.assertEqual(devis.order_line.qty_delivered, 6)
                self._facture_et_paie(devis)
        # Le propriétaire n'est pas limité.
        devis = self._confirme(self.vendeur1, 1)
        self._livre(devis.picking_ids, self.patron, 3)
        self.assertEqual(self._dette(), 300000)

    def _facture_et_paie(self, devis):
        facture = devis._create_invoices()
        facture.action_post()
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=facture.ids).create({})._create_payments()
        self.assertEqual(self._dette(), 0)

    def test_livraison_apres_un_retour(self):
        """Ce qui est revenu se livre de nouveau, une fois."""
        for utilisateur in self.magasinier1 | self.responsable1:
            with self.subTest(utilisateur=utilisateur.login):
                devis = self._confirme(self.vendeur1, 2)
                self._livre(devis.picking_ids, utilisateur, 2)
                livraison = devis.picking_ids
                for bon, quantite in ((livraison, 2), (None, 2)):
                    source = bon or devis.picking_ids.sorted("id")[-1]
                    assistant = self._comme(
                        self.env["stock.return.picking"], utilisateur).with_context(
                            active_model="stock.picking", active_id=source.id).create({})
                    assistant.product_return_moves.quantity = quantite
                    suite = self.env["stock.picking"].browse(
                        assistant.action_create_returns()["res_id"])
                    if not bon:
                        self._refuse(lambda: self._livre(suite, utilisateur, 3),
                                     message=self.TROP_LIVRE)
                    self._livre(suite, utilisateur, quantite)
                self.assertEqual(devis.order_line.qty_delivered, 2)
                self._facture_et_paie(devis)

    def test_livraison_dans_une_autre_unite(self):
        """Commandé en rouleaux, livré au mètre."""
        metre = self.env.ref("uom.product_uom_meter")
        rouleau = self.env["uom.uom"].create({
            "name": "Rouleau de 25 m", "category_id": metre.category_id.id,
            "uom_type": "bigger", "factor_inv": 25, "rounding": 1})
        cable = self._cree_article("Câble", 1000)
        cable.write({"uom_id": metre.id, "uom_po_id": metre.id})
        self.env["stock.quant"]._update_available_quantity(
            cable, self.mag1.lot_stock_id, 1000)
        devis = self._confirme(self.vendeur1, order_line=[Command.create(
            {"product_id": cable.id, "product_uom": rouleau.id, "product_uom_qty": 2})])
        bon = devis.picking_ids
        bon.move_ids.product_uom = metre
        bon.move_ids.product_uom_qty = 50
        # 55 mètres font encore 2 rouleaux, une fois arrondis.
        for trop in (55, 75):
            self._refuse(lambda: self._livre(bon, self.magasinier1, trop),
                         message=self.TROP_LIVRE)
        self._livre(bon, self.magasinier1, 50)
        self.assertEqual(devis.order_line.qty_delivered, 2)

    def test_lot_de_livraisons(self):
        juste, trop = self._confirme(self.vendeur1, 2), self._confirme(self.vendeur1, 2)
        for devis, quantite in ((juste, 2), (trop, 3)):
            for mouvement in self._comme(devis.picking_ids, self.magasinier1).move_ids:
                mouvement.write({"quantity": quantite, "picked": True})
        bons = (juste | trop).picking_ids
        for utilisateur in self.magasinier1 | self.responsable1:
            self._refuse(lambda: self._comme(bons, utilisateur).with_context(
                skip_backorder=True).button_validate(), message=self.TROP_LIVRE)
        self.assertNotIn("done", bons.mapped("state"))

    def test_article_ajoute_a_la_livraison(self):
        """Odoo l'ajouterait à la commande, livré et jamais commandé."""
        devis = self._confirme(self.vendeur1, 2)
        bon = devis.picking_ids
        ajout = {"name": "Vis", "product_id": self.vis.id, "product_uom_qty": 500,
                 "quantity": 500, "picked": True, "location_id": bon.location_id.id,
                 "location_dest_id": bon.location_dest_id.id}
        for utilisateur in self.magasinier1 | self.responsable1:
            def action():
                self._comme(bon, utilisateur).write({"move_ids": [Command.create(ajout)]})
                self._livre(bon, utilisateur, 2)
            with self.subTest(utilisateur=utilisateur.login):
                self._refuse(action, message=self.TROP_LIVRE)

    # --- La destination d'un bon ---

    def _emplacements_interdits(self):
        """Ceux qu'aucun bon du magasin ne désigne."""
        Emplacement = self.env["stock.location"]
        intersociete = self.env.ref("stock.stock_location_inter_company")
        societe = self.env["res.company"].create({"name": "Autre société"})
        return {
            "transit entre sociétés": intersociete,
            "son rayon": Emplacement.create(
                {"name": "Rayon", "usage": "transit", "location_id": intersociete.id}),
            "archivé": Emplacement.create({
                "name": "Ancien rayon", "location_id": self.mag1.lot_stock_id.id,
                "active": False}),
            "autre société": Emplacement.create(
                {"name": "Ailleurs", "usage": "customer", "company_id": societe.id}),
            "perte d'inventaire": self.article.with_company(
                self.company).property_stock_inventory,
            "fournisseurs": self.env.ref("stock.stock_location_suppliers"),
        }

    def test_destination_d_une_livraison_de_vente(self):
        """Hors de la commande, la marchandise partirait sans être due."""
        bon = self._confirme(self.vendeur1, 2).picking_ids
        mouvement, ligne = bon.move_ids, bon.move_line_ids
        self.assertTrue(ligne)
        trajet = {"location_id": bon.location_id.id, "location_dest_id": bon.location_dest_id.id}
        du_mouvement = {"name": "Vis", "product_id": self.vis.id, "product_uom_qty": 1, **trajet}
        de_la_ligne = {"picking_id": bon.id, "move_id": mouvement.id,
                       "product_id": self.article.id, "quantity": 1, **trajet}
        libre = self.env["stock.picking"].create(
            {"picking_type_id": self.mag1.out_type_id.id, **trajet,
             "move_ids": [Command.create(du_mouvement)]})
        for nom, emplacement in self._emplacements_interdits().items():
            for champ in ("location_dest_id", "location_id"):
                vals = {champ: emplacement.id}
                for utilisateur in self.magasinier1 | self.responsable1:
                    def comme(enregistrements):
                        return self._comme(enregistrements, utilisateur)

                    def par_defaut(modele, valeurs):
                        reste = {c: v for c, v in valeurs.items() if c != champ}
                        return comme(self.env[modele]).with_context(
                            **{f"default_{champ}": emplacement.id}).create(reste)

                    gestes = {
                        "bon": lambda: comme(bon).write(vals),
                        "mouvement": lambda: comme(mouvement).write(vals),
                        "ligne": lambda: comme(ligne).write(vals),
                        "mouvement par le bon": lambda: comme(bon).write(
                            {"move_ids": [Command.update(mouvement.id, vals)]}),
                        "ligne par le mouvement": lambda: comme(mouvement).write(
                            {"move_line_ids": [Command.update(ligne.id, vals)]}),
                        "mouvement ajouté par le bon": lambda: comme(bon).write(
                            {"move_ids": [Command.create({**du_mouvement, **vals})]}),
                        "mouvement créé": lambda: comme(self.env["stock.move"]).create(
                            {**du_mouvement, "picking_id": bon.id, **vals}),
                        "ligne créée": lambda: comme(self.env["stock.move.line"]).create(
                            {**de_la_ligne, **vals}),
                        "mouvement par défaut": lambda: par_defaut(
                            "stock.move", {**du_mouvement, "picking_id": bon.id}),
                        "ligne par défaut": lambda: par_defaut("stock.move.line", de_la_ligne),
                    }
                    # Une sortie sans vente peut rendre la marchandise au fournisseur.
                    if nom != "fournisseurs":
                        du_bon = {"picking_type_id": self.mag1.out_type_id.id, **trajet}
                        gestes.update({
                            "bon créé": lambda: comme(self.env["stock.picking"]).create(
                                {**du_bon, **vals}),
                            "bon par défaut": lambda: par_defaut("stock.picking", du_bon),
                            "bon copié": lambda: comme(libre).copy(vals),
                            "mouvement copié": lambda: comme(libre.move_ids).copy(vals),
                        })
                    for geste, action in gestes.items():
                        with self.subTest(emplacement=nom, champ=champ, geste=geste,
                                          utilisateur=utilisateur.login):
                            self._refuse_l_acces(action)

    def test_destinations_permises(self):
        rayon = self.env["stock.location"].create(
            {"name": "Rayon", "location_id": self.mag1.lot_stock_id.id})
        comptoir = self.env["stock.location"].create({
            "name": "Comptoir", "usage": "customer",
            "location_id": self.env.ref("stock.stock_location_customers").id})
        for utilisateur in self.magasinier1 | self.responsable1:
            bon = self._confirme(self.vendeur1, 2).picking_ids
            self._comme(bon.move_line_ids, utilisateur).write({"location_id": rayon.id})
            self._comme(bon.move_ids, utilisateur).write({"location_dest_id": comptoir.id})
            self._comme(bon, utilisateur).write({"location_id": rayon.id})
            self.assertEqual(bon.move_ids.location_dest_id, comptoir)
        # Le propriétaire n'est pas limité, et son choix n'empêche pas de préparer le bon.
        perte = self.article.with_company(self.company).property_stock_inventory
        self._comme(bon, self.patron).write({"location_dest_id": perte.id})
        self._comme(bon.move_ids, self.patron).write({"location_dest_id": perte.id})
        self._comme(bon.move_ids, self.magasinier1).write({"quantity": 1})
        self.assertEqual(bon.move_line_ids.location_dest_id, perte)

    def test_exces_par_le_transit_entre_societes(self):
        """Odoo compte comme livré ce qui part vers le transit entre sociétés."""
        intersociete = self.env.ref("stock.stock_location_inter_company")
        ajout = {"name": "Vis", "product_id": self.vis.id, "product_uom_qty": 5000,
                 "quantity": 5000, "picked": True, "location_id": self.mag1.lot_stock_id.id,
                 "location_dest_id": intersociete.id}
        for utilisateur in self.magasinier1 | self.responsable1:
            devis = self._confirme(self.vendeur1, 2)
            bon = devis.picking_ids

            def detourne():
                self._comme(bon.move_ids, utilisateur).write(
                    {"location_dest_id": intersociete.id})
                self._livre(bon, utilisateur, 30)

            def ajoute():
                self._comme(bon, utilisateur).write({"move_ids": [Command.create(ajout)]})
                self._comme(bon, utilisateur).button_validate()

            for geste, action in {"excès": detourne, "ajout": ajoute}.items():
                with self.subTest(geste=geste, utilisateur=utilisateur.login):
                    self._refuse_l_acces(action)
            self.assertEqual(devis.order_line.qty_delivered, 0)
            self.assertEqual(len(devis.order_line), 1)
            devis.action_cancel()

    def test_exces_compte_comme_odoo(self):
        """Même si le bon désigne déjà un autre emplacement de sortie, ou si une ligne
        ne suit pas son mouvement."""
        clients = self.env.ref("stock.stock_location_customers")
        intersociete = self.env.ref("stock.stock_location_inter_company")
        rayon = self.env["stock.location"].create(
            {"name": "Rayon", "location_id": self.mag1.lot_stock_id.id})
        devis = self._confirme(self.vendeur1, 2)
        mouvement = devis.picking_ids.move_ids
        mouvement.write({"location_dest_id": intersociete.id})
        mouvement.write({"quantity": 30, "picked": True})
        fait = mouvement.with_user(self.magasinier1).sudo()
        with self.env.cr.savepoint():
            mouvement._action_done()
            self.assertEqual(devis.order_line.qty_delivered, 30)
            self._refuse(fait._quinc_verifie_les_livraisons, message=self.TROP_LIVRE)
        for utilisateur in self.magasinier1 | self.responsable1:
            bon = self._confirme(self.vendeur1, 1, self.autre).picking_ids

            def separe():
                self._comme(bon.move_ids, utilisateur).write({"quantity": 30, "picked": True})
                self._comme(bon.move_ids, utilisateur).write({"location_dest_id": rayon.id})
                self._comme(bon.move_line_ids, utilisateur).write(
                    {"location_dest_id": clients.id})
                self._comme(bon, utilisateur).button_validate()

            with self.subTest(utilisateur=utilisateur.login):
                self._refuse(separe, message=self.TROP_LIVRE)

    def test_relivraison_d_un_retour_non_deduit(self):
        """Odoo ne la compte pas dans ce qui est livré."""
        def retourne(bon, utilisateur):
            self.env.invalidate_all()
            assistant = self.env["stock.return.picking"].with_user(utilisateur).with_context(
                active_id=bon.id, active_model="stock.picking").create({"picking_id": bon.id})
            assistant.product_return_moves.write({"quantity": 2, "to_refund": False})
            return self.env["stock.picking"].browse(
                assistant.action_create_returns()["res_id"])

        for utilisateur in self.magasinier1 | self.responsable1:
            with self.subTest(utilisateur=utilisateur.login):
                devis = self._confirme(self.vendeur1, 2)
                bon = devis.picking_ids
                self._livre(bon, utilisateur, 2)
                retour = retourne(bon, utilisateur)
                self._livre(retour, utilisateur, 2)
                relivraison = retourne(retour, utilisateur)
                self._refuse(lambda: self._livre(relivraison, utilisateur, 30),
                             message=self.TROP_LIVRE)
                self._livre(relivraison, utilisateur, 2)
                self.assertEqual(devis.order_line.qty_delivered, 2)

    def test_facture_liee_a_la_main(self):
        facture = self._facture(900000, self.autre)
        lien = {"invoice_lines": [Command.link(facture.invoice_line_ids.id)]}
        devis = self._confirme(self.vendeur1, 9)
        for utilisateur in self.restreints1:
            with self.subTest(utilisateur=utilisateur.login):
                self._refuse_l_acces(
                    lambda: self._comme(devis.order_line, utilisateur).write(lien))
        self._refuse_l_acces(lambda: self._comme(self.env["sale.order.line"], self.vendeur1).create(
            {"order_id": devis.id, "product_id": self.vis.id, **lien}))
        # Les totaux enregistrés, eux, ne comptent pas.
        self._comme(devis, self.vendeur1).write({"amount_total": 1, "invoice_status": "invoiced"})
        self.assertEqual(self._dette(), 900000)

    def test_commande_facturee_comptee_une_fois(self):
        devis = self._confirme(self.vendeur1, 8)
        # Une marchandise ne se facture qu'une fois livrée.
        self._livre(devis.picking_ids, self.magasinier1, 8)
        facture = devis._create_invoices()
        self.assertEqual(self._dette(), 800000)
        facture.action_post()
        self.assertEqual(self._dette(), 800000)
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=facture.ids).create(
                {"amount": 500000})._create_payments()
        self.assertEqual(self._dette(), 300000)
        self._confirme(self.vendeur1, 7)

    # --- Le plafond d'un client ---

    def test_plafond_reserve_au_proprietaire(self):
        for utilisateur in self.restreints1:
            fiche = self._comme(self.client, utilisateur)
            Clients = self._comme(self.env["res.partner"], utilisateur)
            for geste, action in {
                "écriture": lambda: fiche.write({"credit_limit": 9e9}),
                "retour au défaut": lambda: fiche.write({"use_partner_credit_limit": False}),
                "lot": lambda: (fiche | self._comme(self.autre, utilisateur)).write(
                    {"credit_limit": 1000000}),
                "création": lambda: Clients.create({"name": "x", "credit_limit": 9e9}),
                "contexte": lambda: Clients.with_context(
                    default_credit_limit=9e9).create({"name": "x"}),
                "copie": lambda: fiche.copy({"credit_limit": 9e9}),
                "contact": lambda: Clients.create({
                    "name": "x", "child_ids": [Command.create(
                        {"name": "y", "is_company": True, "credit_limit": 9e9})]}),
                "défaut de la société": lambda: self._comme(
                    self.env["ir.default"], utilisateur).set(
                        "res.partner", "credit_limit", 9e9, company_id=self.company.id),
            }.items():
                with self.subTest(utilisateur=utilisateur.login, geste=geste):
                    self._refuse_l_acces(action)
        # Une valeur par défaut personnelle, restée en base, ne sert à rien.
        self.env["ir.default"].set(
            "res.partner", "credit_limit", 9e9, user_id=self.responsable1.id)
        self._refuse_l_acces(lambda: self._comme(
            self.env["res.partner"], self.responsable1).create({"name": "x"}))
        self.assertEqual(self.sans_plafond.credit_limit, 0)
        self.assertEqual(self.client.credit_limit, 1000000)
        # Enregistrer la fiche sans changer le plafond.
        self._comme(self.client, self.responsable1).write({
            "phone": "020", "credit_limit": 1000000, "use_partner_credit_limit": True})
        self._comme(self.client, self.patron).write({"credit_limit": 2000000})
        self.assertEqual(self.client.credit_limit, 2000000)
        self.assertFalse(self._comme(self.client, self.patron).copy().credit_limit)

    def test_plafond_sur_la_fiche(self):
        for utilisateur, modifiable in ((self.responsable1, False), (self.patron, True)):
            with self.subTest(utilisateur=utilisateur.login), \
                    Form(self._comme(self.client, utilisateur)) as fiche:
                fiche.phone = "020"
                # Avant ce module, seuls les comptables les voyaient.
                self.assertEqual((fiche.quinc_dette, fiche.credit_limit), (0, 1000000))
                if modifiable:
                    fiche.credit_limit = 1200000
                else:
                    with self.assertRaises(AssertionError):
                        fiche.credit_limit = 1200000
        self.assertEqual(self.client.credit_limit, 1200000)

    def test_contact_detache_de_sa_societe(self):
        """Il garderait le plafond de la société, sans sa dette."""
        fiche = self._comme(self.env["res.partner"], self.responsable1)
        contact = fiche.create({"name": "Acheteur", "parent_id": self.client.id}).sudo()
        self.assertEqual(contact.credit_limit, 1000000)
        libre = fiche.create({"name": "Nouveau"}).sudo()
        for geste, valeurs in {
                "détaché": {"parent_id": False}, "société": {"is_company": True},
                "ailleurs": {"parent_id": self.autre.id},
                "champ calculé": {"commercial_partner_id": contact.id}}.items():
            with self.subTest(geste=geste):
                self._refuse_l_acces(
                    lambda: self._comme(contact, self.responsable1).write(valeurs))
        self._refuse_l_acces(lambda: self._comme(self.client, self.responsable1).write(
            {"parent_id": self.autre.id, "is_company": False}))
        self._refuse_l_acces(lambda: self._comme(self.autre, self.responsable1).write(
            {"child_ids": [Command.link(contact.id)]}))
        self._comme(contact, self.responsable1).write(
            {"parent_id": self.client.id, "phone": "020"})
        # Un contact sans plafond se range sous une société : il en partage le plafond.
        self._comme(libre, self.responsable1).write({"parent_id": self.client.id})
        self.assertEqual(libre.credit_limit, 1000000)
        self._confirme(self.vendeur1, 10, libre)
        self._refuse(lambda: self._confirme(self.vendeur1, 1))

    # --- La caisse ---

    def _ouvre_caisse(self):
        session = self.env["pos.session"].with_user(self.vendeur1).create(
            {"config_id": self._caisse("Caisse Magasin 1").id})
        self._comme(session, self.vendeur1).set_opening_control(0, "")
        return session.sudo()

    def _vend(self, session, reference, lignes, utilisateur=None, paye=None, **valeurs):
        """Une vente envoyée par la caisse. `lignes` : (article, quantité, valeurs)."""
        utilisateur = utilisateur or self.vendeur1
        especes = session.config_id.payment_method_ids.filtered("is_cash_count")
        total = sum(article.list_price * quantite for article, quantite, _v in lignes)
        paye = total if paye is None else paye
        self._comme(self.env["pos.order"], utilisateur).sync_from_ui([{
            "uuid": reference, "name": reference, "session_id": session.id,
            "user_id": utilisateur.id, "partner_id": self.sans_plafond.id,
            "date_order": fields.Datetime.to_string(fields.Datetime.now()),
            "state": "paid", "amount_tax": 0, "amount_total": total,
            "amount_paid": total, "amount_return": 0,
            "lines": [Command.create({
                "product_id": article.id, "qty": quantite, "price_unit": article.list_price,
                "price_subtotal": article.list_price * quantite,
                "price_subtotal_incl": article.list_price * quantite, **liens})
                for article, quantite, liens in lignes],
            "payment_ids": [Command.create(
                {"amount": paye, "payment_method_id": especes.id})] if paye else [],
            **valeurs}])
        self.env.invalidate_all()
        return self.env["pos.order"].search([("uuid", "=", reference)])

    def _du_devis(self, devis, quantite):
        return [(self.article, quantite, {
            "sale_order_origin_id": devis.id, "sale_order_line_id": devis.order_line.id})]

    def test_devis_encaisse_a_la_caisse_sans_blocage(self):
        session = self._ouvre_caisse()
        devis = self._devis(self.vendeur1, 3, self.sans_plafond)
        self._refuse(self._comme(devis, self.vendeur1).action_confirm)
        self._refuse(lambda: self._comme(devis, self.vendeur1).with_context(
            quinc_encaissement="encaissement").action_confirm())
        self._vend(session, "quinc-credit-1", self._du_devis(devis, 3))
        self.assertEqual(devis.state, "sale")
        self.assertFalse(devis.quinc_credit_valide_par)
        self.assertEqual(self._dette(self.sans_plafond), 0)

    @mute_logger("odoo.addons.point_of_sale.models.pos_order")
    def test_devis_encaisse_sans_etre_paye(self):
        """L'état « payée » vient de la caisse : seuls les paiements comptent."""
        session = self._ouvre_caisse()
        devis = self._devis(self.vendeur1, 3, self.sans_plafond)
        for paye in (0, 100000):
            for etat in ("paid", "done", "invoiced"):
                with self.subTest(paye=paye, etat=etat):
                    # Odoo garde le ticket en brouillon, ou le crédit est
                    # refusé.
                    try:
                        with self.env.cr.savepoint():
                            self._vend(session, f"quinc-impaye-{etat}{paye}",
                                       self._du_devis(devis, 3), paye=paye, state=etat)
                    except (ValidationError, AccessError):
                        pass  # Pas de paiement ni de ligne sur une vente déjà clôturée.
                    except UserError as refus:
                        self.assertIn(MESSAGE, str(refus))
                    self.env.invalidate_all()
                    self.assertEqual(devis.state, "draft")

    def _devis_paye(self, reference):
        session = self._ouvre_caisse()
        devis = self._devis(self.vendeur1, 3, self.sans_plafond)
        return devis, self._vend(session, reference, self._du_devis(devis, 3))

    def test_paiement_enregistre_par_la_caisse_seule(self):
        """Effacer le paiement d'un devis encaissé en ferait un crédit que nul n'a validé."""
        devis, vente = self._devis_paye("quinc-paiement-1")
        paiement = vente.payment_ids
        session, especes = vente.session_id, paiement.payment_method_id
        brouillon = self._vend(
            session, "quinc-brouillon", [(self.article, 1, {})], state="draft")
        autre_moyen = session.config_id.payment_method_ids - especes
        for utilisateur in self.restreints1:
            vu, Paiement = self._comme(paiement, utilisateur), self._comme(
                self.env["pos.payment"], utilisateur)
            valeurs = {"pos_order_id": brouillon.id, "payment_method_id": especes.id,
                       "amount": 5}
            gestes = {
                "écriture": lambda: vu.write({"amount": 0}),
                "moyen": lambda: vu.write({"payment_method_id": autre_moyen[:1].id}),
                "déplacé": lambda: vu.write({"pos_order_id": brouillon.id}),
                "lot": lambda: (vu | self._comme(brouillon.payment_ids, utilisateur)).write(
                    {"amount": 0}),
                "brouillon": lambda: self._comme(
                    brouillon.payment_ids, utilisateur).write({"amount": 0}),
                "suppression": vu.unlink,
                "création": lambda: Paiement.create(valeurs),
                "création négative": lambda: Paiement.create(
                    {**valeurs, "pos_order_id": vente.id, "amount": -300000}),
                "contexte": lambda: Paiement.with_context(
                    default_pos_order_id=vente.id).create(
                        {"payment_method_id": especes.id, "amount": -300000}),
                "marque imitée": lambda: vu.with_context(
                    quinc_encaissement="encaissement",
                    quinc_traitement="traitement-odoo").write({"amount": 0}),
                "copie": lambda: vu.copy({"amount": -300000}),
                "assistant": lambda: self._comme(
                    self.env["pos.make.payment"], utilisateur).with_context(
                        active_id=vente.id).create({
                            "config_id": session.config_id.id, "amount": -300000,
                            "payment_method_id": especes.id}).check(),
            }
            for commande in (
                    Command.update(paiement.id, {"amount": 0}), Command.delete(paiement.id),
                    Command.unlink(paiement.id), Command.clear(), Command.set([]),
                    Command.create({"amount": -300000, "payment_method_id": especes.id})):
                for nom, ticket in (("ticket", vente), ("brouillon", brouillon)):
                    if ticket == brouillon and commande[0] > Command.DELETE:
                        continue
                    gestes[f"{nom} {commande}"] = lambda c=commande, t=ticket: self._comme(
                        t, utilisateur).write({"payment_ids": [c]})
            for geste, action in gestes.items():
                with self.subTest(utilisateur=utilisateur.login, geste=geste):
                    self._refuse_l_acces(action)
        self.assertEqual((vente.amount_paid, sum(vente.payment_ids.mapped("amount"))),
                         (300000, 300000))
        self.assertEqual((devis.state, self._dette(self.sans_plafond)), ("sale", 0))

    def test_remboursement_hors_de_la_caisse(self):
        """Commencé depuis la liste des commandes, il ne s'y paie qu'avec le propriétaire."""
        _devis, vente = self._devis_paye("quinc-hors-caisse")
        especes = vente.payment_ids.payment_method_id

        def paie(utilisateur):
            action = self._comme(vente, utilisateur).refund()
            self._comme(self.env["pos.make.payment"], utilisateur).with_context(
                active_id=action["res_id"]).create({
                    "config_id": vente.config_id.id, "amount": -300000,
                    "payment_method_id": especes.id}).check()
            return self.env["pos.order"].browse(action["res_id"])

        # Odoo n'ouvre pas cet assistant au vendeur.
        self._refuse_l_acces(lambda: paie(self.vendeur1))
        self._refuse_l_acces(lambda: paie(self.responsable1), "s'enregistre à la caisse")
        self.assertEqual(paie(self.patron).state, "paid")

    def test_ticket_encaisse_fige(self):
        """Tout ce qui dit qu'un devis a été payé, ticket et lignes."""
        devis, vente = self._devis_paye("quinc-fige-1")
        brouillon = self._vend(
            vente.session_id, "quinc-fige-2", [(self.article, 1, {})], state="draft")
        ajout = {"product_id": self.article.id, "qty": 1, "price_unit": 100000,
                 "price_subtotal": 100000, "price_subtotal_incl": 100000}
        for utilisateur in self.restreints1:
            vu, lignes = self._comme(vente, utilisateur), self._comme(vente.lines, utilisateur)
            gestes = {
                "ligne ajoutée": lambda: lignes.create({**ajout, "order_id": vente.id}),
                "ligne ajoutée au total": lambda: vu.write(
                    {"amount_total": 400000, "lines": [Command.create(ajout)]}),
                "ligne déplacée": lambda: self._comme(
                    brouillon.lines, utilisateur).write({"order_id": vente.id}),
                "ligne copiée": lambda: lignes.copy({"order_id": vente.id}),
                "création payée": lambda: vu.create({
                    "session_id": vente.session_id.id, "company_id": self.company.id,
                    "amount_tax": 0, "amount_total": 100000, "amount_paid": 100000,
                    "amount_return": 0, "state": "paid", "lines": [Command.create(ajout)]}),
                "brouillon payé": lambda: self._comme(
                    brouillon, utilisateur).write({"state": "paid"}),
                "brouillon payé par le bouton": lambda: self._comme(
                    brouillon, utilisateur).action_pos_order_paid(),
            }
            for champs in ({"amount_paid": 0}, {"amount_total": 400000}, {"amount_return": 5},
                           {"amount_tax": 5}, {"state": "draft"}, {"state": "cancel"},
                           {"state": "done"}, {"state": "invoiced"}):
                gestes[str(champs)] = lambda c=champs: vu.write(c)
            for champs in ({"qty": 1}, {"product_id": self.vis.id}, {"price_subtotal_incl": 1},
                           {"sale_order_line_id": False}, {"order_id": brouillon.id}):
                gestes[f"ligne {champs}"] = lambda c=champs: lignes.write(c)
            for geste, action in gestes.items():
                with self.subTest(utilisateur=utilisateur.login, geste=geste):
                    with self.assertRaises(UserError), self.env.cr.savepoint():
                        action()
                        self.env.flush_all()
                    self.env.invalidate_all()
            # Le reste s'écrit encore, et la même valeur aussi.
            if utilisateur != self.magasinier1:
                vu.write({"general_note": "x", "amount_total": 300000, "state": "paid"})
                lignes.write({"customer_note": "x", "qty": 3})
        self.assertEqual((devis.state, self._dette(self.sans_plafond)), ("sale", 0))

    def test_ticket_encaisse_repris_par_un_autre_envoi(self):
        """Un envoi de la caisse ne touche que sa propre vente."""
        devis, vente = self._devis_paye("quinc-reprise-1")
        paiement, session = vente.payment_ids, vente.session_id
        for numero, commande in enumerate((
                Command.update(paiement.id, {"amount": 0}), Command.link(paiement.id),
                Command.set(paiement.ids), Command.delete(paiement.id))):
            for etat in ("paid", "draft"):
                with self.subTest(commande=commande, etat=etat):
                    try:
                        with self.env.cr.savepoint():
                            self._vend(
                                session, f"quinc-reprise-{numero}{etat}",
                                [(self.article, 1, {})], state=etat, payment_ids=[commande])
                    except (UserError, ValueError):
                        pass
                    self.env.invalidate_all()
                    self.assertEqual(
                        (paiement.pos_order_id, paiement.amount), (vente, 300000))
        self.assertEqual(self._dette(self.sans_plafond), 0)

    def test_ticket_facture_apres_coup(self):
        """Le bouton « Facture » de la caisse écrit dans un ticket encaissé."""
        for numero, utilisateur in enumerate((self.vendeur1, self.responsable1)):
            with self.subTest(utilisateur=utilisateur.login):
                _devis, vente = self._devis_paye(f"quinc-facture-{numero}")
                self._comme(vente, utilisateur).action_pos_order_invoice()
                self.assertEqual((vente.state, vente.account_move.payment_state),
                                 ("invoiced", "paid"))
                self.assertEqual(self._dette(self.sans_plafond), 0)
                vente.session_id.action_pos_session_closing_control()
                self.assertEqual(vente.session_id.state, "closed")

    def test_acompte_deduit_a_la_caisse(self):
        """L'acompte se prend avec le propriétaire, et se déduit du reste dû."""
        acompte = self._cree_article("Acompte", 0)
        acompte.write({"type": "service", "is_storable": False})
        session = self._ouvre_caisse()
        session.config_id.down_payment_product_id = acompte
        devis = self._confirme(self.vendeur1, 3)
        ligne = devis.order_line

        def montant(quantite, **liens):
            return Command.create({
                "product_id": acompte.id, "qty": quantite, "price_unit": 100000,
                "price_subtotal": 100000 * quantite, "price_subtotal_incl": 100000 * quantite,
                "sale_order_origin_id": devis.id, **liens})

        total = {"amount_total": 100000, "amount_paid": 100000, "paye": 100000}
        self._vend(session, "quinc-acompte-1", [], self.patron, lines=[montant(1)], **total)
        self.assertEqual(self._dette(), 200000)
        prise = devis.order_line.filtered("is_downpayment").filtered("product_id")
        self._vend(
            session, "quinc-acompte-2", [], self.patron, amount_total=200000,
            amount_paid=200000, paye=200000, lines=[
                Command.create({
                    "product_id": self.article.id, "qty": 3, "price_unit": 100000,
                    "price_subtotal": 300000, "price_subtotal_incl": 300000,
                    "sale_order_origin_id": devis.id, "sale_order_line_id": ligne.id}),
                montant(-1, sale_order_line_id=prise.id)])
        self.assertEqual(self._dette(), 0)

    def test_devis_encaisse_en_partie(self):
        """Le reste est à crédit : dans le plafond, ou validé d'abord."""
        session = self._ouvre_caisse()
        devis = self._devis(self.vendeur1, 3, self.sans_plafond)
        self._refuse(lambda: self._vend(
            session, "quinc-partie-1", self._du_devis(devis, 1)))
        self._comme(devis, self.responsable1).action_quinc_valider_credit()
        self.assertEqual(self._dette(self.sans_plafond), 300000)
        self._vend(session, "quinc-partie-1", self._du_devis(devis, 1))
        self.assertEqual(self._dette(self.sans_plafond), 200000)
        self._vend(session, "quinc-partie-2", self._du_devis(devis, 2))
        self.assertEqual(self._dette(self.sans_plafond), 0)

    def test_devis_encaisse_puis_rembourse(self):
        """La commande est de nouveau impayée, jusqu'à ce qu'on l'annule."""
        session = self._ouvre_caisse()
        devis = self._devis(self.vendeur1, 3, self.sans_plafond)
        vente = self._vend(session, "quinc-rendu-1", self._du_devis(devis, 3))
        self._vend(session, "quinc-rendu-2", [
            (self.article, -3, {"refunded_orderline_id": vente.lines.id})])
        self.assertEqual(self._dette(self.sans_plafond), 300000)
        self._comme(devis, self.vendeur1).with_context(
            disable_cancel_warning=True).action_cancel()
        self.assertEqual(self._dette(self.sans_plafond), 0)

    @mute_logger("odoo.addons.point_of_sale.models.pos_order")
    def test_ticket_qui_n_efface_pas_la_dette(self):
        """Ni en brouillon, ni impayé, ni pour un autre article que celui de la ligne."""
        session = self._ouvre_caisse()
        devis = self._confirme(self.vendeur1, 10)
        for numero, (article, valeurs) in enumerate((
                (self.article, {"state": "draft"}), (self.article, {"paye": 0}),
                (self.vis, {}))):
            with self.subTest(article=article.name, valeurs=valeurs):
                self._vend(session, f"quinc-ticket-{numero}", [(article, 10, {
                    "sale_order_origin_id": devis.id,
                    "sale_order_line_id": devis.order_line.id})], **valeurs)
                self.assertGreaterEqual(self._dette(), 1000000)

    def test_aucun_credit_a_la_caisse(self):
        Moyen = self.env["pos.payment.method"]
        caisses = self._caisse("Caisse Magasin 1") | self._caisse("Caisse Magasin 2")
        self.assertEqual(len(caisses), 2)
        self.assertNotIn("pay_later", caisses.payment_method_ids.mapped("type"))
        compte = {"name": "Compte client", "split_transactions": True}
        cheque = caisses.payment_method_ids.filtered(lambda m: m.name == "Chèque")
        for Moyens in (Moyen, self._comme(Moyen, self.patron)):
            for geste, action in {
                    "création": lambda: Moyens.create(compte),
                    "création sur une caisse": lambda: Moyens.create(
                        {**compte, "config_ids": [Command.link(caisses[0].id)]}),
                    "sans journal": lambda: cheque.with_env(Moyens.env).write(
                        {"journal_id": False})}.items():
                with self.subTest(su=Moyens.env.su, geste=geste):
                    self._refuse(action, ValidationError, "compte client")
        # Un ancien, d'avant cette règle.
        self.env.cr.execute(
            "INSERT INTO pos_payment_method (name, company_id, active, payment_method_type) "
            "VALUES ('{\"en_US\": \"Ancien compte\"}', %s, true, 'none') RETURNING id",
            [self.company.id])
        ancien = Moyen.browse(self.env.cr.fetchone()[0])
        self.assertEqual(ancien.type, "pay_later")
        for caisse in caisses:
            self._refuse(lambda: self._comme(caisse, self.patron).write(
                {"payment_method_ids": [Command.link(ancien.id)]}),
                ValidationError, "compte client")
            self._refuse(lambda: self._comme(ancien, self.patron).write(
                {"config_ids": [Command.link(caisse.id)]}), ValidationError, "compte client")

    # --- La mise en place et les écrans ---

    def test_mise_a_jour(self):
        spec = spec_from_file_location("quinc_post_migration_credit", file_path(
            "quincaillerie/migrations/18.0.1.4.0/post-migration.py"))
        script = module_from_spec(spec)
        spec.loader.exec_module(script)
        self.assertTrue(self.company.account_use_credit_limit)
        self.company.account_use_credit_limit = False
        defauts = self.env["ir.default"].search([("field_id.name", "=", "credit_limit")])
        self.assertEqual(len(defauts), 1)
        defauts.unlink()
        for _i in range(2):
            script._active_le_plafond_de_credit(self.env)
            self.assertTrue(self.company.account_use_credit_limit)
            defauts = self.env["ir.default"].search([("field_id.name", "=", "credit_limit")])
            self.assertEqual((len(defauts), defauts.json_value), (1, "0"))
        self.assertEqual(self.client.credit_limit, 1000000)
        # Un autre défaut choisi par le propriétaire reste.
        self.env["ir.default"].set(
            "res.partner", "credit_limit", 50000, company_id=self.company.id)
        script._active_le_plafond_de_credit(self.env)
        self.env.invalidate_all()
        self.assertEqual(self.sans_plafond.credit_limit, 50000)

    def test_ecran_du_devis(self):
        devis = self._devis(self.vendeur1, 15)
        for utilisateur, bouton in (
                (self.vendeur1, False), (self.responsable1, True), (self.patron, True)):
            with self.subTest(utilisateur=utilisateur.login):
                vu = self._comme(devis, utilisateur)
                vue = vu.get_views([(False, "form")])
                arch = vue["views"]["form"]["arch"]
                self.assertEqual("action_quinc_valider_credit" in arch, bouton)
                self.assertIn("quinc_client_dette", arch)
                lu = vu.read(["quinc_client_dette", "quinc_client_plafond",
                              "quinc_depasse_plafond"])[0]
                self.assertEqual((lu["quinc_client_dette"], lu["quinc_client_plafond"],
                                  lu["quinc_depasse_plafond"]), (0, 1000000, True))
