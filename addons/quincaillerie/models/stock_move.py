"""La valorisation du stock lit le prix d'achat. C'est un calcul du système :
il se fait en superutilisateur, pour que le vendeur et le magasinier puissent
livrer et réceptionner sans voir ce prix. Les droits sur le transfert ont déjà
été vérifiés à ce stade."""
from contextlib import contextmanager

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import float_compare, float_is_zero

from .ecriture_directe import (
    Marque, copie_directement, cree_directement, defauts_saisis, ecrit_directement,
    ecriture_directe, traitement_d_odoo)
from .product import GROUPE_PROPRIETAIRE, _decide_seul

# Ce qu'un devis confirmé reporte sur sa livraison : la demande, jamais la
# quantité sortie du stock.
CHAMPS_DU_DEVIS = {"product_uom_qty", "date_deadline", "product_packaging_id"}

# Les deux liens d'où Odoo tire le prix d'un mouvement.
LIENS_DE_PRIX = {"purchase_line_id", "origin_returned_move_id"}

# Les liens entre l'expédition d'un magasin et la réception de l'autre.
LIENS_DE_CHAINE = {"move_orig_ids", "move_dest_ids"}

# Ce qui peut changer les emplacements d'un mouvement ou ses liens.
CHAMPS_DU_TRAJET = LIENS_DE_CHAINE | {
    "location_id", "location_dest_id", "picking_id", "picking_type_id"}

# Annonce qu'Odoo crée le reliquat d'un transfert. Reconnue par son identité
# (`is`), comme MARQUE_FLUX_DEVIS : le navigateur ne peut pas l'imiter.
CLE_RELIQUAT = "quinc_flux_reliquat"
MARQUE_RELIQUAT = Marque("flux-reliquat")

# De même pour la validation d'un mouvement et pour la mise au rebut, les deux
# seuls moments où Odoo déclare de lui-même un mouvement « fait ».
CLE_VALIDATION = "quinc_flux_validation"
MARQUE_VALIDATION = Marque("flux-validation")
CLE_REBUT = "quinc_flux_rebut"
MARQUE_REBUT = Marque("flux-rebut")

# Ce qui, sur un mouvement fait, déplace du stock ou change ce qui a été compté.
CHAMPS_D_UN_MOUVEMENT_FAIT = {
    "quantity", "move_line_ids", "move_line_nosuggest_ids", "lot_ids", "product_id",
    "location_id", "location_dest_id", "state"}


