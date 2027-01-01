from odoo import api, models
from odoo.exceptions import AccessError, ValidationError

from .product import GROUPE_PROPRIETAIRE, _change
from .sale_order import _appel_du_client


class QuincReglageDeCaisse(models.AbstractModel):
    """Le propriétaire règle les caisses : lui seul crée, modifie ou supprime ces fiches, y
    compris par une copie ou à travers une autre fiche.

    Le tarif par défaut, l'article d'acompte ou de pourboire et le contrôle des prix se
    choisissent sur la caisse. Un moyen de paiement ou une coupure désigne aussi, de son
    côté, les caisses où il sert : sans ce contrôle, un responsable y ajouterait un compte
    client. Ouvrir, tenir ou clôturer une caisse n'écrit rien dans ces réglages : aucun champ
    n'est donc laissé aux autres rôles."""
    _name = "quinc.reglage.de.caisse"
    _description = "Réglage de caisse réservé au propriétaire"

    def _quinc_verifie_reglages(self):
        if _appel_du_client(self.env):
            raise AccessError(self.env._(
                "Seul le propriétaire règle les caisses, leurs moyens de paiement et leur "
                "matériel."))

    @api.model_create_multi
    def create(self, vals_list):
        self._quinc_verifie_reglages()
        return super().create(vals_list)

    def write(self, vals):
        # Renvoyer une fiche sans la changer reste permis.
        if any(nom in self._fields and (
                self._fields[nom].type == "one2many" or _change(fiche, nom, valeur))
               for fiche in self.sudo() for nom, valeur in vals.items()):
            self._quinc_verifie_reglages()
        return super().write(vals)

    def unlink(self):
        self._quinc_verifie_reglages()
        return super().unlink()


def _refuse_le_compte_client(moyens):
    """Une vente à crédit passe par un devis, qui contrôle le plafond du client. Vaut aussi
    pour le propriétaire."""
    if comptes := moyens.filtered(lambda moyen: moyen.type == "pay_later"):
        raise ValidationError(moyens.env._(
            "« %s » est un compte client (moyen de paiement sans journal) : la caisse ne vend "
            "pas à crédit. Faites un devis, puis une facture.", ", ".join(comptes.mapped("name"))))


# Le contrôle vient en premier dans `_inherit` : il passe avant les méthodes d'Odoo.
class PosPaymentMethod(models.Model):
    _name = "pos.payment.method"
    _inherit = ["quinc.reglage.de.caisse", "pos.payment.method"]

    @api.constrains("journal_id", "config_ids", "active")
    def _check_quinc_compte_client(self):
        _refuse_le_compte_client(self)


class PosPrinter(models.Model):
    _name = "pos.printer"
    _inherit = ["quinc.reglage.de.caisse", "pos.printer"]


class PosBill(models.Model):
    _name = "pos.bill"
    _inherit = ["quinc.reglage.de.caisse", "pos.bill"]

    @api.model
    def name_create(self, name):
        # Celle d'Odoo n'appelle pas notre `create`.
        self._quinc_verifie_reglages()
        return super().name_create(name)


class PosConfig(models.Model):
    _name = "pos.config"
    _inherit = ["quinc.reglage.de.caisse", "pos.config"]

    @api.constrains("payment_method_ids")
    def _check_quinc_compte_client(self):
        _refuse_le_compte_client(self.with_context(active_test=False).payment_method_ids)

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
