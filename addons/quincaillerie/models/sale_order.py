"""Le magasin des devis, et la livraison prévue qui suit le devis que le vendeur modifie.

Hors propriétaire, un devis est toujours dans l'un des magasins de l'utilisateur. Les
règles d'accès (quinc_rules.xml) lui cachent les autres ; ce qu'elles ne voient pas à
l'écriture, la valeur nouvelle, est contrôlé ici.

Le vendeur n'a aucune écriture sur le stock. Quand Odoo reporte sur la livraison
un changement du devis (quantité, date, adresse, annulation, encaissement), les
méthodes ci-dessous l'annoncent dans le contexte, et stock.picking et stock.move
l'appliquent (voir `_quinc_livraisons_du_devis`). Un appel direct sur la
livraison reste refusé.
"""
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_round

from .account_move import aujourd_hui, verifie_responsable
from .ecriture_directe import Marque, contexte_neuf, sans_defauts
from .product import _change, _decide_seul

# Le contexte peut venir du navigateur. La marque est donc reconnue par son
# identité (`is`) : aucune valeur reçue de l'extérieur n'est cet objet.
CLE_FLUX_DEVIS = "quinc_flux_devis"
MARQUE_FLUX_DEVIS = Marque("flux-devis")

# Pendant qu'Odoo remet lui-même les prix au tarif, ou reprend un prix déjà accordé.
CLE_PRIX = "quinc_prix_du_tarif"
MARQUE_PRIX = Marque("prix-du-tarif")

# La date d'un devis choisit les périodes d'un tarif : hors propriétaire, c'est maintenant,
# au temps près de remplir l'écran.
TOLERANCE_DATE = timedelta(hours=1)

# Ce dont dépend le prix d'une ligne de devis ou d'un article optionnel. Les écrire
# déclenche le contrôle ; les autres champs ne changent pas ce que paie le client.
CHAMPS_DU_PRIX = {
    "price_unit", "discount", "product_id", "order_id", "product_uom", "product_uom_qty",
    "product_packaging_id", "product_packaging_qty", "product_no_variant_attribute_value_ids",
    "combo_item_id", "linked_line_id", "is_downpayment", "quantity", "uom_id", "tax_id"}


def _marge_d_arrondi(prix):
    """Le prix est enregistré au centième, et la remise au centième de pour cent."""
    return max(0.01, abs(prix) / 10000)


def _appel_du_client(env):
    """Vrai si un autre que le propriétaire écrit avec ses propres droits."""
    return not env.su and not _decide_seul(env)


def _prix_controles(env):
    """Faux pendant qu'Odoo remet lui-même les prix au tarif, ou qu'il écrit en
    superutilisateur pour quelqu'un d'autre que le propriétaire."""
    return (env.context.get(CLE_PRIX) is not MARQUE_PRIX
            and (not env.su or _decide_seul(env)))


def _prix_net(ligne):
    return ligne.price_unit * (1 - ligne.discount / 100)


def _net_permis(net, tarif, plafond):
    """Vrai si l'utilisateur peut accorder lui-même ce prix : celui du tarif, ou, pour le
    responsable, un prix plus haut ou plus bas dans la limite de son plafond."""
    marge = _marge_d_arrondi(tarif)
    if plafond is None:
        return True
    if plafond:
        return net >= tarif * (1 - plafond / 100) - marge
    return abs(net - tarif) <= marge


def _releve_les_prix(lignes, vals):
    """L'état des lignes avant l'écriture ; `None` si elle ne touche pas aux prix."""
    if not _prix_controles(lignes.env) or not CHAMPS_DU_PRIX & vals.keys():
        return None
    releve = {}
    for ligne in lignes.sudo():
        # Seul un prix que le serveur a contrôlé peut être repris ensuite.
        if ligne._quinc_a_un_prix() and ligne._quinc_prix_est_verifie():
            releve[ligne.id] = {
                "devis": ligne.order_id, "article": ligne.product_id,
                "unite": ligne[ligne._quinc_unite], "prix": ligne.price_unit,
                "remise": ligne.discount, "taxes": ligne._quinc_taxes(),
                "tarif": ligne._quinc_prix_du_tarif()[0],
                "net": _prix_net(ligne), "par": ligne.quinc_prix_verifie["par"]}
    return releve