class StockMove(models.Model):
    _inherit = "stock.move"

    price_unit = fields.Float(groups=GROUPE_PROPRIETAIRE)

    @api.model
    def default_get(self, fields_list):
        return defauts_saisis(self, super().default_get(fields_list))

    def copy(self, default=None):
        if ecriture_directe(self):
            return copie_directement(self, default)
        return super().copy(default)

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

    def _quinc_refuse_correction(self):
        """Corriger un mouvement validé déplace du stock sans autre contrôle, et
        fausse le coût moyen."""
        if (self._quinc_hors_proprietaire()
                and self.env.context.get(CLE_REBUT) is not MARQUE_REBUT):
            raise AccessError(_("Seul le propriétaire corrige un mouvement déjà validé."))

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
        """Hors propriétaire, un mouvement ne se rattache qu'à l'achat confirmé ou au
        mouvement d'un de ses magasins."""
        if not self._quinc_hors_proprietaire():
            return
        mouvements = self.sudo()
        mouvements.origin_returned_move_id.with_env(self.env).check_access("read")
        commandes = mouvements.purchase_line_id.order_id
        if commandes.picking_type_id.warehouse_id - self.env.user.quinc_warehouse_ids:
            raise AccessError(_("Cette commande fournisseur est celle d'un autre magasin."))
        # Le prix d'une commande jamais passée ne vaut rien.
        if commandes.filtered(lambda c: c.state not in ("purchase", "done")):
            raise UserError(_("Cette commande fournisseur n'est pas confirmée."))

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

    def _quinc_par_le_transit(self):
        """Seuls ces mouvements ont une suite dans l'autre magasin."""
        return self.filtered(
            lambda m: "transit" in (m.location_id.usage, m.location_dest_id.usage))

    def _quinc_receptions(self):
        """Parmi ces mouvements en superutilisateur, ceux par lesquels un magasin
        reçoit un transfert. « Retour » sur une expédition n'en est pas une : ces
        liens ne sont écrits que par Odoo (voir ecriture_directe.py)."""
        return self.filtered(
            lambda m: m.location_id.usage == "transit" and m.move_orig_ids
            and m.origin_returned_move_id not in m.move_orig_ids)

    @contextmanager
    def _quinc_garde_transfert(self):
        """Refuse que ce qui est fait dans ce bloc, hors propriétaire, change les
        emplacements d'un transfert entre magasins ou rompe ses liens : il
        échapperait aux règles d'annulation. On compare avant et après, car Odoo
        recalcule aussi les emplacements d'un mouvement depuis son bon.

        Un « Retour », lui, peut changer de destination (vers un fournisseur)."""
        if not self._quinc_hors_proprietaire():
            yield
            return

        def trajet(mouvement):
            return (mouvement.location_id, mouvement.location_dest_id,
                    mouvement.move_orig_ids | mouvement.move_dest_ids)

        avant = {
            m: trajet(m) for m in self._quinc_par_le_transit()._quinc_chaine_complete()
            if m.state not in ("done", "cancel") and (m.move_orig_ids or m.move_dest_ids)
            and m.origin_returned_move_id not in m.move_orig_ids}
        self._quinc_oublie_chaine()
        yield
        self._quinc_oublie_chaine()
        for mouvement, (source, destination, lies) in avant.items():
            if not mouvement.exists():
                continue
            nouvelle_source, nouvelle_destination, nouveaux = trajet(mouvement)
            if (nouvelle_source != source or nouvelle_destination != destination
                    or lies.exists() - nouveaux):
                raise UserError(_(
                    "« %s » : l'origine et la destination d'un transfert entre magasins ne se "
                    "changent pas. Annulez-le, ou faites un « Retour ».",
                    mouvement.product_id.display_name))
        self._quinc_oublie_chaine()

    def _quinc_transfert_complet(self):
        """Tous les mouvements liés de proche en proche à celui-ci, lui compris."""
        chaine = suivants = self
        while suivants:
            suivants = (suivants.move_orig_ids | suivants.move_dest_ids) - chaine
            chaine |= suivants
        return chaine

    def _quinc_etat_du_transfert(self):
        """Pour une réception, en superutilisateur : la quantité encore en transit
        pour son magasin, les expéditions et les réceptions encore à faire."""
        self.ensure_one()
        transit = self.company_id.internal_transit_location_id
        magasin = self.location_dest_id.warehouse_id
        chaine = self._quinc_transfert_complet().filtered(
            lambda m: m.product_id == self.product_id)
        expedie = renvoye = recu = repris = 0
        for ligne in chaine.filtered(lambda m: m.state == "done").move_line_ids:
            quantite = ligne.quantity_product_uom
            if ligne.location_dest_id == transit:
                if ligne.location_id.warehouse_id == magasin:
                    renvoye += quantite
                else:
                    expedie += quantite
            if ligne.location_id == transit:
                if ligne.location_dest_id.warehouse_id == magasin:
                    recu += quantite
                else:
                    repris += quantite
        # Ce que ce magasin a renvoyé attend l'autre : c'est repris en premier.
        en_transit = expedie - recu - max(0, repris - renvoye)
        a_faire = chaine.filtered(lambda m: m.state not in ("done", "cancel"))
        envois = a_faire.filtered(
            lambda m: m.location_dest_id == transit and m.location_id.warehouse_id != magasin)
        receptions = a_faire.filtered(
            lambda m: m.location_id == transit and m.location_dest_id.warehouse_id == magasin)
        return en_transit, envois, receptions

    def _quinc_refuse_abandon(self, en_transit, a_recevoir):
        """Refuse de clore une réception en laissant de la marchandise en transit."""
        arrondi = self.product_id.uom_id.rounding
        if float_compare(en_transit, a_recevoir, precision_rounding=arrondi) > 0:
            raise UserError(_(
                "« %(article)s » : %(quantite)s %(unite)s de ce transfert resteraient en "
                "transit. Recevez-les, gardez un reliquat pour les recevoir plus tard, ou "
                "demandez à l'autre magasin de les reprendre (« Retour » sur son expédition).",
                article=self.product_id.display_name, quantite=en_transit - a_recevoir,
                unite=self.product_id.uom_id.name))

    def _quinc_annule_envois(self, reception):
        """Annule ces expéditions, que plus personne n'attend, et le dit au magasin
        qui devait expédier. À n'appeler, en superutilisateur, qu'une fois vérifiés
        les droits de l'utilisateur sur `reception`."""
        for bon in self.picking_id:
            articles = (self & bon.move_ids).product_id
            bon.message_post(body=_(
                "%(utilisateur)s n'attend plus « %(articles)s » (réception %(reception)s) : "
                "l'expédition est annulée.",
                utilisateur=self.env.user.name,
                articles=", ".join(articles.mapped("display_name")),
                reception=reception.picking_id.name or reception.reference))
        self._action_cancel()

    def _quinc_ajuste_receptions(self):
        """Une réception n'attend que ce qui est en transit ou reste à expédier :
        ni ce que l'autre magasin a renoncé à envoyer, ni moins que ce qui arrive."""
        for reception in self:
            if reception.state in ("done", "cancel"):
                continue
            en_transit, envois, receptions = reception._quinc_etat_du_transfert()
            unite = reception.product_id.uom_id
            ecart = (en_transit + sum(envois.mapped("product_qty"))
                     - sum(receptions.mapped("product_qty")))
            for attendue in receptions.sorted("id", reverse=True):
                if float_is_zero(ecart, precision_rounding=unite.rounding):
                    break
                nouvelle = max(0, attendue.product_qty + ecart)
                ecart -= nouvelle - attendue.product_qty
                if float_is_zero(nouvelle, precision_rounding=unite.rounding):
                    attendue._action_cancel()
                else:
                    attendue.product_uom_qty = unite._compute_quantity(
                        nouvelle, attendue.product_uom)

    def _skip_push(self):
        if self.env.su or not self._quinc_par_le_transit():
            return super()._skip_push()
        # Une simple question, sans écriture : ce mouvement a-t-il déjà une suite ?
        reponse = super(StockMove, self._quinc_chaine_complete())._skip_push()
        self._quinc_oublie_chaine()
        return reponse

    @traitement_d_odoo
    def _action_confirm(self, merge=True, merge_into=False):
        return super()._action_confirm(merge=merge, merge_into=merge_into)

    @traitement_d_odoo
    def _do_unreserve(self):
        return super()._do_unreserve()

    def _quinc_non_duplicables(self):
        """Vrai si l'un de ces mouvements vient d'une commande fournisseur ou d'un
        devis, ou appartient à un transfert entre magasins, retours compris."""
        mouvements = self._quinc_chaine_complete()
        resultat = bool(
            mouvements.purchase_line_id or mouvements.sale_line_id
            or mouvements._quinc_transfert_complet()._quinc_par_le_transit())
        self._quinc_oublie_chaine()
        return resultat

    @traitement_d_odoo
    def unlink(self):
        if self._quinc_hors_proprietaire():
            # Odoo l'interdit pour un mouvement lié, mais l'utilisateur ne voit pas
            # le lien vers l'autre magasin.
            lies = self._quinc_par_le_transit()._quinc_chaine_complete().filtered(
                lambda m: m.state != "cancel" and (m.move_orig_ids or m.move_dest_ids))
            self._quinc_oublie_chaine()
            if lies:
                raise UserError(_(
                    "« %s » : un transfert entre magasins ne se supprime pas. Annulez-le, ou "
                    "faites un « Retour ».", ", ".join(lies.product_id.mapped("display_name"))))
        return super().unlink()

    @traitement_d_odoo
    def _action_assign(self, force_qty=False):
        par_transit = self.browse() if self.env.su else self._quinc_par_le_transit()
        if not par_transit:
            return super()._action_assign(force_qty=force_qty)
        # Une réception ne se sert que de ce que l'autre magasin a expédié.
        attendus = par_transit._quinc_chaine_complete().filtered(
            lambda m: m.location_id.usage == "transit" and m.move_orig_ids)
        self._quinc_oublie_chaine()
        if attendus:
            attendus.with_env(self.env)._quinc_verifie_ecriture()
            super(StockMove, attendus)._action_assign(force_qty=force_qty)
            attendus.move_line_ids.with_env(self.env)._quinc_verifie_emplacements()
            self._quinc_oublie_chaine()
        return super(StockMove, self - attendus.with_env(self.env))._action_assign(
            force_qty=force_qty)

    @traitement_d_odoo
    def _action_cancel(self):
        par_transit = self.browse() if self.env.su else self._quinc_par_le_transit()
        if not par_transit:
            return super()._action_cancel()
        par_transit._quinc_verifie_ecriture()
        ouverts = par_transit._quinc_chaine_complete().filtered(
            lambda m: m.state not in ("done", "cancel"))
        # Annuler sa réception annule l'expédition que l'autre magasin prépare ;
        # déjà partie, la marchandise resterait en transit sans que nul ne l'attende.
        abandons = []
        for reception in ouverts._quinc_receptions():
            en_transit, envois, receptions = reception._quinc_etat_du_transfert()
            restantes = receptions - ouverts
            reception._quinc_refuse_abandon(en_transit, sum(restantes.mapped("product_qty")))
            if not restantes:
                abandons.append((reception, envois - ouverts))
        # Annuler une expédition annule la réception que l'autre magasin attend.
        envoyes = ouverts.filtered(
            lambda m: m.location_dest_id.usage == "transit" and m.move_dest_ids)
        if envoyes:
            suites = envoyes.move_dest_ids._quinc_receptions()
            super(StockMove, envoyes)._action_cancel()
            suites._quinc_ajuste_receptions()
        self._quinc_oublie_chaine()
        resultat = super(StockMove, self - envoyes.with_env(self.env))._action_cancel()
        for reception, envois in abandons:
            envois.filtered(lambda m: m.state != "cancel")._quinc_annule_envois(reception)
        self._quinc_oublie_chaine()
        return resultat

    def _quinc_libere_les_reprises(self):
        """Avant que le magasin qui a expédié reprenne sa marchandise en transit :
        libère la réservation de l'autre. Sinon Odoo la libère de lui-même, mais en
        rompant le lien entre la réception et l'expédition."""
        par_transit = self.browse() if self.env.su else self._quinc_par_le_transit()
        if not par_transit:
            return
        complets = par_transit._quinc_chaine_complete()
        reprises = complets.filtered(
            lambda m: m.location_id.usage == "transit" and m.move_orig_ids
        ) - complets._quinc_receptions()
        if reprises:
            reprises.with_env(self.env)._quinc_verifie_ecriture()
            reprises._quinc_receptions_soeurs()._do_unreserve()
        self._quinc_oublie_chaine()

    def _quinc_receptions_soeurs(self):
        """Les réceptions à faire des mêmes expéditions."""
        return self.move_orig_ids.move_dest_ids._quinc_receptions().filtered(
            lambda m: m.state not in ("done", "cancel"))

    @traitement_d_odoo
    def _action_done(self, cancel_backorder=False):
        self._quinc_libere_les_reprises()
        faits = super(StockMove, self.with_context(
            **{CLE_VALIDATION: MARQUE_VALIDATION}))._action_done(
                cancel_backorder=cancel_backorder).with_env(self.env)
        faits._quinc_verifie_les_livraisons()
        faits._quinc_verifie_sorties_du_transit()
        par_transit = faits._quinc_par_le_transit()
        if par_transit:
            # L'utilisateur vient de valider ces mouvements avec ses propres droits.
            par_transit._quinc_chaine_complete()._quinc_suit_le_transfert()
            self._quinc_oublie_chaine()
        # Une fois ajusté ce que l'autre magasin attend.
        faits._quinc_verifie_entrees_du_transit()
        return faits

    def _quinc_verifie_les_livraisons(self):
        """Hors propriétaire, on ne livre au client que ce qui est commandé : ce qui part en
        plus serait à crédit sans que personne l'ait accordé. Vaut aussi pour un article
        ajouté au bon, qu'Odoo mettrait ensuite sur la commande. « Livré » a le sens
        qu'Odoo lui donne pour compter la commande (`_is_outgoing`) ; une ligne qui sort sans
        que son mouvement sorte n'y serait pas comptée du tout."""
        if _decide_seul(self.env):
            return
        # L'utilisateur vient de valider ces mouvements avec ses propres droits.
        livres = self.sudo().filtered(
            lambda m: m.state == "done" and not m.scrapped and m.quantity
            and any(e._is_outgoing()
                    for e in m.location_dest_id | m.move_line_ids.location_dest_id)
            and (m.sale_line_id or m.picking_id.sale_id))
        for mouvement in livres:
            if (not mouvement.sale_line_id
                    or not mouvement.location_dest_id._is_outgoing()
                    or mouvement.sale_line_id._quinc_trop_livree()):
                raise UserError(_(
                    "La livraison dépasse la commande : faites augmenter la commande.\n"
                    "« %(article)s », %(commande)s : le vendeur augmente la quantité sur la "
                    "commande, puis vous livrez.",
                    article=mouvement.product_id.display_name,
                    commande=(mouvement.sale_line_id.order_id
                              or mouvement.picking_id.sale_id).name))

    def _quinc_suit_le_transfert(self):
        """Après la validation de ces mouvements, en superutilisateur : rien ne
        reste en transit, ni à expédier, sans une réception qui l'attend."""
        for reception in self._quinc_receptions():
            en_transit, envois, receptions = reception._quinc_etat_du_transfert()
            reception._quinc_refuse_abandon(en_transit, sum(receptions.mapped("product_qty")))
            if envois and not receptions:
                envois._quinc_annule_envois(reception)
        # La marchandise expédiée est réservée pour la réception attendue.
        suites = self.filtered(lambda m: m.location_dest_id.usage == "transit").move_dest_ids
        suites._quinc_receptions()._quinc_ajuste_receptions()
        suites |= self._quinc_receptions_soeurs()
        suites.filtered(lambda m: m.state not in ("done", "cancel"))._action_assign()

    def _quinc_verifie_sorties_du_transit(self):
        """Rien ne sort du transit que par le transfert qui l'y a mis, et jamais plus
        que ce qui a été expédié. Quelle que soit la destination : Odoo laisserait
        livrer à un client, ou mettre au rebut, la marchandise de l'autre magasin."""
        # Par les lignes : ce sont elles qui déplacent le stock.
        sortis = self.sudo().filtered(
            lambda m: m.state == "done" and
            m.company_id.internal_transit_location_id in m.move_line_ids.location_id)
        if not sortis:
            return
        sortis._quinc_oublie_chaine()
        for sorti in sortis:
            chaine = sorti._quinc_transfert_complet()
            # Le propriétaire peut récupérer une marchandise restée en transit.
            if chaine == sorti and not self._quinc_hors_proprietaire():
                continue
            transit = sorti.company_id.internal_transit_location_id
            lignes = chaine.filtered(
                lambda m: m.state == "done" and m.product_id == sorti.product_id).move_line_ids
            entree = sum(lignes.filtered(lambda l: l.location_dest_id == transit)
                         .mapped("quantity_product_uom"))
            sortie = sum(lignes.filtered(lambda l: l.location_id == transit)
                         .mapped("quantity_product_uom"))
            if float_compare(
                    sortie, entree, precision_rounding=sorti.product_id.uom_id.rounding) > 0:
                raise UserError(_(
                    "« %(article)s » : la marchandise en transit ne sort que par le transfert "
                    "qui l'y a mise, et pas au-delà de ce que l'autre magasin a expédié "
                    "(%(quantite)s %(unite)s).",
                    article=sorti.product_id.display_name, quantite=entree,
                    unite=sorti.product_id.uom_id.name))
        sortis._quinc_oublie_chaine()

    def _quinc_verifie_entrees_du_transit(self):
        """Hors propriétaire, ce qui entre dans le transit est attendu par une
        réception de l'autre magasin, ou bien rend ce que ce magasin en a reçu."""
        if not self._quinc_hors_proprietaire():
            return
        # Par les lignes : ce sont elles qui déplacent le stock.
        entres = self.sudo().filtered(
            lambda m: m.state == "done" and
            m.company_id.internal_transit_location_id in m.move_line_ids.location_dest_id)
        if not entres:
            return
        entres._quinc_oublie_chaine()
        for entre in entres:
            if not entre._quinc_rend_au_transit() and not entre._quinc_est_attendu():
                raise UserError(_(
                    "« %s » : la marchandise n'entre en transit que par une demande de "
                    "transfert (« Demander un transfert »), et ne se rend que dans la limite "
                    "de ce qui a été reçu.", entre.product_id.display_name))
        entres._quinc_oublie_chaine()

    def _quinc_rend_au_transit(self):
        """Vrai si, dans ce transfert, le magasin de ce mouvement n'a pas renvoyé
        plus qu'il n'a reçu."""
        self.ensure_one()
        transit = self.company_id.internal_transit_location_id
        magasin = self.move_line_ids.location_id.warehouse_id
        if len(magasin) != 1:
            return False
        lignes = self._quinc_transfert_complet().filtered(
            lambda m: m.state == "done" and m.product_id == self.product_id).move_line_ids
        recu = sum(lignes.filtered(
            lambda l: l.location_id == transit and l.location_dest_id.warehouse_id == magasin)
            .mapped("quantity_product_uom"))
        rendu = sum(lignes.filtered(
            lambda l: l.location_dest_id == transit and l.location_id.warehouse_id == magasin)
            .mapped("quantity_product_uom"))
        return float_compare(
            rendu, recu, precision_rounding=self.product_id.uom_id.rounding) <= 0

    def _quinc_est_attendu(self):
        """Vrai si une réception à faire couvre tout ce qui est en transit."""
        self.ensure_one()
        magasin = self.move_line_ids.location_id.warehouse_id
        reception = self._quinc_transfert_complet()._quinc_receptions().filtered(
            lambda m: m.state not in ("done", "cancel") and m.product_id == self.product_id
            and m.location_dest_id.warehouse_id not in magasin)[:1]
        if not reception:
            return False
        en_transit, _envois, receptions = reception._quinc_etat_du_transfert()
        return float_compare(
            en_transit, sum(receptions.mapped("product_qty")),
            precision_rounding=self.product_id.uom_id.rounding) <= 0

    @api.model_create_multi
    def create(self, vals_list):
        if ecriture_directe(self):
            return cree_directement(self, vals_list)
        reliquat = self.env.context.get(CLE_RELIQUAT) is MARQUE_RELIQUAT
        # Avant et après, comme pour les lignes.
        if any(vals.get("state") == "done" or self.env["stock.picking"].browse(
                vals.get("picking_id")).state == "done" for vals in vals_list):
            self._quinc_refuse_correction()
        if not reliquat and self._quinc_hors_proprietaire():
            # Odoo ne contrôle pas `groups` à la création. Zéro, et non rien : le
            # contexte pourrait fournir une valeur par défaut.
            vals_list = [{**vals, "price_unit": 0} for vals in vals_list]
        mouvements = super().create(vals_list)
        mouvements._quinc_verifie_emplacements()
        # Le bon peut venir d'une valeur par défaut, et un mouvement de plus rouvre
        # un bon validé : on le reconnaît à ses autres mouvements, déjà faits.
        deja_valides = (mouvements.sudo().picking_id.move_ids - mouvements.sudo()).filtered(
            lambda m: m.state == "done" and not m.scrapped)
        if deja_valides or "done" in mouvements.mapped("state"):
            self._quinc_refuse_correction()
        if not reliquat:
            mouvements._quinc_verifie_liens_de_prix()
            # Se rattacher de soi-même au mouvement d'un autre magasin donnerait
            # prise sur lui : l'annuler, ou réserver son stock.
            lies = any(
                champ in vals or f"default_{champ}" in self.env.context
                for champ in LIENS_DE_CHAINE for vals in vals_list)
            if lies and self._quinc_hors_proprietaire():
                mouvements._quinc_mouvements_lies().check_access("read")
        return mouvements

    def write(self, vals):
        if ecriture_directe(self):
            return ecrit_directement(self, vals)
        if vals.keys() <= CHAMPS_DU_DEVIS:
            self = self._quinc_mouvements_du_devis()
        # Odoo ne vérifie qu'après avoir déjà rédigé des messages de suivi.
        self.check_access("write")
        if CHAMPS_D_UN_MOUVEMENT_FAIT & vals.keys() and (
                "done" in self.mapped("state")
                or vals.get("state") == "done"
                and self.env.context.get(CLE_VALIDATION) is not MARQUE_VALIDATION):
            self._quinc_refuse_correction()
        chaine = LIENS_DE_CHAINE & vals.keys() and self._quinc_hors_proprietaire()
        if chaine:
            # Odoo déplace des liens entre les mouvements d'un transfert qu'il fusionne.
            transfert = self | self.sudo().picking_id.move_ids.with_env(self.env)
            lies = transfert._quinc_mouvements_lies()
        # Avant (un mouvement de l'autre magasin ne se modifie pas) et après.
        self._quinc_verifie_emplacements()
        if CHAMPS_DU_TRAJET & vals.keys():
            with self._quinc_garde_transfert():
                resultat = super().write(vals)
        else:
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
        if self._quinc_par_le_transit():
            self._quinc_oublie_chaine()
        return reliquats.with_env(self.env)

    def _prepare_move_split_vals(self, qty):
        if not self._quinc_par_le_transit():
            # Le prix n'est lisible que par le propriétaire.
            return super(StockMove, self.sudo())._prepare_move_split_vals(qty)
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
