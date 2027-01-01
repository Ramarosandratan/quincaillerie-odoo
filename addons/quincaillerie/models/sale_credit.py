"""Le plafond de crédit d'une commande : ce que le client en doit, le contrôle, et la
validation du responsable.

Le contrôle se fait quand une commande devient confirmée ou grossit, quel que soit le chemin
(`_quinc_suit_le_credit`). La dette du client, toutes commandes comprises, est dans
res_partner.py ; les devis, leur magasin et leurs prix, dans sale_order.py.
"""
from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_compare

from .ecriture_directe import Marque
from .product import _change, _decide_seul
from .res_users import ROLES_DE_MAGASIN
from .sale_order import CHAMPS_DU_PRIX, _appel_du_client, _prix_net

# Posée pendant que la caisse enregistre ses ventes : le devis qu'elle vient d'encaisser se
# confirme, et ce qui a été payé n'est pas à crédit.
CLE_ENCAISSEMENT = "quinc_encaissement"
MARQUE_ENCAISSEMENT = Marque("encaissement")

# La validation d'un dépassement du plafond de crédit. Écrite par le serveur seul.
CHAMPS_DE_VALIDATION = (
    "quinc_credit_valide_par", "quinc_credit_valide_le", "quinc_credit_valide_note")

# Ce dont dépend le montant que doit le client d'une commande.
CHAMPS_DU_CREDIT = {
    "state", "order_line", "partner_id", "partner_invoice_id", "fiscal_position_id"}

# Ce qu'Odoo tire des livraisons et des factures : la dette en dépend.
CHAMPS_CALCULES = {"qty_delivered", "qty_delivered_method", "qty_invoiced"}

CLE_SUIVI_CREDIT = "quinc_suivi_credit"


class SuiviCredit:
    """Posé dans le contexte pendant l'écriture d'un devis : ses lignes ne sont contrôlées
    qu'à la fin, toutes ensemble. Le navigateur ne peut pas envoyer un tel objet."""
    __slots__ = ("ids",)

    def __init__(self, devis):
        self.ids = frozenset(devis.ids)

    @classmethod
    def hors_suivi(cls, devis):
        suivi = devis.env.context.get(CLE_SUIVI_CREDIT)
        return devis.filtered(lambda d: d.id not in suivi.ids) if isinstance(suivi, cls) else devis


