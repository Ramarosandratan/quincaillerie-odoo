from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .ecriture_directe import (
    copie_directement, cree_directement, defauts_saisis, ecrit_directement, ecriture_directe,
    traitement_d_odoo)
from .sale_order import CLE_FLUX_DEVIS, MARQUE_FLUX_DEVIS
from .stock_location import GROUPE_MAGASINIER, GROUPE_VENDEUR


class StockPicking(models.Model):
    _inherit = "stock.picking"

    quinc_autre_magasin = fields.Char(
        string="Autre magasin", compute="_compute_quinc_autre_magasin")
    # Une colonne de liste n'affiche qu'un champ : celui-ci tient lieu de contact.
    quinc_contact = fields.Char(string="Contact", compute="_compute_quinc_contact")

    quinc_livraison_client = fields.Boolean(
        string="Livraison à un client", compute="_compute_quinc_livraison_client",
        compute_sudo=True)
    quinc_recu_par = fields.Char(
        string="Reçu par", copy=False, tracking=True,
        help="La personne qui a reçu la marchandise, comme sur le bon de livraison signé.")
    quinc_recu_le = fields.Date(string="Reçu le", copy=False, tracking=True)

    @api.depends("picking_type_id.code", "location_dest_id.usage")
    def _compute_quinc_livraison_client(self):
        for transfert in self:
            transfert.quinc_livraison_client = (
                transfert.picking_type_id.code == "outgoing"
                and transfert.location_dest_id.usage == "customer")

    @api.constrains("quinc_recu_par", "quinc_recu_le")
    def _check_quinc_recu(self):
        for transfert in self:
            if (transfert.quinc_recu_par or transfert.quinc_recu_le) and (
                    not transfert.quinc_livraison_client):
                raise ValidationError(self.env._(
                    "« %s » : on ne note qui a reçu la marchandise que sur une livraison à un "
                    "client.", transfert.name))

    def _quinc_lignes_du_bon(self):
        """Par article et par unité, ce que remet cette livraison et ce qu'il restait à livrer
        après elle : ses reliquats, même livrés depuis, pour qu'un bon réimprimé dise la même
        chose. Avant la validation, ce qui est préparé."""
        self.ensure_one()

        def utiles(bons):
            return bons.move_ids.filtered(lambda m: m.state != "cancel" and not m.scrapped)

        suites = a_suivre = self.backorder_ids
        while a_suivre:
            a_suivre = a_suivre.backorder_ids - suites
            suites |= a_suivre
        lignes = {}

        def ajoute(mouvement, livre, reste):
            ligne = lignes.setdefault((mouvement.product_id, mouvement.product_uom), {
                "article": mouvement.product_id, "unite": mouvement.product_uom,
                "livre": 0, "reste": 0})
            ligne["livre"] += livre
            ligne["reste"] += reste

        mouvements = utiles(self)
        # Comme à la validation : dès qu'un article est marqué prêt, les autres ne partent pas.
        partent = mouvements.filtered("picked") or mouvements
        for mouvement in mouvements:
            livre = mouvement.quantity if mouvement in partent else 0
            ajoute(mouvement, livre, 0 if self.state == "done" else max(
                0, mouvement.product_uom_qty - livre))
        for mouvement in utiles(suites):
            ajoute(mouvement, 0, mouvement.product_uom_qty)
        return list(lignes.values())

    @api.depends("quinc_autre_magasin", "partner_id.display_name")
    def _compute_quinc_contact(self):
        for transfert in self:
            transfert.quinc_contact = (
                transfert.quinc_autre_magasin or transfert.partner_id.display_name)

    @api.depends("group_id", "location_id", "location_dest_id", "picking_type_id")
    def _compute_quinc_autre_magasin(self):
        for transfert in self:
            # Le bon enregistré : un brouillon envoyé par l'écran ne désigne rien.
            transfert.quinc_autre_magasin = transfert._origin._quinc_nom_autre_magasin()

    def _quinc_nom_autre_magasin(self):
        """Entre magasins, le nom de l'autre. Son bon reste fermé à qui n'en est
        pas : lu en superutilisateur après le droit de lire celui-ci, il n'en
        sort que le nom du magasin."""
        if not self:
            return False
        self.check_access("read")
        bon = self.sudo()
        if not bon.group_id or "transit" not in (
                bon.location_id.usage, bon.location_dest_id.usage):
            return False
        autre = bon.search([
            ("group_id", "=", bon.group_id.id),
            ("picking_type_id.warehouse_id", "!=", bon.picking_type_id.warehouse_id.id),
            "|", ("location_id.usage", "=", "transit"),
            ("location_dest_id.usage", "=", "transit")], limit=1)
        return autre.picking_type_id.warehouse_id.name or False

    @api.model
    def default_get(self, fields_list):
        return defauts_saisis(self, super().default_get(fields_list))

    def copy(self, default=None):
        if ecriture_directe(self):
            return copie_directement(self, default)
        return super().copy(default)

    @api.depends("picking_type_id", "partner_id")
    def _compute_location_id(self):
        # Changer le contact d'un transfert entre magasins l'enverrait au client.
        transferts = self.filtered(
            lambda t: t._origin and t._origin.state != "draft"
            and "transit" in (t._origin.location_id.usage, t._origin.location_dest_id.usage))
        for transfert in transferts:
            transfert.location_id = transfert._origin.location_id
            transfert.location_dest_id = transfert._origin.location_dest_id
        super(StockPicking, self - transferts)._compute_location_id()

    # Les boutons d'un bon.
    @traitement_d_odoo
    def action_confirm(self):
        return super().action_confirm()

    @traitement_d_odoo
    def do_unreserve(self):
        return super().do_unreserve()

    @traitement_d_odoo
    def button_validate(self):
        return super().button_validate()

    @traitement_d_odoo
    def action_split_transfer(self):
        return super().action_split_transfer()

    @traitement_d_odoo
    def action_toggle_is_locked(self):
        return super().action_toggle_is_locked()

    @traitement_d_odoo
    def do_print_picking(self):
        return super().do_print_picking()

    def _quinc_flux_devis_du_vendeur(self):
        """Vrai si un simple vendeur est en train de modifier un devis, et non
        s'il appelle directement une méthode du stock."""
        user = self.env.user
        return (not self.env.su
                and self.env.context.get(CLE_FLUX_DEVIS) is MARQUE_FLUX_DEVIS
                and user.has_group(GROUPE_VENDEUR)
                and not user.has_group(GROUPE_MAGASINIER))

    def _quinc_livraisons_du_devis(self):
        """Pendant une modification de devis par un simple vendeur : ceux de ces
        transferts qui restent à livrer et ne contiennent que des articles de ses
        devis, en superutilisateur, et les autres transferts en cours."""
        self.check_access("read")
        self.move_ids.sale_line_id.order_id.check_access("write")
        en_cours = self.sudo().filtered(lambda t: t.state not in ("done", "cancel"))
        livraisons = en_cours.filtered(
            lambda t: t.move_ids.sale_line_id and all(
                m._quinc_a_livrer_pour_un_devis()
                for m in t.move_ids if m.state != "cancel"))
        return livraisons, (en_cours - livraisons).with_env(self.env)

    @traitement_d_odoo
    def action_cancel(self):
        if not self._quinc_flux_devis_du_vendeur():
            return super().action_cancel()
        livraisons, autres = self._quinc_livraisons_du_devis()
        # Un retour attendu, un article ajouté par le magasinier : refusé.
        autres.check_access("write")
        return super(StockPicking, livraisons).action_cancel()

    @traitement_d_odoo
    def action_assign(self):
        if not self._quinc_flux_devis_du_vendeur():
            return super().action_assign()
        # Réserver le reste ne doit pas bloquer l'encaissement d'un devis : ce
        # qui n'en vient pas est laissé au magasinier.
        livraisons, _autres = self._quinc_livraisons_du_devis()
        return super(StockPicking, livraisons).action_assign() if livraisons else True

    def activity_schedule(self, *args, **kwargs):
        # Changer l'adresse d'un devis dépose une note sur sa livraison.
        if self._quinc_flux_devis_du_vendeur():
            self = self._quinc_livraisons_du_devis()[0]
        return super(StockPicking, self).activity_schedule(*args, **kwargs)

    def _quinc_verifie_emplacements(self):
        transferts = self.sudo()
        emplacements = transferts.location_id | transferts.location_dest_id
        emplacements.with_env(self.env)._quinc_verifie_magasin()

    def _quinc_verifie_emplacements_complets(self):
        """Les transferts, leurs mouvements et leurs lignes, avec les droits de
        l'utilisateur : pour ce que le système vient de créer."""
        transferts = self.sudo()
        for enregistrements in (transferts, transferts.move_ids, transferts.move_line_ids):
            enregistrements.with_env(self.env)._quinc_verifie_emplacements()

    @api.model_create_multi
    def create(self, vals_list):
        if ecriture_directe(self):
            return cree_directement(self, vals_list)
        transferts = super().create(vals_list)
        transferts._quinc_verifie_emplacements()
        return transferts

    def write(self, vals):
        if ecriture_directe(self):
            return ecrit_directement(self, vals)
        if vals.keys() == {"partner_id"} and self._quinc_flux_devis_du_vendeur():
            self = self._quinc_livraisons_du_devis()[0]
        if not {"location_id", "location_dest_id", "picking_type_id", "move_ids",
                "move_ids_without_package"} & vals.keys():
            return super().write(vals)
        # Les emplacements du bon se reportent sur ses mouvements.
        with self.move_ids._quinc_garde_transfert():
            resultat = super().write(vals)
        if {"location_id", "location_dest_id", "picking_type_id"} & vals.keys():
            self._quinc_verifie_emplacements()
        return resultat


class ReportBonLivraison(models.AbstractModel):
    _name = "report.quincaillerie.report_bon_livraison"
    _description = "Bon de livraison"

    @api.model
    def _get_report_values(self, docids, data=None):
        # Tout vient des droits de l'utilisateur, et rien des paramètres de l'adresse (`data`).
        bons = self.env["stock.picking"].browse(docids)
        bons.check_access("read")
        autres = bons.filtered(lambda b: not b.quinc_livraison_client)
        if autres:
            raise UserError(self.env._(
                "Un bon de livraison s'imprime pour une livraison à un client, ce que n'est "
                "pas : %s.", ", ".join(autres.mapped("name"))))
        return {
            "doc_ids": docids,
            "doc_model": "stock.picking",
            "docs": bons,
            "lignes": {bon.id: bon._quinc_lignes_du_bon() for bon in bons},
        }
