from odoo import SUPERUSER_ID, api

from odoo.addons.quincaillerie.models.res_company import QUINC_SHOPS


def migrate(cr, version):
    """Crée les routes entre magasins des sociétés déjà en place : la mise en
    place ne se lance d'elle-même qu'à l'installation."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    for societe in env["res.company"].search([]):
        if any(societe._quinc_shop_warehouse(nom, code) for nom, code in QUINC_SHOPS):
            societe._quinc_setup_reassort()
