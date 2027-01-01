from odoo import api, fields, models
from odoo.exceptions import AccessError

from .product import _change, _decide_seul
from .res_users import ROLES_DE_MAGASIN
from .sale_order import _appel_du_client

# Le tarif du client, tel qu'on le lit et tel qu'Odoo l'enregistre.
CHAMPS_DU_TARIF = {"property_product_pricelist", "specific_property_product_pricelist"}

# Le plafond de crédit ; décocher le second remet le premier à sa valeur par défaut.
CHAMPS_DU_PLAFOND = {"credit_limit", "use_partner_credit_limit"}
# D'où vient et où part la marchandise de ce contact : ailleurs, elle sortirait du stock sans
# être comptée comme livrée.
CHAMPS_DU_TRAJET = {"property_stock_customer", "property_stock_supplier"}
# Où vont ses factures en comptabilité, quand elles sont dues, et avec quelles taxes.
CHAMPS_COMPTABLES = {
    "property_account_receivable_id", "property_account_payable_id",
    "property_account_position_id", "property_payment_term_id",
    "property_supplier_payment_term_id"}
# Ceux qui lisent les champs de crédit d'Odoo, et tous nos rôles.
LECTEURS_DU_PLAFOND = (
    f"account.group_account_invoice,account.group_account_readonly,{ROLES_DE_MAGASIN}")


