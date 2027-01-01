"""Inventaire : le magasinier compte, le responsable valide les écarts.

Hors propriétaire, un quant ne s'écrit que par un comptage : écrire directement
sa quantité, son article ou un emplacement non interne changerait le stock sans
mouvement ni trace.

Le stock de l'autre magasin se consulte, mais pas ses comptages en cours. Les valeurs
lues, exportées, cherchées ou regroupées sont alors vides ; le cache d'Odoo garde les
vraies, dont ses propres traitements ont besoin."""
from itertools import groupby

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import SQL, float_is_zero

from .ecriture_directe import Marque, defauts_saisis, en_traitement, traitement_d_odoo
from .product import GROUPE_PROPRIETAIRE, _decide_seul
from .stock_location import GROUPE_RESPONSABLE

# Ce qui dit qu'un comptage est en cours, sa date, son résultat ou son auteur.
CHAMPS_DE_COMPTAGE = {
    "inventory_quantity", "inventory_diff_quantity", "inventory_quantity_set",
    "inventory_date", "user_id", "write_uid", "write_date", "is_outdated",
    "quinc_ecart_a_valider"}

CLE_VRAIES_VALEURS = "quinc_vraies_valeurs"
MARQUE_VRAIES_VALEURS = Marque("vraies-valeurs")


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

    def action_quinc_compter(self):
        """Depuis une carte de l'inventaire : la saisie du « Compté » dans une
        fenêtre, les champs d'une carte n'étant pas modifiables."""
        self.ensure_one()
        self.check_access("write")
        return {
            "type": "ir.actions.act_window",
            "name": _("Comptage"),
            "res_model": self._name,
            "res_id": self.id,
            "views": [(self.env.ref("quincaillerie.view_quinc_inventaire_saisie").id, "form")],
            "target": "new",
            "context": dict(self.env.context, inventory_mode=True),
        }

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
        if aggregate_spec == "value:sum" and not (self.env.su or _decide_seul(self.env)):
            # Odoo additionne les valeurs lui-même, sans contrôler le droit de lire le champ.
            raise AccessError(_(
                "La valeur du stock est au coût d'achat : seul le propriétaire la voit."))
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
        # Avant qu'Odoo ne réponde, sans rien écrire, que le quant est déjà compté.
        self.check_access("write")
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

    # --- Comptages de l'autre magasin ---

    def _quinc_voit_tous_les_comptages(self):
        return self.env.su or _decide_seul(self.env)

    def _quinc_comptages_masques(self):
        """Ceux de ces quants qui sont hors des magasins de l'utilisateur."""
        if self._quinc_voit_tous_les_comptages():
            return self.browse()
        magasins = self.env.user.quinc_warehouse_ids
        # À l'écran, un brouillon (`new`) reprend les valeurs de son quant d'origine.
        return self.filtered(
            lambda q: q._origin and q._origin.sudo().location_id.warehouse_id not in magasins)

    def _read_format(self, fnames, load="_classic_read"):
        lignes = super()._read_format(fnames, load)
        champs = CHAMPS_DE_COMPTAGE.intersection(fnames)
        if champs:
            lus = self.browse([ligne["id"] for ligne in lignes])
            masques = set(lus._quinc_comptages_masques()._ids)
            vides = {c: 0.0 if self._fields[c].type == "float" else False for c in champs}
            for ligne in lignes:
                if ligne["id"] in masques:
                    ligne.update(vides)
        return lignes

    # `onchange`, sur le quant ou sur une fiche qui le contient, compare les valeurs
    # envoyées aux vraies : par essais, les champs qu'il renvoie les diraient. Il les
    # pose sur un brouillon du quant, par l'une ou l'autre de ces méthodes.

    def _quinc_refuse_brouillon_masque(self, values):
        if values and not any(self._ids) and self._quinc_comptages_masques():
            raise AccessError(_("Ce comptage est celui d'un autre magasin."))

    def _update_cache(self, values, validate=True):
        self._quinc_refuse_brouillon_masque(values)
        return super()._update_cache(values, validate=validate)

    def update(self, values):
        self._quinc_refuse_brouillon_masque(values)
        return super().update(values)

    def _export_rows(self, fields, *, _is_toplevel_call=True):
        colonnes = [i for i, chemin in enumerate(fields)
                    if chemin and chemin[0] in CHAMPS_DE_COMPTAGE]
        masques = set(self._quinc_comptages_masques()._ids) if colonnes else set()
        if not masques:
            return super()._export_rows(fields, _is_toplevel_call=_is_toplevel_call)
        lignes = []
        for masque, quants in groupby(self, key=lambda q: q.id in masques):
            exportees = super(StockQuant, self.browse([q.id for q in quants]))._export_rows(
                fields, _is_toplevel_call=_is_toplevel_call)
            if masque:
                for ligne in exportees:
                    for colonne in colonnes:
                        ligne[colonne] = ""
            lignes += exportees
        return lignes

    def copy_data(self, default=None):
        # Odoo refuse de dupliquer un quant, mais pas d'en donner les valeurs.
        copies = super().copy_data(default)
        masques = self._quinc_comptages_masques()
        for quant, valeurs in zip(self, copies):
            if valeurs and quant in masques:
                for champ in CHAMPS_DE_COMPTAGE:
                    valeurs.pop(champ, None)
        return copies

    def _field_to_sql(self, alias, fname, query=None, flush=True):
        """Recherches, tris et regroupements : le champ y vaut NULL hors des magasins
        de l'utilisateur, sans quoi il se devinerait par essais."""
        champ = super()._field_to_sql(alias, fname, query, flush)
        if (fname not in CHAMPS_DE_COMPTAGE or self._quinc_voit_tous_les_comptages()
                or self.env.context.get(CLE_VRAIES_VALEURS) is MARQUE_VRAIES_VALEURS):
            return champ
        emplacements = self.env["stock.location"].sudo().with_context(active_test=False).search(
            [("warehouse_id", "in", self.env.user.quinc_warehouse_ids.ids)])
        return SQL(
            "(CASE WHEN %s IN %s THEN %s END)",
            super()._field_to_sql(alias, "location_id", query, flush),
            tuple(sorted(emplacements.ids)) or (0,), champ)

    def _fetch_query(self, query, fields):
        # Le cache est commun à l'utilisateur et aux traitements d'Odoo en superutilisateur.
        if self.env.su:
            return super()._fetch_query(query, fields)
        vraies = self.with_context(**{CLE_VRAIES_VALEURS: MARQUE_VRAIES_VALEURS})
        return super(StockQuant, vraies)._fetch_query(query, fields).with_env(self.env)


class StockInventoryAdjustmentName(models.TransientModel):
    _inherit = "stock.inventory.adjustment.name"

    def action_apply(self):
        # Odoo ignore les quants non comptés : refuser les autres dirait lesquels le sont.
        self.quant_ids = self.quant_ids._filtered_access("write")
        return super().action_apply()


class StockInventoryWarning(models.TransientModel):
    _inherit = "stock.inventory.warning"

    def action_set(self):
        # De même pour les quants déjà comptés.
        self.quant_ids = self.quant_ids._filtered_access("write")
        return super().action_set()


class ReportInventaire(models.AbstractModel):
    _name = "report.stock.report_inventory"
    _description = "Feuille de comptage"

    @api.model
    def _get_report_values(self, docids, data=None):
        # La feuille porte la quantité déjà comptée : chacun imprime celle de son magasin.
        quants = self.env["stock.quant"].browse(docids)
        return {
            "doc_ids": docids,
            "doc_model": "stock.quant",
            "docs": quants - quants._quinc_comptages_masques(),
        }
