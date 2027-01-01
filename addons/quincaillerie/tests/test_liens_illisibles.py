"""Hors propriétaire, nul ne se rattache à une fiche qu'il ne lit pas : Odoo en rendrait les
montants par `onchange`, qui ne contrôle aucun droit."""
import json

from odoo import Command, api
from odoo.exceptions import AccessError
from odoo.tests import Form, tagged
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
        """`cas` : {nom: appel, qui reçoit l'utilisateur}."""
        for utilisateur in self.restreints:
            for nom, appel in cas.items():
                with self.subTest(utilisateur=utilisateur.login, cas=nom):
                    self._refuse(lambda: appel(utilisateur), message=message)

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
        }, message=None)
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
