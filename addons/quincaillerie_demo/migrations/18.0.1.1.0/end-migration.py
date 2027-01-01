from odoo import SUPERUSER_ID, api

from odoo.addons.quincaillerie_demo.hooks import _langue_des_comptes
from odoo.addons.quincaillerie_demo.ventes import jeu_de_ventes


def migrate(cr, version):
    """Le crochet d'installation ne rejoue pas à la mise à jour : ajoute les clients
    professionnels et leurs ventes. À la fin, quand tous les modules sont chargés : une vente
    passe par des champs que d'autres ajoutent."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    _langue_des_comptes(env)
    jeu_de_ventes(env)
