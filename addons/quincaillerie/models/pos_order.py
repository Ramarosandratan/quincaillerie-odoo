import logging

from odoo import api, fields, models
from odoo.exceptions import AccessError

from .ecriture_directe import Marque, ecriture_directe, en_traitement, sans_defauts
from .pos_payment import ENCAISSEES, en_encaissement
from .product import GROUPE_PROPRIETAIRE, _change
from .sale_credit import CLE_ENCAISSEMENT, MARQUE_ENCAISSEMENT
from .sale_order import CLE_FLUX_DEVIS, MARQUE_FLUX_DEVIS, _appel_du_client

_logger = logging.getLogger(__name__)

# Posée quand la vente vient d'être contrôlée : Odoo change ensuite son état.
CLE_VERIFIEE = "quinc_vente_verifiee"
MARQUE_VERIFIEE = Marque("vente-verifiee")

# Une commande dans l'un de ces états n'est pas une vente.
EN_COURS = ("draft", "cancel")

# Ce qui dit qu'une vente a été payée, et combien. Figé une fois la vente encaissée ; ses
# lignes le sont aussi (voir pos_order_line.py).
CHAMPS_DU_REGLEMENT = {
    "amount_paid", "amount_return", "amount_total", "amount_tax", "amount_difference",
    "payment_ids", "session_id", "config_id", "fiscal_position_id"}


