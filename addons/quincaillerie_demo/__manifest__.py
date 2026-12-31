{
    "name": "Quincaillerie - démonstration",
    "version": "18.0.1.0.0",
    "author": "Projet quincaillerie-odoo",
    "summary": "Jeu d'essai fictif. NE JAMAIS INSTALLER EN PRODUCTION.",
    "description": """
NE JAMAIS INSTALLER EN PRODUCTION.

Ce module crée des utilisateurs dont le mot de passe est identique au login
(dépôt public), des clients et fournisseurs fictifs, un catalogue aux prix
fictifs, un stock de démonstration, des prix d'achat, des seuils minimum et une
commande fournisseur à recevoir.
""",
    "license": "LGPL-3",
    "depends": ["quincaillerie"],
    "data": [
        "data/product.template.csv",
        "data/quinc_demo_partners.xml",
        "data/quinc_demo_users.xml",
    ],
    "post_init_hook": "post_init_hook",
}
