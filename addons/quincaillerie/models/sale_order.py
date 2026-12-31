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
from odoo import api, fields, models
from odoo.exceptions import AccessError

from .ecriture_directe import Marque

# Le contexte peut venir du navigateur. La marque est donc reconnue par son
# identité (`is`) : aucune valeur reçue de l'extérieur n'est cet objet.
CLE_FLUX_DEVIS = "quinc_flux_devis"
MARQUE_FLUX_DEVIS = Marque("flux-devis")

# Pendant qu'Odoo remet lui-même les prix au tarif, ou reprend un prix déjà accordé.
CLE_PRIX = "quinc_prix_du_tarif"
MARQUE_PRIX = Marque("prix-du-tarif")
# Pendant que la caisse enregistre une vente : elle écrit les acomptes sur le devis.
CLE_CAISSE = "quinc_caisse"
MARQUE_CAISSE = Marque("caisse")

# Ce dont dépend le prix d'une ligne de devis ou d'un article optionnel. Les écrire
# déclenche le contrôle ; les autres champs ne changent pas ce que paie le client.
CHAMPS_DU_PRIX = {
    "price_unit", "discount", "product_id", "order_id", "product_uom", "product_uom_qty",
    "product_packaging_id", "product_packaging_qty", "product_no_variant_attribute_value_ids",
    "combo_item_id", "linked_line_id", "is_downpayment", "quantity", "uom_id"}


def _marge_d_arrondi(prix):
    """Le prix est enregistré au centième, et la remise au centième de pour cent."""
    return max(0.01, abs(prix) / 10000)


def _prix_controles(env):
    return not env.su and env.context.get(CLE_PRIX) is not MARQUE_PRIX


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
        if ligne._quinc_a_un_prix():
            tarif = ligne._quinc_prix_du_tarif()[0]
            releve[ligne.id] = {
                "article": ligne.product_id, "unite": ligne[ligne._quinc_unite],
                "prix": ligne.price_unit, "remise": ligne.discount, "tarif": tarif,
                "net": _prix_net(ligne)}
    return releve