def _prix_deja_accorde(ligne, avant, tarif, affiche):
    """Vrai si la ligne garde la remise qu'un autre lui avait accordée : le vendeur change
    la quantité d'une ligne remisée sans perdre ni étendre la remise."""
    if (not avant or avant["devis"] != ligne.order_id
            or avant["article"] != ligne.product_id
            or avant["unite"] != ligne[ligne._quinc_unite]
            or avant["remise"] != ligne.discount):
        return False
    marge = _marge_d_arrondi(tarif)
    # Le prix est le même, ou Odoo vient de le reprendre du tarif.
    if ligne.price_unit != avant["prix"] and abs(ligne.price_unit - affiche) > marge:
        return False
    # Et l'écart avec le tarif n'a pas grandi.
    return _prix_net(ligne) * avant["tarif"] >= (avant["net"] - marge) * tarif


def _verifie_les_prix(lignes, avant=None):
    """Refuse, après l'écriture, un prix que l'utilisateur ne peut pas accorder ; note les
    autres, avec celui qui les a accordés."""
    env = lignes.env
    if not _prix_controles(env):
        return
    for ligne in lignes.sudo():
        if not ligne._quinc_a_un_prix():
            ligne._quinc_note_le_prix(False)
            continue
        plafond = env.user._quinc_remise_permise(ligne.order_id.company_id)
        if plafond is None:
            ligne._quinc_note_le_prix(env.uid)
            continue
        if ligne[ligne._quinc_quantite] < 0:
            raise AccessError(env._(
                "« %s » : une quantité négative revient à une remise. Un retour se fait à la "
                "caisse ; sinon, demandez au propriétaire.", ligne.product_id.display_name))
        releve = (avant or {}).get(ligne.id)
        if not ligne._quinc_taxes_permises(releve):
            ligne._quinc_refuse_les_taxes()
        tarif, affiche = ligne._quinc_prix_du_tarif()
        if _net_permis(_prix_net(ligne), tarif, plafond):
            ligne._quinc_note_le_prix(env.uid)
            continue
        if _prix_deja_accorde(ligne, releve, tarif, affiche):
            ligne._quinc_note_le_prix(releve["par"])
            continue
        article = ligne.product_id.display_name
        if plafond:
            raise AccessError(env._(
                "« %(article)s » : un responsable accorde au plus %(plafond)g %% de remise sur "
                "le tarif du client (%(tarif)s). Au-delà, demandez au propriétaire.",
                article=article, plafond=plafond, tarif=ligne.order_id.currency_id.format(tarif)))
        raise AccessError(env._(
            "« %(article)s » : le prix est celui du tarif du client (%(tarif)s). Seul un "
            "responsable le change ou accorde une remise.",
            article=article, tarif=ligne.order_id.currency_id.format(tarif)))


def _refuse_les_acomptes(env):
    raise AccessError(env._("Les acomptes se font avec le propriétaire."))


def _verifie_la_note(modele, vals_list):
    if not modele.env.su and any("quinc_prix_verifie" in vals for vals in vals_list):
        raise AccessError(modele.env._("Seul le serveur note les prix qu'il a contrôlés."))


def _sans_les_prix(lignes, vals_list, default):
    """Une copie prend le tarif et les taxes du jour : une remise valait pour l'original."""
    env = lignes.env
    if not _prix_controles(env) or env.user._quinc_remise_permise(env.company) is None:
        return vals_list
    for vals in vals_list:
        for champ in {"price_unit", "technical_price_unit", "discount",
                      "tax_id"} - (default or {}).keys():
            vals.pop(champ, None)
    return vals_list