class ResPartner(models.Model):
    _inherit = "res.partner"

    # Un client a une seule dette pour les deux magasins, que le vendeur doit pouvoir lui
    # dire. Odoo la réserve à la comptabilité, et l'additionne sans règle d'accès.
    credit = fields.Monetary(
        groups="account.group_account_invoice,account.group_account_readonly,"
               "quincaillerie.group_quinc_vendeur")

    # Tous les rôles lisent le plafond ; seul le propriétaire l'écrit (voir `write`).
    credit_limit = fields.Float(groups=LECTEURS_DU_PLAFOND)
    use_partner_credit_limit = fields.Boolean(groups=LECTEURS_DU_PLAFOND)
    quinc_dette = fields.Monetary(
        "Dette du client", compute="_compute_quinc_dette", groups=LECTEURS_DU_PLAFOND,
        help="Ce qu'il doit dans les deux magasins : factures ouvertes et commandes confirmées "
             "pas encore facturées.")

    # --- La dette ---

    @api.depends_context("company")
    def _compute_credit_to_invoice(self):
        """Remplace le calcul d'Odoo. Le sien déduit d'une commande tout ticket de caisse qui
        la cite, même en brouillon ou impayé, et deux fois ce qui est payé en partie ; il
        oublie aussi une commande annulée après livraison."""
        montants = self._origin._quinc_a_facturer()
        for client in self:
            client.credit_to_invoice = montants.get(client._origin.id, 0)

    def _quinc_a_facturer(self, sauf=None):
        """Ce que doivent ces clients pour leurs commandes, pas encore facturé, dans tous les
        magasins, par identifiant ; `sauf` : des commandes à ne pas compter."""
        commandes = self.env["sale.order"].sudo().with_context(active_test=False).search([
            ("company_id", "=", self.env.company.id),
            ("id", "not in", sauf.ids if sauf else []),
            ("partner_invoice_id", "any", [("commercial_partner_id", "in", self.ids)]),
            "|", ("state", "=", "sale"),
            ("picking_ids", "any", [("state", "!=", "cancel")])])
        montants = dict.fromkeys(self.ids, 0)
        for commande in commandes:
            payeur = commande.partner_invoice_id.commercial_partner_id
            montants[payeur.id] += commande._quinc_montant_du()
        return montants

    def _quinc_dettes(self, sauf=None):
        """La dette de chacun de ces clients (des sociétés, pas leurs contacts), par
        identifiant, factures ouvertes comprises. Compte ce que l'utilisateur ne voit pas :
        l'appelant n'en montre que le total, à qui peut lire ce client."""
        clients = self.sudo()
        # Champ non enregistré, qu'Odoo ne recalcule pas après une facture.
        clients.invalidate_recordset(["credit"], flush=False)
        a_facturer = clients._quinc_a_facturer(sauf)
        return {client.id: client.credit + a_facturer[client.id] for client in clients}

    @api.depends_context("company")
    def _compute_quinc_dette(self):
        self.check_access("read")
        dettes = self.sudo().commercial_partner_id._origin._quinc_dettes()
        for client in self:
            client.quinc_dette = dettes.get(client.sudo().commercial_partner_id._origin.id, 0)

    def _quinc_reserve_la_dette(self):
        """Deux magasins ne donnent pas en même temps le même reste de crédit : écrire la
        fiche fait recommencer par Odoo celui des deux qui arrive second."""
        self.env.cr.execute(
            "UPDATE res_partner SET credit_limit = credit_limit WHERE id IN %s",
            [tuple(self.ids)])

    # --- Ce que chacun écrit ---

    def _quinc_refuse_le_plafond(self):
        raise AccessError(self.env._(
            "Seul le propriétaire accorde ou change le plafond de crédit d'un client."))

    def _quinc_refuse_le_trajet(self):
        raise AccessError(self.env._(
            "Seul le propriétaire choisit les emplacements de stock d'un contact."))

    def _quinc_refuse_la_comptabilite(self, champ):
        raise AccessError(self.env._(
            "Seul le propriétaire choisit « %(libelle)s » (%(champ)s) sur la fiche d'un contact : "
            "ses factures en dépendent.", champ=champ,
            libelle=self._fields[champ].get_description(self.env, ["string"])["string"]))

    def _quinc_releve_les_plafonds(self):
        """La société de chaque contact, et s'il a un plafond quelque part."""
        clients = self.sudo()
        societes = self.env["res.company"].sudo().search([])
        return {client.id: (client.commercial_partner_id, any(
            client.with_company(societe).credit_limit for societe in societes))
            for client in clients}

    def _quinc_verifie_les_rattachements(self, avant):
        """Un contact reprend le plafond de sa société, et le garde quand il la quitte : l'en
        détacher donnerait un second plafond, ou en sortirait une dette."""
        for client in self.sudo():
            societe, plafond = avant[client.id]
            if plafond and client.commercial_partner_id != societe:
                raise AccessError(self.env._(
                    "« %s » a un plafond de crédit : seul le propriétaire change la société "
                    "dont il dépend.", client.display_name))

    def _quinc_choisit_le_tarif(self):
        return self.env.su or _decide_seul(self.env) or self.env.user.has_group(
            "quincaillerie.group_quinc_responsable")

    def _quinc_refuse_le_tarif(self):
        raise AccessError(self.env._("Seul un responsable choisit le tarif d'un client."))

    @api.model_create_multi
    def create(self, vals_list):
        clients = super().create(vals_list)
        if not clients._quinc_choisit_le_tarif():
            # Un contact prend le tarif de son entreprise.
            for client in clients.sudo():
                tarif = client.specific_property_product_pricelist
                societe = client.commercial_partner_id - client
                if tarif and tarif != societe.specific_property_product_pricelist:
                    self._quinc_refuse_le_tarif()
        if _appel_du_client(self.env):
            defaut = self._fields["credit_limit"].get_company_dependent_fallback(self)
            for client in clients.sudo():
                societe = client.commercial_partner_id - client
                if client.credit_limit != (societe.credit_limit if societe else defaut):
                    self._quinc_refuse_le_plafond()
            for champ in CHAMPS_DU_TRAJET:
                defaut = self._fields[champ].get_company_dependent_fallback(self)
                if any(client[champ].id != defaut.id for client in clients.sudo()):
                    self._quinc_refuse_le_trajet()
            for champ in sorted(CHAMPS_COMPTABLES):
                defaut = self._fields[champ].get_company_dependent_fallback(self)
                for client in clients.sudo():
                    # Un contact prend les réglages de sa société.
                    societe = client.commercial_partner_id - client
                    if client[champ].id != (societe[champ] if societe else defaut).id:
                        self._quinc_refuse_la_comptabilite(champ)
        return clients

    def write(self, vals):
        champs = CHAMPS_DU_TARIF & vals.keys()
        if champs and not self._quinc_choisit_le_tarif() and any(
                _change(client, champ, vals[champ])
                for client in self.sudo() for champ in champs):
            self._quinc_refuse_le_tarif()
        if not _appel_du_client(self.env):
            return super().write(vals)
        if any(_change(client, champ, vals[champ]) for client in self.sudo()
               for champ in CHAMPS_DU_PLAFOND & vals.keys()):
            self._quinc_refuse_le_plafond()
        if any(_change(client, champ, vals[champ]) for client in self.sudo()
               for champ in CHAMPS_DU_TRAJET & vals.keys()):
            self._quinc_refuse_le_trajet()
        for champ in sorted(CHAMPS_COMPTABLES & vals.keys()):
            if any(_change(client, champ, vals[champ]) for client in self.sudo()):
                self._quinc_refuse_la_comptabilite(champ)
        if not {"parent_id", "is_company", "commercial_partner_id"} & vals.keys():
            return super().write(vals)
        avant = self._quinc_releve_les_plafonds()
        resultat = super().write(vals)
        self._quinc_verifie_les_rattachements(avant)
        return resultat

    def copy_data(self, default=None):
        vals_list = super().copy_data(default=default)
        retires = set() if self._quinc_choisit_le_tarif() else set(CHAMPS_DU_TARIF)
        if _appel_du_client(self.env):
            retires |= CHAMPS_COMPTABLES
        for vals in vals_list:
            for champ in retires - (default or {}).keys():
                vals.pop(champ, None)
        return vals_list
