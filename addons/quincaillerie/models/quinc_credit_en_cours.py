"""Ce que doivent les clients, facture par facture, et leur retard."""
from odoo import fields, models

from .account_move import FUSEAU


class QuincCreditEnCours(models.Model):
    """Une ligne par facture ouverte, et une par avoir pas encore déduit, en négatif : le total
    d'un client est ce qu'il doit pour ce qui est facturé. Les tranches de retard sont des
    colonnes : la liste groupée par client en donne les totaux."""
    _name = "quinc.credit.en.cours"
    _description = "Crédit en cours"
    _auto = False
    _rec_name = "move_id"
    _order = "retard desc, id"
    _depends = {"account.move": [
        "move_type", "state", "amount_residual_signed", "commercial_partner_id", "company_id",
        "quinc_warehouse_id", "invoice_date", "invoice_date_due", "date"]}

    move_id = fields.Many2one("account.move", string="Facture", readonly=True)
    partner_id = fields.Many2one("res.partner", string="Client", readonly=True)
    quinc_warehouse_id = fields.Many2one("stock.warehouse", string="Magasin", readonly=True)
    company_id = fields.Many2one("res.company", string="Société", readonly=True)
    currency_id = fields.Many2one(related="company_id.currency_id", related_sudo=False)
    invoice_date = fields.Date("Date de facture", readonly=True)
    invoice_date_due = fields.Date("Échéance", readonly=True)
    retard = fields.Integer("Jours de retard", readonly=True, aggregator="max")
    reste_du = fields.Monetary("Reste dû", readonly=True)
    tranche_0_30 = fields.Monetary(
        "0-30 jours", readonly=True,
        help="Pas encore échu, ou depuis 30 jours au plus. Les avoirs y sont déduits.")
    tranche_31_60 = fields.Monetary("31-60 jours", readonly=True)
    tranche_61_90 = fields.Monetary("61-90 jours", readonly=True)
    tranche_plus_90 = fields.Monetary("Plus de 90 jours", readonly=True)

    @property
    def _table_query(self):
        return f"""
            SELECT f.*,
                   CASE WHEN retard <= 30 THEN reste_du ELSE 0 END AS tranche_0_30,
                   CASE WHEN retard BETWEEN 31 AND 60 THEN reste_du ELSE 0 END AS tranche_31_60,
                   CASE WHEN retard BETWEEN 61 AND 90 THEN reste_du ELSE 0 END AS tranche_61_90,
                   CASE WHEN retard > 90 THEN reste_du ELSE 0 END AS tranche_plus_90
              FROM (
                SELECT id, id AS move_id, commercial_partner_id AS partner_id,
                       quinc_warehouse_id, company_id, invoice_date, invoice_date_due,
                       amount_residual_signed AS reste_du,
                       CASE WHEN amount_residual_signed < 0 THEN 0 ELSE
                       GREATEST((now() AT TIME ZONE '{FUSEAU}')::date
                                - COALESCE(invoice_date_due, invoice_date, date), 0)
                       END AS retard
                  FROM account_move
                 WHERE move_type IN ('out_invoice', 'out_refund', 'out_receipt')
                   AND state = 'posted' AND amount_residual_signed <> 0
              ) f
        """