def _prix_deja_accorde(ligne, avant, tarif, affiche):
    """Vrai si la ligne garde la remise qu'un autre lui avait accordée : le vendeur change
    la quantité d'une ligne remisée sans perdre ni étendre la remise."""
    if (not avant or avant["article"] != ligne.product_id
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
    """Refuse, après l'écriture, un prix que l'utilisateur ne peut pas accorder."""
    env = lignes.env
    if not _prix_controles(env):
        return
    for ligne in lignes.sudo():
        plafond = env.user._quinc_remise_permise(ligne.order_id.company_id)
        if (plafond is None or not ligne._quinc_a_un_prix()
                or not avant and ligne._quinc_acompte_neuf()):
            continue
        tarif, affiche = ligne._quinc_prix_du_tarif()
        if (_net_permis(_prix_net(ligne), tarif, plafond)
                or _prix_deja_accorde(ligne, (avant or {}).get(ligne.id), tarif, affiche)):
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


def _sans_les_prix(lignes, vals_list, default):
    """Une copie prend le tarif du jour : la remise valait pour l'original."""
    env = lignes.env
    if not _prix_controles(env) or env.user._quinc_remise_permise(env.company) is None:
        return vals_list
    for vals in vals_list:
        for champ in {"price_unit", "technical_price_unit", "discount"} - (default or {}).keys():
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


class SaleOrder(models.Model):
    _inherit = "sale.order"

    warehouse_id = fields.Many2one(domain=_magasins_proposes)

    quinc_prix_reserves = fields.Boolean(
        compute="_compute_quinc_prix_reserves",
        help="L'utilisateur ne change ni les prix, ni les remises, ni le tarif : ses écrans "
             "les grisent.")

    @api.depends("company_id")
    @api.depends_context("uid")
    def _compute_quinc_prix_reserves(self):
        for devis in self:
            devis.quinc_prix_reserves = self.env.user._quinc_remise_permise(
                devis.company_id or self.env.company) == 0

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
        if _prix_controles(self.env) and {"partner_id", "pricelist_id"} & values.keys():
            avant = {devis.id: (devis.partner_id, devis.pricelist_id) for devis in self.sudo()}
        resultat = super(SaleOrder, self.with_context(
            **{CLE_FLUX_DEVIS: MARQUE_FLUX_DEVIS})).write(values)
        for devis in self.browse(avant):
            client, tarif = avant[devis.id]
            if (devis.partner_id, devis.pricelist_id) != (client, tarif):
                devis._quinc_suit_le_tarif(
                    choisi="pricelist_id" in values and devis.pricelist_id != tarif)
        return resultat

    @api.model_create_multi
    def create(self, vals_list):
        commandes = super().create(vals_list)
        if _prix_controles(self.env):
            for devis in commandes:
                devis._quinc_verifie_le_tarif()
        return commandes

    def copy_data(self, default=None):
        vals_list = super().copy_data(default=default)
        if (_prix_controles(self.env) and "pricelist_id" not in (default or {})
                and self.env.user._quinc_remise_permise(self.env.company) is not None):
            for vals in vals_list:
                vals.pop("pricelist_id", None)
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
                if ligne._quinc_a_un_prix() and not ligne._quinc_acompte_neuf() and not (
                        _net_permis(_prix_net(ligne), ligne._quinc_prix_du_tarif()[0], plafond)):
                    if devis.state == "sale":
                        raise AccessError(self.env._(
                            "Les prix de cette commande confirmée ont été accordés à son "
                            "client : seul un responsable la passe à un autre."))
                    ligne._quinc_remet_au_tarif()

    def _recompute_prices(self):
        return super(SaleOrder, self.with_context(
            **{CLE_PRIX: MARQUE_PRIX}))._recompute_prices()

    def _action_cancel(self):
        return super(SaleOrder, self.with_context(
            **{CLE_FLUX_DEVIS: MARQUE_FLUX_DEVIS}))._action_cancel()


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    _quinc_unite = "product_uom"

    def _quinc_a_un_prix(self):
        return bool(self.product_id) and not self.display_type

    def _quinc_acompte_neuf(self):
        """Un acompte n'a pas de tarif. Sa ligne ne compte pas dans le total du devis, et ne
        se déduit qu'une fois encaissée : son montant ne se change plus ensuite."""
        return self.is_downpayment and not self.product_uom_qty and self.price_unit >= 0

    def _quinc_prix_du_tarif(self):
        """Le prix net que donne le tarif du devis, et celui qu'Odoo met sur la ligne, dont
        une remise de la liste de prix peut rester à déduire."""
        self.ensure_one()
        ligne = self.with_company(self.company_id)
        # Champ non enregistré, qu'Odoo ne recalcule pas quand le devis change de tarif.
        ligne.invalidate_recordset(["pricelist_item_id"], flush=False)
        affiche = ligne._get_display_price()
        en_lot = ligne.product_type == "combo" or ligne.combo_item_id
        net = affiche if en_lot else ligne._get_pricelist_price()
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

    @api.model_create_multi
    def create(self, vals_list):
        lignes = super().create(vals_list)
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
        avant = _releve_les_prix(self, values)
        resultat = super(SaleOrderLine, self.with_context(
            **{CLE_FLUX_DEVIS: MARQUE_FLUX_DEVIS})).write(values)
        if avant is not None and self.env.context.get(CLE_CAISSE) is not MARQUE_CAISSE:
            _verifie_les_prix(self, avant)
        return resultat


class SaleOrderOption(models.Model):
    _inherit = "sale.order.option"

    _quinc_unite = "uom_id"

    def _quinc_a_un_prix(self):
        return bool(self.product_id and self.order_id)

    def _quinc_acompte_neuf(self):
        return False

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

    @api.model_create_multi
    def create(self, vals_list):
        options = super().create(vals_list)
        _verifie_les_prix(options)
        return options

    def write(self, vals):
        avant = _releve_les_prix(self, vals)
        resultat = super().write(vals)
        if avant is not None:
            _verifie_les_prix(self, avant)
        return resultat

    def copy_data(self, default=None):
        return _sans_les_prix(self, super().copy_data(default=default), default)

    def add_option_to_order(self):
        # Son prix a été contrôlé quand on l'a mis au devis.
        ligne = super(SaleOrderOption, self.with_context(
            **{CLE_PRIX: MARQUE_PRIX})).add_option_to_order()
        return ligne.with_env(self.env)

    @api.constrains("order_id")
    def _check_quinc_magasin(self):
        _verifie_devis_accessibles(self, self.sudo().order_id)
