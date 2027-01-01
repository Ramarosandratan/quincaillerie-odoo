"""Le magasin d'un paiement, et l'écran où le responsable saisit un règlement."""
from odoo import api, fields, models


class AccountPayment(models.Model):
    _name = "account.payment"
    _inherit = ["quinc.comptabilite.reservee", "account.payment"]

    quinc_warehouse_id = fields.Many2one(
        "stock.warehouse", string="Magasin", compute="_compute_quinc_warehouse_id", store=True,
        index=True, help="Le magasin du journal de règlements, ou de la caisse clôturée.")

    @api.depends("journal_id.quinc_warehouse_id", "pos_session_id")
    def _compute_quinc_warehouse_id(self):
        for paiement in self:
            paiement.quinc_warehouse_id = (
                paiement.journal_id.quinc_warehouse_id
                or paiement.pos_session_id.config_id.picking_type_id.warehouse_id)


class QuincReglement(models.TransientModel):
    """Ce que l'écran demande : un montant, et une référence si l'on veut. Tout est contrôlé par
    la facture (`action_quinc_enregistrer_reglement`)."""
    _name = "quinc.reglement"
    _description = "Règlement d'un client"

    move_id = fields.Many2one(
        "account.move", string="Facture", required=True, readonly=True, ondelete="cascade")
    # Lus avec les droits de l'utilisateur, et non en superutilisateur comme Odoo le ferait.
    currency_id = fields.Many2one(related="move_id.company_currency_id", related_sudo=False)
    partner_id = fields.Many2one(
        related="move_id.partner_id", string="Client", related_sudo=False)
    reste_du = fields.Monetary(
        "Reste dû", related="move_id.amount_residual", related_sudo=False)
    montant = fields.Monetary(
        "Montant reçu", compute="_compute_montant", store=True, readonly=False, required=True,
        # Un champ calculé et enregistré l'est sinon en superutilisateur : l'écran donnerait,
        # avant tout enregistrement, le reste dû de n'importe quelle facture.
        compute_sudo=False)
    reference = fields.Char(
        "Référence", help="Numéro du chèque ou de la transaction, par exemple.")

    @api.depends("move_id")
    def _compute_montant(self):
        for reglement in self:
            reglement.montant = reglement.move_id.amount_residual

    @api.constrains("move_id")
    def _check_move_id(self):
        # Le nom d'une fiche liée se lit sans droit sur elle.
        self.move_id.check_access("read")

    def action_enregistrer(self):
        self.ensure_one()
        self.move_id.action_quinc_enregistrer_reglement(self.montant, self.reference)
        return {"type": "ir.actions.act_window_close"}
