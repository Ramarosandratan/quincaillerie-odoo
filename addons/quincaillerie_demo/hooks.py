"""Nom de la société, codes-barres, stock et achats de démonstration, posés à l'installation."""
from .achats import jeu_d_achats

# Articles en rupture au Magasin 2, pour montrer la différence entre magasins.
RUPTURES_MAG2 = (
    "demo_visserie_16", "demo_outillage_21", "demo_plomberie_23", "demo_electricite_20",
    "demo_peinture_02", "demo_gros_oeuvre_02", "demo_serrurerie_03", "demo_divers_08",
)


def post_init_hook(env):
    _nom_de_la_societe(env)
    articles = _articles_demo(env)
    # Dans l'ordre des identifiants externes : la séquence donne des codes
    # reproductibles.
    for article in articles.values():
        article.action_quinc_generate_barcode()
    _stock_initial(env, articles)
    _langue_des_comptes(env)
    # En dernier : la commande est créée dans la langue du propriétaire.
    jeu_d_achats(env, articles)


def _nom_de_la_societe(env):
    """Remplace le nom par défaut d'Odoo, imprimé sur les reçus. Un nom choisi reste."""
    if env.company.name == "My Company":
        env.company.name = "Quincaillerie Démo (fictif)"


def _articles_demo(env):
    """Les articles de ce module, indexés et triés par identifiant externe."""
    donnees = env["ir.model.data"].search(
        [("module", "=", "quincaillerie_demo"), ("model", "=", "product.template")],
        order="name")
    return {d.name: env["product.template"].browse(d.res_id) for d in donnees}


def _quantite_mag1(article, rang):
    """Quantité plausible selon l'unité et le prix, variée d'un article à l'autre."""
    if article.uom_id == article.env.ref("uom.product_uom_meter"):
        base = 180
    elif article.uom_id == article.env.ref("uom.product_uom_kgm"):
        base = 90
    elif article.uom_id == article.env.ref("uom.product_uom_litre"):
        base = 40
    elif article.list_price < 2000:
        base = 300
    elif article.list_price < 20000:
        base = 45
    elif article.list_price < 100000:
        base = 18
    else:
        base = 6
    # Entre 70 % et 130 % de la base.
    return round(base * (7 + rang * 3 % 7) / 10)


def _stock_initial(env, articles):
    """Inventaire initial des deux magasins, avec mouvements et valorisation."""
    company = env.company
    entrepots = {
        code: env["stock.warehouse"].search(
            [("code", "=", code), ("company_id", "=", company.id)])
        for code in ("MAG1", "MAG2")
    }
    comptages = []
    for rang, (nom, article) in enumerate(articles.items()):
        quantite = _quantite_mag1(article, rang)
        for code, entrepot in entrepots.items():
            if code == "MAG2":
                if nom in RUPTURES_MAG2:
                    continue
                # Le second magasin est plus petit.
                quantite = round(quantite * 0.6)
            comptages.append({
                "product_id": article.product_variant_id.id,
                "location_id": entrepot.lot_stock_id.id,
                "inventory_quantity": quantite,
            })
    env["stock.quant"].with_context(inventory_mode=True).create(comptages).action_apply_inventory()


def _langue_des_comptes(env):
    """Passe les comptes de démonstration en français si la langue est installée."""
    if not env["res.lang"].search_count([("code", "=", "fr_FR")]):
        return
    comptes = env["ir.model.data"].search(
        [("module", "=", "quincaillerie_demo"), ("model", "=", "res.users")])
    env["res.users"].browse(comptes.mapped("res_id")).lang = "fr_FR"