def _verifie_devis_accessibles(enregistrements, devis):
    """Refuse de rattacher ces enregistrements à un devis d'un autre magasin."""
    env = enregistrements.env
    if not env.su and env.user._quinc_est_cloisonne():
        devis.with_env(env).check_access("write")


def _magasins_proposes(modele):
    """Domaine des magasins où l'utilisateur peut faire un devis : un confort d'écran, le
    contrôle est dans `_check_quinc_magasin`."""
    utilisateur = modele.env.user
    return ([("id", "in", utilisateur.quinc_warehouse_ids.ids)]
            if utilisateur._quinc_est_cloisonne() else [])


class QuincPrixVerifie(models.AbstractModel):
    """Le dernier prix que le serveur a contrôlé sur une ligne de devis ou un article
    optionnel. Un prix « déjà accordé » se juge sur cette note, jamais sur la seule valeur
    de la ligne : l'utilisateur a pu l'y mettre par un autre chemin."""
    _name = "quinc.prix.verifie"
    _description = "Prix contrôlé par le serveur"

    # L'état contrôlé, et l'utilisateur qui l'a accordé (`par`). Écrit par le serveur seul.
    quinc_prix_verifie = fields.Json("Prix contrôlé", copy=False, readonly=True)

    def _quinc_etat_du_prix(self):
        return {"devis": self.order_id.id, "article": self.product_id.id,
                "unite": self[self._quinc_unite].id,
                "prix": float_round(self.price_unit, precision_digits=2),
                "remise": float_round(self.discount, precision_digits=2),
                "taxes": self._quinc_taxes()}

    def _quinc_prix_est_verifie(self):
        note = self.quinc_prix_verifie
        # Les taxes manquent aux notes prises avant qu'elles ne soient contrôlées.
        return bool(note) and self._quinc_etat_du_prix() == {
            "taxes": self._quinc_taxes(),
            **{cle: valeur for cle, valeur in note.items() if cle != "par"}}

    def _quinc_taxes(self):
        """Les identifiants des taxes de la ligne. Un article optionnel n'en a pas encore."""
        return []

    def _quinc_taxes_permises(self, avant):
        """`avant` : l'état de la ligne avant l'écriture, si le serveur l'avait contrôlé."""
        return True

    def _quinc_note_le_prix(self, par):
        """`par` : qui a accordé ce prix ; faux s'il n'y a pas de prix à noter. L'appelant
        vient de le contrôler."""
        self.ensure_one()
        note = {**self._quinc_etat_du_prix(), "par": par} if par else False
        if (self.quinc_prix_verifie or False) != note:
            self.sudo().write({"quinc_prix_verifie": note})

    def _quinc_note_les_prix_du_tarif(self):
        """Après qu'Odoo a remis ces lignes au tarif. Celles qu'il a laissées, parce que
        facturées, gardent leur note."""
        for ligne in self.sudo():
            if ligne._quinc_a_un_prix() and _net_permis(
                    _prix_net(ligne), ligne._quinc_prix_du_tarif()[0], 0):
                ligne._quinc_note_le_prix(self.env.uid)


