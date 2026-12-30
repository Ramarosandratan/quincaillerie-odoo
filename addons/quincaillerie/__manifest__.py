{
    "name": "Quincaillerie",
    "license": "LGPL-3",
    "application": True,
    "depends": ["point_of_sale", "stock", "sale_management", "purchase", "account"],
    "data": ["security/ir.model.access.csv"],
    "post_init_hook": "post_init_hook",
}
