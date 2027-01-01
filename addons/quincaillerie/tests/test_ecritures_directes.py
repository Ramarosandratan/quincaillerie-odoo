"""Ce qu'un magasinier ou un responsable pourrait écrire par un appel technique
(RPC), sans passer par les boutons d'Odoo."""
from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged

from ..models import sale_order, stock_move
from .test_transfert import QuincTransfertCommon

CHAMPS_TECHNIQUES = {
    "stock.move": {
        "state": "cancel", "move_orig_ids": [Command.clear()], "move_dest_ids": [Command.clear()],
        "origin_returned_move_id": False, "returned_move_ids": [Command.clear()],
        "purchase_line_id": False, "sale_line_id": False, "group_id": False, "rule_id": False,
        "procure_method": "make_to_order", "picking_id": False, "is_inventory": True,
        "scrapped": True, "scrap_id": False, "price_unit": 1, "propagate_cancel": False,
        "warehouse_id": False, "company_id": False, "to_refund": True, "reference": "X"},
    "stock.move.line": {
        "state": "cancel", "move_id": False, "picking_id": False, "is_inventory": True,
        "company_id": False, "product_id": False, "reference": "X"},
    "stock.picking": {
        "state": "cancel", "group_id": False, "return_id": False, "backorder_id": False,
        "is_locked": False, "date_done": False, "name": "X", "sale_id": False,
        "move_line_ids": [Command.clear()], "return_ids": [Command.clear()],
        "backorder_ids": [Command.clear()], "company_id": False},
    "stock.scrap": {
        "state": "done", "move_ids": [Command.clear()], "name": "X", "date_done": False,
        "company_id": False},
}


