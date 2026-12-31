"""La valorisation du stock lit le prix d'achat. C'est un calcul du système :
il se fait en superutilisateur, pour que le vendeur et le magasinier puissent
livrer et réceptionner sans voir ce prix. Les droits sur le transfert ont déjà
été vérifiés à ce stade."""
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_compare

from .product import GROUPE_PROPRIETAIRE

# Ce qu'un devis confirmé reporte sur sa livraison : la demande, jamais la
# quantité sortie du stock.
CHAMPS_DU_DEVIS = {"product_uom_qty", "date_deadline", "product_packaging_id"}

# Les deux liens d'où Odoo tire le prix d'un mouvement.
LIENS_DE_PRIX = {"purchase_line_id", "origin_returned_move_id"}

# Les liens entre l'expédition d'un magasin et la réception de l'autre.
LIENS_DE_CHAINE = {"move_orig_ids", "move_dest_ids"}

# Annonce qu'Odoo crée le reliquat d'un transfert. Reconnue par son identité
# (`is`), comme MARQUE_FLUX_DEVIS : le navigateur ne peut pas l'imiter.
CLE_RELIQUAT = "quinc_flux_reliquat"
MARQUE_RELIQUAT = "".join(["flux", "-", "reliquat"])


class StockMove(models.Model):
    _inherit = "stock.move"

    price_unit = fields.Float(groups=GROUPE_PROPRIETAIRE)

    def _quinc_verifie_emplacements(self):
        mouvements = self.sudo()
        emplacements = mouvements.location_id | mouvements.location_dest_id
        emplacements.with_env(self.env)._quinc_verifie_magasin()

    def _quinc_mouvements_du_devis(self):
        """Pendant une modification de devis par un simple vendeur : ceux de ces
        mouvements qui restent à livrer pour ses devis, en superutilisateur. Les
        autres (faits, annulés, retours) sont écartés : le devis n'y change rien.
        Sinon, les mouvements inchangés."""
        if not self or not self.env["stock.picking"]._quinc_flux_devis_du_vendeur():
            return self
        self.check_access("read")
        self.sale_line_id.order_id.check_access("write")
        return self.sudo().filtered(lambda m: m._quinc_a_livrer_pour_un_devis())

    def _quinc_a_livrer_pour_un_devis(self):
        self.ensure_one()
        return bool(
            self.sale_line_id and self.picking_type_id.code == "outgoing"
            and not self.origin_returned_move_id and self.state not in ("done", "cancel"))

    def _quinc_hors_proprietaire(self):
        """Vrai si l'appelant ne doit ni influencer le coût des articles, ni agir
        sur l'autre magasin."""
        return not self.env.su and not self.env.user.has_group(GROUPE_PROPRIETAIRE)

    # Une nomenclature en kit (module mrp, non utilisé) recevrait des composants
    # sur la ligne d'achat du kit : elle demanderait d'assouplir cette contrainte.
    @api.constrains("product_id", "purchase_line_id", "origin_returned_move_id")
    def _check_quinc_meme_article(self):
        for mouvement in self.sudo():
            for lie in (mouvement.purchase_line_id, mouvement.origin_returned_move_id):
                if lie and lie.product_id != mouvement.product_id:
                    raise ValidationError(_(
                        "Le mouvement de « %s » est lié à l'achat ou au mouvement d'un "
                        "autre article.", mouvement.product_id.display_name))

    def _quinc_verifie_liens_de_prix(self):
        """Hors propriétaire, un mouvement ne se rattache qu'à l'achat ou au
        mouvement d'un de ses magasins."""
        if not self._quinc_hors_proprietaire():
            return
        mouvements = self.sudo()
        mouvements.origin_returned_move_id.with_env(self.env).check_access("read")
        magasins = mouvements.purchase_line_id.order_id.picking_type_id.warehouse_id
        if magasins - self.env.user.quinc_warehouse_ids:
            raise AccessError(_("Cette commande fournisseur est celle d'un autre magasin."))

    # --- Transfert entre magasins ---
    #
    # L'expédition d'un magasin et la réception de l'autre sont liées, mais chaque
    # magasin ne voit que son bon : Odoo, qui suit ces liens avec les droits de
    # l'utilisateur, ne trouve pas l'autre bon. Les méthodes ci-dessous suivent la
    # chaîne en superutilisateur, après avoir vérifié les droits de l'appelant sur
    # son propre bon.

    def _quinc_oublie_chaine(self):
        """Odoo garde en cache les liens tels que l'utilisateur précédent les a
        vus, filtrés ou non : à appeler à chaque changement de droits."""
        self.env["stock.move"].invalidate_model(list(LIENS_DE_CHAINE))

    def _quinc_chaine_complete(self):
        """Ces mouvements en superutilisateur, avec tous leurs liens."""
        self._quinc_oublie_chaine()
        return self.sudo()

    def _quinc_verifie_ecriture(self):
        self.check_access("write")
        self._quinc_verifie_emplacements()

    def _quinc_mouvements_lies(self):
        mouvements = self._quinc_chaine_complete()
        lies = mouvements.move_orig_ids | mouvements.move_dest_ids
        self._quinc_oublie_chaine()
        return lies.with_env(self.env)

    def _skip_push(self):
        if self.env.su:
            return super()._skip_push()
        # Une simple question, sans écriture : ce mouvement a-t-il déjà une suite ?
        reponse = super(StockMove, self._quinc_chaine_complete())._skip_push()
        self._quinc_oublie_chaine()
        return reponse

    def _action_assign(self, force_qty=False):
        if self.env.su:
            return super()._action_assign(force_qty=force_qty)
        # Une réception ne se sert que de ce que l'autre magasin a expédié.
        attendus = self._quinc_chaine_complete().filtered(
            lambda m: m.location_id.usage == "transit" and m.move_orig_ids)
        self._quinc_oublie_chaine()
        if attendus:
            attendus.with_env(self.env)._quinc_verifie_ecriture()
            super(StockMove, attendus)._action_assign(force_qty=force_qty)
            attendus.move_line_ids.with_env(self.env)._quinc_verifie_emplacements()
            self._quinc_oublie_chaine()
        return super(StockMove, self - attendus.with_env(self.env))._action_assign(
            force_qty=force_qty)

    def _action_cancel(self):
        if self.env.su:
            return super()._action_cancel()
        # Annuler une expédition annule la réception que l'autre magasin attend.
        envois = self._quinc_chaine_complete().filtered(
            lambda m: m.location_dest_id.usage == "transit" and m.move_dest_ids)
        self._quinc_oublie_chaine()
        if envois:
            envois.with_env(self.env)._quinc_verifie_ecriture()
            super(StockMove, envois)._action_cancel()
            self._quinc_oublie_chaine()
        return super(StockMove, self - envois.with_env(self.env))._action_cancel()

    def _action_done(self, cancel_backorder=False):
        faits = super()._action_done(cancel_backorder=cancel_backorder)
        faits._quinc_verifie_sorties_du_transit()
        if not self.env.su:
            # La marchandise expédiée est réservée pour la réception attendue.
            suite = faits._quinc_chaine_complete().filtered(
                lambda m: m.location_dest_id.usage == "transit").move_dest_ids
            suite._action_assign()
            faits._quinc_oublie_chaine()
        return faits

    def _quinc_verifie_sorties_du_transit(self):
        """Un magasin ne fait entrer du transit que ce qui lui a été expédié :
        Odoo laisserait saisir davantage, ou recevoir la marchandise d'un autre
        transfert."""
        # Par les lignes : ce sont elles qui déplacent le stock.
        recus = self.sudo().filtered(
            lambda m: m.state == "done" and not m.is_inventory and any(
                ligne.location_id == m.company_id.internal_transit_location_id
                and ligne.location_dest_id.usage == "internal" for ligne in m.move_line_ids))
        if not recus:
            return
        recus._quinc_oublie_chaine()
        for recu in recus:
            chaine = suivants = recu
            while suivants:
                suivants = (suivants.move_orig_ids | suivants.move_dest_ids) - chaine
                chaine |= suivants
            # Le propriétaire peut récupérer une marchandise restée en transit.
            if chaine == recu and not self._quinc_hors_proprietaire():
                continue
            transit = recu.company_id.internal_transit_location_id
            lignes = chaine.filtered(
                lambda m: m.state == "done" and m.product_id == recu.product_id).move_line_ids
            expedie = sum(lignes.filtered(lambda l: l.location_dest_id == transit)
                          .mapped("quantity_product_uom"))
            sorti = sum(lignes.filtered(lambda l: l.location_id == transit)
                        .mapped("quantity_product_uom"))
            if float_compare(
                    sorti, expedie, precision_rounding=recu.product_id.uom_id.rounding) > 0:
                raise UserError(_(
                    "« %(article)s » : vous ne pouvez pas recevoir plus que ce que l'autre "
                    "magasin a expédié (%(quantite)s %(unite)s).",
                    article=recu.product_id.display_name, quantite=expedie,
                    unite=recu.product_id.uom_id.name))
        recus._quinc_oublie_chaine()

    @api.model_create_multi
    def create(self, vals_list):
        reliquat = self.env.context.get(CLE_RELIQUAT) is MARQUE_RELIQUAT
        if not reliquat and self._quinc_hors_proprietaire():
            # Odoo ne contrôle pas `groups` à la création. Zéro, et non rien : le
            # contexte pourrait fournir une valeur par défaut.
            vals_list = [{**vals, "price_unit": 0} for vals in vals_list]
        mouvements = super().create(vals_list)
        mouvements._quinc_verifie_emplacements()
        if not reliquat:
            mouvements._quinc_verifie_liens_de_prix()
            # Se rattacher de soi-même au mouvement d'un autre magasin donnerait
            # prise sur lui : l'annuler, ou réserver son stock.
            if self._quinc_hors_proprietaire():
                mouvements._quinc_mouvements_lies().check_access("read")
        return mouvements

    def write(self, vals):
        if vals.keys() <= CHAMPS_DU_DEVIS:
            self = self._quinc_mouvements_du_devis()
        # Odoo ne vérifie qu'après avoir déjà rédigé des messages de suivi.
        self.check_access("write")
        chaine = LIENS_DE_CHAINE & vals.keys() and self._quinc_hors_proprietaire()
        if chaine:
            # Odoo déplace des liens entre les mouvements d'un transfert qu'il fusionne.
            transfert = self | self.sudo().picking_id.move_ids.with_env(self.env)
            lies = transfert._quinc_mouvements_lies()
        # Avant (un mouvement de l'autre magasin ne se modifie pas) et après.
        self._quinc_verifie_emplacements()
        resultat = super().write(vals)
        self._quinc_verifie_emplacements()
        if LIENS_DE_PRIX & vals.keys():
            self._quinc_verifie_liens_de_prix()
        if chaine:
            (self._quinc_mouvements_lies() - lies).check_access("read")
        return resultat

    def _trigger_assign(self):
        # Réservation automatique par le système après une réception : elle peut
        # concerner un envoi direct préparé par le propriétaire.
        return super(StockMove, self.sudo())._trigger_assign()

    def _create_in_svl(self, forced_quantity=None):
        return super(StockMove, self.sudo())._create_in_svl(forced_quantity)

    def _create_out_svl(self, forced_quantity=None):
        return super(StockMove, self.sudo())._create_out_svl(forced_quantity)

    # Sans `api.private`, cette méthode publique serait appelable à distance,
    # en superutilisateur, sur n'importe quel mouvement.
    @api.private
    def product_price_update_before_done(self, forced_qty=None):
        return super(StockMove, self.sudo()).product_price_update_before_done(forced_qty)

    def _create_backorder(self):
        reliquats = super(StockMove, self.with_context(
            **{CLE_RELIQUAT: MARQUE_RELIQUAT}))._create_backorder()
        self._quinc_oublie_chaine()
        return reliquats.with_env(self.env)

    def _prepare_move_split_vals(self, qty):
        # Réception partielle : le reliquat reprend le prix du mouvement, et reste
        # lié au bon de l'autre magasin.
        vals = super(StockMove, self._quinc_chaine_complete())._prepare_move_split_vals(qty)
        self._quinc_oublie_chaine()
        return vals

    def _merge_move_itemgetter(self, distinct_fields, excluded_fields=None):
        # Odoo compare le prix des mouvements d'un transfert pour les fusionner.
        cle = super()._merge_move_itemgetter(distinct_fields, excluded_fields)
        return lambda mouvement: cle(mouvement.sudo())

    def _merge_moves(self, merge_into=False):
        # Une demande négative diminue un mouvement du même transfert, dont Odoo
        # recalcule alors le prix.
        if self.env.su or not any(m.product_uom_qty < 0 for m in self):
            return super()._merge_moves(merge_into=merge_into)
        (self | self.picking_id.move_ids | (merge_into or self.browse())).check_access("write")
        return super(StockMove, self.sudo())._merge_moves(
            merge_into=merge_into and merge_into.sudo()).with_env(self.env)