class SaleOrder(models.Model):
    _inherit = "sale.order"

    warehouse_id = fields.Many2one(domain=_magasins_proposes)

    quinc_prix_reserves = fields.Boolean(
        compute="_compute_quinc_prix_reserves",
        help="L'utilisateur ne change ni les prix, ni les remises, ni le tarif : ses écrans "
             "les grisent.")
    quinc_taxes_reservees = fields.Boolean(
        compute="_compute_quinc_prix_reserves",
        help="L'utilisateur ne change ni les taxes, ni la position fiscale.")

    @api.depends("company_id")
    @api.depends_context("uid")
    def _compute_quinc_prix_reserves(self):
        for devis in self:
            plafond = self.env.user._quinc_remise_permise(
                devis.company_id or self.env.company)
            devis.quinc_prix_reserves = plafond == 0
            devis.quinc_taxes_reservees = plafond is not None

    def _compute_warehouse_id(self):
        """Odoo prend le magasin du vendeur du devis, qui est souvent celui du client :
        ce peut être un vendeur de l'autre magasin. Ici, c'est celui de l'utilisateur, et
        changer de vendeur ne déplace pas le devis."""
        utilisateur = self.env.user
        if not utilisateur._quinc_est_cloisonne():
            return super()._compute_warehouse_id()
        for devis in self:
            if devis.warehouse_id.company_id != devis.company_id:
                devis.warehouse_id = utilisateur._quinc_magasin_pour(devis.company_id)

    @api.constrains("warehouse_id", "company_id")
    def _check_quinc_magasin(self):
        utilisateur = self.env.user
        if self.env.su or not utilisateur._quinc_est_cloisonne():
            return
        for devis in self.sudo():
            if devis.warehouse_id not in utilisateur.quinc_warehouse_ids:
                raise AccessError(self.env._(
                    "Un devis se fait dans l'un de vos magasins (%s).",
                    ", ".join(utilisateur.quinc_warehouse_ids.mapped("name"))
                    or self.env._("aucun ne vous est attribué")))

    @api.constrains("procurement_group_id")
    def _check_quinc_groupe(self):
        # Le groupe relie une commande à ses livraisons : jamais à celles d'une autre, ni
        # à un transfert. Voir aussi procurement_group.py.
        if self.env.su or not self.env.user._quinc_est_cloisonne():
            return
        if any(devis.procurement_group_id.sale_id != devis
               for devis in self.sudo() if devis.procurement_group_id):
            raise AccessError(self.env._(
                "Ce groupe de livraison n'est pas celui de cette commande."))

    def _quinc_est_engage(self):
        """Vrai si la commande est confirmée, ou si sa marchandise est déjà réservée ou
        sortie, quel que soit l'état qu'on lui a donné."""
        self.ensure_one()
        return self.state == "sale" or any(
            transfert.state != "cancel" for transfert in self.sudo().picking_ids)

    def _quinc_verifie_magasin_fige(self, magasin_id):
        """La marchandise part du magasin où la commande a été confirmée."""
        if self.env.su or not self.env.user._quinc_est_cloisonne():
            return
        self.check_access("write")
        if any(devis.warehouse_id.id != magasin_id and devis._quinc_est_engage()
               for devis in self):
            raise AccessError(self.env._(
                "Seul le propriétaire change le magasin d'une commande confirmée."))

    def write(self, values):
        if "warehouse_id" in values:
            self._quinc_verifie_magasin_fige(values["warehouse_id"])
        avant = {}
        if _prix_controles(self.env) and {
                "partner_id", "pricelist_id", "partner_shipping_id",
                "fiscal_position_id"} & values.keys():
            avant = {devis.id: (devis.partner_id, devis.pricelist_id, devis.fiscal_position_id)
                     for devis in self.sudo()}
        if "date_order" in values and any(
                _change(devis, "date_order", values["date_order"]) for devis in self.sudo()):
            self._quinc_verifie_la_date(fields.Datetime.to_datetime(values["date_order"]))
        resultat = super(SaleOrder, self.with_context(
            **{CLE_FLUX_DEVIS: MARQUE_FLUX_DEVIS})).write(values)
        for devis in self.browse(avant):
            client, tarif, position = avant[devis.id]
            if devis.fiscal_position_id != position:
                devis._quinc_verifie_la_position()
            # Selon la position fiscale, un prix taxes comprises change aussi.
            taxes_a_revoir = (
                devis.partner_id != client or devis.fiscal_position_id != position)
            if taxes_a_revoir or devis.pricelist_id != tarif:
                devis._quinc_suit_le_tarif(
                    choisi="pricelist_id" in values and devis.pricelist_id != tarif)
            if taxes_a_revoir:
                devis._quinc_suit_les_taxes()
        return resultat

    @api.model_create_multi
    def create(self, vals_list):
        commandes = super().create(vals_list)
        if _prix_controles(self.env):
            for devis in commandes:
                devis._quinc_verifie_la_date(devis.date_order)
                devis._quinc_verifie_le_tarif()
                devis._quinc_verifie_la_position()
        return commandes

    def _quinc_verifie_la_date(self, date):
        if _appel_du_client(self.env) and (
                not date or abs(date - fields.Datetime.now()) > TOLERANCE_DATE):
            raise AccessError(self.env._(
                "La date d'un devis est celle du jour : elle peut changer les prix. Seul le "
                "propriétaire en choisit une autre."))

    def copy_data(self, default=None):
        vals_list = super().copy_data(default=default)
        if (_prix_controles(self.env)
                and self.env.user._quinc_remise_permise(self.env.company) is not None):
            for vals in vals_list:
                for champ in {"pricelist_id", "fiscal_position_id"} - (default or {}).keys():
                    vals.pop(champ, None)
        return vals_list

    def _quinc_tarif_du_client(self):
        self.ensure_one()
        return self.sudo().partner_id.with_company(self.company_id).property_product_pricelist

    def _quinc_verifie_le_tarif(self):
        """Le vendeur ne choisit pas le tarif : c'est celui du client."""
        self.ensure_one()
        if (self.env.user._quinc_remise_permise(self.company_id) == 0
                and self.sudo().pricelist_id != self._quinc_tarif_du_client()):
            raise AccessError(self.env._(
                "Le tarif du devis est celui du client. Seul un responsable en choisit un "
                "autre."))

    def _quinc_suit_le_tarif(self, choisi):
        """Après un changement de client ou de tarif : remet au tarif les prix que
        l'utilisateur n'aurait pas pu accorder. `choisi` : il a demandé ce tarif-là."""
        self.ensure_one()
        plafond = self.env.user._quinc_remise_permise(self.company_id)
        if plafond is None:
            return
        # L'utilisateur vient de modifier ce devis : ses droits sont déjà vérifiés.
        devis = self.sudo()
        if choisi or devis.state == "sale":
            self._quinc_verifie_le_tarif()
        elif plafond == 0:
            devis.pricelist_id = self._quinc_tarif_du_client()
        for lignes in (devis.order_line, devis.sale_order_option_ids):
            for ligne in lignes:
                if ligne._quinc_a_un_prix() and not _net_permis(
                        _prix_net(ligne), ligne._quinc_prix_du_tarif()[0], plafond):
                    if devis.state == "sale":
                        raise AccessError(self.env._(
                            "Les prix de cette commande confirmée ont été accordés à son "
                            "client : seul un responsable la passe à un autre."))
                    ligne._quinc_remet_au_tarif()

    def _quinc_verifie_la_position(self):
        """Elle remplace ou retire des taxes : hors propriétaire, c'est celle du client."""
        self.ensure_one()
        if self.env.user._quinc_remise_permise(self.company_id) is None:
            return
        devis = self.sudo()
        client, livraison = devis.partner_id, devis.partner_shipping_id
        if livraison.commercial_partner_id != client.commercial_partner_id:
            # Livrer chez un client exonéré n'exonère pas celui qui achète.
            livraison = None
        if devis.fiscal_position_id != devis.env["account.fiscal.position"].with_company(
                devis.company_id)._get_fiscal_position(client, livraison):
            raise AccessError(self.env._(
                "La position fiscale du devis est celle du client et de ses adresses. Seul le "
                "propriétaire en choisit une autre."))

    def _quinc_suit_les_taxes(self):
        """Après un changement de client ou de position fiscale : les taxes que le
        propriétaire avait choisies valaient pour l'ancien."""
        self.ensure_one()
        if self.env.user._quinc_remise_permise(self.company_id) is None:
            return
        for ligne in self.order_line:
            attendues = ligne.sudo()._quinc_taxes_de_l_article()
            if not ligne.sudo()._quinc_a_un_prix() or ligne.sudo().tax_id == attendues:
                continue
            if self.state == "sale":
                ligne._quinc_refuse_les_taxes()
            ligne.tax_id = attendues

    def _recompute_prices(self):
        resultat = super(SaleOrder, self.with_context(
            **{CLE_PRIX: MARQUE_PRIX}))._recompute_prices()
        self.order_line._quinc_note_les_prix_du_tarif()
        return resultat

    def _action_cancel(self):
        return super(SaleOrder, self.with_context(
            **{CLE_FLUX_DEVIS: MARQUE_FLUX_DEVIS}))._action_cancel()

    # --- La facture ---

    def _prepare_invoice(self):
        return {**super()._prepare_invoice(), "quinc_warehouse_id": self.warehouse_id.id}

    def _get_invoice_grouping_keys(self):
        # Une facture, un magasin : même le propriétaire n'en réunit pas deux.
        return super()._get_invoice_grouping_keys() + ["quinc_warehouse_id"]

    def action_quinc_creer_facture(self):
        """Le responsable du magasin facture ce qui est livré de ces commandes, et pas encore
        facturé. La facture est validée : lui ne pourrait pas la compléter."""
        self.check_access("write")
        magasins = self.sudo().warehouse_id
        verifie_responsable(self.env, magasins, self.env._(
            "Seul le responsable du magasin, ou le propriétaire, crée une facture."))
        if any(commande.state != "sale" for commande in self):
            raise UserError(self.env._("Seule une commande confirmée se facture."))
        factures = self._quinc_facture_le_livre().with_env(self.env)
        action = {
            "type": "ir.actions.act_window", "res_model": "account.move",
            "name": self.env._("Factures"), "context": {"create": False}}
        if len(factures) == 1:
            return {**action, "view_mode": "form", "res_id": factures.id}
        return {**action, "view_mode": "list,form", "domain": [("id", "in", factures.ids)]}

    def _quinc_facture_le_livre(self):
        """L'appelant a contrôlé l'utilisateur et les commandes."""
        commandes = contexte_neuf(self).sudo()
        # `final` déduit un acompte, et ce qui est revenu depuis la dernière facture.
        factures = commandes._create_invoices(final=True)
        if any(facture.move_type != "out_invoice" or facture.amount_total <= 0
               for facture in factures):
            raise UserError(self.env._(
                "Le total à facturer n'est pas positif. S'il y a un avoir à faire au client, "
                "seul le propriétaire le fait."))
        factures.invoice_date = aujourd_hui(factures)
        factures.action_post()
        return factures


