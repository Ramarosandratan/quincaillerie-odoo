{
    "name": "Quincaillerie",
    "license": "LGPL-3",
    "application": True,
    "depends": ["point_of_sale", "stock", "sale_management", "purchase", "account"],
    "data": [
        "security/quinc_groups.xml",
        "security/ir.model.access.csv",
        "security/quinc_rules.xml",
        "data/uom_data.xml",
        "data/product_category_data.xml",
        "data/pos_category_data.xml",
        "data/ir_sequence_data.xml",
        "views/res_users_views.xml",
        "views/product_views.xml",
    ],
    "post_init_hook": "post_init_hook",
}
