from itertools import permutations

from odoo import api, fields, models
from odoo.exceptions import AccessError

from .decisions_proprietaire import CLE_TARIF_AU, TarifAu
from .pos_payment import ENCAISSEES
from .product import GROUPE_PROPRIETAIRE, _change
from .sale_order import (
    _appel_du_client, _marge_d_arrondi, _prix_net, _refuse_les_acomptes,
    _verifie_devis_accessibles)

# Ce que paie le client.
CHAMPS_DU_PRIX = {
    "product_id", "qty", "price_unit", "discount", "price_subtotal", "price_subtotal_incl",
    "tax_ids", "order_id", "refunded_orderline_id", "combo_parent_id", "combo_line_ids"}

# Ce qui justifie ce prix : les détacher permettrait de se servir deux fois du même devis ou
# du même ticket.
LIENS_DU_PRIX = {
    "order_id", "sale_order_origin_id", "sale_order_line_id", "refunded_orderline_id"}


class PosOrderLine(models.Model):
    _inherit = "pos.order.line"

    total_cost = fields.Float(groups=GROUPE_PROPRIETAIRE)
    margin = fields.Monetary(groups=GROUPE_PROPRIETAIRE)
    margin_percent = fields.Float(groups=GROUPE_PROPRIETAIRE)

    @api.constrains("sale_order_origin_id", "sale_order_line_id")
    def _check_quinc_devis(self):
        # Encaisser un devis change ses quantités livrées et annule sa livraison, en
        # superutilisateur (voir pos_order.py).
        lignes = self.sudo()
        _verifie_devis_accessibles(
            self, lignes.sale_order_origin_id | lignes.sale_order_line_id.order_id)

    def _compute_total_cost(self, stock_moves):
        # Calcul du système à partir du prix d'achat (voir stock_move.py).
        return super(PosOrderLine, self.sudo())._compute_total_cost(
            stock_moves and stock_moves.sudo())

    # --- Les prix et les remises : voir `_quinc_verifie_vente` (pos_order.py) ---

    @api.model_create_multi
    def create(self, vals_list):
        lignes = super().create(vals_list)
        encaissees = lignes.order_id.filtered(lambda vente: vente.state in ENCAISSEES)
        # Le motif précis d'abord : un prix refusé, une caisse clôturée.
        encaissees._quinc_verifie_vente()
        if encaissees and _appel_du_client(self.env):
            self._quinc_refuse_de_changer()
        return lignes

    def write(self, vals):
        if _appel_du_client(self.env):
            figes = (CHAMPS_DU_PRIX | LIENS_DU_PRIX) & vals.keys()
            cible = self.order_id.browse(vals.get("order_id") or []).sudo()
            for ligne in self.sudo():
                if (ligne.order_id.state in ENCAISSEES or cible.state in ENCAISSEES) and any(
                        _change(ligne, nom, vals[nom]) for nom in figes):
                    self._quinc_refuse_de_changer()
        return super().write(vals)

    def _quinc_refuse_de_changer(self):
        raise AccessError(self.env._(
            "Une vente encaissée garde ses articles, ses prix, son devis et son ticket "
            "d'origine. Faites un retour à la caisse, ou demandez au propriétaire."))

    def _quinc_reglees(self, article):
        """Parmi ces ventes, celles de cet article qui ont été payées à la caisse, et leurs
        retours."""
        return (self | self.refund_orderline_ids).filtered(
            lambda ligne: ligne.product_id == article and ligne.order_id.state in ENCAISSEES
            and ligne.order_id._quinc_est_reglee())

    def _quinc_verifie_prix(self, plafond):
        """Refuse la ligne si son prix net n'est pas celui que permet ce plafond. Renvoie
        vrai si elle n'est admise qu'au prix qu'avait l'article à l'ouverture de la caisse.

        Aucun article n'y échappe, pourboire compris : ce projet n'en a pas."""
        self.ensure_one()
        if (self.sale_order_line_id.is_downpayment or self.product_id
                and self.product_id == self.order_id.session_id.config_id.down_payment_product_id):
            _refuse_les_acomptes(self.env)
        self._quinc_verifie_taxes()
        self._quinc_verifie_montant()
        if not self.qty:
            return False
        net = _prix_net(self)
        if self.qty < 0:
            return self._quinc_verifie_retour(net, plafond)
        lot = self.combo_parent_id
        if lot and lot._quinc_supplement_du_lot() is not None:
            return False  # Son prix se juge avec celui du lot.
        supplement = 0
        if self.combo_line_ids:
            supplement = self._quinc_supplement_du_lot()
            if supplement is not None:
                # Le prix d'un lot est réparti sur ses articles, arrondi pour chacun.
                net += sum(map(_prix_net, self.combo_line_ids))
        marge = self.currency_id.rounding * len(self.combo_line_ids)
        convenu = self._quinc_prix_convenu()
        for perime in (False, True):
            tarifs = [prix + (supplement or 0)
                      for prix in self._quinc_prix_des_tarifs(plafond, perime)]
            admis = [prix * (1 - plafond / 100) for prix in tarifs]
            if not perime:
                actuel = min(tarifs)
                if convenu is not None:
                    admis.append(convenu)
            ecarts = [(net - prix, _marge_d_arrondi(prix) + marge) for prix in admis]
            # Le responsable peut aussi vendre plus cher ; le vendeur, au prix juste.
            if any(abs(ecart) <= tolere or plafond and ecart > 0 for ecart, tolere in ecarts):
                return perime
        self._quinc_refuse_le_prix(plafond, actuel)

    def _quinc_verifie_retour(self, net, plafond):
        """Un retour ne se rembourse pas plus cher que l'article n'a été vendu. Sans son
        ticket, au plus au tarif, seulement pour un article qui revient en stock, et jamais
        avec une vente : sinon ce serait une remise que rien ne montre."""
        paye = self._quinc_prix_paye()
        if paye is not None:
            if net <= paye + _marge_d_arrondi(paye):
                return False
        elif not self.product_id.is_storable:
            raise AccessError(self.env._(
                "« %s » n'est pas suivi en stock : il se rembourse à partir de son ticket.",
                self.product_id.display_name))
        elif any(ligne.qty > 0 for ligne in self.order_id.lines):
            raise AccessError(self.env._(
                "« %s » : un retour sans son ticket ne se mélange pas à une vente. Faites-le "
                "seul, ou à partir du ticket d'origine.", self.product_id.display_name))
        else:
            for perime in (False, True):
                paye = max(self._quinc_prix_des_tarifs(plafond, perime))
                if net <= paye + _marge_d_arrondi(paye):
                    return perime
        self._quinc_refuse_le_prix(plafond, paye)

    def _quinc_refuse_le_prix(self, plafond, tarif):
        valeurs = {"article": self.product_id.display_name, "plafond": plafond,
                   "tarif": self.currency_id.format(tarif)}
        if self.qty < 0:
            raise AccessError(self.env._(
                "« %(article)s » : un retour se rembourse au plus au prix payé.", **valeurs))
        if plafond:
            raise AccessError(self.env._(
                "« %(article)s » : un responsable accorde au plus %(plafond)g %% de remise sur "
                "le tarif (%(tarif)s). Au-delà, demandez au propriétaire.", **valeurs))
        raise AccessError(self.env._(
            "« %(article)s » : le prix est celui du tarif (%(tarif)s). Seul un responsable "
            "accorde une remise ou change un prix.", **valeurs))

    def _quinc_verifie_taxes(self):
        """Les taxes et la position fiscale viennent de la caisse. C'est leur résultat, ce que
        paie le client, qui est contrôlé."""
        if self.tax_ids_after_fiscal_position not in self._quinc_taxes_admises():
            raise AccessError(self.env._(
                "« %s » : les taxes sont celles de l'article, selon la position fiscale du "
                "client. Rechargez la page de la caisse si elles viennent de changer ; sinon, "
                "demandez au propriétaire.", self.product_id.display_name))

    def _quinc_taxes_admises(self):
        """Celles du ticket que l'on rend ou du devis que l'on encaisse, sinon celles de
        l'article : une liste de jeux de taxes."""
        if self.qty < 0 and self._quinc_prix_paye() is not None:
            return [self.refunded_orderline_id.tax_ids_after_fiscal_position]
        if self._quinc_prix_convenu() is not None:
            devis = self.sale_order_line_id
            position = devis.order_id.fiscal_position_id
            # La caisse l'applique aux taxes du devis, et le serveur à celles de la caisse.
            return [position.map_tax(position.map_tax(devis.tax_id))]
        config = self.order_id.session_id.config_id
        connues = config.fiscal_position_ids
        du_client = self.order_id.partner_id.with_company(
            config.company_id).property_account_position_id
        positions = [du_client] if du_client else []
        if not du_client & connues:
            # La caisse prend alors la sienne.
            positions.append(config.default_fiscal_position_id & connues)
        taxes = self.product_id.taxes_id._filter_taxes_by_company(config.company_id)
        return [position.map_tax(taxes) for position in positions]

    def _quinc_verifie_montant(self):
        """Le sous-total vient de la caisse : il doit être celui du prix et de la remise."""
        taxes = self.tax_ids_after_fiscal_position.compute_all(
            _prix_net(self), self.currency_id, self.qty, product=self.product_id,
            partner=self.order_id.partner_id)
        for montant, attendu in ((self.price_subtotal, taxes["total_excluded"]),
                                 (self.price_subtotal_incl, taxes["total_included"])):
            if abs(montant - attendu) > self.currency_id.rounding:
                raise AccessError(self.env._(
                    "« %s » : le montant de la ligne ne correspond pas à son prix.",
                    self.product_id.display_name))

    def _quinc_supplement_du_lot(self):
        """Pour la ligne d'un menu composé : le supplément des articles choisis, ou `None`
        s'ils ne sont pas chacun l'un de ses choix, en même quantité que lui."""
        articles = self.combo_line_ids
        choix = self.product_id.product_tmpl_id.combo_ids
        if (not articles or len(articles) > len(choix)
                or any(ligne.order_id != self.order_id or ligne.qty != self.qty
                       for ligne in articles)):
            return None
        supplements = []
        for ordre in permutations(choix, len(articles)):
            retenus = [
                lot.combo_item_ids.filtered(lambda c, a=ligne.product_id: c.product_id == a)[:1]
                for lot, ligne in zip(ordre, articles)]
            if all(retenus):
                supplements.append(sum(article.extra_price for article in retenus))
        return min(supplements) if supplements else None

    def _quinc_tarifs_permis(self, plafond):
        """Les tarifs auxquels ce client a droit, celui de la caisse d'abord (peut-être vide :
        c'est alors le prix de la fiche)."""
        vente = self.order_id
        config = vente.session_id.config_id
        tarifs = config.pricelist_id if config.use_pricelist else vente.pricelist_id.browse()
        proposes = config.available_pricelist_ids if config.use_pricelist else tarifs
        client = vente.partner_id.with_company(config.company_id)
        choisis = client.property_product_pricelist
        if plafond:
            # Choisir un autre tarif est réservé au responsable.
            choisis |= vente.pricelist_id
        return [tarifs, *(choisis & proposes - tarifs)]

    def _quinc_prix_des_tarifs(self, plafond, a_l_ouverture=False):
        """Le prix de l'article selon chacun d'eux, maintenant ou tel qu'il était quand la
        caisse a ouvert. Rien d'autre n'est admis entre les deux."""
        vente = self.order_id
        article = self.product_id
        date = fields.Datetime.now()
        listes = self._quinc_tarifs_permis(plafond)
        if a_l_ouverture:
            date = vente._quinc_ouverture()
            avant = {CLE_TARIF_AU: TarifAu(date)}
            article = article.with_context(**avant)
            listes = [liste.with_context(**avant) for liste in listes]
        article = article.with_context(
            **article._get_product_price_context(self.attribute_value_ids))
        # Le prix par quantité se compte sur toute la vente, ou sur la ligne seule.
        meme_article = vente.lines.filtered(
            lambda ligne: ligne.product_id == self.product_id and ligne.qty * self.qty > 0)
        quantites = {abs(self.qty), abs(sum(meme_article.mapped("qty")))}
        return [
            liste._get_product_price(
                article, quantite, currency=vente.currency_id, date=date)
            for liste in listes for quantite in quantites]

    def _quinc_prix_paye(self):
        """Le prix payé pour l'article que l'on rend, dans la limite de ce qui a été vendu."""
        vendue = self.refunded_orderline_id
        if (vendue.product_id != self.product_id or vendue.qty <= 0
                or vendue.order_id.state not in ENCAISSEES):
            return None
        rendues = vendue.refund_orderline_ids.filtered(
            lambda ligne: ligne.order_id == self.order_id
            or ligne.order_id.state in ENCAISSEES)
        if vendue.qty + sum(rendues.mapped("qty")) < -self.product_id.uom_id.rounding:
            return None
        return _prix_net(vendue)

    def _quinc_prix_convenu(self):
        """Le prix du devis que l'on encaisse, si le serveur l'a contrôlé, et dans la limite
        des quantités du devis."""
        devis = self.sale_order_line_id
        if (not devis or devis.product_id != self.product_id or devis.state == "cancel"
                or not devis._quinc_prix_est_verifie()):
            return None
        unite = self.product_id.uom_id
        prevue = devis.product_uom._compute_quantity(
            devis.product_uom_qty, unite, round=False)
        encaissees = devis.pos_order_line_ids.filtered(
            lambda ligne: ligne.order_id == self.order_id
            or ligne.order_id.state in ENCAISSEES)
        rendues = encaissees.refund_orderline_ids.filtered(
            lambda ligne: ligne.order_id.state in ENCAISSEES)
        if sum((encaissees | rendues).mapped("qty")) > prevue + unite.rounding:
            return None
        return devis.product_uom._compute_price(_prix_net(devis), unite)
