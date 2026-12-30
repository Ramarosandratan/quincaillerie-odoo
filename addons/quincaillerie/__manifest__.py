{
    "name": "Quincaillerie",
    "license": "LGPL-3",
    "application": True,
    "depends": ["point_of_sale", "stock", "sale_management", "purchase", "account"],
    "data": [
        "security/ir.model.access.csv",
        "data/uom_data.xml",
        "data/product_category_data.xml",
    ],
    "post_init_hook": "post_init_hook",
}
