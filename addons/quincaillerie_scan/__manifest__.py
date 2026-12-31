{
    "name": "Quincaillerie - scan dans le stock",
    "version": "18.0.1.0.0",
    "author": "Projet quincaillerie-odoo",
    "summary": "Branche les écrans de scan de l'OCA (stock_barcodes) sur les rôles et les magasins.",
    # AGPL-3, comme les modules de l'OCA dont celui-ci dépend.
    "license": "AGPL-3",
    "depends": ["quincaillerie", "stock_barcodes"],
    "data": [
        "security/ir.model.access.csv",
        "security/quinc_scan_rules.xml",
        "data/stock_barcodes_data.xml",
        "views/scan_views.xml",
    ],
    "assets": {
        "web.assets_backend": ["quincaillerie_scan/static/src/**/*"],
    },
}
