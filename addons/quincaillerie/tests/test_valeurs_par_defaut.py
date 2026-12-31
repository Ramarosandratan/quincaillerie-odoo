"""Les valeurs par défaut du contexte (`default_*`) viennent du navigateur : elles
n'ont pas à changer ce qu'Odoo crée lui-même en validant un document."""
from odoo import Command
from odoo.tests import tagged

from .test_inventaire import QuincInventaireCommon


@tagged("post_install", "-at_install")
class TestValeursParDefaut(QuincInventaireCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.clients = cls.env.ref("stock.stock_location_customers")
        cls.utilisateurs = (cls.magasinier1, cls.responsable1, cls.patron)

    # --- Inventaire ---

    def test_comptage_sans_ecart_ne_sort_rien(self):
        for utilisateur in self.utilisateurs:
            for chemin in ("Appliquer", "Tout appliquer"):
                with self.subTest(utilisateur=utilisateur.login, chemin=chemin):
                    avant = self._mouvements()
                    self._compte(self.quant1, 10, utilisateur)
                    if chemin == "Appliquer":
                        self._inventorie(self.quant1, utilisateur).with_context(
                            default_quantity=4).action_apply_inventory()
                    else:
                        self._comme(
                            self.env["stock.inventory.adjustment.name"], utilisateur).with_context(
                                default_quant_ids=self.quant1.ids, default_quantity=4,
                            ).create({}).action_apply()
                    self.env.invalidate_all()
                    self.assertEqual(self.quant1.quantity, 10)
                    # Odoo garde la trace du comptage : un mouvement de zéro.
                    self.assertFalse(any((self._mouvements() - avant).mapped("quantity")))

    def test_comptage_valide_donne_la_quantite_comptee(self):
        self._compte(self.quant1, 9, self.responsable1)
        self._inventorie(self.quant1, self.responsable1).with_context(
            default_quantity=50).action_apply_inventory()
        self.env.invalidate_all()
        self.assertEqual(self.quant1.quantity, 9)

    def test_comptage_perime(self):
        """L'assistant proposé quand le stock a bougé depuis le comptage."""
        for bouton, attendu in (("action_keep_difference", 13), ("action_keep_counted_quantity", 9)):
            with self.subTest(bouton=bouton):
                self.quant1.sudo().quantity = 10
                self._compte(self.quant1, 9, self.responsable1)
                self._stocke(self.mag1, 4)
                self.env.flush_all()
                self.env.invalidate_all()
                action = self._applique(self.quant1, self.responsable1)
                self.assertEqual(action["res_model"], "stock.inventory.conflict")
                assistant = self.env[action["res_model"]].with_user(self.responsable1).with_context(
                    action["context"]).create({})
                # Le navigateur appelle le bouton dans une autre requête.
                self.env.flush_all()
                self.env.invalidate_all()
                getattr(assistant.with_context(default_quantity=50), bouton)()
                self.env.invalidate_all()
                self.assertEqual(self.quant1.quantity, attendu)

    # --- Tous les traitements ---

    def _reception(self, quantite=5):
        return self._commande(
            self.fournisseur, self.mag1, [(self.article, quantite, self.unite, 1000)]).picking_ids

    def _valide(self, bon, utilisateur, contexte):
        self._comme(bon, utilisateur).with_context(**contexte).button_validate()
        self.assertEqual(bon.state, "done")

    def _fait_reception(self, utilisateur, contexte):
        self._valide(self._reception(), utilisateur, contexte)

    def _fait_reception_partielle(self, utilisateur, contexte):
        bon = self._comme(self._reception(), utilisateur)
        bon.move_ids.write({"quantity": 2, "picked": True})
        action = bon.with_context(**contexte).button_validate()
        self.env[action["res_model"]].with_user(utilisateur).with_context(
            **{**action["context"], **contexte}).create({}).process()
        self.assertEqual(bon.state, "done")

    def _fait_livraison(self, utilisateur, contexte):
        bon = self._comme(self.env["stock.picking"], utilisateur).create({
            "picking_type_id": self.mag1.out_type_id.id,
            "location_id": self.mag1.lot_stock_id.id, "location_dest_id": self.clients.id,
            "move_ids": [Command.create({
                "name": "Sortie", "product_id": self.article.id, "product_uom_qty": 2,
                "location_id": self.mag1.lot_stock_id.id,
                "location_dest_id": self.clients.id})]})
        bon.with_context(**contexte).action_confirm()
        bon.with_context(**contexte).action_assign()
        self._valide(bon, utilisateur, contexte)

    def _fait_rebut(self, utilisateur, contexte):
        rebut = self._comme(self.env["stock.scrap"], utilisateur).create({
            "product_id": self.article.id, "scrap_qty": 1,
            "location_id": self.mag1.lot_stock_id.id})
        rebut.with_context(**contexte).action_validate()
        self.assertEqual(rebut.state, "done")

    def _fait_retour(self, utilisateur, contexte):
        bon = self._reception()
        self._recoit(bon, utilisateur)
        assistant = self._comme(self.env["stock.return.picking"], utilisateur).create(
            {"picking_id": bon.id})
        assistant.product_return_moves.quantity = 2
        action = assistant.with_context(**contexte).action_create_returns()
        self._valide(self.env["stock.picking"].browse(action["res_id"]), utilisateur, contexte)

    def _fait_demande(self, utilisateur, contexte):
        demande = self._comme(self.env["quinc.transfert.demande"], utilisateur).create({
            "warehouse_dest_id": self.mag1.id, "warehouse_src_id": self.mag2.id,
            "line_ids": [Command.create({"product_id": self.article.id, "quantity": 3})]})
        demande.with_context(**contexte).action_demander()

    def _fait_reassort(self, utilisateur, contexte):
        # Le responsable seul tient les seuils.
        route = self.env["stock.route"].search([
            ("supplied_wh_id", "=", self.mag1.id), ("supplier_wh_id", "=", self.mag2.id)], limit=1)
        seuil = self._comme(self.env["stock.warehouse.orderpoint"], self.responsable1).create({
            "product_id": self.article.id, "warehouse_id": self.mag1.id,
            "location_id": self.mag1.lot_stock_id.id, "route_id": route.id,
            "product_min_qty": 0, "product_max_qty": 0, "qty_to_order": 3})
        seuil.with_context(**contexte).action_replenish()
        seuil.sudo().unlink()

    def _fait_inventaire(self, utilisateur, contexte):
        self._compte(self.quant1, self.quant1.quantity, utilisateur)
        self._inventorie(self.quant1, utilisateur).with_context(
            **contexte).action_apply_inventory()

    def _photo(self, geste, utilisateur, contexte):
        """Le stock déplacé et les mouvements créés par ce geste."""
        self.env.flush_all()
        self.env.invalidate_all()
        dernier = self.env["stock.move"].search([], order="id desc", limit=1).id or 0
        avant = self.quant1.quantity, self.quant2.quantity
        geste(utilisateur, contexte)
        self.env.flush_all()
        self.env.invalidate_all()
        mouvements = self.env["stock.move"].search([("id", ">", dernier)], order="id")
        photo = (
            self.quant1.quantity - avant[0], self.quant2.quantity - avant[1],
            [(m.product_uom_qty, m.quantity, m.state, m.price_unit, m.location_id,
              m.location_dest_id, m.picked,
              [(ligne.quantity, ligne.location_id, ligne.location_dest_id, ligne.state)
               for ligne in m.move_line_ids]) for m in mouvements])
        # Sinon Odoo y ajouterait la demande suivante.
        mouvements.filtered(lambda m: m.state not in ("done", "cancel"))._action_cancel()
        return photo

    def test_defauts_du_contexte_sans_effet_sur_une_validation(self):
        self._stocke(self.mag1, 500)
        self._stocke(self.mag2, 500)
        defauts = {
            "default_quantity": 7, "default_product_uom_qty": 7, "default_state": "done",
            "default_location_dest_id": self.env["stock.location"].search(
                [("usage", "=", "inventory"), ("company_id", "=", self.company.id)], limit=1).id,
            "default_price_unit": 9000, "default_picked": True}
        for nom in ("reception", "reception_partielle", "livraison", "rebut", "retour",
                    "demande", "reassort", "inventaire"):
            geste = getattr(self, f"_fait_{nom}")
            for utilisateur in self.utilisateurs:
                temoin = self._photo(geste, utilisateur, {})
                self.assertTrue(temoin[2], nom)
                for contexte in [{cle: v} for cle, v in defauts.items()] + [defauts]:
                    with self.subTest(geste=nom, qui=utilisateur.login, contexte=list(contexte)):
                        self.assertEqual(self._photo(geste, utilisateur, contexte), temoin)

    def test_reliquat_garde_son_origine_et_son_unite(self):
        """Odoo recopie dans le reliquat ces deux clés du contexte."""
        self._stocke(self.mag1, 500)
        self._stocke(self.mag2, 500)
        douzaine = self.env.ref("uom.product_uom_dozen")
        cles = {"source_location_id": self.env.ref("stock.stock_location_suppliers").id,
                "force_split_uom_id": douzaine.id}
        for utilisateur in self.utilisateurs:
            # Reçu ou envoyé par le magasin 1, dont c'est le magasin.
            for bon in (self._reception(),
                        self._transfert(self.mag1, self.mag2, self.article, 5, self.patron)[0]):
                origine = bon.location_id
                for cle, valeur in cles.items():
                    with self.subTest(qui=utilisateur.login, bon=bon.name, cle=cle):
                        mouvement = self._comme(bon.move_ids, utilisateur)
                        mouvement.write({"quantity": 1, "picked": True})
                        self._comme(bon, utilisateur).with_context(
                            skip_backorder=True, **{cle: valeur}).button_validate()
                        self.assertEqual(bon.state, "done")
                        reste = bon.move_ids.product_uom_qty
                        self.env.invalidate_all()
                        reliquat = bon.backorder_ids
                        self.assertEqual(len(reliquat.move_ids), 1)
                        self.assertEqual(reliquat.move_ids.location_id, origine)
                        self.assertEqual(reliquat.move_ids.product_uom, self.unite)
                        self.assertEqual(reste, 1)
                        bon = reliquat

    def test_livraison_d_une_vente(self):
        """Odoo y crée le bon en superutilisateur, avec le contexte du vendeur."""
        besoin = self.env["procurement.group"].sudo().with_user(self.vendeur1).sudo()
        groupe = besoin.create({"name": "Vente"})
        besoin.with_context(default_quantity=7, default_picked=True).run([besoin.Procurement(
            self.article, 2, self.unite, self.clients, "Vente", "Vente", self.company,
            {"warehouse_id": self.mag1, "group_id": groupe})])
        mouvement = self.env["stock.move"].search([("group_id", "=", groupe.id)])
        self.assertEqual(mouvement.product_uom_qty, 2)
        self.assertLessEqual(mouvement.quantity, 2)
        self.assertFalse(mouvement.picked)

    def test_quantite_jamais_par_defaut(self):
        """Aucun écran ne fournit une quantité par défaut."""
        for utilisateur in (self.magasinier1, self.responsable1):
            Mouvement = self._comme(self.env["stock.move"], utilisateur).with_context(
                default_quantity=7, default_picked=True, default_product_uom_qty=7)
            defauts = Mouvement.default_get(["quantity", "picked", "product_uom_qty"])
            self.assertFalse(any(defauts.values()), defauts)
            Ligne = self._comme(self.env["stock.move.line"], utilisateur).with_context(
                default_quantity=7, default_picked=True)
            self.assertFalse(any(Ligne.default_get(["quantity", "picked"]).values()))
            Rebut = self._comme(self.env["stock.scrap"], utilisateur).with_context(
                default_scrap_qty=7)
            self.assertNotEqual(Rebut.default_get(["scrap_qty"]).get("scrap_qty"), 7)