class SaleOrder(models.Model):
    _inherit = "sale.order"

    quinc_client_dette = fields.Monetary(
        "Dette du client", related="partner_invoice_id.quinc_dette", groups=ROLES_DE_MAGASIN)
    quinc_client_plafond = fields.Float(
        "Plafond de crédit", related="partner_invoice_id.commercial_partner_id.credit_limit",
        groups=ROLES_DE_MAGASIN)
    quinc_depasse_plafond = fields.Boolean(
        "Dépasse le plafond de crédit", compute="_compute_quinc_depasse_plafond",
        groups=ROLES_DE_MAGASIN)
    quinc_credit_valide_par = fields.Many2one(
        "res.users", string="Crédit validé par", readonly=True, copy=False, tracking=True)
    quinc_credit_valide_le = fields.Datetime("Crédit validé le", readonly=True, copy=False)
    # Ce qui a été validé : le client, celui qui paie, et le montant.
    quinc_credit_valide_note = fields.Json("Crédit validé", readonly=True, copy=False)

    def write(self, values):
        self._quinc_verifie_la_validation([values])
        credit = self._quinc_releve_le_credit() if CHAMPS_DU_CREDIT & values.keys() else {}
        resultat = super(SaleOrder, self.with_context(
            **{CLE_SUIVI_CREDIT: SuiviCredit(self)})).write(values)
        self._quinc_suit_le_credit(credit)
        return resultat

    @api.model_create_multi
    def create(self, vals_list):
        self._quinc_verifie_la_validation(vals_list)
        commandes = super().create(vals_list)
        # Une valeur par défaut du contexte a pu remplir ces champs.
        commandes._quinc_oublie_la_validation()
        commandes._quinc_suit_le_credit(
            {devis.id: {"etat": False} for devis in commandes})
        return commandes

    def _quinc_parties(self):
        """Celui qui achète et celui qui paie, chacun par sa société."""
        self.ensure_one()
        return (self.partner_id.commercial_partner_id,
                self.partner_invoice_id.commercial_partner_id)

    def _quinc_montant_du(self, confirme=False, encaisse=True):
        """Ce que doit encore le client pour cette commande, hors factures déjà émises, dans la
        monnaie de la société. `confirme` : ce qu'il devrait si on la confirmait ; `encaisse` :
        déduire ce qui a été payé à la caisse.

        Calculé sur les quantités et les prix, jamais sur un total enregistré, qu'un appel
        technique pourrait changer. Une commande annulée, ou remise en devis à la main, compte
        encore pour ce qui est livré ou en route."""
        self.ensure_one()
        entiere = confirme or self.state == "sale" or any(
            transfert.state not in ("done", "cancel") for transfert in self.picking_ids)
        montant = 0
        for ligne in self.order_line:
            if ligne.display_type:
                continue
            quantite = max(ligne.product_uom_qty if entiere else 0, ligne.qty_delivered)
            if encaisse:
                payees = ligne.pos_order_line_ids._quinc_reglees(ligne.product_id)
                if ligne.is_downpayment:
                    montant -= sum(payees.mapped("price_subtotal_incl"))
                else:
                    quantite -= sum(
                        ligne._convert_qty(ligne, vendue.qty, "p2s") for vendue in payees)
            montant += ligne._quinc_montant_ttc(quantite) - ligne.amount_invoiced
        societe = self.company_id or self.env.company
        return self.currency_id._convert(
            max(montant, 0), societe.currency_id, societe, fields.Date.context_today(self))

    @api.depends("state", "company_id", "partner_id", "partner_invoice_id",
                 "order_line.price_total")
    def _compute_quinc_depasse_plafond(self):
        for devis in self.sudo():
            devis.quinc_depasse_plafond = False
            if devis.state not in ("draft", "sent") or not devis.partner_invoice_id:
                continue
            montant = devis._quinc_montant_du(confirme=True)
            client, payeur = devis._quinc_parties()
            payeur = payeur._origin.with_company(devis.company_id)
            dette = payeur._quinc_dettes(sauf=devis._origin)[payeur.id]
            devis.quinc_depasse_plafond = devis.company_id.currency_id.compare_amounts(
                montant, 0) > 0 and (
                    client._origin != payeur or devis.company_id.currency_id.compare_amounts(
                        dette + montant, payeur.credit_limit) > 0)

    def _quinc_releve_le_credit(self):
        """L'état de ces devis avant une écriture qui peut changer ce que doit le client."""
        return {devis.id: {
            "etat": devis.state, "engage": devis._quinc_est_engage(),
            "parties": devis._quinc_parties(),
            "montant": devis._quinc_montant_du() if devis.state == "sale" else 0,
        } for devis in self.sudo()}

    def _quinc_suit_le_credit(self, avant):
        """Après l'écriture. Toute commande qui devient confirmée, par le bouton, par un appel
        technique ou par la signature du client, doit tenir dans le plafond ; hors propriétaire,
        une commande confirmée ne le dépasse pas non plus en grossissant."""
        a_controler = self.browse()
        for devis in self.browse(avant).sudo():
            releve = avant[devis.id]
            if (releve.get("engage") and devis._quinc_parties() != releve["parties"]
                    and _appel_du_client(self.env)):
                raise AccessError(self.env._(
                    "La commande %s est confirmée : sa dette ne passe pas à un autre client. "
                    "Annulez-la et refaites un devis, ou demandez au propriétaire.", devis.name))
            if devis.quinc_credit_valide_par and (
                    releve["etat"] == "sale" and devis.state != "sale"
                    or not devis._quinc_credit_est_valide()):
                devis._quinc_oublie_la_validation()
            if devis.state == "sale" and (
                    releve["etat"] != "sale" and self.env.uid != SUPERUSER_ID
                    or _appel_du_client(self.env) and devis.currency_id.compare_amounts(
                        devis._quinc_montant_du(), releve.get("montant", 0)) > 0):
                a_controler |= devis
        nouvelles = a_controler.filtered(lambda devis: avant[devis.id]["etat"] != "sale")
        a_controler._quinc_controle_le_credit(nouvelles)

    def _quinc_controle_le_credit(self, nouvelles):
        """Refuse ces commandes, déjà dans leur nouvel état, si la dette dépasse le plafond et
        que personne ne l'a validé. L'appelant a les droits d'écriture ; la dette compte ce que
        l'utilisateur ne voit pas, il n'en lit que le total."""
        au_comptant = self.env.context.get(CLE_ENCAISSEMENT) is MARQUE_ENCAISSEMENT
        for (societe, payeur), commandes in self.sudo().grouped(
                lambda devis: (devis.company_id, devis._quinc_parties()[1])).items():
            montants = {
                devis: devis._quinc_montant_du(
                    encaisse=au_comptant or devis not in nouvelles)
                for devis in commandes}
            a_credit = commandes.filtered(
                lambda devis: societe.currency_id.compare_amounts(montants[devis], 0) > 0
                and not devis._quinc_credit_est_valide())
            if not a_credit:
                continue
            payeur = payeur.with_company(societe)
            payeur._quinc_reserve_la_dette()
            ailleurs = payeur._quinc_dettes(sauf=commandes)[payeur.id]
            total = ailleurs + sum(montants.values())
            valeurs = {
                "devis": ", ".join(a_credit.mapped("name")), "client": payeur.display_name}
            if any(devis._quinc_parties()[0] != payeur for devis in a_credit):
                raise UserError(self.env._(
                    "Plafond de crédit dépassé : à faire valider par le responsable.\n"
                    "%(devis)s est facturé à « %(client)s », qui n'est pas celui qui achète.",
                    **valeurs))
            if societe.currency_id.compare_amounts(total, payeur.credit_limit) <= 0:
                continue
            monnaie = societe.currency_id
            valeurs.update(
                dette=monnaie.format(ailleurs), plafond=monnaie.format(payeur.credit_limit),
                montant=monnaie.format(total - ailleurs))
            if a_credit <= nouvelles:
                raise UserError(self.env._(
                    "Plafond de crédit dépassé : à faire valider par le responsable.\n"
                    "« %(client)s » doit déjà %(dette)s, son plafond est de %(plafond)s, et "
                    "%(devis)s ajoute %(montant)s à crédit. Le responsable du magasin ouvre le "
                    "devis et clique sur « Valider le crédit ».", **valeurs))
            raise UserError(self.env._(
                "Plafond de crédit dépassé : à faire valider par le responsable.\n"
                "« %(client)s » doit %(dette)s par ailleurs, son plafond est de %(plafond)s, et "
                "%(devis)s passerait à %(montant)s. Faites un autre devis pour le supplément.",
                **valeurs))

    def _quinc_etat_du_credit(self):
        client, payeur = self._quinc_parties()
        return {"client": client.id, "payeur": payeur.id}

    def _quinc_montant_total(self):
        """Sans déduire ce qui est facturé ou encaissé depuis."""
        return sum(
            ligne._quinc_montant_ttc(ligne.product_uom_qty)
            for ligne in self.order_line if not ligne.display_type)

    def _quinc_credit_est_valide(self):
        """Vrai si un responsable a validé ce client pour ce montant, ou un plus grand."""
        self.ensure_one()
        note = self.quinc_credit_valide_note
        return bool(self.quinc_credit_valide_par and note) and (
            self._quinc_etat_du_credit().items() <= note.items()
            and self.currency_id.compare_amounts(
                self._quinc_montant_total(), note["montant"]) <= 0)

    def _quinc_verifie_la_validation(self, vals_list):
        """`self` : les commandes écrites, ou vide à la création. Même au propriétaire : il
        valide par le bouton, à son nom et à la date du jour. L'effacer est refusé aussi, la
        commande garderait son crédit sans personne pour en répondre."""
        if not self.env.su and any(
                any(_change(devis, champ, vals[champ]) for devis in self.sudo())
                if self else vals[champ]
                for vals in vals_list for champ in CHAMPS_DE_VALIDATION if champ in vals):
            raise AccessError(self.env._(
                "Seul le bouton « Valider le crédit » enregistre une validation."))

    def _quinc_oublie_la_validation(self):
        valides = self.sudo().filtered(
            lambda devis: any(devis[champ] for champ in CHAMPS_DE_VALIDATION))
        if valides:
            valides.write(dict.fromkeys(CHAMPS_DE_VALIDATION, False))

    def action_quinc_valider_credit(self):
        """Le responsable du magasin accorde le crédit de ces devis, et les confirme."""
        self.check_access("write")
        utilisateur = self.env.user
        if not _decide_seul(self.env) and (
                not utilisateur.has_group("quincaillerie.group_quinc_responsable")
                or self.sudo().warehouse_id - utilisateur.quinc_warehouse_ids):
            raise AccessError(self.env._(
                "Seul le responsable du magasin, ou le propriétaire, valide un crédit."))
        for devis in self.sudo():
            devis.write({
                "quinc_credit_valide_par": utilisateur.id,
                "quinc_credit_valide_le": fields.Datetime.now(),
                "quinc_credit_valide_note": {
                    **devis._quinc_etat_du_credit(), "montant": devis._quinc_montant_total()}})
        return self.action_confirm()


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    def _quinc_montant_ttc(self, quantite):
        """Le montant de cette quantité, au prix de la ligne."""
        self.ensure_one()
        return self.tax_id.compute_all(
            _prix_net(self), currency=self.currency_id, quantity=quantite,
            product=self.product_id, partner=self.order_id.partner_shipping_id
        )["total_included"]

    def _quinc_verifie_ce_qui_est_du(self, vals):
        """Hors propriétaire, on ne fait pas disparaître ce que doit le client : la quantité
        livrée et les factures viennent d'Odoo, et une ligne qui a une livraison garde son
        article et sa commande."""
        if not _appel_du_client(self.env):
            return
        for ligne in self.sudo():
            champs = CHAMPS_CALCULES | {"invoice_lines"}
            if any(mouvement.state != "cancel" for mouvement in ligne.move_ids):
                champs |= {"order_id", "product_id"}
            for nom in sorted(champs & vals.keys()):
                if _change(ligne, nom, vals[nom]):
                    raise AccessError(self.env._(
                        "« %(article)s » : « %(libelle)s » (%(champ)s) ne se change pas à la "
                        "main, ce que doit le client en dépend.",
                        article=ligne.product_id.display_name, champ=nom,
                        libelle=self._fields[nom].get_description(
                            self.env, ["string"])["string"]))

    @api.model_create_multi
    def create(self, vals_list):
        lignes = super().create(vals_list)
        # Les lignes, et non les valeurs reçues : une valeur par défaut a pu les remplir.
        # `qty_delivered_method`, lui, est toujours recalculé à la création.
        if _appel_du_client(self.env) and any(
                ligne.invoice_lines or ligne.qty_delivered or ligne.qty_invoiced
                for ligne in lignes.sudo()):
            raise AccessError(self.env._(
                "Une ligne neuve n'a encore ni livraison ni facture."))
        devis = SuiviCredit.hors_suivi(lignes.order_id)
        devis._quinc_suit_le_credit({d.id: {"etat": d.state} for d in devis.sudo()})
        return lignes

    def write(self, values):
        self._quinc_verifie_ce_qui_est_du(values)
        credit = {}
        if (CHAMPS_DU_PRIX | {"tax_id"}) & values.keys():
            devis = self.order_id | self.order_id.browse(values.get("order_id") or [])
            credit = SuiviCredit.hors_suivi(devis)._quinc_releve_le_credit()
        resultat = super().write(values)
        self.env["sale.order"]._quinc_suit_le_credit(credit)
        return resultat

    def _quinc_trop_livree(self):
        """Vrai si les livraisons faites, retours déduits, dépassent la commande. Comparé
        aussi dans l'unité de l'article : un demi-rouleau de trop disparaîtrait dans
        l'arrondi du rouleau."""
        self.ensure_one()
        if float_compare(self.qty_delivered, self.product_uom_qty,
                         precision_rounding=self.product_uom.rounding) > 0:
            return True
        unite = self.product_id.uom_id

        def sorti(mouvements):
            return sum(m.product_uom._compute_quantity(m.quantity, unite, round=False)
                       for m in mouvements if m.state == "done")

        # Odoo ne compte pas la relivraison d'un retour non déduit de la commande : elle
        # ne fait que remplacer ce qui est revenu.
        relivres = self.move_ids.filtered(
            lambda m: m.state == "done" and m.origin_returned_move_id and not m.to_refund
            and not m.scrapped and m.location_dest_id._is_outgoing())
        for retour in relivres.origin_returned_move_id:
            if float_compare(
                    sorti(relivres.filtered(lambda m: m.origin_returned_move_id == retour)),
                    sorti(retour), precision_rounding=unite.rounding) > 0:
                return True
        sorties, retours = self._get_outgoing_incoming_moves()
        livre = sorti(sorties) - sorti(retours)
        commande = self.product_uom._compute_quantity(self.product_uom_qty, unite)
        return float_compare(livre, commande, precision_rounding=unite.rounding) > 0

    def unlink(self):
        if _appel_du_client(self.env) and any(
                mouvement.state != "cancel" for mouvement in self.sudo().move_ids):
            raise AccessError(self.env._(
                "Une ligne livrée ou en cours de livraison ne se supprime pas : mettez sa "
                "quantité à zéro, ou annulez la commande."))
        return super().unlink()
