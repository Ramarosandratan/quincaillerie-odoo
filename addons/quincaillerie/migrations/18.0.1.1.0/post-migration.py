from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Retire « utilisateur du stock » du rôle Vendeur et des comptes qui ne
    l'avaient que par lui : modifier le fichier XML n'enlève pas un groupe."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env.ref("quincaillerie.group_quinc_vendeur")._remove_group(
        env.ref("stock.group_stock_user"))
