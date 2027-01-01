"""Les écrans de scan de l'OCA, cloisonnés par magasin.

Un assistant s'écrit librement par un appel technique (RPC). Les documents qu'il
modifie gardent leurs contrôles, car il agit avec les droits de l'utilisateur. Ce
qu'il recopie d'un bon, en revanche, Odoo le lirait en superutilisateur : ces champs
sont donc lus ici avec les droits de l'utilisateur."""
from odoo import _, fields, models

from odoo.addons.quincaillerie.models.ecriture_directe import CHAMPS_SAISIS, ecriture_directe


class WizStockBarcodesRead(models.AbstractModel):
    _inherit = "wiz.stock.barcodes.read"

    # Le type du document scanné : seul son nom se voit. Le document, lui, est contrôlé.
    _quinc_liens_libres = frozenset({"res_model_id"})

    def _set_message_info(self, message_type, message):
        # L'OCA n'a pas traduit ces messages, et Odoo ne cherche la traduction d'un
        # message Python que dans le module qui l'émet : un `.po` d'ici n'y ferait rien.
        message = {
            "Product not demanded": _("Article non prévu sur ce bon"),
            "Quantities scanned are higher than necessary.": _(
                "Quantité lue supérieure à la quantité attendue"),
        }.get(message, message)
        return super()._set_message_info(message_type, message)


class WizStockBarcodesReadPicking(models.TransientModel):
    _inherit = "wiz.stock.barcodes.read.picking"

    picking_state = fields.Selection(related_sudo=False)
    picking_location_id = fields.Many2one(related_sudo=False)
    picking_location_dest_id = fields.Many2one(related_sudo=False)
    company_id = fields.Many2one(related_sudo=False)
    partner_id = fields.Many2one(related_sudo=False)
    partner_name = fields.Char(related_sudo=False)

    def _update_stock_move_line(self, line, sml_vals):
        # L'écran renvoie aussi, sans les changer, des champs que l'utilisateur ne
        # remplit pas (colis). Changés, ils sont refusés comme partout ailleurs.
        if ecriture_directe(line):
            sml_vals = {
                champ: valeur for champ, valeur in sml_vals.items()
                if champ in CHAMPS_SAISIS[line._name]
                or line._fields[champ].convert_to_write(line[champ], line) != valeur}
        return super()._update_stock_move_line(line, sml_vals)


class WizStockBarcodesReadTodo(models.TransientModel):
    _inherit = "wiz.stock.barcodes.read.todo"

    picking_state = fields.Selection(related_sudo=False)
    product_qty_reserved = fields.Float(compute_sudo=False)
    product_uom_qty = fields.Float(compute_sudo=False)
    qty_done_rest = fields.Float(compute_sudo=False)


class StockQuant(models.Model):
    _inherit = "stock.quant"

    def action_barcode_inventory_quant_edit(self):
        # L'OCA recopie la quantité comptée dans l'assistant, que l'utilisateur lit.
        self.check_access("write")
        return super().action_barcode_inventory_quant_edit()


class StockBarcodesAction(models.Model):
    _inherit = "stock.barcodes.action"

    def open_inventory_action(self, ctx):
        action = super().open_inventory_action(ctx)
        # Odoo propose toujours le stock du premier magasin.
        magasins = self.env.user.quinc_warehouse_ids
        if magasins:
            self.env[action["res_model"]].browse(
                action["res_id"]).location_id = magasins[0].lot_stock_id
        return action