class SaleOrderLine(models.Model):
    _name = "sale.order.line"
    _inherit = ["sale.order.line", "quinc.prix.verifie"]

    _quinc_unite = "product_uom"
    _quinc_quantite = "product_uom_qty"

    def _quinc_a_un_prix(self):
        """Une ligne d'acompte n'a pas de tarif : voir `_quinc_verifie_acomptes`."""
        return bool(self.product_id) and not self.display_type and not self.is_downpayment

    def _quinc_taxes(self):
        return sorted(self.tax_id.ids)

    def _quinc_taxes_de_l_article(self):
        """Celles qu'Odoo met lui-même sur la ligne (voir son `_compute_tax_id`)."""
        self.ensure_one()
        if self.product_type == "combo":
            return self.env["account.tax"]
        ligne = self.with_company(self.company_id)
        return ligne.order_id.fiscal_position_id.map_tax(
            ligne.product_id.taxes_id._filter_taxes_by_company(ligne.company_id))

    def _quinc_taxes_permises(self, avant):
        # Une ligne garde aussi celles qu'elle avait, sur le même devis et pour le même
        # article : l'article a pu en changer depuis, ou le propriétaire les choisir.
        return self.tax_id == self._quinc_taxes_de_l_article() or bool(avant) and (
            avant["devis"] == self.order_id and avant["article"] == self.product_id
            and avant["taxes"] == self._quinc_taxes())

    def _quinc_refuse_les_taxes(self):
        raise AccessError(self.env._(
            "« %s » : les taxes sont celles de l'article, selon la position fiscale du client. "
            "Seul le propriétaire en choisit d'autres.", self.product_id.display_name))

    def _quinc_verifie_acomptes(self, vals=None):
        """Hors propriétaire, aucune ligne d'acompte ne se crée ni ne se modifie, et aucune
        ligne sans article ne porte de montant. `vals` : ce qui va être écrit ; sans lui,
        les lignes viennent d'être créées, valeurs par défaut comprises."""
        if not _appel_du_client(self.env):
            return
        for ligne in self.sudo():
            if vals is None:
                refusee = ligne.is_downpayment or not (ligne.product_id or ligne.display_type)
            elif ligne.is_downpayment:
                refusee = any(
                    self._fields[nom].type == "one2many" or _change(ligne, nom, valeur)
                    for nom, valeur in vals.items()
                    if nom in self._fields and nom not in ("name", "sequence"))
            else:
                refusee = vals.get("is_downpayment")
            if refusee:
                _refuse_les_acomptes(self.env)

    def _quinc_vient_d_un_lot(self):
        """Vrai si cette ligne est bien l'un des choix du menu composé auquel elle est liée.
        Odoo ne le vérifie qu'à l'écriture de `combo_item_id`, pas à celle de l'article."""
        lot = self._get_linked_line()
        return (lot.order_id == self.order_id
                and self.combo_item_id.product_id == self.product_id
                and self.combo_item_id in lot.product_template_id.combo_ids.combo_item_ids)

    def _quinc_prix_du_tarif(self):
        """Le prix net que donne le tarif du devis, et celui qu'Odoo met sur la ligne, dont
        une remise de la liste de prix peut rester à déduire."""
        self.ensure_one()
        ligne = self.with_company(self.company_id)
        # Champ non enregistré, qu'Odoo ne recalcule pas quand le devis change de tarif.
        ligne.invalidate_recordset(["pricelist_item_id"], flush=False)
        if ligne.product_type == "combo" or ligne._quinc_vient_d_un_lot():
            net = affiche = ligne._get_display_price()
        else:
            net = ligne._get_pricelist_price()
            affiche = ligne._get_display_price_ignore_combo()
        taxes = ligne.product_id.taxes_id._filter_taxes_by_company(ligne.company_id)
        return tuple(
            ligne.product_id._get_tax_included_unit_price_from_price(
                prix, product_taxes=taxes,
                fiscal_position=ligne.order_id.fiscal_position_id)
            for prix in (net, affiche))

    def _quinc_remet_au_tarif(self):
        ligne = self.with_context(
            force_price_recomputation=True, **{CLE_PRIX: MARQUE_PRIX})
        ligne.invalidate_recordset(["pricelist_item_id"], flush=False)
        ligne._compute_price_unit()
        ligne.discount = 0
        ligne._compute_discount()
        self._quinc_note_les_prix_du_tarif()

    @api.model_create_multi
    def create(self, vals_list):
        _verifie_la_note(self, vals_list)
        lignes = super().create(vals_list)
        # Une valeur par défaut du contexte a pu la remplir.
        lignes.sudo().filtered("quinc_prix_verifie").quinc_prix_verifie = False
        lignes._quinc_verifie_acomptes()
        _verifie_les_prix(lignes)
        return lignes

    def copy_data(self, default=None):
        return _sans_les_prix(self, super().copy_data(default=default), default)

    @api.constrains("order_id", "route_id")
    def _check_quinc_magasin(self):
        _verifie_devis_accessibles(self, self.sudo().order_id)
        if self._quinc_parties_d_ailleurs():
            raise AccessError(self.env._(
                "Cette route ferait partir la marchandise de l'autre magasin."))

    def _quinc_parties_d_ailleurs(self):
        """Les lignes dont la route fait partir la marchandise d'un magasin qui n'est pas à
        l'utilisateur : une route choisie sur la ligne l'emporte sur le magasin du devis."""
        utilisateur = self.env.user
        if self.env.su or not utilisateur._quinc_est_cloisonne():
            return self.browse()
        return self.sudo().filtered(
            lambda ligne: ligne.route_id
            and ligne.warehouse_id - utilisateur.quinc_warehouse_ids).with_env(self.env)

    def _action_launch_stock_rule(self, previous_product_uom_qty=False):
        # Une route posée par le propriétaire. Odoo refuserait aussi, mais sans dire
        # pourquoi : l'utilisateur ne peut pas créer de livraison dans l'autre magasin.
        ailleurs = self.filtered(
            lambda ligne: ligne.state == "sale")._quinc_parties_d_ailleurs()
        if ailleurs:
            raise AccessError(self.env._(
                "La route choisie pour « %s » fait partir la marchandise de l'autre magasin : "
                "seul le propriétaire peut confirmer ou modifier cette vente.",
                ", ".join(ailleurs.product_id.mapped("display_name"))))
        return super()._action_launch_stock_rule(
            previous_product_uom_qty=previous_product_uom_qty)

    def write(self, values):
        _verifie_la_note(self, [values])
        self._quinc_verifie_acomptes(values)
        avant = _releve_les_prix(self, values)
        resultat = super(SaleOrderLine, self.with_context(
            **{CLE_FLUX_DEVIS: MARQUE_FLUX_DEVIS})).write(values)
        if avant is not None:
            _verifie_les_prix(self, avant)
        return resultat


