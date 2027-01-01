"""Hors propriétaire, nul ne se rattache à une fiche qu'il ne lit pas : Odoo en rendrait les
montants par `onchange`, qui ne contrôle aucun droit."""
import json
import re
from html import unescape

from markupsafe import Markup

from odoo import Command, api
from odoo.addons.mail.tools.discuss import Store
from odoo.exceptions import AccessError
from odoo.tests import Form, tagged
from odoo.tools.misc import format_amount
from odoo.tools.safe_eval import safe_eval

from .test_facture_reglement import QuincFactureCommon

MONTANT = 777123
REFERENCE = "REF-SECRET"
LIEN_REFUSE = "Vous ne pouvez pas vous rattacher"
ECRAN_REFUSE = "Votre rôle n'ouvre pas cet écran"


@tagged("post_install", "-at_install")
class TestLiensIllisibles(QuincFactureCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.achat = cls.env["purchase.order"].with_user(cls.patron).create({
            "partner_id": cls.fournisseur.id, "partner_ref": REFERENCE,
            "picking_type_id": cls.mag2.in_type_id.id, "order_line": [Command.create({
                "product_id": cls.article.id, "product_qty": 1, "price_unit": MONTANT})]})
        cls.achat.button_confirm()
        cls.message = cls.achat.message_post(body="Rappeler").with_env(cls.env)
        cls.achat = cls.achat.with_env(cls.env)
        cls.achat_facture = cls.env["account.move"].create({
            "move_type": "in_invoice", "partner_id": cls.fournisseur.id, "ref": REFERENCE,
            "invoice_date": "2026-12-01", "invoice_line_ids": [Command.create({
                "product_id": cls.article.id, "price_unit": MONTANT,
                "purchase_line_id": cls.achat.order_line.id})]})
        cls.achat_facture.action_post()

    def _appel(self, utilisateur, modele, methode, *args, ids=(), **contexte):
        """Comme le ferait un navigateur, qui n'envoie que du JSON."""
        self.env.flush_all()
        self.env.invalidate_all()
        args, contexte = json.loads(json.dumps([args, contexte]))
        if methode not in ("create", "default_get"):
            args = [list(ids), *args]
        return api.call_kw(
            self.env[modele].with_user(utilisateur), methode, args, {"context": contexte})

    def _ecran(self, utilisateur, modele, valeurs, champs, modifies=(), **contexte):
        return self._appel(
            utilisateur, modele, "onchange", valeurs, list(modifies),
            {champ: {} for champ in (*champs, *modifies)}, **contexte)

    def _tous_refuses(self, cas, message=LIEN_REFUSE):
        """`cas` : {nom: appel, qui reçoit l'utilisateur} ; `message` : un motif."""
        for utilisateur in self.restreints:
            for nom, appel in cas.items():
                with self.subTest(utilisateur=utilisateur.login, cas=nom):
                    with self.assertRaisesRegex(AccessError, message), self.env.cr.savepoint():
                        appel(utilisateur)
                    self.env.invalidate_all()

    # --- Les quatre fuites constatées ---

    def test_prix_d_achat(self):
        ligne, autre = self.achat.order_line, self._livree(magasin=2)
        self._tous_refuses({
            f"{modele} {champ} {code}": lambda u, m=modele, i=fiche.id, c=champ, k=commande: (
                self._ecran(u, m, {}, ["order_line", c], default_order_line=k(i)))
            for modele, fiche, champs in (
                ("purchase.order", ligne, ("amount_total", "amount_untaxed", "amount_total_cc")),
                ("sale.order", autre.order_line, ("amount_total", "amount_untaxed",
                                                  "amount_invoiced")))
            for champ in champs
            for code, commande in {
                "remplacer": lambda i: [[6, 0, [i]]], "lier": lambda i: [[4, i]],
                "modifier": lambda i: [[1, i, {}]], "liste": lambda i: [i]}.items()
        }, f"{LIEN_REFUSE}|{ECRAN_REFUSE}")
        # Le propriétaire, lui, en voit le total.
        vu = self._ecran(self.patron, "purchase.order", {}, ["order_line", "amount_total"],
                         default_order_line=[[6, 0, ligne.ids]])
        self.assertEqual(vu["value"]["amount_total"], MONTANT)

    def test_montant_d_une_ligne_de_facture(self):
        vente = self._facture_livree(magasin=2).invoice_line_ids
        self._tous_refuses({
            f"{champ} {ligne.id}": lambda u, i=ligne.id, c=champ: self._ecran(
                u, "sale.order.line", {}, ["invoice_lines", c],
                default_invoice_lines=[[6, 0, [i]]])
            for ligne in (self.achat_facture.invoice_line_ids, vente)
            for champ in ("amount_invoiced", "untaxed_amount_invoiced")})

    def test_reference_du_fournisseur_par_un_message(self):
        self._tous_refuses({
            "réponse": lambda u: self._ecran(
                u, "mail.compose.message", {}, ["record_name"],
                default_parent_id=self.message.id)})
        self._tous_refuses({
            "courriel": lambda u: self._ecran(
                u, "mail.mail", {}, ["mail_message_id", "record_name"],
                default_mail_message_id=self.message.id)}, ECRAN_REFUSE)

    def test_montant_d_un_paiement(self):
        paiement = self._regle(self._facture_livree(magasin=2), 123457, self.responsable2)
        self._tous_refuses({
            champ: lambda u, c=champ: self._ecran(
                u, "payment.refund.wizard", {}, ["payment_id", c],
                default_payment_id=paiement.id)
            for champ in ("payment_amount", "refunded_amount")}, ECRAN_REFUSE)

    def test_nom_garde_dans_un_message_ou_une_activite(self):
        """Ce que le propriétaire adresse à quelqu'un se lit, sans la référence du fournisseur."""
        for utilisateur in self.restreints:
            message = self.achat.with_user(self.patron).message_post(
                body="Pour information", partner_ids=utilisateur.partner_id.ids)
            activite = self.env["mail.activity"].with_user(self.patron).create({
                "res_model_id": self.env["ir.model"]._get_id("purchase.order"),
                "res_id": self.achat.id, "user_id": utilisateur.id, "summary": "Rappeler"})
            for fiche, champ in ((message, "record_name"), (activite, "res_name")):
                with self.subTest(utilisateur=utilisateur.login, modele=fiche._name):
                    self.assertIn(REFERENCE, fiche[champ])
                    vue, = self._comme(fiche, utilisateur).read([champ, "display_name"])
                    self.assertEqual(vue[champ], self.achat.name)
                    self.assertNotIn(REFERENCE, str(vue))
            Activites = self._comme(self.env["mail.activity"], utilisateur)
            for cherche, trouvee in ((self.achat.name, activite), (REFERENCE, activite.browse())):
                self.assertEqual(Activites.search(
                    [("res_name", "ilike", cherche), ("id", "=", activite.id)]).ids, trouvee.ids)

    def test_chercher_un_message_par_son_document(self):
        for utilisateur in (*self.restreints, self.patron):
            message = self.achat.with_user(self.patron).message_post(
                body="Pour information", partner_ids=utilisateur.partner_id.ids)
            Messages = self._comme(self.env["mail.message"], utilisateur)
            proprietaire = utilisateur == self.patron
            for cherche, trouve in ((self.achat.name, True), (REFERENCE, proprietaire),
                                    ("introuvable", False)):
                with self.subTest(utilisateur=utilisateur.login, cherche=cherche):
                    trouves = Messages.search([("record_name", "ilike", cherche)])
                    self.assertEqual(message.id in trouves.ids, trouve)
                    noms = dict(Messages.name_search(cherche, limit=None))
                    self.assertEqual(message.id in noms, trouve)
            self.assertFalse(Messages.search_count([("record_name", "=", "introuvable")]))
            self.assertFalse(Messages.name_search("introuvable"))

    # --- Ce que disent les messages ---

    def _chiffres(self, donnees):
        """Tous les textes et nombres de `donnees`, sans les séparateurs de milliers.

        Chaque valeur est prise telle quelle : `str` d'une liste écrirait `\\xa0` pour l'espace
        insécable qu'Odoo met dans les montants, et le montant ne se verrait plus."""
        if isinstance(donnees, dict):
            donnees = [*donnees.keys(), *donnees.values()]
        if isinstance(donnees, (list, tuple, set)):
            return "|".join(map(self._chiffres, donnees))
        return re.sub(r"[\s.,]", "", unescape(str(donnees)))

    def test_aucun_montant_dans_les_messages(self):
        """La référence du fournisseur peut s'y lire ; un prix d'achat ou un montant de l'autre
        magasin, jamais, même dans le suivi des modifications."""
        prix, prix_facture, temoin = 654987, 888321, 432109
        self.article.list_price = 345678
        achat = self._commande(
            self.fournisseur, self.mag1, [(self.article, 3, self.unite, prix)])
        achat.partner_ref = REFERENCE
        self._recoit(achat.picking_ids, self.magasinier1)
        partenaires = self.env["res.users"].union(*self.restreints).partner_id.ids
        facture = self.env["account.move"].with_user(self.patron).create({
            "move_type": "in_invoice", "partner_id": self.fournisseur.id, "ref": REFERENCE,
            "invoice_date": "2026-12-01", "invoice_line_ids": [Command.create({
                "product_id": self.article.id, "quantity": 3, "price_unit": prix_facture})]})
        facture.action_post()
        vente = self._livree(magasin=2)
        facture2 = self._facture(vente, self.responsable2)
        paiement = self._regle(facture2, 123457, self.responsable2)
        # Le propriétaire prévient chacun, sur chaque document.
        for document in (achat, facture, vente, facture2, paiement):
            document = self._comme(document, self.patron)
            document.message_post(body="À voir", partner_ids=partenaires)
            for utilisateur in self.restreints:
                document.activity_schedule(
                    "mail.mail_activity_data_todo", user_id=utilisateur.id, summary="À voir")
        # L'acheteur change, puis le prix : Odoo garde l'ancien et le nouveau montant dans le fil.
        self.cr.flush()
        achat = self._comme(achat, self.patron)
        achat.user_id = self.responsable1
        achat.order_line.price_unit = prix + 1000
        self.cr.flush()
        montants = {prix, prix + 1000, prix_facture, temoin, 345678, 123457}
        for document in (achat, facture, vente, facture2):
            montants |= {document.amount_untaxed, document.amount_total}
        montants |= {3 * prix, facture2.amount_residual}
        montants = {str(round(montant)) for montant in montants}
        self.assertTrue(all(len(montant) >= 6 for montant in montants), montants)
        for forme in ("654 987", "654\xa0987", "654\u202f987", "654&nbsp;987", "654&#8239;987",
                      "654,987.00", "654987", Markup("<b>654\xa0987</b>"), prix, float(prix)):
            with self.subTest(forme=forme):
                self.assertIn(str(prix), self._chiffres([{"fil": [{"body": ("Prix", forme)}]}]))
        # Un montant écrit par Odoo, que le propriétaire garde pour lui. L'objet en garde
        # l'espace insécable ; le corps, en HTML, en fait `&nbsp;`.
        self.env["res.lang"]._activate_lang("fr_FR")
        ecrit = format_amount(self.env, temoin, self.env.ref("base.MGA"), lang_code="fr_FR")
        self.assertRegex(ecrit, r"432[\xa0\u202f]109")
        achat.message_post(subject=ecrit, body="À vérifier")

        def lus(utilisateur):
            messages = self._comme(self.env["mail.message"], utilisateur).search([])
            activites = self._comme(self.env["mail.activity"], utilisateur).search([])
            if utilisateur != self.patron:
                prevenus = {(d._name, d.id) for d in (achat, facture, vente, facture2, paiement)}
                self.assertLessEqual(prevenus, {(m.model, m.res_id) for m in messages})
                self.assertLessEqual(prevenus, {(a.res_model, a.res_id) for a in activites})
            textes = messages.read(["subject", "body", "record_name", "display_name"])
            textes += activites.read(["summary", "note", "res_name", "display_name"])
            # Ce que reçoit le fil de discussion, suivi des modifications compris.
            textes.append(Store(messages, for_current_user=True).get_result())
            return self._chiffres(textes)

        # Témoins : le propriétaire, lui, lit le montant de l'achat et celui qu'il a noté.
        texte = lus(self.patron)
        for montant in (round(achat.amount_untaxed), temoin):
            self.assertIn(str(montant), texte)
        for utilisateur in self.restreints:
            with self.subTest(utilisateur=utilisateur.login):
                texte = lus(utilisateur)
                self.assertEqual([m for m in montants if m in texte], [])

    # --- Toutes les façons de nommer une fiche ---

    def test_dans_les_valeurs(self):
        ligne, facturee = self.achat.order_line.id, self.achat_facture.invoice_line_ids.id
        siennes = self._vend()
        for nom, commande in {
                "remplacer": [6, 0, [facturee]], "lier": [4, facturee], "ôter": [3, facturee],
                "modifier": [1, facturee, {"quantity": 2}], "en texte": [4, str(facturee)],
                "à virgule": [4, facturee + 0.0]}.items():
            self._tous_refuses({
                nom: lambda u, c=commande: self._ecran(
                    u, "sale.order.line", {"invoice_lines": [c]}, ["amount_invoiced"],
                    ["invoice_lines"]),
                f"{nom}, par la commande": lambda u, c=commande: self._ecran(
                    u, "sale.order", {"order_line": [[0, "virtual_1", {"invoice_lines": [c]}]]},
                    ["amount_invoiced"], ["order_line"])})
        for nom, valeur in {"fiche": self.achat.id, "parent": {"id": self.achat.id},
                            "parent, en texte": {"id": str(self.achat.id)},
                            "parent neuf": {"order_line": [[4, ligne]]}}.items():
            self._tous_refuses({nom: lambda u, v=valeur: self._ecran(
                u, "stock.picking", {"purchase_id": v}, ["origin"], ["purchase_id"])})
        # Une ligne de sa propre commande, rattachée à la facture d'un autre.
        self._refuse(lambda: self._ecran(
            self.vendeur1, "sale.order", {"order_line": [
                [1, siennes.order_line.id, {"invoice_lines": [[4, facturee]]}]]},
            ["amount_invoiced"], ["order_line"]), message=LIEN_REFUSE)

    def test_par_une_reference(self):
        modele = self.env["ir.model"]._get_id("purchase.order")
        i = self.achat.id
        self._tous_refuses({
            "activité": lambda u: self._ecran(
                u, "mail.activity", {"res_model_id": modele, "res_id": i}, ["res_name"],
                ["res_id"]),
            "activité, par défaut": lambda u: self._ecran(
                u, "mail.activity", {}, ["res_model", "res_model_id", "res_id", "res_name"],
                default_res_model="purchase.order", default_res_id=i),
            "activité, à moitié par défaut": lambda u: self._ecran(
                u, "mail.activity", {"res_id": i}, ["res_name"], ["res_id"],
                default_res_model_id=modele),
            "activité, type seul": lambda u: self._ecran(
                u, "mail.activity", {"res_model_id": modele}, ["res_name"], ["res_model_id"],
                default_res_id=i),
            "pièce jointe": lambda u: self._ecran(
                u, "ir.attachment", {"res_model": "purchase.order", "res_id": i}, ["res_name"],
                ["res_id"]),
            "message": lambda u: self._ecran(
                u, "mail.compose.message", {"model": "purchase.order", "res_ids": str([i])},
                ["record_name"], ["res_ids"]),
            "programmation": lambda u: self._ecran(
                u, "mail.activity.schedule", {"res_model": "purchase.order", "res_ids": str([i])},
                ["company_id"], ["res_ids"]),
        }, "purchase.order")
        # Une activité à soi, déplacée par son numéro ou par son type.
        for utilisateur in self.restreints:
            sienne = self.env["mail.activity"].create({
                "res_model_id": self.env["ir.model"]._get_id("res.partner"),
                "res_id": self.client.id, "user_id": utilisateur.id})
            sienne = self._comme(sienne, utilisateur)
            meme_numero = self.achat.copy()
            self.env.cr.execute("UPDATE mail_activity SET res_id = %s WHERE id = %s", [
                meme_numero.id, sienne.id])
            self.env.invalidate_all()
            self._refuse(lambda: sienne.write({"res_model_id": modele}), message="purchase.order")
            self._refuse(lambda: self._appel(
                utilisateur, "mail.activity", "onchange", {"res_model_id": modele},
                ["res_model_id"], {"res_model_id": {}, "res_name": {}}, ids=sienne.ids,
                default_res_model="res.partner"), message="purchase.order")
            self.env.cr.execute(
                "UPDATE mail_activity SET res_model_id = %s, res_model = 'purchase.order' "
                "WHERE id = %s", [modele, sienne.id])
            self.env.invalidate_all()
            self._refuse(lambda: self._appel(
                utilisateur, "mail.activity", "write", {"res_id": i}, ids=sienne.ids,
                default_res_model="res.partner"), message="purchase.order")
            self._refuse(lambda: self._ecran(
                utilisateur, "res.partner", {"activity_ids": [[1, sienne.id, {"res_id": i}]]},
                [], ["activity_ids"]), message=LIEN_REFUSE)
        self.assertTrue(self.env["sms.template.preview"]._fields["resource_ref"])
        apercu = self.env["sms.template.preview"].with_user(self.vendeur1)
        for valeur in (f"purchase.order,{i}", f"purchase.order, +{i}"):
            self._refuse(lambda v=valeur: apercu.with_context(
                default_resource_ref=v).default_get(["resource_ref"]), message=LIEN_REFUSE)

    def test_par_les_autres_methodes(self):
        facturee = self.achat_facture.invoice_line_ids.id
        sienne = self._vend()
        for utilisateur in (self.vendeur1, self.responsable1):
            for nom, appel in {
                "valeurs par défaut": lambda u: self._appel(
                    u, "sale.order.line", "default_get", ["invoice_lines"],
                    default_invoice_lines=[[6, 0, [facturee]]]),
                "création": lambda u: self._appel(
                    u, "sale.order.line", "create", [{
                        "order_id": sienne.id, "product_id": self.vis.id,
                        "invoice_lines": [[4, facturee]]}]),
                "création, par défaut": lambda u: self._appel(
                    u, "sale.order.line", "create", [{
                        "order_id": sienne.id, "product_id": self.vis.id}],
                    default_invoice_lines=[[4, facturee]]),
                "écriture": lambda u: self._appel(
                    u, "sale.order.line", "write", {"invoice_lines": [[4, facturee]]},
                    ids=sienne.order_line.ids),
                "enregistrement": lambda u: self._appel(
                    u, "sale.order.line", "web_save", {"invoice_lines": [[6, 0, [facturee]]]},
                    {"amount_invoiced": {}}, ids=sienne.order_line.ids),
            }.items():
                with self.subTest(utilisateur=utilisateur.login, geste=nom):
                    self._refuse(lambda: appel(utilisateur))

    def test_par_la_fiche_active(self):
        """Un assistant prend dans le contexte la fiche d'où on l'ouvre."""
        autre, sienne = self._livree(magasin=2), self._livree()
        actives = {
            "liste": {"active_ids": autre.ids}, "seule": {"active_id": autre.id},
            "lot": {"active_id": sienne.id, "active_ids": (sienne | autre).ids}}
        modele = "sale.advance.payment.inv"
        self._tous_refuses({
            f"{geste}, {nom}": lambda u, a=appel, c=contexte: a(
                u, active_model="sale.order", **c)
            for nom, contexte in actives.items() for geste, appel in {
                "écran": lambda u, **c: self._ecran(
                    u, modele, {}, ["sale_order_ids", "currency_id"], **c),
                "défauts": lambda u, **c: self._appel(
                    u, modele, "default_get", ["sale_order_ids"], **c),
                "création": lambda u, **c: self._appel(u, modele, "create", [{}], **c),
                "enregistrement": lambda u, **c: self._appel(
                    u, modele, "web_save", {}, {"sale_order_ids": {}}, **c),
            }.items()}, f"{LIEN_REFUSE}|{ECRAN_REFUSE}")
        for utilisateur in (self.vendeur1, self.responsable1):
            self._ecran(utilisateur, modele, {}, ["sale_order_ids"],
                        active_model="sale.order", active_ids=sienne.ids)

    def test_valeurs_sans_danger(self):
        """Ni valeur vide, ni ligne neuve, ni fiche disparue ne sont des liens."""
        for valeurs in (
                {"order_line": [[0, "virtual_1", {"product_id": False}], [5, 0, 0], [6, 0, []]]},
                {"partner_id": 0}, {"partner_id": [999999999, "Disparu"]}):
            self._ecran(self.vendeur1, "sale.order", valeurs, ["amount_total"], list(valeurs))

    # --- Tous les modèles ---

    def _illisibles(self):
        """Une fiche que le vendeur du magasin 1 ne lit pas, par modèle sensible."""
        vente = self._livree(magasin=2)
        facture = self._facture(vente, self.responsable2)
        session = self._ouvre_caisse(2)
        ticket = self._vente_de_caisse(session, "quinc-liens", {self._especes(session): 100000})
        # Le stock et les prix des fournisseurs se lisent d'un magasin à l'autre, non d'une
        # société à l'autre.
        societe = self.env["res.company"].create({"name": "Autre société"})
        ailleurs = self.env["stock.location"].create({
            "name": "Ailleurs", "usage": "internal", "company_id": societe.id})
        fiches = (
            facture, facture.invoice_line_ids, self._regle(facture, 1000, self.responsable2),
            self.achat, self.achat.order_line, vente, vente.order_line, ticket,
            ticket.payment_ids, vente.picking_ids, vente.picking_ids.move_ids,
            self.env["stock.valuation.layer"].search([], limit=1),
            self.env["stock.quant"].create({
                "product_id": self.article.id, "location_id": ailleurs.id, "quantity": 1}),
            self.env["product.supplierinfo"].create({
                "partner_id": self.fournisseur.id, "company_id": societe.id,
                "product_tmpl_id": self.article.product_tmpl_id.id}))
        for fiche in fiches:
            self.assertEqual(len(fiche), 1, fiche)
            self.assertFalse(self._comme(fiche, self.vendeur1).has_access("read"), fiche)
        return {fiche._name: fiche.id for fiche in fiches}

    def test_tous_les_modeles(self):
        illisibles = self._illisibles()
        self.assertEqual(len(illisibles), 14)
        liens = [
            (modele, nom, champ) for modele, classe in sorted(self.env.registry.items())
            if not classe._abstract
            for nom, champ in sorted(classe._fields.items())
            if champ.type in ("many2one", "one2many", "many2many")
            and champ.comodel_name in illisibles]
        messages = []
        for modele, nom, champ in liens:
            fiche = illisibles[champ.comodel_name]
            defaut = fiche if champ.type == "many2one" else [Command.set([fiche])]
            with self.subTest(modele=modele, champ=nom):
                with self.assertRaises(AccessError) as refus:
                    self.env[modele].with_user(self.vendeur1).with_context(
                        **{f"default_{nom}": defaut}).onchange({}, [], {nom: {}})
                messages.append(str(refus.exception))
        # Le balayage a bien vu des écrans ouverts au vendeur, et non que des écrans fermés.
        self.assertGreater(len([m for m in messages if LIEN_REFUSE in m]), 50)

    # --- Ce que chacun fait chaque jour ---

    def test_ecrans_ordinaires(self):
        commande = self._vend()
        vu = self._ecran(
            self.vendeur1, "sale.order", {"partner_id": self.client.id, "order_line": [
                [0, "virtual_1", {"product_id": self.article.id, "product_uom_qty": 2}]]},
            ["amount_total"], ["order_line"])
        self.assertEqual(vu["value"]["amount_total"], 200000)
        vu = self._ecran(
            self.magasinier1, "stock.move", {
                "picking_id": commande.picking_ids.id, "product_id": self.vis.id}, ["product_uom"],
            ["product_id"])
        self.assertEqual(vu["value"]["product_uom"], self.vis.uom_id.id)
        facture = self._facture_livree()
        vu = self._ecran(
            self.responsable1, "quinc.reglement", {}, ["move_id", "montant"],
            default_move_id=facture.id)
        self.assertEqual(vu["value"]["montant"], 300000)
        for utilisateur, fiche in (
                (self.vendeur1, commande), (self.magasinier1, commande.picking_ids),
                (self.responsable1, commande)):
            with self.subTest(utilisateur=utilisateur.login):
                vu = self._ecran(
                    utilisateur, "mail.activity", {},
                    ["res_model", "res_model_id", "res_id", "res_name"],
                    default_res_model=fiche._name, default_res_id=fiche.id)
                self.assertEqual(vu["value"]["res_name"], fiche.name)
                # La fenêtre « Activité » de la fiche, ouverte puis remplie.
                fenetre = Form(self._comme(
                    self.env["mail.activity.schedule"], utilisateur).with_context(
                        active_model=fiche._name, active_id=fiche.id, active_ids=fiche.ids))
                fenetre.summary = f"Rappeler {utilisateur.login}"
                fenetre.save().action_schedule_activities()
                self.assertIn(
                    f"Rappeler {utilisateur.login}",
                    self._comme(fiche, utilisateur).activity_ids.mapped("summary"))
                note = self._comme(fiche, utilisateur).message_post(body="Vu")
                self.assertEqual(note.read(["record_name"])[0]["record_name"], fiche.name)

    def test_actions_depuis_sa_fiche(self):
        """Le navigateur joint la fiche ouverte à chaque action ; Odoo crée alors, en
        superutilisateur, des fiches que ce contexte suit : bons, reliquat, facture, paiement."""
        def depuis(fiche, utilisateur):
            return self._comme(fiche, utilisateur).with_context(
                active_model=fiche._name, active_id=fiche.id, active_ids=fiche.ids)

        for vendeur in (self.vendeur1, self.responsable1):
            with self.subTest(vendeur=vendeur.login):
                devis = self._comme(self.env["sale.order"], vendeur).create({
                    "partner_id": self.client.id, "order_line": [Command.create({
                        "product_id": self.article.id, "product_uom_qty": 10})]})
                depuis(devis, vendeur).action_confirm()
                commande = devis.with_env(self.env)
                bon = commande.picking_ids
                self.assertEqual(bon.move_ids.product_uom_qty, 10)
                vu = depuis(bon, self.magasinier1)
                vu.move_ids.write({"quantity": 6, "picked": True})
                action = vu.button_validate()
                self.assertEqual(action["res_model"], "stock.backorder.confirmation")
                Form(vu.env[action["res_model"]].with_context(
                    action["context"])).save().process()
                self.assertEqual((bon.state, bon.backorder_ids.move_ids.product_uom_qty),
                                 ("done", 4))
                depuis(commande, self.responsable1).action_quinc_creer_facture()
                facture = commande.invoice_ids
                self.assertEqual(facture.state, "posted")
                paiement = depuis(facture, self.responsable1).action_quinc_enregistrer_reglement(
                    1000)
                self.assertEqual(paiement.amount, 1000)

    def test_envoyer_son_devis(self):
        for utilisateur in (self.vendeur1, self.responsable1):
            with self.subTest(utilisateur=utilisateur.login):
                devis = self._comme(self._vend(), utilisateur)
                action = devis.action_quotation_send()
                fenetre = Form(self._comme(self.env[action["res_model"]], utilisateur).with_context(
                    action["context"]))
                fenetre.subject = "Votre devis"
                envoi = fenetre.save()
                envoi.template_name = "Le mien"
                envoi.create_mail_template()
                envoi.action_send_mail()
                message = devis.message_ids[0]
                self.assertEqual((message.subject, message.record_name), (
                    "Votre devis", devis.name))

    def test_nouvelle_fiche_de_chaque_menu(self):
        """Chaque menu de chaque rôle, « Nouveau », puis une saisie : Odoo renvoie alors tout ce
        qu'il a proposé."""
        for utilisateur in self.restreints:
            menus = self._comme(self.env["ir.ui.menu"], utilisateur)
            actions = menus.browse(menus._visible_menu_ids()).sudo().mapped("action")
            ouverts = set()
            for action in {a for a in actions if a and a._name == "ir.actions.act_window"}:
                modele = self._comme(self.env[action.res_model], utilisateur)
                if (modele._name in ouverts or modele._abstract or "form" not in action.view_mode
                        # Odoo refuse de créer un ticket ailleurs qu'à la caisse.
                        or modele._name == "pos.order" or not modele.has_access("create")):
                    continue
                ouverts.add(modele._name)
                with self.subTest(utilisateur=utilisateur.login, modele=modele._name):
                    contexte = safe_eval(action.context or "{}", {
                        "uid": utilisateur.id, "allowed_company_ids": self.company.ids,
                        "active_id": False, "active_ids": []})
                    formulaire = Form(modele.with_context(**contexte))
                    formulaire._perform_onchange(next(
                        nom for nom in formulaire._view["fields"]
                        if nom in formulaire._view["onchange"]))
            self.assertGreater(len(ouverts), 3, utilisateur.login)
