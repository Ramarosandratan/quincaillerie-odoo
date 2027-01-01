"""Le nom d'une fiche liée se lit sans droit sur elle : hors propriétaire, celui d'un document
n'en dit que le numéro, quoi que demande le contexte."""
from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .test_facture_reglement import QuincFactureCommon

MONTANT = 777123
REFERENCE = "REF-FOURNISSEUR"

# Tout ce qui allonge un nom dans Odoo, selon le contexte.
CLES = {
    "name_as_amount_total": True, "input_full_display_name": True, "show_total_amount": True,
    "sale_show_partner_name": True, "show_address": True, "show_email": True, "show_vat": True,
    "display_account_trust": True, "hierarchical_naming": True}


@tagged("post_install", "-at_install")
class TestNomsAffiches(QuincFactureCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.achat = cls.env["purchase.order"].with_user(cls.patron).create({
            "partner_id": cls.fournisseur.id, "partner_ref": REFERENCE,
            "picking_type_id": cls.mag2.in_type_id.id,
            "order_line": [Command.create({
                "product_id": cls.article.id, "product_qty": 1, "price_unit": MONTANT,
                "name": f"Boulon {REFERENCE}"})]})
        cls.achat.button_confirm()
        cls.achat = cls.achat.with_env(cls.env)
        cls.achat_facture = cls.env["account.move"].with_user(cls.patron).create({
            "move_type": "in_invoice", "partner_id": cls.fournisseur.id, "ref": REFERENCE,
            "invoice_date": fields.Date.today(), "invoice_line_ids": [
                Command.create({"name": f"Boulon {REFERENCE}", "price_unit": MONTANT})]})
        cls.achat_facture.action_post()
        cls.achat_facture = cls.achat_facture.with_env(cls.env)

    def _nom_lie(self, utilisateur, fiche):
        """Le nom qu'Odoo donne d'une fiche liée : lu en superutilisateur, pour l'utilisateur."""
        return self._comme(fiche, utilisateur).sudo().with_context(**CLES).display_name

    def _ecran(self, utilisateur, modele, champ, fiche):
        return self._comme(self.env[modele], utilisateur).with_context(
            **CLES, **{f"default_{champ}": fiche.id}).onchange(
                {}, [], {champ: {"fields": {"display_name": {}}}})

    def _nom_par_activite(self, utilisateur, fiche):
        """Une activité donne le nom de n'importe quelle fiche, de n'importe quel modèle."""
        modele = self.env["ir.model"]._get_id(fiche._name)
        return self._comme(self.env["mail.activity"], utilisateur).with_context(**CLES).onchange(
            {"res_model_id": modele, "res_id": fiche.id}, ["res_id"], {"res_name": {}}
        )["value"]["res_name"]

    def _verifie(self, fiche, attendu, modele=None, champ=None, secrets=()):
        """Pour les trois rôles, le nom réduit, et aucun écran où se rattacher à cette fiche
        qu'ils ne lisent pas ; pour le propriétaire, le nom d'Odoo, avec ses secrets."""
        for utilisateur in self.restreints:
            with self.subTest(fiche=fiche._name, utilisateur=utilisateur.login):
                self.assertEqual(self._nom_lie(utilisateur, fiche), attendu)
                self._refuse(lambda: self._nom_par_activite(utilisateur, fiche))
                if champ:
                    self._refuse(lambda: self._ecran(utilisateur, modele, champ, fiche))
        with self.subTest(fiche=fiche._name, utilisateur="propriétaire"):
            nom = self._nom_par_activite(self.patron, fiche).replace("\u202f", "").replace(
                "\xa0", "").replace(" ", "").replace(",", "").replace(".", "")
            for secret in secrets:
                self.assertIn(str(secret).replace(" ", ""), nom)

    def test_factures(self):
        vente = self._facture_livree(magasin=2)
        for facture, montant in ((self.achat_facture, MONTANT), (vente, 300000)):
            for modele, champ in (("quinc.reglement", "move_id"), ("pos.order", "account_move")):
                self._verifie(facture, facture.name, modele, champ, [montant])
        self._verifie(
            self.achat_facture.invoice_line_ids, self.achat_facture.name,
            "account.analytic.line", "move_line_id", [REFERENCE])
        plan = self.env["account.analytic.plan"].create({"name": "Essai"})
        analytique = self.env["account.analytic.line"].create({
            "name": f"Boulon {REFERENCE}",
            "account_id": self.env["account.analytic.account"].create(
                {"name": "Essai", "plan_id": plan.id}).id,
            "move_line_id": self.achat_facture.invoice_line_ids.id})
        self._verifie(analytique, self.achat_facture.name, secrets=[REFERENCE])
        # Un brouillon n'a pas encore de numéro.
        self._verifie(
            self._manuelle(ref=REFERENCE), "Facture brouillon", "quinc.reglement", "move_id",
            [1000])

    def test_achats(self):
        ligne, bon = self.achat.order_line, self.achat.picking_ids
        self._verifie(
            self.achat, self.achat.name, "bill.to.po.wizard", "purchase_order_id",
            [REFERENCE, MONTANT])
        self._verifie(
            ligne, self.achat.name, "purchase.bill.line.match", "pol_id", [REFERENCE])
        self._verifie(
            bon.move_ids, bon.name, "stock.return.picking.line", "move_id", [self.achat.name])
        self.env.flush_all()
        Union = self.env["purchase.bill.union"]
        facture = Union.search([("vendor_bill_id", "=", self.achat_facture.id)])
        self._verifie(facture, self.achat_facture.name, secrets=[REFERENCE, MONTANT])
        Lignes = self.env["purchase.bill.line.match"]
        self._verifie(Lignes.search([("pol_id", "=", ligne.id)]), self.achat.name)
        self._verifie(Lignes.search(
            [("aml_id", "=", self.achat_facture.invoice_line_ids.id)]), self.achat_facture.name)

    def test_ventes(self):
        commande = self._livree(magasin=2)
        bon = commande.picking_ids
        self._verifie(commande, commande.name, "pos.order.line", "sale_order_origin_id",
                      [self.client.name])
        self._verifie(commande.order_line, commande.name, "pos.order.line", "sale_order_line_id",
                      [self.article.name])
        option = self.env["sale.order.option"].create({
            "order_id": commande.id, "product_id": self.vis.id, "name": "Option remisée",
            "quantity": 1, "uom_id": self.vis.uom_id.id})
        self._verifie(option, commande.name, secrets=["Option remisée"])
        self._verifie(bon.move_ids, bon.name, "stock.return.picking.line", "move_id",
                      [commande.name])
        self._verifie(bon.move_line_ids, bon.name, secrets=[self.article.name])
        # Un écart d'inventaire n'a pas de bon.
        self._compte(self.quant2, 8, self.responsable2)
        self._applique(self.quant2, self.responsable2)
        self._verifie(self._mouvements(), "Mouvement de stock")

    def test_caisse(self):
        session = self._ouvre_caisse(2)
        ticket = self._vente_de_caisse(
            session, "quinc-noms", {self._especes(session): 300000})
        self._verifie(ticket.lines, ticket.name, "pos.order.line", "refunded_orderline_id",
                      [self.article.name])
        self._verifie(ticket.payment_ids, ticket.name, secrets=[300000])

    def test_message_du_proprietaire(self):
        """Odoo garde dans le message le nom complet du document, tel que le voyait l'auteur."""
        message = self.achat.with_user(self.patron).message_post(body="Rappeler").with_env(
            self.env)
        self.assertIn(REFERENCE, message.record_name)
        self._verifie(message, self.achat.name, "mail.compose.message", "parent_id", [REFERENCE])

    def test_noms_laisses_tels_quels(self):
        """Ce que le contexte ajoute au nom d'un article ou d'un contact, les trois rôles le
        lisent déjà sur la fiche : le code du fournisseur, l'adresse, le compte bancaire."""
        prix = self.env["product.supplierinfo"].create({
            "partner_id": self.fournisseur.id, "product_tmpl_id": self.article.product_tmpl_id.id,
            "product_code": REFERENCE, "price": MONTANT})
        compte = self.env["res.partner.bank"].create(
            {"acc_number": "ESSAI-1", "partner_id": self.fournisseur.id})
        for utilisateur in self.restreints:
            with self.subTest(utilisateur=utilisateur.login):
                vu = self._comme(prix, utilisateur)
                self.assertEqual(vu.product_code, REFERENCE)
                self.assertEqual(vu.partner_id.display_name, vu.display_name)
                self.assertEqual(self._comme(compte, utilisateur).acc_number, "ESSAI-1")
                self.assertNotIn(str(MONTANT), vu.product_id.with_context(
                    **CLES, partner_id=self.fournisseur.id).display_name or "")
                with self.assertRaises(AccessError):
                    self._comme(prix, utilisateur).read(["price"])
