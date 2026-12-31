from odoo import fields, models


class QuincRemiseMaximum(models.TransientModel):
    """L'écran où le propriétaire fixe la remise maximum du responsable."""
    _name = "quinc.remise.maximum"
    _description = "Remise maximum du responsable"

    company_id = fields.Many2one(
        "res.company", string="Société", required=True, readonly=True,
        default=lambda self: self.env.company)
    remise = fields.Float(
        "Remise maximum (%)", required=True,
        default=lambda self: self.env.company.sudo().quinc_remise_max_responsable,
        help="Ce qu'un responsable de magasin peut accorder seul, sur un devis ou à la "
             "caisse, par rapport au tarif du client.")

    def action_enregistrer(self):
        self.ensure_one()
        self.company_id._quinc_change_plafond(self.remise)
        return {"type": "ir.actions.act_window_close"}
