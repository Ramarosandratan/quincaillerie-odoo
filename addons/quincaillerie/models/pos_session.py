"""L'ouverture et la clôture d'une caisse.

Le contrôle des prix (pos_order_line.py) part de la session : sa caisse et son heure
d'ouverture. Hors propriétaire, elle ne s'écrit donc que par les boutons d'Odoo.
"""
from odoo import api, models
from odoo.exceptions import AccessError

from .ecriture_directe import (
    defauts_saisis, ecriture_directe, sans_defauts, traitement_d_odoo)
from .product import _change

# Ce que l'on donne pour ouvrir une caisse.
CHAMPS_A_L_OUVERTURE = {"config_id", "user_id"}
# La discussion de la session, qu'Odoo écrit aussi au nom de l'utilisateur.
CHAMPS_DE_DISCUSSION = {
    "message_ids", "message_follower_ids", "message_main_attachment_id", "activity_ids"}


class PosSession(models.Model):
    _inherit = "pos.session"

    def _quinc_verifie_champs(self, vals, permis):
        for nom, valeur in vals.items():
            if nom not in self._fields or nom in permis:
                continue
            champ = self._fields[nom]
            if (champ.type == "one2many" or not self
                    or any(_change(session, nom, valeur) for session in self.sudo())):
                raise AccessError(self.env._(
                    "« %(libelle)s » (%(champ)s) : une caisse s'ouvre et se clôture par ses "
                    "boutons, seul le propriétaire écrit directement dans sa session.",
                    libelle=champ.get_description(self.env, ["string"])["string"], champ=nom))

    @api.model
    def default_get(self, fields_list):
        return defauts_saisis(self, super().default_get(fields_list), CHAMPS_A_L_OUVERTURE)

    @api.model_create_multi
    def create(self, vals_list):
        if ecriture_directe(self):
            for vals in vals_list:
                self.browse()._quinc_verifie_champs(vals, CHAMPS_A_L_OUVERTURE)
        return super().create(vals_list).with_env(self.env)

    def write(self, vals):
        if ecriture_directe(self):
            self._quinc_verifie_champs(vals, CHAMPS_DE_DISCUSSION)
        return super().write(vals)

    # Les boutons. Ils ne reçoivent de l'écran que des montants et des remarques, qu'Odoo
    # écrit dans les champs prévus pour eux.

    @traitement_d_odoo
    def action_pos_session_open(self):
        return super().action_pos_session_open()

    @traitement_d_odoo
    def set_opening_control(self, cashbox_value, notes):
        return super().set_opening_control(cashbox_value, notes)

    @traitement_d_odoo
    def update_closing_control_state_session(self, notes):
        return super().update_closing_control_state_session(notes)

    @traitement_d_odoo
    def post_closing_cash_details(self, counted_cash):
        return super().post_closing_cash_details(counted_cash)

    @traitement_d_odoo
    def close_session_from_ui(self, bank_payment_method_diff_pairs=None):
        return super().close_session_from_ui(bank_payment_method_diff_pairs)

    @traitement_d_odoo
    def action_pos_session_closing_control(
            self, balancing_account=False, amount_to_balance=0, bank_payment_method_diffs=None):
        return super().action_pos_session_closing_control(
            balancing_account, amount_to_balance, bank_payment_method_diffs)

    @traitement_d_odoo
    def action_pos_session_validate(
            self, balancing_account=False, amount_to_balance=0, bank_payment_method_diffs=None):
        return super().action_pos_session_validate(
            balancing_account, amount_to_balance, bank_payment_method_diffs)

    @traitement_d_odoo
    def action_pos_session_close(
            self, balancing_account=False, amount_to_balance=0, bank_payment_method_diffs=None):
        return super().action_pos_session_close(
            balancing_account, amount_to_balance, bank_payment_method_diffs)

    def _load_pos_data_relations(self, model, response):
        super()._load_pos_data_relations(model, response)
        # La caisse ne garde que les champs déclarés ici : sans cela, l'absence
        # du prix d'achat ferait planter la fiche d'information d'un article.
        if model == "product.product":
            response[model]["relations"].setdefault("standard_price", {
                "name": "standard_price", "type": "float",
                "compute": False, "related": False,
            })

    def _create_picking_at_end_of_session(self):
        # Même sortie de stock par le système que dans pos_order.py, quand la
        # société la fait à la clôture.
        self.check_access("write")
        super(PosSession, sans_defauts(self.sudo()))._create_picking_at_end_of_session()
        self.sudo().picking_ids.with_env(self.env)._quinc_verifie_emplacements_complets()