class SaleOrderOption(models.Model):
    _name = "sale.order.option"
    _inherit = ["sale.order.option", "quinc.prix.verifie"]

    _quinc_unite = "uom_id"
    _quinc_quantite = "quantity"

    def _quinc_a_un_prix(self):
        return bool(self.product_id and self.order_id)

    def _quinc_prix_du_tarif(self):
        """Voir la ligne de devis : c'est ce que l'article optionnel deviendrait."""
        self.ensure_one()
        ligne = self.env["sale.order.line"].new(self._get_values_to_add_to_order())
        prix = ligne._quinc_prix_du_tarif()
        # Elle ne doit pas rester dans le devis en mémoire.
        ligne.order_id = False
        return prix

    def _quinc_remet_au_tarif(self):
        option = self.with_context(
            force_price_recomputation=True, **{CLE_PRIX: MARQUE_PRIX})
        option.discount = 0
        option._compute_price_unit()
        option._compute_discount()
        self._quinc_note_les_prix_du_tarif()

    @api.model_create_multi
    def create(self, vals_list):
        _verifie_la_note(self, vals_list)
        options = super().create(vals_list)
        options.sudo().filtered("quinc_prix_verifie").quinc_prix_verifie = False
        _verifie_les_prix(options)
        return options

    def write(self, vals):
        _verifie_la_note(self, [vals])
        avant = _releve_les_prix(self, vals)
        resultat = super().write(vals)
        if avant is not None:
            _verifie_les_prix(self, avant)
        return resultat

    def copy_data(self, default=None):
        return _sans_les_prix(self, super().copy_data(default=default), default)

    def add_option_to_order(self):
        # Son prix a été contrôlé quand on l'a mis au devis : la ligne en reprend la note. Le
        # contexte du navigateur, lui, ne complète pas la ligne.
        option = self.sudo()
        if not option._quinc_prix_est_verifie():
            return super().add_option_to_order()
        ligne = super(SaleOrderOption, sans_defauts(self).with_context(
            **{CLE_PRIX: MARQUE_PRIX})).add_option_to_order()
        ligne.sudo()._quinc_note_le_prix(option.quinc_prix_verifie["par"])
        return ligne.with_env(self.env)

    @api.constrains("order_id")
    def _check_quinc_magasin(self):
        _verifie_devis_accessibles(self, self.sudo().order_id)


class SaleAdvancePaymentInv(models.TransientModel):
    _inherit = "sale.advance.payment.inv"

    def _create_invoices(self, sale_orders):
        if not _decide_seul(self.env):
            if self.advance_payment_method != "delivered":
                _refuse_les_acomptes(self.env)
            raise AccessError(self.env._(
                "Le responsable du magasin facture par le bouton « Créer la facture » de la "
                "commande ; cet assistant est réservé au propriétaire."))
        return super()._create_invoices(sale_orders)
