import logging

from odoo import SUPERUSER_ID, api

from odoo.addons.quincaillerie.models.product import GROUPE_PROPRIETAIRE
from odoo.addons.quincaillerie.models.res_company import QUINC_SHOPS

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Cloisonne les ventes par magasin, installe les tarifs des clients et leur plafond de
    crédit, facture les marchandises sur les quantités livrées, arrête les SMS de livraison, crée
    les journaux de règlements des clients, donne leur magasin aux factures et retire les valeurs
    par défaut personnelles.
    Le magasin par défaut des utilisateurs, champ calculé et enregistré, est déjà rempli par
    Odoo quand il crée la colonne."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    _rattache_les_devis(env)
    _installe_les_tarifs(env)
    _note_les_prix_en_place(env)
    _active_le_plafond_de_credit(env)
    _facture_sur_le_livre(env)
    _arrete_les_sms(env)
    _installe_les_reglements(env)
    _rattache_les_factures(env)
    _retire_les_defauts_personnels(env)


def _rattache_les_devis(env):
    """Rattache au magasin de son vendeur le devis qui n'est pas dans l'un des siens.

    Jusqu'ici, un devis fait sans choisir de magasin prenait le premier de la société, et
    seul son vendeur le voyait : la règle par magasin le lui cacherait. Une commande
    confirmée garde son magasin, d'où part la marchandise."""
    for devis in env["sale.order"].search([]):
        vendeur = devis.user_id
        magasin = vendeur._quinc_magasin_pour(devis.company_id)
        if (not magasin or not vendeur._quinc_est_cloisonne()
                or devis.warehouse_id in vendeur.quinc_warehouse_ids):
            continue
        if devis.warehouse_id and devis._quinc_est_engage():
            _logger.warning(
                "La commande %s part de « %s », qui n'est pas un magasin de son vendeur : "
                "il ne la voit plus.", devis.name, devis.warehouse_id.name)
            continue
        _logger.info("Le devis %s passe au magasin « %s ».", devis.name, magasin.name)
        devis.warehouse_id = magasin


def _installe_les_tarifs(env):
    """Crée les tarifs des sociétés déjà en place, et signale les règles sur le coût, qu'on
    ne peut plus enregistrer mais qu'Odoo appliquerait encore."""
    for societe in env["res.company"].search([]):
        if any(societe._quinc_shop_warehouse(nom, code) for nom, code in QUINC_SHOPS):
            societe._quinc_setup_tarifs()
    for regle in env["product.pricelist.item"].search([("base", "=", "standard_price")]):
        _logger.warning(
            "Le tarif « %s » a une règle calculée sur le coût (%s) : à remplacer.",
            regle.pricelist_id.name, regle.id)


def _active_le_plafond_de_credit(env):
    """Les plafonds déjà accordés restent ; les commandes déjà confirmées aussi, et elles
    comptent dans la dette. Signale les comptes clients d'une caisse, qu'on ne peut plus y
    ajouter."""
    for societe in env["res.company"].search([]):
        if any(societe._quinc_shop_warehouse(nom, code) for nom, code in QUINC_SHOPS):
            societe._quinc_setup_credit()
    for caisse in env["pos.config"].with_context(active_test=False).search([]):
        for moyen in caisse.payment_method_ids.filtered(lambda m: m.type == "pay_later"):
            _logger.warning(
                "La caisse « %s » accepte « %s », un compte client : à retirer.",
                caisse.name, moyen.name)


def _note_les_prix_en_place(env):
    """Les prix des devis d'avant ce contrôle sont tenus pour accordés : sinon, un vendeur ne
    pourrait plus changer la quantité d'une ligne déjà remisée."""
    for modele in ("sale.order.line", "sale.order.option"):
        for ligne in env[modele].search([("quinc_prix_verifie", "=", False)]):
            if ligne._quinc_a_un_prix():
                ligne._quinc_note_le_prix(SUPERUSER_ID)


def _facture_sur_le_livre(env):
    """Les articles déjà créés, archivés compris, mais pas les services, puis ce qui reste à
    facturer sur les commandes en cours."""
    for societe in env["res.company"].search([]):
        if any(societe._quinc_shop_warehouse(nom, code) for nom, code in QUINC_SHOPS):
            societe._quinc_setup_facturation()
    env["product.template"].with_context(active_test=False, tracking_disable=True).search([
        ("type", "=", "consu"), ("invoice_policy", "!=", "delivery"),
    ]).invoice_policy = "delivery"
    # Odoo ne revient pas de lui-même sur les commandes confirmées : sans cela, elles se
    # factureraient sur les quantités commandées jusqu'à leur prochaine livraison. Une ligne
    # déjà toute facturée avant d'être livrée reste soldée : il n'y a rien à rembourser.
    lignes = env["sale.order.line"].search([
        ("state", "=", "sale"), ("display_type", "=", False), ("product_id.type", "=", "consu"),
    ]).filtered(lambda ligne: not (
        ligne.qty_invoiced >= ligne.product_uom_qty and ligne.qty_invoiced > ligne.qty_delivered))
    # Comme après une livraison : quantité, montants et états de facturation se recalculent.
    lignes.modified(["qty_delivered"])


def _arrete_les_sms(env):
    """Odoo les avait activés d'office, ou un magasinier en répondant à sa question."""
    for societe in env["res.company"].search([]):
        if any(societe._quinc_shop_warehouse(nom, code) for nom, code in QUINC_SHOPS):
            societe._quinc_setup_sms()


def _installe_les_reglements(env):
    """Le magasin des paiements, champ calculé et enregistré, est déjà rempli par Odoo."""
    for societe in env["res.company"].search([]):
        if any(societe._quinc_shop_warehouse(nom, code) for nom, code in QUINC_SHOPS):
            societe._quinc_setup_reglements()


def _rattache_les_factures(env):
    """Une facture prend le magasin de sa caisse ou de sa commande. Faite à la main, sans l'un
    ni l'autre, elle prend celui de son vendeur, qui la voyait jusqu'ici."""
    for facture in env["account.move"].search([
            ("move_type", "in", env["account.move"].get_sale_types(include_receipts=True)),
            ("quinc_warehouse_id", "=", False)], order="id"):
        facture._quinc_rattache_au_magasin()
        vendeur = facture.invoice_user_id
        if (not facture.quinc_warehouse_id and vendeur and vendeur._quinc_est_cloisonne()
                and not facture.line_ids.sale_line_ids):
            facture.quinc_warehouse_id = vendeur._quinc_magasin_pour(facture.company_id)
        if not facture.quinc_warehouse_id:
            _logger.warning(
                "La facture %s n'a pas de magasin, ou en réunit deux : seul le propriétaire la "
                "voit. Il peut y choisir un magasin.", facture.name or facture.id)


def _retire_les_defauts_personnels(env):
    """Hors propriétaire, on ne peut plus en enregistrer (voir ir_default.py) ; ceux déjà en place
    s'appliqueraient encore."""
    defauts = env["ir.default"].search([("user_id", "not in", (False, SUPERUSER_ID))]).filtered(
        lambda defaut: not defaut.user_id.has_group(GROUPE_PROPRIETAIRE))
    for defaut in defauts:
        _logger.info(
            "Valeur par défaut de %s retirée : %s.%s.", defaut.user_id.login,
            defaut.field_id.model, defaut.field_id.name)
    defauts.unlink()