class PosOrder(models.Model):
    _inherit = "pos.order"

    margin = fields.Monetary(groups=GROUPE_PROPRIETAIRE)
    margin_percent = fields.Float(groups=GROUPE_PROPRIETAIRE)

    @api.constrains("procurement_group_id")
    def _check_quinc_groupe(self):
        # Une vente à livrer plus tard rejoindrait la livraison d'une autre commande.
        if self.env.su or not self.env.user._quinc_est_cloisonne():
            return
        if any(vente.procurement_group_id.pos_order_id != vente
               for vente in self.sudo() if vente.procurement_group_id):
            raise AccessError(self.env._(
                "Ce groupe de livraison n'est pas celui de cette vente."))

    def _create_order_picking(self):
        # Le vendeur n'écrit pas dans le stock : c'est le système qui sort la
        # marchandise vendue, pour une commande que le vendeur peut modifier.
        self.check_access("write")
        super(PosOrder, sans_defauts(self.sudo()))._create_order_picking()
        # La destination vient de la fiche du client : elle peut désigner le
        # stock de l'autre magasin. Un refus annule la vente.
        self.sudo().picking_ids.with_env(self.env)._quinc_verifie_emplacements_complets()

    @api.model
    def sync_from_ui(self, orders):
        # Encaisser un devis le confirme, et réduit ou annule sa livraison (voir
        # sale_order.py). Les valeurs par défaut du contexte rempliraient les factures et les
        # paiements qu'Odoo crée ici en superutilisateur.
        return super(PosOrder, sans_defauts(self).with_context(**{
            CLE_FLUX_DEVIS: MARQUE_FLUX_DEVIS,
            CLE_ENCAISSEMENT: MARQUE_ENCAISSEMENT})).sync_from_ui(orders)

    @api.model
    def _process_order(self, order, existing_order):
        if _appel_du_client(self.env) and order.get("state") in ("done", "invoiced"):
            raise AccessError(self.env._(
                "La caisse envoie une vente payée ; Odoo la clôture ou la facture ensuite."))
        return super()._process_order(order, existing_order)

    def action_pos_order_invoice(self):
        # Le bouton « Facture » d'un ticket encaissé en change l'état.
        if ecriture_directe(self) and any(
                vente.session_id.state == "closed" and not vente.account_move
                for vente in self.sudo()):
            # Odoo corrigerait l'écriture de clôture, ce que seul le propriétaire peut faire.
            raise AccessError(self.env._(
                "La caisse de ce ticket est clôturée : seul le propriétaire peut encore en "
                "faire la facture. Demandez-lui."))
        return super(PosOrder, sans_defauts(self).with_context(
            **{CLE_ENCAISSEMENT: MARQUE_ENCAISSEMENT})).action_pos_order_invoice()

    def _quinc_est_reglee(self):
        """Vrai si de vrais moyens de paiement couvrent toute la vente. L'état « payée »
        vient de la caisse : il ne suffit pas."""
        self.ensure_one()
        recu = sum(self.payment_ids.filtered(
            lambda paiement: paiement.payment_method_id.type in ("cash", "bank")
        ).mapped("amount"))
        return recu >= self.amount_total - self._quinc_arrondi_de_caisse()

    def _quinc_arrondi_de_caisse(self):
        caisse = self.session_id.config_id
        return caisse.rounding_method.rounding if caisse.cash_rounding else 0

    # --- Les prix et les remises ---

    def _process_saved_order(self, draft):
        """Avant Odoo, qui ne ferait que noter le refus dans son journal. Un refus annule
        l'enregistrement de cette vente : la caisse la garde, et la renverra."""
        if draft or self.state == "cancel":
            return super()._process_saved_order(draft)
        self._quinc_verifie_vente()
        return super(PosOrder, self.with_context(
            **{CLE_VERIFIEE: MARQUE_VERIFIEE}))._process_saved_order(draft)

    @api.model_create_multi
    def create(self, vals_list):
        ventes = super().create(vals_list)
        encaissees = ventes.filtered(lambda vente: vente.state not in EN_COURS)
        encaissees._quinc_verifie_vente()
        if encaissees and _appel_du_client(self.env):
            self._quinc_refuse_l_encaissement()
        return ventes

    def write(self, vals):
        en_cours = (self.filtered(lambda vente: vente.state in EN_COURS)
                    if vals.get("state") else self.browse())
        if _appel_du_client(self.env):
            self._quinc_verifie_le_reglement(vals)
        resultat = super().write(vals)
        en_cours.filtered(lambda vente: vente.state not in EN_COURS)._quinc_verifie_vente()
        return resultat

    def _quinc_verifie_le_reglement(self, vals):
        """Hors propriétaire, une vente devient payée par la caisse seule, et ce qu'elle a
        encaissé ne change plus."""
        for vente in self.sudo():
            if (vals.get("state") in ENCAISSEES and vente.state != vals["state"]
                    and not en_encaissement(self.env) and not en_traitement(self)):
                self._quinc_refuse_l_encaissement()
            if vente.state not in ENCAISSEES:
                continue
            for nom in sorted(CHAMPS_DU_REGLEMENT & vals.keys()):
                if vals[nom] if nom == "payment_ids" else _change(vente, nom, vals[nom]):
                    raise AccessError(self.env._(
                        "La vente %(vente)s est encaissée : « %(libelle)s » (%(champ)s) ne "
                        "change plus. Faites un retour à la caisse, ou demandez au "
                        "propriétaire.", vente=vente.pos_reference or vente.name, champ=nom,
                        libelle=self._fields[nom].get_description(
                            self.env, ["string"])["string"]))

    def _quinc_refuse_l_encaissement(self):
        raise AccessError(self.env._("Une vente s'encaisse à la caisse, avec son paiement."))

    def _quinc_verifie_vente(self):
        """Refuse une vente dont un prix ou une remise dépasse ce que peut accorder
        l'utilisateur connecté à la caisse. Le nom de vendeur que porte la commande vient
        du navigateur : il ne compte pas."""
        if self.env.su or self.env.context.get(CLE_VERIFIEE) is MARQUE_VERIFIEE:
            return
        self.check_access("write")
        for vente in self.sudo():
            # Tout ce qui décide du prix part de la session : le reste de la commande vient
            # de la caisse (voir pos_session.py et pos_config.py).
            plafond = self.env.user._quinc_remise_permise(
                vente.session_id.config_id.company_id)
            if plafond is None:
                continue
            if vente.session_id.state == "closed":
                raise AccessError(self.env._(
                    "La caisse de cette vente est clôturée : seul le propriétaire en change "
                    "encore les montants."))
            perimees = vente.lines.browse()
            for ligne in vente.lines:
                if ligne._quinc_verifie_prix(plafond):
                    perimees |= ligne
            vente._quinc_verifie_total()
            if perimees:
                vente._quinc_signale_ancien_prix(perimees)

    def _quinc_verifie_total(self):
        # Le serveur n'a pas recalculé ces montants : ils viennent de la caisse.
        self.ensure_one()
        ecart = abs(self.amount_total - sum(self.lines.mapped("price_subtotal_incl")))
        marge = (self.currency_id.rounding * (len(self.lines) + 1)
                 + self._quinc_arrondi_de_caisse())
        if ecart > marge:
            raise AccessError(self.env._(
                "Le total de la vente ne correspond pas à ses articles."))

    def _quinc_signale_ancien_prix(self, lignes):
        self.ensure_one()
        articles = ", ".join(lignes.product_id.mapped("display_name"))
        _logger.warning("Vente %s encaissée à un ancien prix : %s.",
                        self.pos_reference or self.name, articles)
        # Une note, et non un message : Odoo refuserait celui d'un vendeur sans adresse
        # e-mail, et la vente avec.
        self._message_log(body=self.env._(
            "Vente encaissée à un ancien prix (%s) : le prix ou le tarif a changé pendant que "
            "la caisse était ouverte. Rechargez la page de la caisse pour qu'elle prenne le "
            "nouveau.", articles))

    def _quinc_ouverture(self):
        """Quand la caisse a chargé ses prix. La date de la vente, elle, vient du navigateur :
        elle ne compte pas."""
        self.ensure_one()
        return self.session_id.start_at or self.session_id.create_date
