"""Inventaire : le magasinier compte, le responsable valide les écarts.

Hors propriétaire, un quant ne s'écrit que par un comptage : écrire directement
sa quantité, son article ou un emplacement non interne changerait le stock sans
mouvement ni trace."""
from odoo import SUPERUSER_ID, _, api, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import SQL, float_is_zero

from .product import GROUPE_PROPRIETAIRE
from .stock_location import GROUPE_RESPONSABLE


class StockQuant(models.Model):
    _inherit = "stock.quant"

    def _quinc_refuse_hors_comptage(self, champs, autorises):
        if self.env.su or self.env.user.has_group(GROUPE_PROPRIETAIRE):
            return
        if set(champs) - set(autorises):
            raise AccessError(_("Le stock ne se corrige que par un comptage (« Inventaire »)."))

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.su:
            return super().create(vals_list)
        autorises = self._get_inventory_fields_create()
        for vals in vals_list:
            self._quinc_refuse_hors_comptage(vals, autorises)
        # Le contexte pourrait fournir une quantité par défaut.
        contexte = {
            cle: valeur for cle, valeur in self.env.context.items()
            if not cle.startswith("default_") or cle.removeprefix("default_") in autorises}
        quants = super(StockQuant, self.with_context(contexte)).create(vals_list).with_env(
            self.env)
        # En mode inventaire, Odoo écrit le comptage en superutilisateur : les
        # règles de magasin sont vérifiées ici. Un refus annule la transaction.
        if self._is_inventory_mode():
            quants.check_access("write")
        return quants

    def write(self, vals):
        # L'emplacement est contrôlé après l'écriture.
        interdits = {*self._get_forbidden_fields_write()} - {"location_id"}
        self._quinc_refuse_hors_comptage(
            vals, {*self._get_inventory_fields_write()} - interdits)
        if "inventory_quantity" in vals and "user_id" not in vals and self._is_inventory_mode():
            # Le nom de qui a compté reste sur le mouvement d'inventaire.
            vals = {**vals, "user_id": self.env.uid}
        resultat = super().write(vals)
        # Hors mode inventaire, Odoo laisse changer l'emplacement d'un quant :
        # la règle d'accès n'a vu que l'ancien.
        if "location_id" in vals:
            self.check_access("write")
        return resultat

    def _read_group_select(self, aggregate_spec, query):
        if aggregate_spec == "inventory_diff_quantity:sum":
            # Pour Odoo, l'écart d'un article non compté est tout son stock.
            return SQL(
                "SUM(%s) FILTER (WHERE %s)",
                self._field_to_sql(self._table, "inventory_diff_quantity", query),
                self._field_to_sql(self._table, "inventory_quantity_set", query))
        return super()._read_group_select(aggregate_spec, query)

    def _quinc_verifie_ecarts(self):
        """Seul un responsable, ou le propriétaire, applique un comptage qui
        diffère du stock. Les droits sont ceux de l'utilisateur, même quand Odoo
        applique le comptage en superutilisateur."""
        if self.env.uid == SUPERUSER_ID:
            return
        quants = self.sudo(False)
        quants.check_access("write")
        if self.env.user.has_group(GROUPE_RESPONSABLE):
            return
        ecarts = quants.filtered(lambda q: not float_is_zero(
            q.inventory_diff_quantity, precision_rounding=q.product_uom_id.rounding))
        if ecarts:
            raise UserError(_(
                "Écart à faire valider par le responsable : %s.",
                ", ".join(ecarts.product_id.mapped("display_name"))))

    def action_apply_inventory(self):
        # Avant qu'Odoo ne demande quoi faire d'un comptage périmé.
        self._quinc_verifie_ecarts()
        return super().action_apply_inventory()

    def _apply_inventory(self):
        # Certains assistants d'Odoo passent directement par ici.
        self._quinc_verifie_ecarts()
        return super()._apply_inventory()