@tagged("post_install", "-at_install")
class TestEcrituresDirectes(QuincTransfertCommon):
    def setUp(self):
        super().setUp()
        # 5 unités sont en route vers MAG1.
        self.expedition, self.reception = self._demande()
        self._recoit(self.expedition, self.magasinier2)
        self.clients = self.env.ref("stock.stock_location_customers")
        self.fournisseurs = self.env.ref("stock.stock_location_suppliers")
        self.receveurs = (self.magasinier1, self.responsable1)
        self.donneurs = (self.magasinier2, self.responsable2)
        self.assertEqual(self._stocks(), (15, 5, 0))

    def _mouvement(self, magasin, utilisateur, source=None, destination=None, **valeurs):
        return self._comme(self.env["stock.move"], utilisateur).create({
            "name": "À la main", "product_id": self.article.id, "product_uom_qty": 5,
            "location_id": (source or magasin.lot_stock_id).id,
            "location_dest_id": (destination or self.clients).id, **valeurs})

    def _bon(self, magasin, utilisateur, source=None, destination=None, **valeurs):
        source, destination = source or magasin.lot_stock_id, destination or self.clients
        return self._comme(self.env["stock.picking"], utilisateur).create({
            "picking_type_id": magasin.out_type_id.id, "location_id": source.id,
            "location_dest_id": destination.id, "move_ids": [Command.create({
                "name": "À la main", "product_id": self.article.id, "product_uom_qty": 5,
                "location_id": source.id, "location_dest_id": destination.id, **valeurs})]})

    def _verifie_intact(self):
        self.env.invalidate_all()
        mouvement = self.reception.move_ids
        self.assertEqual((self.reception.state, mouvement.state), ("assigned", "assigned"))
        self.assertEqual(mouvement.move_orig_ids, self.expedition.move_ids)
        self.assertEqual(mouvement.location_id, self.transit)
        self.assertEqual(self._stocks(), (15, 5, 0))

    # --- Un « Retour » ne s'imite pas ---

    def test_faux_retour_d_une_reception(self):
        mouvement = self.reception.move_ids
        for utilisateur in self.receveurs:
            faux = self._mouvement(self.mag1, utilisateur)
            liens = {"move_orig_ids": [Command.link(faux.id)], "origin_returned_move_id": faux.id}
            gestes = {
                "mouvement": lambda: self._comme(mouvement, utilisateur).write(liens),
                "mouvement du bon": lambda: self._comme(self.reception, utilisateur).write(
                    {"move_ids": [Command.update(mouvement.id, liens)]}),
                "depuis l'autre bout": lambda: self._comme(faux, utilisateur).write({
                    "move_dest_ids": [Command.link(mouvement.id)],
                    "returned_move_ids": [Command.link(mouvement.id)]}),
                "création": lambda: self._mouvement(self.mag1, utilisateur, **liens),
                "création dans un bon": lambda: self._bon(self.mag1, utilisateur, **liens),
                "copie": lambda: self._comme(faux, utilisateur).copy(liens),
            }
            for geste, action in gestes.items():
                with self.subTest(geste=geste, utilisateur=utilisateur.login), \
                        self.assertRaises(AccessError):
                    action()
            for suite, action in {
                "annuler": lambda: self._comme(self.reception, utilisateur).action_cancel(),
                "détourner": lambda: self._comme(mouvement, utilisateur).write(
                    {"location_id": self.fournisseurs.id}),
            }.items():
                with self.subTest(suite=suite, utilisateur=utilisateur.login), \
                        self._refus("trans"):
                    action()
        self._verifie_intact()

    def test_faux_retour_d_une_expedition(self):
        expedition, _reception = self._demande(3)
        for utilisateur in self.donneurs:
            faux = self._mouvement(self.mag2, utilisateur)
            with self.subTest(utilisateur=utilisateur.login), self.assertRaises(AccessError):
                self._comme(expedition.move_ids, utilisateur).write({
                    "move_orig_ids": [Command.link(faux.id)], "origin_returned_move_id": faux.id})
            with self.subTest(utilisateur=utilisateur.login), self._refus("transfert entre"):
                self._comme(expedition.move_ids, utilisateur).write(
                    {"location_dest_id": self.clients.id})
        self.assertEqual(expedition.move_ids.location_dest_id, self.transit)

    def test_retour_d_un_mouvement_etranger_au_bon(self):
        """L'assistant « Retour » accepterait n'importe quel mouvement."""
        for utilisateur in self.donneurs:
            autre = self._bon(self.mag2, utilisateur)
            assistant = self._comme(self.env["stock.return.picking"], utilisateur).create({
                "picking_id": self.expedition.id,
                "product_return_moves": [Command.clear(), Command.create({
                    "product_id": self.article.id, "quantity": 2,
                    "move_id": autre.move_ids.id})]})
            with self.subTest(utilisateur=utilisateur.login), self.assertRaises(UserError):
                assistant.action_create_returns()
        self._verifie_intact()

    # --- Le contact ne change pas le trajet d'un transfert ---

    def test_contact_d_un_transfert(self):
        client = self.env["res.partner"].create({"name": "Client"})
        for utilisateur in self.receveurs:
            self._comme(self.reception, utilisateur).web_save(
                {"partner_id": client.id}, {"partner_id": {}})
            self.env.invalidate_all()
            self.assertEqual(self.reception.partner_id, client)
            self.assertEqual(
                (self.reception.location_id, self.reception.location_dest_id),
                (self.transit, self.mag1.lot_stock_id))
            self._verifie_intact()
            self.reception.partner_id = False
        attendu = 15
        for utilisateur in self.donneurs:
            expedition, _reception = self._demande(2)
            self._comme(expedition, utilisateur).web_save(
                {"partner_id": client.id}, {"partner_id": {}})
            self.env.invalidate_all()
            self.assertEqual(expedition.location_dest_id, self.transit)
            self.assertEqual(expedition.move_ids.location_dest_id, self.transit)
            self._recoit(expedition, utilisateur)
            attendu -= 2
            self.assertEqual(self._stocks(), (attendu, 20 - attendu, 0))

    def test_contact_d_une_livraison_ordinaire(self):
        """Odoo choisit encore la destination d'après le client."""
        zone = self.env["stock.location"].create({"name": "Chantiers", "usage": "customer"})
        client = self.env["res.partner"].create({
            "name": "Chantier", "property_stock_customer": zone.id})
        bon = self._bon(self.mag1, self.magasinier1)
        self._comme(bon, self.magasinier1).write({"partner_id": client.id})
        self.assertEqual(bon.location_dest_id, zone)

    # --- Rien n'entre en transit sans être attendu ---

    def test_entree_rattachee_a_un_ancien_transfert(self):
        self._recoit(self.reception, self.magasinier1)
        for utilisateur in self.donneurs:
            lien = {"move_orig_ids": [Command.link(self.expedition.move_ids.id)]}
            with self.subTest(utilisateur=utilisateur.login), self.assertRaises(AccessError):
                self._bon(self.mag2, utilisateur, destination=self.transit, **lien)
            # Même si le lien existait, personne n'attendrait la marchandise.
            bon = self._bon(self.mag2, utilisateur, destination=self.transit)
            bon.sudo().move_ids.write(lien)
            bon.action_confirm()
            with self.subTest(utilisateur=utilisateur.login), self._refus("transit"):
                self._saisit(bon, 5, utilisateur)
        self.assertEqual(self._stocks(), (15, 0, 5))

    def test_retour_superieur_a_ce_qui_a_ete_recu(self):
        self._recoit(self.reception, self.magasinier1)
        self.env["stock.quant"]._update_available_quantity(
            self.article, self.mag1.lot_stock_id, 10)
        for utilisateur in self.receveurs:
            retour = self._assistant_de_retour(self.reception, utilisateur, 8)
            with self.subTest(utilisateur=utilisateur.login), self._refus("transit"):
                self._saisit(retour, 8, utilisateur)
        self.assertEqual(self._stocks(), (15, 0, 15))

    # --- L'état ne s'écrit pas ---

    def test_etats(self):
        rebut = self._comme(self.env["stock.scrap"], self.magasinier1).create({
            "product_id": self.article.id, "scrap_qty": 1,
            "location_id": self.mag1.lot_stock_id.id})
        cibles = (self.reception, self.reception.move_ids, self.reception.move_line_ids, rebut)
        for utilisateur in self.receveurs:
            for cible in cibles:
                avant = cible.state
                for etat in ("draft", "confirmed", "cancel", "done"):
                    if cible._name == "stock.scrap" and etat not in ("draft", "done"):
                        continue
                    with self.subTest(modele=cible._name, etat=etat, utilisateur=utilisateur.login), \
                            self._refus("Seul le propriétaire"):
                        self._comme(cible, utilisateur).write({"state": etat})
                self.assertEqual(cible.state, avant)
        self._verifie_intact()

    def test_suppression_d_un_transfert(self):
        """Odoo l'interdit si le mouvement est lié, mais l'utilisateur ne voit pas
        le lien vers l'autre magasin."""
        def a_l_ecran(utilisateur):
            self.env.invalidate_all()
            with Form(self._comme(self.reception, utilisateur)) as ecran:
                ecran.move_ids_without_package.remove(0)

        mouvement = self.reception.move_ids
        for utilisateur in self.receveurs:
            gestes = {
                "mouvement": lambda: self._comme(mouvement, utilisateur).unlink(),
                "bon": lambda: self._comme(self.reception, utilisateur).unlink(),
                "ligne à l'écran": lambda: a_l_ecran(utilisateur),
                **{f"commande sur {champ}": lambda c=champ: self._comme(
                    self.reception, utilisateur).write({c: [Command.delete(mouvement.id)]})
                   for champ in ("move_ids", "move_ids_without_package")},
            }
            for geste, action in gestes.items():
                with self.subTest(geste=geste, utilisateur=utilisateur.login), \
                        self.assertRaises(UserError):
                    action()
                self.assertTrue(mouvement.exists())
                self._verifie_intact()

    def test_suppression_d_une_expedition(self):
        """Avant le départ : elle s'annule, ce qui prévient l'autre magasin."""
        expedition, reception = self._demande(3)
        with self._refus("transfert entre magasins"):
            self._comme(expedition.move_ids, self.responsable2).unlink()
        self.assertEqual(reception.move_ids.move_orig_ids, expedition.move_ids)
        self._comme(expedition, self.responsable2).unlink()
        self.assertEqual(reception.state, "cancel")

    def test_suppression_ordinaire(self):
        bon = self._bon(self.mag1, self.responsable1)
        bon.write({"move_ids": [Command.delete(bon.move_ids.id)]})
        self.assertFalse(bon.move_ids)

    def test_etats_a_la_creation(self):
        for utilisateur in self.receveurs:
            for etat in ("confirmed", "assigned", "cancel", "done"):
                gestes = {
                    "mouvement": lambda: self._mouvement(self.mag1, utilisateur, state=etat),
                    "mouvement d'un bon": lambda: self._bon(self.mag1, utilisateur, state=etat),
                    "bon": lambda: self._comme(self.env["stock.picking"], utilisateur).create(
                        {"picking_type_id": self.mag1.out_type_id.id, "state": etat}),
                    "ligne": lambda: self._comme(self.env["stock.move.line"], utilisateur).create({
                        "picking_id": self.reception.id, "move_id": self.reception.move_ids.id,
                        "product_id": self.article.id, "quantity": 1, "state": etat,
                        "location_id": self.transit.id,
                        "location_dest_id": self.mag1.lot_stock_id.id}),
                    "rebut": lambda: self._comme(self.env["stock.scrap"], utilisateur).create({
                        "product_id": self.article.id, "scrap_qty": 1, "state": etat,
                        "location_id": self.mag1.lot_stock_id.id}),
                }
                for geste, action in gestes.items():
                    with self.subTest(geste=geste, etat=etat, utilisateur=utilisateur.login), \
                            self._refus("Seul le propriétaire"):
                        action()
            # Le navigateur, lui, envoie toujours « brouillon ».
            self.assertEqual(
                self._mouvement(self.mag1, utilisateur, state="draft").state, "draft")
        self._verifie_intact()

    def test_valeurs_par_defaut_du_contexte(self):
        """Elles vaudraient une écriture ; Odoo en envoie, on les ignore donc."""
        defauts = {
            "default_state": "done", "default_is_inventory": True, "default_scrapped": True,
            "default_origin_returned_move_id": self.expedition.move_ids.id,
            "default_move_orig_ids": [Command.link(self.expedition.move_ids.id)]}
        for utilisateur in self.donneurs:
            mouvement = self.env["stock.move"].with_user(utilisateur).with_context(
                **defauts).create({
                    "name": "À la main", "product_id": self.article.id, "product_uom_qty": 1,
                    "location_id": self.mag2.lot_stock_id.id,
                    "location_dest_id": self.clients.id}).sudo()
            self.assertEqual(mouvement.state, "draft")
            self.assertFalse(mouvement.is_inventory or mouvement.scrapped)
            self.assertFalse(mouvement.origin_returned_move_id or mouvement.move_orig_ids)
        for utilisateur in self.receveurs:
            rebut = self._comme(self.env["stock.scrap"], utilisateur).with_context(
                default_state="done").create({
                    "product_id": self.article.id, "scrap_qty": 1,
                    "location_id": self.mag1.lot_stock_id.id})
            self.assertEqual(rebut.state, "draft")
        self._verifie_intact()

    def _achat_cher(self):
        """5 unités à 90 000 commandées par MAG1, pas encore reçues."""
        return self._commande(
            self.fournisseur, self.mag1, [(self.article, 5, self.unite, 90000)])

    def _defaut(self, utilisateur, modele, champ, valeur):
        """Comme si ce défaut personnel existait déjà."""
        self.env["ir.default"].set(modele, champ, valeur, user_id=utilisateur.id)

    def test_mouvements_par_defaut_du_contexte(self):
        ligne = self._achat_cher().order_line
        fournisseurs, stock = self.fournisseurs, self.mag1.lot_stock_id
        self.env["stock.quant"]._update_available_quantity(self.article, stock, 10)
        for utilisateur in self.receveurs:
            autre = self._bon(self.mag1, utilisateur)
            valeurs = {
                "picking_type_id": self.mag1.in_type_id.id,
                "location_id": fournisseurs.id, "location_dest_id": stock.id}
            mouvement = {
                "name": "Faux", "product_id": self.article.id, "product_uom_qty": 5,
                "location_id": fournisseurs.id, "location_dest_id": stock.id,
                "purchase_line_id": ligne.id}
            for champ in ("move_ids", "move_ids_without_package"):
                for commande in (Command.create(mouvement),
                                 Command.update(autre.move_ids.id, {"product_uom_qty": 9}),
                                 Command.link(autre.move_ids.id)):
                    with self.subTest(champ=champ, commande=commande[0],
                                      utilisateur=utilisateur.login):
                        bon = self._comme(self.env["stock.picking"], utilisateur).with_context(
                            **{f"default_{champ}": [commande]}).create(valeurs)
                        self.env.invalidate_all()
                        self.assertFalse(bon.sudo().move_ids.purchase_line_id)
                        self.assertEqual(autre.move_ids.picking_id, autre)
                        self.assertEqual(autre.move_ids.product_uom_qty, 5)
            autre.action_confirm()
            autre.action_assign()
            deplacee = autre.move_line_ids
            self.assertTrue(deplacee)
            for commande in (Command.update(deplacee.id, {"quantity": 1}),
                             Command.link(deplacee.id)):
                with self.subTest(champ="move_line_ids", commande=commande[0],
                                  utilisateur=utilisateur.login):
                    self._comme(self.env["stock.move"], utilisateur).with_context(
                        default_move_line_ids=[commande]).create({
                            "name": "À la main", "product_id": self.article.id,
                            "location_id": stock.id, "location_dest_id": self.clients.id})
                    self.env.invalidate_all()
                    self.assertEqual(deplacee.move_id, autre.move_ids)
                    self.assertEqual(deplacee.quantity, 5)
            autre.action_cancel()
        self.assertEqual(self.article.standard_price, 1000)

    def test_mouvement_modifie_en_creant_un_bon(self):
        """Créer un bon ne permet pas d'en modifier un autre."""
        for utilisateur in self.receveurs:
            autre = self._bon(self.mag1, utilisateur)
            for commande in (Command.update(autre.move_ids.id, {"product_uom_qty": 9}),
                             Command.delete(autre.move_ids.id)):
                with self.subTest(commande=commande[0], utilisateur=utilisateur.login), \
                        self._refus("(move_ids)"):
                    self._comme(self.env["stock.picking"], utilisateur).create({
                        "picking_type_id": self.mag1.in_type_id.id, "move_ids": [commande]})

    def test_defauts_personnels_ignores(self):
        """Tout utilisateur interne peut s'en créer."""
        achat = self._achat_cher()
        for utilisateur in self.receveurs:
            for champ, valeur in (
                    ("purchase_line_id", achat.order_line.id), ("is_inventory", True),
                    ("scrapped", True), ("state", "confirmed"), ("state", "assigned"),
                    ("state", "cancel"), ("state", "done"), ("price_unit", 90000),
                    ("origin_returned_move_id", self.reception.move_ids.id)):
                self._defaut(utilisateur, "stock.move", champ, valeur)
                with self.subTest(champ=champ, valeur=valeur, utilisateur=utilisateur.login):
                    seul = self._mouvement(self.mag1, utilisateur).sudo()
                    bon = self._bon(self.mag1, utilisateur, source=self.fournisseurs,
                                    destination=self.mag1.lot_stock_id).sudo()
                    for mouvement in seul + bon.move_ids:
                        self.assertEqual(mouvement.state, "draft")
                        self.assertFalse(
                            mouvement.purchase_line_id or mouvement.origin_returned_move_id
                            or mouvement.is_inventory or mouvement.scrapped
                            or mouvement.price_unit)
                self.env["ir.default"].search([("user_id", "=", utilisateur.id)]).unlink()
            self._defaut(utilisateur, "stock.scrap", "state", "done")
            self._defaut(utilisateur, "stock.picking", "state", "done")
            rebut = self._comme(self.env["stock.scrap"], utilisateur).create({
                "product_id": self.article.id, "scrap_qty": 1,
                "location_id": self.mag1.lot_stock_id.id})
            bon = self._comme(self.env["stock.picking"], utilisateur).create(
                {"picking_type_id": self.mag1.out_type_id.id})
            with self.subTest(geste="rebut et bon", utilisateur=utilisateur.login):
                self.assertEqual((rebut.state, bon.state), ("draft", "draft"))
        self.assertEqual(self.article.standard_price, 1000)
        self._verifie_intact()

    def test_defaut_personnel_avant_une_demande(self):
        """La demande crée les mouvements en superutilisateur, mais au nom de
        l'utilisateur : ses défauts s'y appliqueraient."""
        for utilisateur in self.receveurs:
            faux = self._mouvement(self.mag1, utilisateur)
            self._defaut(utilisateur, "stock.move", "returned_move_ids",
                         [Command.link(self.reception.move_ids.id)])
            self._defaut(utilisateur, "stock.move", "origin_returned_move_id", faux.id)
            self._defaut(utilisateur, "stock.move", "move_orig_ids", [Command.link(faux.id)])
            self._defaut(utilisateur, "stock.move", "origin", "Imposé")
            with self.subTest(utilisateur=utilisateur.login):
                expedition, reception = self._demande(1, utilisateur)
                mouvements = (expedition + reception).move_ids
                self.assertFalse(mouvements.origin_returned_move_id + mouvements.returned_move_ids)
                self.assertEqual(reception.move_ids.move_orig_ids, expedition.move_ids)
                self.assertNotIn("Imposé", mouvements.mapped("origin"))
                self.assertFalse(self.reception.move_ids.origin_returned_move_id)

    def test_defaut_personnel_refuse(self):
        """Sur aucun modèle, par aucun chemin (R-7G)."""
        for utilisateur in (self.vendeur1, *self.receveurs):
            sien = self.env["ir.default"].create({
                "field_id": self.env["ir.model.fields"]._get("res.partner", "comment").id,
                "user_id": utilisateur.id, "json_value": '"x"'})
            for modele, champ, valeur in (
                    ("res.partner", "comment", "y"), ("sale.order", "note", "X"),
                    ("pos.order", "general_note", "X"),
                    ("quinc.transfert.demande.ligne", "quantity", 2),
                    ("account.bank.statement.line", "payment_ref", "X"),
                    ("stock.move", "is_inventory", True), ("stock.scrap", "state", "done"),
                    ("stock.quant", "quantity", 99), ("stock.picking", "note", "X"),
                    ("stock.move.line", "quantity", 3),
                    ("stock.return.picking.line", "quantity", 3)):
                with self.subTest(modele=modele, utilisateur=utilisateur.login), \
                        self.assertRaises(AccessError):
                    self.env["ir.default"].with_user(utilisateur).set(
                        modele, champ, valeur, user_id=True)
            for geste, action in {
                "écriture": lambda: sien.with_user(utilisateur).write({"json_value": '"z"'}),
                "création": lambda: self.env["ir.default"].with_user(utilisateur).create({
                    "field_id": sien.field_id.id, "user_id": utilisateur.id,
                    "json_value": '"z"', "condition": "x=1"}),
                "copie": lambda: sien.with_user(utilisateur).copy({"condition": "x=1"}),
            }.items():
                with self.subTest(geste=geste, utilisateur=utilisateur.login), \
                        self.assertRaises(AccessError):
                    action()
        self.env["ir.default"].with_user(self.patron).set(
            "stock.picking", "note", "X", user_id=True)

    # --- Les autres champs techniques ---

    def test_champs_techniques_refuses(self):
        rebut = self._comme(self.env["stock.scrap"], self.magasinier1).create({
            "product_id": self.article.id, "scrap_qty": 1,
            "location_id": self.mag1.lot_stock_id.id})
        cibles = {e._name: e for e in (
            self.reception, self.reception.move_ids, self.reception.move_line_ids, rebut)}
        for modele, champs in CHAMPS_TECHNIQUES.items():
            for champ, valeur in champs.items():
                for utilisateur in self.receveurs:
                    with self.subTest(modele=modele, champ=champ, utilisateur=utilisateur.login), \
                            self._refus(f"({champ})"):
                        self._comme(cibles[modele], utilisateur).write({champ: valeur})
        self._verifie_intact()

    def test_marque_non_imitable(self):
        mouvement = self._comme(self.reception.move_ids, self.magasinier1)
        # Une première écriture, pour qu'un environnement marqué existe déjà.
        mouvement.write({"sequence": 11})
        imite = mouvement.with_context(quinc_traitement="-".join(["traitement", "odoo"]))
        with self._refus("(state)"):
            imite.write({"state": "cancel"})
        imite.write({"sequence": 12})
        # Et elle ne sort pas vers le navigateur.
        self._comme(self.reception.move_ids, self.magasinier1).write(
            {"quantity": 3, "picked": True})
        action = self._comme(self.reception, self.magasinier1).button_validate()
        self.assertEqual(action["res_model"], "stock.backorder.confirmation")
        self.assertFalse([cle for cle in action["context"] if cle.startswith("quinc_")])

    def test_aucune_marque_ne_s_imite(self):
        """Odoo réutilise l'environnement d'un contexte égal : une marque qui serait un
        texte ordinaire serait rendue à celui qui l'imite."""
        for cle, marque, texte in (
                (sale_order.CLE_FLUX_DEVIS, sale_order.MARQUE_FLUX_DEVIS, "devis"),
                (stock_move.CLE_RELIQUAT, stock_move.MARQUE_RELIQUAT, "reliquat"),
                (stock_move.CLE_VALIDATION, stock_move.MARQUE_VALIDATION, "validation"),
                (stock_move.CLE_REBUT, stock_move.MARQUE_REBUT, "rebut")):
            with self.subTest(cle=cle):
                marques = self._comme(self.env["stock.move"], self.magasinier1).with_context(
                    **{cle: marque})
                self.assertIs(marques.env.context[cle], marque)
                imite = self.env["stock.move"].with_user(self.magasinier1).with_context(
                    **{cle: "-".join(["flux", texte])})
                self.assertIsNot(imite.env.context[cle], marque)

    def test_bon_de_l_autre_magasin(self):
        autre, _attendu = self._demande(2)
        for utilisateur in self.receveurs:
            gestes = {
                "mouvement": lambda: self._mouvement(
                    self.mag1, utilisateur, picking_id=autre.id),
                "ligne": lambda: self._comme(self.env["stock.move.line"], utilisateur).create({
                    "picking_id": autre.id, "product_id": self.article.id, "quantity": 1,
                    "location_id": self.mag1.lot_stock_id.id,
                    "location_dest_id": self.clients.id}),
                "mouvement par le contexte": lambda: self._comme(
                    self.env["stock.move"], utilisateur).with_context(
                        default_picking_id=autre.id).create({
                            "name": "Faux", "product_id": self.article.id,
                            "location_id": self.mag1.lot_stock_id.id,
                            "location_dest_id": self.clients.id}),
                "ligne à travers un mouvement": lambda: self._mouvement(
                    self.mag1, utilisateur, move_line_ids=[Command.create({
                        "picking_id": autre.id, "product_id": self.article.id, "quantity": 1,
                        "location_id": self.mag1.lot_stock_id.id,
                        "location_dest_id": self.clients.id})]),
                "rebut": lambda: self._comme(self.env["stock.scrap"], utilisateur).create({
                    "product_id": self.article.id, "scrap_qty": 1, "picking_id": autre.id,
                    "location_id": self.mag1.lot_stock_id.id}),
                "mouvement d'un autre bon": lambda: self._bon(self.mag1, utilisateur).write(
                    {"move_ids": [Command.link(self.reception.move_ids.id)]}),
            }
            for geste, action in gestes.items():
                with self.subTest(geste=geste, utilisateur=utilisateur.login), \
                        self.assertRaises(AccessError):
                    action()
        self._verifie_intact()

    def test_bon_confirme(self):
        """Ni l'article ni le type d'opération ne changent plus."""
        autre = self._cree_article("Autre article")
        for utilisateur in self.receveurs:
            for cible, champ, valeur in (
                    (self.reception.move_ids, "product_id", autre.id),
                    (self.reception, "picking_type_id", self.mag1.out_type_id.id)):
                with self.subTest(champ=champ, utilisateur=utilisateur.login), \
                        self._refus(f"({champ})"):
                    self._comme(cible, utilisateur).write({champ: valeur})
        self._verifie_intact()

    # --- Les lignes suivent leur mouvement ---

    def test_ligne_d_un_transfert(self):
        expedition, _reception = self._demande(3)
        rayon = self.env["stock.location"].create(
            {"name": "Rayon", "location_id": self.mag2.lot_stock_id.id})
        autre = self._cree_article("Autre article")
        for utilisateur in self.donneurs:
            ligne = self._comme(expedition.move_line_ids, utilisateur)
            gestes = {
                "ligne": lambda: ligne.write({"location_dest_id": self.clients.id}),
                "ligne du mouvement": lambda: ligne.move_id.write({"move_line_ids": [
                    Command.update(ligne.id, {"location_dest_id": self.clients.id})]}),
                "ligne ajoutée": lambda: ligne.create({
                    "move_id": ligne.move_id.id, "picking_id": expedition.id,
                    "product_id": self.article.id, "quantity": 1,
                    "location_id": self.mag2.lot_stock_id.id,
                    "location_dest_id": self.clients.id}),
                "autre article": lambda: ligne.create({
                    "move_id": ligne.move_id.id, "picking_id": expedition.id,
                    "product_id": autre.id, "quantity": 1,
                    "location_id": self.mag2.lot_stock_id.id,
                    "location_dest_id": self.transit.id}),
            }
            for geste, action in gestes.items():
                with self.subTest(geste=geste, utilisateur=utilisateur.login), \
                        self.assertRaises(UserError):
                    action()
        # Choisir le rayon où prendre l'article reste possible.
        self._comme(expedition.move_line_ids, self.magasinier2).write({"location_id": rayon.id})
        self.assertEqual(expedition.move_line_ids.location_id, rayon)
        self.assertEqual(self._stocks(), (15, 5, 0))

    # --- Ce qui reste possible ---

    def test_bon_cree_et_complete_a_l_ecran(self):
        for utilisateur in self.donneurs:
            avant = self._stocks()[0]
            self.env.invalidate_all()
            ecran = Form(self.env["stock.picking"].with_user(utilisateur).with_context(
                default_picking_type_id=self.mag2.out_type_id.id,
                # Le bouton « Livraison » d'un devis envoie ce groupe.
                default_group_id=self.expedition.group_id.id))
            ecran.partner_id = self.fournisseur
            ecran.note = "À livrer demain"
            with ecran.move_ids_without_package.new() as mouvement:
                mouvement.product_id = self.article
                mouvement.product_uom_qty = 1
            bon = ecran.save()
            self.assertFalse(bon.sudo().group_id)
            bon.action_confirm()
            with Form(bon) as ecran:
                with ecran.move_ids_without_package.edit(0) as mouvement:
                    mouvement.quantity = 2
            bon.move_ids.picked = True
            bon.with_context(skip_backorder=True).button_validate()
            self.assertEqual(bon.state, "done")
            self.assertEqual(self._stocks()[0], avant - 2)

    def test_echange_avec_un_fournisseur(self):
        """« Retour pour échange » : le retour, puis une nouvelle réception."""
        for utilisateur in self.receveurs:
            avant = self._stocks()[2]
            achat = self._commande(
                self.fournisseur, self.mag1, [(self.article, 4, self.unite, 1000)])
            reception = self._recoit(achat.picking_ids, utilisateur)
            assistant = self._comme(self.env["stock.return.picking"], utilisateur).with_context(
                active_id=reception.id, active_model="stock.picking").create({})
            assistant.product_return_moves.quantity = 1
            retour = self.env["stock.picking"].browse(
                assistant.action_create_exchanges()["res_id"])
            echange = self.env["stock.picking"].search([("return_id", "=", retour.id)])
            self._recoit(retour, utilisateur)
            self.assertEqual(self._stocks()[2], avant + 3)
            self._recoit(echange, utilisateur)
            self.assertEqual(self._stocks()[2], avant + 4)

    def test_bon_duplique(self):
        for utilisateur in self.donneurs:
            bon = self._bon(self.mag2, utilisateur)
            copie = self._comme(bon, utilisateur).copy()
            self.assertEqual((copie.state, len(copie.move_ids)), ("draft", 1))

    def test_transfert_non_duplicable(self):
        self._recoit(self.reception, self.magasinier1)
        retour = self._assistant_de_retour(self.reception, self.magasinier1, 1)
        for utilisateurs, bon in ((self.receveurs, self.reception), (self.receveurs, retour),
                                  (self.donneurs, self.expedition)):
            for utilisateur in utilisateurs:
                for cible in (bon, bon.move_ids):
                    with self.subTest(modele=cible._name, bon=bon.name,
                                      utilisateur=utilisateur.login), \
                            self._refus("Seul le propriétaire duplique"):
                        self._comme(cible, utilisateur).copy()
        self.assertTrue(self._comme(self.reception, self.patron).copy())

    def test_livraison_de_vente_non_duplicable(self):
        """Livrée de nouveau, la copie s'ajouterait à la quantité livrée du devis."""
        client = self.env["res.partner"].create(
            {"name": "Client", "credit_limit": 10000000})
        self.env["stock.quant"]._update_available_quantity(
            self.article, self.mag1.lot_stock_id, 10)
        devis = self._comme(self.env["sale.order"], self.vendeur1).create({
            "partner_id": client.id, "warehouse_id": self.mag1.id,
            "order_line": [Command.create({
                "product_id": self.article.id, "product_uom_qty": 10})]})
        devis.action_confirm()
        livraison = devis.sudo().picking_ids
        for validee in (False, True):
            if validee:
                self._recoit(livraison, self.magasinier1)
            for utilisateur in self.receveurs:
                for cible in (livraison, livraison.move_ids):
                    with self.subTest(modele=cible._name, validee=validee,
                                      utilisateur=utilisateur.login), \
                            self._refus("une livraison de vente"):
                        self._comme(cible, utilisateur).copy()
        self.assertEqual(devis.sudo().order_line.qty_delivered, 10)
        self.assertTrue(self._comme(livraison, self.patron).copy())

    def test_bon_valide_non_rouvert(self):
        """Un mouvement ajouté par une valeur par défaut le remettrait en brouillon."""
        achat = self._commande(self.fournisseur, self.mag1, [(self.article, 2, self.unite, 1000)])
        self._recoit(achat.picking_ids, self.magasinier1)
        avant = self._stocks()
        for bon, utilisateurs in ((achat.picking_ids, self.receveurs),
                                  (self.expedition, self.donneurs)):
            bon = bon.sudo()
            trajet = {"location_id": bon.location_id.id,
                      "location_dest_id": bon.location_dest_id.id}
            mouvement = {"name": "Ajout", "product_id": self.article.id,
                         "product_uom_qty": 3, **trajet}
            ligne = {"product_id": self.article.id, "quantity": 3,
                     "company_id": self.company.id, **trajet}
            for utilisateur in utilisateurs:
                for modele, valeurs, defauts in (
                        ("stock.move", mouvement, {"picking_id": bon.id}),
                        ("stock.move.line", ligne, {"picking_id": bon.id}),
                        ("stock.move.line", ligne, {"move_id": bon.move_ids.id}),
                        ("stock.move.line", ligne,
                         {"picking_id": bon.id, "move_id": bon.move_ids.id})):
                    for source in ("contexte", "ir.default"):
                        with self.subTest(bon=bon.name, modele=modele, defauts=list(defauts),
                                          source=source, utilisateur=utilisateur.login), \
                                self._refus("Seul le propriétaire corrige"):
                            Modele = self._comme(self.env[modele], utilisateur)
                            if source == "contexte":
                                Modele = Modele.with_context(
                                    **{f"default_{c}": v for c, v in defauts.items()})
                            else:
                                for champ, valeur in defauts.items():
                                    self._defaut(utilisateur, modele, champ, valeur)
                            Modele.create(valeurs)
                self.env.invalidate_all()
                self.assertEqual((bon.state, len(bon.move_ids), len(bon.move_line_ids)),
                                 ("done", 1, 1))
        self.assertEqual(self._stocks(), avant)

    def test_mouvement_ajoute_a_un_bon_ouvert(self):
        """Même si une partie en a déjà été mise au rebut."""
        for utilisateur in self.donneurs:
            bon = self._bon(self.mag2, utilisateur)
            bon.action_confirm()
            self._comme(self.env["stock.scrap"], utilisateur).create({
                "product_id": self.article.id, "scrap_qty": 1, "picking_id": bon.id,
                "location_id": self.mag2.lot_stock_id.id}).action_validate()
            ajout = self._comme(self.env["stock.move"], utilisateur).with_context(
                default_picking_id=bon.id).create({
                    "name": "Ajout", "product_id": self.article.id, "product_uom_qty": 1,
                    "location_id": self.mag2.lot_stock_id.id,
                    "location_dest_id": self.clients.id})
            self.assertEqual(ajout.picking_id, bon)

    def test_rebut_valide_non_modifiable(self):
        self._recoit(self.reception, self.magasinier1)
        for utilisateur in self.receveurs:
            rebut = self._comme(self.env["stock.scrap"], utilisateur).create({
                "product_id": self.article.id, "scrap_qty": 1,
                "location_id": self.mag1.lot_stock_id.id})
            rebut.action_validate()
            with self.subTest(utilisateur=utilisateur.login), self.assertRaises(UserError):
                rebut.write({"scrap_qty": 50})
        self.assertEqual(self._stocks(), (15, 0, 3))

    def test_le_proprietaire_ecrit_tout(self):
        self._comme(self.reception, self.patron).write({"is_locked": False})
        mouvement = self._comme(self.reception.move_ids, self.patron)
        mouvement.write({"propagate_cancel": False, "to_refund": True})
        self.assertTrue(mouvement.to_refund)
