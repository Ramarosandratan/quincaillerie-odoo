"""Inventaire : le magasinier compte, le responsable valide les écarts.

Hors propriétaire, un quant ne s'écrit que par un comptage : écrire directement
sa quantité, son article ou un emplacement non interne changerait le stock sans
mouvement ni trace."""
from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import SQL, float_is_zero

from .ecriture_directe import defauts_saisis, en_traitement, traitement_d_odoo
from .product import GROUPE_PROPRIETAIRE
from .stock_location import GROUPE_RESPONSABLE


class StockQuant(models.Model):
    _inherit = "stock.quant"

    quinc_ecart_a_valider = fields.Boolean(
        compute="_compute_quinc_ecart_a_valider",
        help="Écart que l'utilisateur ne peut pas appliquer lui-même.")

    @api.depends_context("uid")
    @api.depends("inventory_diff_quantity", "inventory_quantity_set")
    def _compute_quinc_ecart_a_valider(self):
        responsable = self.env.user.has_group(GROUPE_RESPONSABLE)
        for quant in self:
            quant.quinc_ecart_a_valider = (
                not responsable and quant.inventory_quantity_set and quant._quinc_a_un_ecart())

    def _quinc_a_un_ecart(self):
        self.ensure_one()
        return not float_is_zero(
            self.inventory_diff_quantity, precision_rounding=self.product_uom_id.rounding)

    def _quinc_nomme_le_compteur(self, vals):
        """Un comptage porte le nom de qui l'a saisi, qui reste sur le mouvement
        d'inventaire. Sous le Responsable, ce nom ne se choisit pas."""
        if en_traitement(self):
            return vals
        compte = {"inventory_quantity", "inventory_quantity_set"} & vals.keys()
        impose = not self.env.user.has_group(GROUPE_RESPONSABLE)
        if compte and (impose or "user_id" not in vals):
            return {**vals, "user_id": self.env.uid}
        if impose and "user_id" in vals:
            raise AccessError(_("Le nom du compteur est celui de qui saisit le comptage."))
        return vals

    def _quinc_refuse_hors_comptage(self, champs, autorises):
        if self.env.su or self.env.user.has_group(GROUPE_PROPRIETAIRE):
            return
        if set(champs) - set(autorises):
            raise AccessError(_("Le stock ne se corrige que par un comptage (« Inventaire »)."))

    @api.model
    def default_get(self, fields_list):
        # Une quantité par défaut créerait du stock sans mouvement.
        permis = {*self._get_inventory_fields_create()}
        if not self.env.user.has_group(GROUPE_RESPONSABLE):
            permis.discard("user_id")
        return defauts_saisis(self, super().default_get(fields_list), permis)

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.su:
            return super().create(vals_list)
        autorises = self._get_inventory_fields_create()
        for vals in vals_list:
            self._quinc_refuse_hors_comptage(vals, autorises)
        # Un comptage fourni par une valeur par défaut porte aussi un nom.
        comptes = self.default_get(["inventory_quantity", "inventory_quantity_set"])
        vals_list = [self._quinc_nomme_le_compteur({**comptes, **vals}) for vals in vals_list]
        quants = super().create(vals_list)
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
        if not self.env.su:
            vals = self._quinc_nomme_le_compteur(vals)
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
        ecarts = quants.filtered(lambda q: q._quinc_a_un_ecart())
        if ecarts:
            raise UserError(_(
                "Écart à faire valider par le responsable : %s.",
                ", ".join(ecarts.product_id.mapped("display_name"))))

    def action_apply_inventory(self):
        # Avant qu'Odoo ne demande quoi faire d'un comptage périmé.
        self._quinc_verifie_ecarts()
        return super().action_apply_inventory()

    # Odoo y écrit ou y efface lui-même le nom du compteur.
    @traitement_d_odoo
    def action_set_inventory_quantity(self):
        return super().action_set_inventory_quantity()

    @traitement_d_odoo
    def action_set_inventory_quantity_zero(self):
        return super().action_set_inventory_quantity_zero()

    @traitement_d_odoo
    def action_clear_inventory_quantity(self):
        return super().action_clear_inventory_quantity()

    @traitement_d_odoo
    def _apply_inventory(self):
        # Certains assistants d'Odoo passent directement par ici.
        self._quinc_verifie_ecarts()
        return super()._apply_inventory()
