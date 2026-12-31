from odoo import api, fields, models
from odoo.exceptions import AccessError

from .product import GROUPE_PROPRIETAIRE
from .sale_order import _marge_d_arrondi, _prix_net, _verifie_devis_accessibles

# Ce que paie le client. Une fois la vente encaissée, l'écrire la fait contrôler de nouveau.
CHAMPS_DU_PRIX = {
    "product_id", "qty", "price_unit", "discount", "price_subtotal", "price_subtotal_incl",
    "tax_ids", "order_id", "refunded_orderline_id", "combo_parent_id", "combo_line_ids"}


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
        lignes._quinc_ventes_encaissees()._quinc_verifie_vente()
        return lignes

    def write(self, vals):
        resultat = super().write(vals)
        if CHAMPS_DU_PRIX & vals.keys():
            self._quinc_ventes_encaissees()._quinc_verifie_vente()
        return resultat

    def _quinc_ventes_encaissees(self):
        return self.order_id.filtered(lambda vente: vente.state not in ("draft", "cancel"))

    def _quinc_verifie_prix(self, plafond):
        """Refuse la ligne si son prix net dépasse ce que permet ce plafond. Renvoie vrai si
        elle n'est admise qu'à un prix changé depuis l'ouverture de la caisse.

        Un prix plus haut que le tarif est admis : ce n'est pas une remise. Un retour, lui,
        ne se rembourse pas plus cher que l'article n'a été vendu."""
        self.ensure_one()
        self._quinc_verifie_montant()
        if not self.qty:
            return False
        config = self.order_id.config_id
        net = _prix_net(self)
        if self.product_id == config.down_payment_product_id:
            self._quinc_verifie_acompte(net)
            return False
        if config.iface_tipproduct and self.product_id == config.tip_product_id and net >= 0:
            return False
        if self._quinc_est_dans_un_lot():
            return False
        if self.combo_line_ids:
            # Le prix d'un lot est réparti sur ses articles.
            net += sum(_prix_net(ligne) for ligne in self.combo_line_ids
                       if ligne._quinc_est_dans_un_lot())
            net += self.currency_id.rounding * len(self.combo_line_ids)
        convenu = self._quinc_prix_convenu()
        tarifs = self._quinc_prix_des_tarifs(plafond)
        if self.qty < 0:
            plus_haut = max(tarifs) if convenu is None else convenu
            if net <= plus_haut + _marge_d_arrondi(plus_haut):
                return False
        else:
            plus_bas = min(tarifs) * (1 - plafond / 100)
            if convenu is not None:
                plus_bas = min(plus_bas, convenu)
            if net >= plus_bas - _marge_d_arrondi(plus_bas):
                return False
            if self._quinc_est_un_ancien_prix(net, min(tarifs), plafond):
                return True
        self._quinc_refuse_le_prix(plafond, max(tarifs) if self.qty < 0 else min(tarifs))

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

    def _quinc_est_dans_un_lot(self):
        """Vrai pour l'article d'un menu composé : son prix se juge avec celui du lot."""
        lot = self.combo_parent_id
        choix = lot.product_id.product_tmpl_id.combo_ids
        return bool(
            lot and lot.order_id == self.order_id and lot.qty == self.qty
            and self.product_id in choix.combo_item_ids.product_id
            and len(lot.combo_line_ids) <= len(choix))

    def _quinc_tarifs_permis(self, plafond):
        """Les tarifs auxquels ce client a droit, celui de la caisse d'abord (peut-être vide :
        c'est alors le prix de la fiche)."""
        vente = self.order_id
        config = vente.config_id
        tarifs = config.pricelist_id if config.use_pricelist else vente.pricelist_id.browse()
        proposes = config.available_pricelist_ids if config.use_pricelist else tarifs
        client = vente.partner_id.with_company(vente.company_id)
        choisis = client.property_product_pricelist
        if plafond:
            # Choisir un autre tarif est réservé au responsable.
            choisis |= vente.pricelist_id
        return [tarifs, *(choisis & proposes - tarifs)]

    def _quinc_prix_des_tarifs(self, plafond):
        """Le prix de l'article selon chacun d'eux."""
        vente = self.order_id
        article = self.product_id.with_context(**self.product_id._get_product_price_context(
            self.attribute_value_ids))
        # Le prix par quantité se compte sur toute la vente, ou sur la ligne seule.
        meme_article = vente.lines.filtered(
            lambda ligne: ligne.product_id == self.product_id and ligne.qty * self.qty > 0)
        quantites = {abs(self.qty), abs(sum(meme_article.mapped("qty")))}
        return [
            liste._get_product_price(
                article, quantite, currency=vente.currency_id, date=date)
            for liste in self._quinc_tarifs_permis(plafond) for quantite in quantites
            for date in set(vente._quinc_dates_des_prix())]

    def _quinc_prix_convenu(self):
        """Le prix déjà accordé pour cet article : celui de la vente que l'on rembourse, ou du
        devis que l'on encaisse, dans la limite des quantités du devis."""
        if self.qty < 0:
            vendue = self.refunded_orderline_id
            return _prix_net(vendue) if vendue.product_id == self.product_id else None
        devis = self.sale_order_line_id
        if (not devis or devis.product_id != self.product_id or devis.state == "cancel"
                or devis.is_downpayment):
            return None
        unite = self.product_id.uom_id
        prevue = devis.product_uom._compute_quantity(
            devis.product_uom_qty, unite, round=False)
        encaissees = devis.pos_order_line_ids.filtered(
            lambda ligne: ligne.order_id == self.order_id
            or ligne.order_id.state not in ("draft", "cancel"))
        rendues = encaissees.refund_orderline_ids.filtered(
            lambda ligne: ligne.order_id.state not in ("draft", "cancel"))
        if sum((encaissees | rendues).mapped("qty")) > prevue + unite.rounding:
            return None
        return devis.product_uom._compute_price(_prix_net(devis), unite)

    def _quinc_verifie_acompte(self, net):
        """Le montant d'un acompte est libre. Sa déduction ne dépasse pas ce qui a été
        encaissé, à la caisse ou sur facture."""
        montant = net * self.qty
        if montant >= 0:
            return
        if self.refunded_orderline_id:
            vendue = self.refunded_orderline_id
            encaisse = _prix_net(vendue) * vendue.qty
        else:
            devis = self.sale_order_line_id
            lignes = (devis.pos_order_line_ids | devis.pos_order_line_ids.refund_orderline_ids
                      ).filtered(lambda ligne: ligne.order_id != self.order_id
                                 and ligne.order_id.state not in ("draft", "cancel"))
            factures = devis.invoice_lines.filtered(
                lambda ligne: ligne.move_id.state == "posted")
            encaisse = (sum(lignes.mapped("price_subtotal"))
                        - sum(factures.mapped("amount_currency"))) if devis.is_downpayment else 0
        if -montant > encaisse + self.currency_id.rounding:
            raise AccessError(self.env._(
                "L'acompte à déduire dépasse celui qui a été encaissé (%s).",
                self.currency_id.format(max(encaisse, 0))))

    def _quinc_est_un_ancien_prix(self, net, tarif, plafond):
        """Vrai si le prix a pu être celui de l'article quand la caisse a chargé ses prix :
        la vente est faite, et le client est parti avec sa marchandise."""
        vente = self.order_id
        ouverture = vente._quinc_dates_des_prix()[0]
        fiche = self.product_id.product_tmpl_id
        anciens = self.env["mail.tracking.value"].search([
            ("mail_message_id.model", "=", "product.template"),
            ("mail_message_id.res_id", "=", fiche.id),
            ("field_id.name", "=", "list_price"),
            ("create_date", ">=", ouverture),
        ]).mapped("old_value_float")
        for ancien in anciens:
            # Le tarif suit le prix de la fiche.
            avant = tarif * ancien / fiche.list_price if fiche.list_price else ancien
            plus_bas = avant * (1 - plafond / 100)
            # L'arrondi d'un tarif à l'ariary, fait sur un autre prix.
            if net >= plus_bas - _marge_d_arrondi(plus_bas) - self.currency_id.rounding:
                return True
        # Une règle de tarif changée depuis : son ancien prix n'est pas gardé par Odoo.
        if self.discount:
            return False
        return any(
            regle.write_date >= ouverture and regle._is_applicable_for(
                self.product_id, max(abs(self.qty), regle.min_quantity))
            for liste in self._quinc_tarifs_permis(plafond) for regle in liste.item_ids)
