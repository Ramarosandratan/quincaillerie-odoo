"""Planche de codes-barres et étiquettes : ce que le magasin imprime."""
import json
import re

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import QuincCommon

PLANCHE = "quincaillerie.action_report_planche_codes"
# Valeurs reconnaissables : elles ne doivent apparaître sur aucun imprimé.
COUT = 777123
PRIX_FOURNISSEUR = 666543


def _chiffres(html):
    """Le HTML sans séparateurs de milliers, quelle que soit la langue."""
    return re.sub(r"(?<=\d)(?:[\s,.]|&nbsp;|&#160;|&#8239;)(?=\d{3})", "", html)


@tagged("post_install", "-at_install")
class TestEtiquettes(QuincCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.magasinier = cls._cree_utilisateur(
            "magasinier_etiq", "quincaillerie.group_quinc_magasinier", ["MAG1"])
        cls.vendeur = cls._cree_utilisateur(
            "vendeur_etiq", "quincaillerie.group_quinc_vendeur", ["MAG1"])
        cls.responsable = cls._cree_utilisateur(
            "responsable_etiq", "quincaillerie.group_quinc_responsable", ["MAG1"])
        visserie = cls.env.ref("quincaillerie.pos_categ_visserie")
        outillage = cls.env.ref("quincaillerie.pos_categ_outillage")
        fournisseur = cls.env["res.partner"].create({"name": "Fournisseur d'essai"})
        cls.articles = cls.env["product.template"].create([
            {"name": nom, "barcode": code, "list_price": prix, "standard_price": COUT,
             "uom_id": cls.env.ref(unite).id, "uom_po_id": cls.env.ref(unite).id,
             "pos_categ_ids": [Command.set(famille.ids)],
             "seller_ids": [Command.create(
                 {"partner_id": fournisseur.id, "price": PRIX_FOURNISSEUR})]}
            for nom, code, prix, unite, famille in (
                ("Marteau d'essai", "4006381333931", 12500,
                 "uom.product_uom_unit", outillage),
                ("Vis d'essai", "6000000000992", 3400,
                 "uom.product_uom_unit", visserie),
                ("Câble d'essai", "2990000000013", 2100,
                 "uom.product_uom_meter", cls.env["pos.category"]),
            )
        ])

    def _planche(self, utilisateur, articles, data=None):
        # Sans valeurs en cache, qui masqueraient un refus d'accès.
        self.env.flush_all()
        self.env.invalidate_all()
        html = self.env["ir.actions.report"].with_user(utilisateur)._render_qweb_html(
            PLANCHE, articles.ids, data=data)[0]
        return html.decode()

    def test_planche_rendue_par_un_magasinier(self):
        html = self._planche(self.magasinier, self.articles)
        for article in self.articles:
            self.assertIn(article.name.replace("'", "&#39;"), html)
            # Dessiné par le générateur d'Odoo, et écrit en chiffres.
            self.assertIn(f"value={article.barcode}", html)
            self.assertIn(f">{article.barcode}<", html)
        self.assertEqual(html.count("/report/barcode/?"), 3)
        # Prix de vente sans décimales, avec le symbole de la société.
        prix = re.findall(r'oe_currency_value">([^<]*)</span>\s*(?:&nbsp;)?\s*([^<\s]*)',
                          _chiffres(html))
        self.assertEqual(sorted(prix), [("12500", "Ar"), ("2100", "Ar"), ("3400", "Ar")])
        # Unité de vente.
        self.assertIn(f">{self.articles[2].uom_id.name}<", html)

    def test_planche_groupee_par_famille_de_caisse(self):
        html = self._planche(self.magasinier, self.articles)
        # Familles dans l'ordre de la caisse, les articles sans famille à la fin.
        reperes = ["Visserie et fixation", "Vis d", "Outillage", "Marteau d",
                   "Sans famille", "Câble d"]
        positions = [html.find(repere) for repere in reperes]
        self.assertNotIn(-1, positions, reperes)
        self.assertEqual(positions, sorted(positions))

    def test_planche_triee_sans_les_accents(self):
        famille = self.env.ref("quincaillerie.pos_categ_visserie")
        articles = self.env["product.template"].create([
            {"name": nom, "pos_categ_ids": [Command.set(famille.ids)]}
            for nom in ("Vis Z", "Écrou Z", "boulon Z", "écrou A", "Clou Z")])
        html = self._planche(self.magasinier, articles)
        noms = ["boulon Z", "Clou Z", "écrou A", "Écrou Z", "Vis Z"]
        positions = [html.find(nom) for nom in noms]
        self.assertNotIn(-1, positions, noms)
        self.assertEqual(positions, sorted(positions))

    def test_planche_sans_prix_d_achat(self):
        for utilisateur in (self.vendeur, self.magasinier, self.responsable):
            html = _chiffres(self._planche(utilisateur, self.articles))
            self.assertNotIn(str(COUT), html, utilisateur.name)
            self.assertNotIn(str(PRIX_FOURNISSEUR), html, utilisateur.name)

    def test_planche_ignore_les_donnees_forgees(self):
        # La route /report passe à la planche les paramètres de l'adresse.
        forge = {"familles": [{"nom": "Forgée", "rangees": []}],
                 "docs": "forge", "doc_ids": [], "doc_model": "res.users"}
        html = self._planche(self.magasinier, self.articles, data=forge)
        self.assertNotIn("Forgée", html)
        self.assertEqual(html.count("/report/barcode/?"), 3)

    def test_article_sans_code_signale(self):
        sans_code = self.env["product.template"].create({"name": "Pelle d'essai"})
        html = self._planche(self.magasinier, self.articles + sans_code)
        self.assertIn("Pelle d", html)
        self.assertEqual(html.count("sans code"), 1)
        self.assertEqual(html.count("/report/barcode/?"), 3)

    def test_planche_une_case_par_variante(self):
        taille = self.env["product.attribute"].create({
            "name": "Diamètre",
            "value_ids": [Command.create({"name": "14 mm"}), Command.create({"name": "20 mm"})],
        })
        modele = self.env["product.template"].create({
            "name": "Tube d'essai", "list_price": 5000,
            "attribute_line_ids": [Command.create({
                "attribute_id": taille.id,
                "value_ids": [Command.set(taille.value_ids.ids)]})],
        })
        petit, grand = modele.product_variant_ids
        petit.barcode, grand.barcode = "2990000000020", "2990000000037"
        html = self._planche(self.magasinier, modele)
        for attendu in ("14 mm", "20 mm", petit.barcode, grand.barcode):
            self.assertIn(attendu, html)
        self.assertNotIn("sans code", html)

    def test_action_planche_dans_le_menu_imprimer(self):
        action = self.env.ref(PLANCHE)
        self.assertEqual(action.report_type, "qweb-pdf")
        self.assertEqual(action.binding_view_types, "list")
        self.assertEqual(action.paperformat_id.format, "A4")
        for utilisateur, attendu in (
                (self.vendeur, False), (self.magasinier, True), (self.responsable, True)):
            liaisons = self.env["ir.actions.actions"].with_user(utilisateur).get_bindings(
                "product.template")
            noms = [liaison["name"] for liaison in liaisons.get("report", [])]
            self.assertEqual("Planche de codes" in noms, attendu, utilisateur.name)

    def test_etiquette_standard_par_un_magasinier(self):
        self.env.flush_all()
        self.env.invalidate_all()
        ouverture = self.articles.with_user(self.magasinier).action_open_label_layout()
        assistant = self.env["product.label.layout"].with_user(self.magasinier).with_context(
            ouverture["context"]).create({})
        action = assistant.process()
        self.assertEqual(action["type"], "ir.actions.report")
        # Comme depuis le navigateur : les données repassent par JSON.
        donnees = json.loads(json.dumps(action["data"]))
        html = _chiffres(self.env["ir.actions.report"].with_user(
            self.magasinier)._render_qweb_html(
                action["report_name"], None, data=donnees)[0].decode())
        self.assertIn("12500", html)
        self.assertNotIn(str(COUT), html)
        self.assertNotIn(str(PRIX_FOURNISSEUR), html)

    def test_bouton_generer_reserve(self):
        for modele, xmlid in (
            ("product.template", "product.product_template_only_form_view"),
            ("product.product", "product.product_normal_form_view"),
            ("product.product", "product.product_variant_easy_edit_view"),
        ):
            for utilisateur, attendu in (
                    (self.vendeur, 0), (self.magasinier, 0),
                    (self.responsable, 1), (self._proprietaire(), 1)):
                arch = self.env[modele].with_user(utilisateur).get_view(
                    self.env.ref(xmlid).id, "form")["arch"]
                self.assertEqual(
                    arch.count('name="action_quinc_generate_barcode"'), attendu,
                    f"{xmlid} {utilisateur.name}")

    def test_action_groupee_generer_reservee(self):
        for modele, xmlid in (
            ("product.template", "quincaillerie.action_quinc_barcode_template"),
            ("product.product", "quincaillerie.action_quinc_barcode_product"),
        ):
            action = self.env.ref(xmlid)
            for utilisateur, attendu in (
                    (self.vendeur, False), (self.magasinier, False), (self.responsable, True)):
                liaisons = self.env["ir.actions.actions"].with_user(utilisateur).get_bindings(
                    modele)
                ids = [liaison["id"] for liaison in liaisons.get("action", [])]
                self.assertEqual(action.id in ids, attendu, f"{xmlid} {utilisateur.name}")
            article = self.env[modele].create({"name": "Refusé"})
            with self.assertRaises(AccessError):
                action.with_user(self.magasinier).with_context(
                    active_model=modele, active_ids=article.ids, active_id=article.id).run()
            self.assertFalse(article.barcode)
