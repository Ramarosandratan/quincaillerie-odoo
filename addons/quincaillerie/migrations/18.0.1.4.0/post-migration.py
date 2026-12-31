import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    """Cloisonne les ventes par magasin. Le magasin par défaut des utilisateurs, champ
    calculé et enregistré, est déjà rempli par Odoo quand il crée la colonne."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    _rattache_les_devis(env)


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
