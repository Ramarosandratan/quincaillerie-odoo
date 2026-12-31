from odoo import api, models
from odoo.exceptions import AccessError

from .product import GROUPE_PROPRIETAIRE, _change
from .sale_order import _appel_du_client


class PosConfig(models.Model):
    _inherit = "pos.config"

    # --- Le propriétaire règle les caisses ---
    # Le tarif par défaut, l'article d'acompte ou de pourboire et le contrôle des prix se
    # choisissent là. Ouvrir, tenir ou clôturer une caisse n'écrit rien dans ses réglages :
    # aucun champ n'est donc laissé aux autres rôles.

    def _quinc_refuse_reglages(self):
        raise AccessError(self.env._("Seul le propriétaire règle les caisses."))

    @api.model_create_multi
    def create(self, vals_list):
        if _appel_du_client(self.env):
            self._quinc_refuse_reglages()
        return super().create(vals_list)

    def write(self, vals):
        if _appel_du_client(self.env):
            for caisse in self.sudo():
                if any(nom in self._fields and (
                        self._fields[nom].type == "one2many" or _change(caisse, nom, valeur))
                       for nom, valeur in vals.items()):
                    self._quinc_refuse_reglages()
        return super().write(vals)

    def unlink(self):
        if _appel_du_client(self.env):
            self._quinc_refuse_reglages()
        return super().unlink()

    def _ensure_access_token(self):
        # Odoo donne ce jeton, tiré au hasard, à une caisse qui n'en a pas encore, quand un
        # vendeur l'utilise.
        self.check_access("read")
        return super(PosConfig, self.sudo())._ensure_access_token()

    def _load_pos_data(self, data):
        resultat = super()._load_pos_data(data)
        # La caisse reçoit un coût nul hors propriétaire : la rubrique des
        # marges afficherait 100 %, quel que soit le réglage de la caisse.
        caisse = resultat["data"][0]
        if not self.env.user.has_group(GROUPE_PROPRIETAIRE):
            caisse["is_margins_costs_accessible_to_every_user"] = False
        # La caisse refuse une remise trop forte avant l'encaissement ; le serveur la refuse
        # de toute façon (voir pos_order.py).
        plafond = self.env.user._quinc_remise_permise(
            self.browse(caisse["id"]).company_id)
        caisse["_quinc_remise_max"] = 100 if plafond is None else plafond
        return resultat
