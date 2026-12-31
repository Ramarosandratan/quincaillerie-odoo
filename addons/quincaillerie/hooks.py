def post_init_hook(env):
    """Mise en place à l'installation du module."""
    env.company._quinc_setup_shops()
    # Quand `account` est installé en même temps que ce module, Odoo garde en
    # attente un chargement du plan comptable qu'il lancerait après ce hook. Le
    # plan est déjà chargé ci-dessus : le relancer réécrirait nos réglages.
    if hasattr(env.registry, "_auto_install_template"):
        del env.registry._auto_install_template
