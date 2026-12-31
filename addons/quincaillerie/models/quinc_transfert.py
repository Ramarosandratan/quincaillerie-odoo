"""Demande de marchandise à l'autre magasin.

Elle crée deux bons par les routes de réassort standard d'Odoo : l'expédition du
magasin qui donne, vers le transit de la société, et la réception de celui qui
demande, depuis ce transit.
"""
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_compare

from .product import GROUPE_PROPRIETAIRE
from .stock_location import GROUPE_MAGASINIER


class QuincTransfertDemande(models.TransientModel):
    _name = "quinc.transfert.demande"
    _description = "Demande de transfert entre magasins"
    _rec_name = "warehouse_dest_id"

    warehouse_dest_id = fields.Many2one(
        "stock.warehouse", string="Magasin qui reçoit", required=True,
        default=lambda self: self._default_warehouse_dest_id())
    warehouse_src_id = fields.Many2one(
        "stock.warehouse", string="Magasin qui donne", required=True,
        compute="_compute_warehouse_src_id", store=True, readonly=False, precompute=True)
    line_ids = fields.One2many(
        "quinc.transfert.demande.ligne", "demande_id", string="Articles demandés")
    # Les choix proposés à l'écran ; les droits sont vérifiés par `action_demander`.
    magasins_autorises_ids = fields.Many2many(
        "stock.warehouse", compute="_compute_magasins_autorises_ids")
    magasins_fournisseurs_ids = fields.Many2many(related="warehouse_dest_id.resupply_wh_ids")

    @api.model
    def _quinc_magasins_autorises(self):
        if self.env.user.has_group(GROUPE_PROPRIETAIRE):
            return self.env["stock.warehouse"].search([
                ("company_id", "in", self.env.companies.ids),
                ("resupply_wh_ids", "!=", False)])
        return self.env.user.quinc_warehouse_ids

    def _default_warehouse_dest_id(self):
        magasins = self._quinc_magasins_autorises()
        return magasins if len(magasins) == 1 else False

    @api.depends_context("uid", "allowed_company_ids")
    def _compute_magasins_autorises_ids(self):
        self.magasins_autorises_ids = self._quinc_magasins_autorises()

    @api.depends("warehouse_dest_id")
    def _compute_warehouse_src_id(self):
        for demande in self:
            demande.warehouse_src_id = demande.warehouse_dest_id.resupply_wh_ids[:1]

    def _quinc_verifie_demandeur(self):
        self.ensure_one()
        utilisateur = self.env.user
        if not utilisateur.has_group(GROUPE_MAGASINIER):
            raise AccessError(_("Seul un magasinier peut demander un transfert."))
        if (not utilisateur.has_group(GROUPE_PROPRIETAIRE)
                and self.sudo().warehouse_dest_id not in utilisateur.quinc_warehouse_ids):
            raise AccessError(_("Vous ne pouvez demander un transfert que pour votre magasin."))

    def action_demander(self):
        self._quinc_verifie_demandeur()
        if not self.line_ids:
            raise UserError(_("Ajoutez au moins un article à la demande."))
        reception = self._quinc_approvisionne()
        return {
            "type": "ir.actions.act_window",
            "name": _("Réception attendue"),
            "res_model": "stock.picking",
            "view_mode": "form",
            "res_id": reception.id,
        }

    def _quinc_approvisionne(self):
        """Lance le réassort standard et renvoie la réception créée. En
        superutilisateur : l'un des deux bons est toujours celui de l'autre
        magasin. Les droits du demandeur ont été vérifiés."""
        nom = self.env.user.name
        demande = self.sudo().with_company(self.sudo().warehouse_dest_id.company_id)
        dest, src = demande.warehouse_dest_id, demande.warehouse_src_id
        route = demande.env["stock.route"].search([
            ("supplied_wh_id", "=", dest.id), ("supplier_wh_id", "=", src.id),
            ("company_id", "=", dest.company_id.id)], limit=1)
        if not route:
            raise UserError(_(
                "Aucune route de réassort de « %(src)s » vers « %(dest)s ».",
                src=src.name, dest=dest.name))
        Groupe = demande.env["procurement.group"]
        # Odoo recopie le nom du groupe dans l'origine de l'expédition.
        numero = demande.env["ir.sequence"].next_by_code("procurement.group") or "/"
        groupe = Groupe.create({"name": f"{numero} - {nom}"})
        Groupe.run([
            Groupe.Procurement(
                ligne.product_id, ligne.quantity, ligne.uom_id, dest.lot_stock_id,
                ligne.product_id.display_name, groupe.name, dest.company_id, {
                    "group_id": groupe,
                    "route_ids": route,
                    "warehouse_id": dest,
                    "date_planned": fields.Datetime.now(),
                })
            for ligne in demande.line_ids])
        return demande.env["stock.picking"].search([
            ("group_id", "=", groupe.id), ("picking_type_id.warehouse_id", "=", dest.id)],
            limit=1).with_env(self.env)


class QuincTransfertDemandeLigne(models.TransientModel):
    _name = "quinc.transfert.demande.ligne"
    _description = "Article demandé à l'autre magasin"
    _rec_name = "product_id"

    demande_id = fields.Many2one(
        "quinc.transfert.demande", required=True, ondelete="cascade")
    product_id = fields.Many2one(
        "product.product", string="Article", required=True,
        domain=[("is_storable", "=", True)])
    quantity = fields.Float(
        string="Quantité", digits="Product Unit of Measure", required=True, default=1)
    product_uom_category_id = fields.Many2one(related="product_id.uom_id.category_id")
    uom_id = fields.Many2one(
        "uom.uom", string="Unité", required=True,
        compute="_compute_uom_id", store=True, readonly=False, precompute=True,
        domain="[('category_id', '=', product_uom_category_id)]")

    @api.depends("product_id")
    def _compute_uom_id(self):
        for ligne in self:
            ligne.uom_id = ligne.product_id.uom_id

    @api.constrains("product_id", "quantity", "uom_id")
    def _check_quinc_ligne(self):
        for ligne in self:
            article = ligne.product_id
            if not article.is_storable:
                raise ValidationError(_(
                    "« %s » n'est pas suivi en stock.", article.display_name))
            if ligne.uom_id.category_id != article.uom_id.category_id:
                raise ValidationError(_(
                    "L'unité choisie ne convient pas à « %s ».", article.display_name))
            if float_compare(ligne.quantity, 0, precision_rounding=ligne.uom_id.rounding) <= 0:
                raise ValidationError(_(
                    "Indiquez une quantité positive de « %s ».", article.display_name))
