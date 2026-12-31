"""Fournisseurs, prix d'achat, seuils minimum et commande à recevoir de la démonstration.

Seuils et commande sont créés par le compte `patron` : un seuil manuel créé par le
superutilisateur est supprimé par Odoo dès qu'il a été servi.
"""
from odoo import Command

# Fournisseur fictif de chaque famille (partie du nom de l'identifiant externe).
FOURNISSEURS = {
    "visserie": "demo_fournisseur2",
    "outillage": "demo_fournisseur3",
    "plomberie": "demo_fournisseur4",
    "electricite": "demo_fournisseur4",
    "peinture": "demo_fournisseur3",
    "gros_oeuvre": "demo_fournisseur2",
    "serrurerie": "demo_fournisseur3",
    "divers": "demo_fournisseur3",
}
# Ciments, plâtre et colle : à la cimenterie, pas chez le marchand d'acier.
CIMENTERIE = tuple(f"demo_gros_oeuvre_{n:02d}" for n in range(1, 6))

# Articles en rupture au Magasin 2, pour montrer la différence entre magasins.
RUPTURES_MAG2 = (
    "demo_visserie_16", "demo_outillage_21", "demo_plomberie_23", "demo_electricite_20",
    "demo_peinture_02", "demo_gros_oeuvre_02", "demo_serrurerie_03", "demo_divers_08",
)
# Sous leur seuil au Magasin 1 seulement.
BAS_AU_MAGASIN_1 = (
    "demo_visserie_07", "demo_electricite_04", "demo_gros_oeuvre_01", "demo_peinture_19",
)
# Trente articles courants avec un seuil minimum dans chaque magasin.
ARTICLES_A_SEUIL = RUPTURES_MAG2 + BAS_AU_MAGASIN_1 + (
    # Au-dessus de leur seuil dans les deux magasins.
    "demo_visserie_02", "demo_visserie_05", "demo_visserie_13", "demo_visserie_14",
    "demo_visserie_17", "demo_outillage_12", "demo_outillage_24", "demo_plomberie_05",
    "demo_plomberie_14", "demo_plomberie_20", "demo_electricite_01", "demo_electricite_09",
    "demo_electricite_15", "demo_electricite_22", "demo_peinture_17", "demo_gros_oeuvre_08",
    "demo_gros_oeuvre_17", "demo_serrurerie_02",
)

# Commande à recevoir au Magasin 1 : (article, quantité dans son unité d'achat).
FOURNISSEUR_DE_LA_COMMANDE = "demo_fournisseur4"
COMMANDE = (
    ("demo_electricite_09", 10),
    ("demo_electricite_11", 20),
    ("demo_electricite_15", 30),
    ("demo_electricite_01", 2),
)


def jeu_d_achats(env, articles):
    """`articles` : {identifiant externe: product.template} du catalogue de démonstration."""
    patron = env.ref("quincaillerie_demo.demo_user_proprietaire")
    _fournisseurs(env, articles)
    # La langue aussi : `env(user=...)` garderait celle de l'installation.
    env_patron = env(user=patron, context={**env.context, "lang": patron.lang})
    magasins = {
        code: env_patron["stock.warehouse"].search(
            [("code", "=", code), ("company_id", "=", patron.company_id.id)])
        for code in ("MAG1", "MAG2")
    }
    _seuils(env_patron, articles, magasins)
    _commande_a_recevoir(env_patron, articles, magasins["MAG1"])


def _fournisseurs(env, articles):
    """Un fournisseur par article, au coût de l'article, dans son unité d'achat."""
    offres = []
    for nom, article in articles.items():
        famille = nom.removeprefix("demo_").rsplit("_", 1)[0]
        fournisseur = "demo_fournisseur1" if nom in CIMENTERIE else FOURNISSEURS[famille]
        offres.append({
            "partner_id": env.ref(f"quincaillerie_demo.{fournisseur}").id,
            "product_tmpl_id": article.id,
            "price": round(article.uom_id._compute_price(
                article.standard_price, article.uom_po_id)),
        })
    env["product.supplierinfo"].create(offres)


def _seuils(env, articles, magasins):
    seuils = []
    for nom in ARTICLES_A_SEUIL:
        produit = articles[nom].product_variant_id
        stocks = {
            code: produit.with_context(warehouse_id=magasin.id).qty_available
            for code, magasin in magasins.items()
        }
        for code, magasin in magasins.items():
            # En rupture : le seuil vient du stock habituel, celui du Magasin 1.
            stock = stocks[code] or round(stocks["MAG1"] * 0.6)
            if code == "MAG1" and nom in BAS_AU_MAGASIN_1:
                mini, maxi = stock + max(2, round(stock * 0.2)), stock * 2
            else:
                mini = max(1, round(stock * 0.3))
                maxi = max(mini + 1, stock)
            seuils.append({
                "warehouse_id": magasin.id,
                "location_id": magasin.lot_stock_id.id,
                "product_id": produit.id,
                "product_min_qty": mini,
                "product_max_qty": maxi,
            })
    env["stock.warehouse.orderpoint"].create(seuils)


def _commande_a_recevoir(env, articles, magasin):
    """Confirmée, pas encore reçue. Le fournisseur a augmenté ses prix de 10 % :
    la réception fera monter le coût moyen."""
    lignes = []
    for nom, quantite in COMMANDE:
        article = articles[nom]
        offre = article.seller_ids[:1]
        lignes.append(Command.create({
            "product_id": article.product_variant_id.id,
            "product_qty": quantite,
            "product_uom": article.uom_po_id.id,
            "price_unit": round(offre.price * 1.1),
        }))
    env["purchase.order"].create({
        "partner_id": env.ref(f"quincaillerie_demo.{FOURNISSEUR_DE_LA_COMMANDE}").id,
        "picking_type_id": magasin.in_type_id.id,
        "order_line": lignes,
    }).button_confirm()
