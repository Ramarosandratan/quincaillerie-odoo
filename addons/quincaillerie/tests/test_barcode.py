from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged

from .common import QuincCommon


@tagged("post_install", "-at_install")
class TestBarcode(QuincCommon):
    def _code_suivant(self, decalage=0):
        """Le code qu'attribuera la séquence après `decalage` autres valeurs."""
        P = self.env["product.product"]
        sequence = self.env.ref("quincaillerie.seq_quinc_barcode")
        code12 = f"200{sequence.number_next_actual + decalage:09d}"
        return code12 + P._quinc_ean13_checksum(code12)

    def test_chiffre_de_controle(self):
        P = self.env["product.product"]
        self.assertEqual(P._quinc_ean13_checksum("200000000001"), "5")
        self.assertEqual(P._quinc_ean13_checksum("400638133393"), "1")

    def test_sequence_commune_aux_societes(self):
        sequence = self.env.ref("quincaillerie.seq_quinc_barcode")
        self.assertFalse(sequence.company_id)
        self.assertEqual(sequence.code, "quinc.barcode")
        self.assertEqual(sequence.padding, 9)
        self.assertFalse(sequence.prefix)

    def test_generation(self):
        a = self.env["product.product"].create({"name": "Pointe 70"})
        a.action_quinc_generate_barcode()
        self.assertEqual(len(a.barcode), 13)
        self.assertTrue(a.barcode.startswith("200"))
        self.assertEqual(a.barcode[-1], a._quinc_ean13_checksum(a.barcode[:12]))

    def test_code_existant_conserve(self):
        # Review Focus 4
        a = self.env["product.product"].create({"name": "Marteau", "barcode": "4006381333931"})
        a.action_quinc_generate_barcode()
        self.assertEqual(a.barcode, "4006381333931")

    def test_codes_distincts(self):
        lot = self.env["product.product"].create([{"name": f"Art {i}"} for i in range(20)])
        lot.action_quinc_generate_barcode()
        self.assertEqual(len(set(lot.mapped("barcode"))), 20)

    def test_doublon_refuse(self):
        # Review Focus 4
        # Hors de la plage interne (200…), que le catalogue de démonstration occupe.
        self.env["product.product"].create({"name": "A", "barcode": "6000000000992"})
        with self.assertRaises(ValidationError):
            self.env["product.product"].create({"name": "B", "barcode": "6000000000992"})

    def test_code_deja_pris_saute(self):
        # Un code saisi à la main, même sur un article archivé, n'est pas réattribué.
        pris, pris_archive, libre = (self._code_suivant(i) for i in range(3))
        P = self.env["product.product"]
        P.create({"name": "Saisi à la main", "barcode": pris})
        P.create({"name": "Archivé", "barcode": pris_archive, "active": False})
        a = P.create({"name": "Vis"})
        a.action_quinc_generate_barcode()
        self.assertEqual(a.barcode, libre)

    def test_code_de_conditionnement_saute(self):
        pris, libre = self._code_suivant(0), self._code_suivant(1)
        P = self.env["product.product"]
        boite = P.create({"name": "Boulon"})
        self.env["product.packaging"].create(
            {"name": "Boîte", "product_id": boite.id, "qty": 100, "barcode": pris})
        boite.action_quinc_generate_barcode()
        self.assertEqual(boite.barcode, libre)

    def test_recherche_par_code_barres(self):
        a = self.env["product.product"].create({"name": "Scie"})
        a.action_quinc_generate_barcode()
        self.assertEqual(self.env["product.product"].search([("barcode", "=", a.barcode)]), a)

    def test_generation_depuis_la_fiche_modele(self):
        modele = self.env["product.template"].create({"name": "Truelle"})
        modele.action_quinc_generate_barcode()
        self.assertEqual(len(modele.barcode), 13)
        self.assertEqual(modele.barcode, modele.product_variant_id.barcode)

    def test_generation_par_un_responsable(self):
        # Sans droits d'administration : le droit de modifier l'article suffit.
        responsable = self._cree_utilisateur(
            "responsable_cb", "quincaillerie.group_quinc_responsable", ["MAG1"])
        a = self.env["product.product"].create({"name": "Pelle"})
        modele = self.env["product.template"].create({"name": "Pioche"})
        a.with_user(responsable).action_quinc_generate_barcode()
        modele.with_user(responsable).action_quinc_generate_barcode()
        self.assertEqual(len(a.barcode), 13)
        self.assertEqual(len(modele.barcode), 13)

    def test_generation_refusee_sans_droit_de_modification(self):
        vendeur = self._cree_utilisateur(
            "vendeur_cb", "quincaillerie.group_quinc_vendeur", ["MAG1"])
        a = self.env["product.product"].create({"name": "Râteau"})
        avant = self._code_suivant()
        with self.assertRaises(AccessError):
            a.with_user(vendeur).action_quinc_generate_barcode()
        self.assertFalse(a.barcode)
        # Aucun numéro n'est consommé par un refus.
        self.assertEqual(self._code_suivant(), avant)

    def test_action_groupee_des_listes(self):
        responsable = self._cree_utilisateur(
            "responsable_lot", "quincaillerie.group_quinc_responsable", ["MAG1"])
        for modele, xmlid in (
            ("product.template", "quincaillerie.action_quinc_barcode_template"),
            ("product.product", "quincaillerie.action_quinc_barcode_product"),
        ):
            articles = self.env[modele].create([{"name": "Lot 1"}, {"name": "Lot 2"}])
            action = self.env.ref(xmlid)
            self.assertEqual(action.binding_model_id.model, modele)
            action.with_user(responsable).with_context(
                active_model=modele, active_ids=articles.ids, active_id=articles[0].id).run()
            self.assertTrue(all(articles.mapped("barcode")), modele)

    def test_bouton_sur_les_fiches(self):
        for modele, xmlid in (
            ("product.template", "product.product_template_only_form_view"),
            ("product.product", "product.product_normal_form_view"),
            ("product.product", "product.product_variant_easy_edit_view"),
        ):
            arch = self.env[modele].get_view(self.env.ref(xmlid).id, "form")["arch"]
            self.assertEqual(arch.count('name="action_quinc_generate_barcode"'), 1, xmlid)
            # Dans le bandeau existant : un second bandeau s'afficherait à part.
            self.assertEqual(arch.count("<header"), 1, xmlid)
