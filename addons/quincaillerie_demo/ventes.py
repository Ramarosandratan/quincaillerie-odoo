"""Clients professionnels de la démonstration : tarif, plafond, un devis, et une commande à
crédit livrée, facturée et réglée en partie.

Les plafonds et les tarifs sont posés par le compte `patron`, le reste par `responsable1`, avec
leurs droits : la démonstration passe par les mêmes contrôles que les écrans.
"""
from odoo import Command

# Client : (plafond de crédit en ariary, tarif « Professionnel »).
CLIENTS = {
    "demo_client_pro1": (2000000, True),
    "demo_client_pro2": (600000, True),
    "demo_client_pro3": (1500000, False),
    "demo_client_pro4": (1000000, False),
}

# (article, quantité), au Magasin 1.
CLIENT_DU_DEVIS = "demo_client_pro1"
DEVIS = (
    ("demo_gros_oeuvre_07", 20),
    ("demo_gros_oeuvre_15", 5),
)
# (article, quantité commandée, quantité livrée). Le reste à payer et à livrer laisse ce client
# près de son plafond.
CLIENT_DE_LA_COMMANDE = "demo_client_pro2"
COMMANDE = (
    ("demo_peinture_08", 10, 5),
    ("demo_outillage_14", 20, 20),
)
PREMIER_VERSEMENT = 100000


def jeu_de_ventes(env):
    """Ne fait rien si ces clients ont déjà acheté : la démonstration a servi."""
    clients = {nom: env.ref(f"quincaillerie_demo.{nom}") for nom in CLIENTS}
    if env["sale.order"].search_count(
            [("partner_id", "in", [client.id for client in clients.values()])], limit=1):
        return
    patron = env.ref("quincaillerie_demo.demo_user_proprietaire")
    responsable = env.ref("quincaillerie_demo.demo_user_responsable1")
    _plafonds_et_tarifs(_au_nom_de(env, patron), clients)
    env_responsable = _au_nom_de(env, responsable)
    _devis(env_responsable, clients[CLIENT_DU_DEVIS], DEVIS)
    _commande_en_cours(env_responsable, clients[CLIENT_DE_LA_COMMANDE])


def _au_nom_de(env, utilisateur):
    # La langue aussi : `env(user=...)` garderait celle de l'installation.
    return env(user=utilisateur, context={**env.context, "lang": utilisateur.lang})


def _plafonds_et_tarifs(env, clients):
    for nom, (plafond, professionnel) in CLIENTS.items():
        valeurs = {"credit_limit": plafond}
        if professionnel:
            valeurs["property_product_pricelist"] = env.company.quinc_tarif_pro_id.id
        clients[nom].with_env(env).write(valeurs)


def _devis(env, client, lignes):
    """Dans le magasin par défaut de l'utilisateur."""
    return env["sale.order"].create({
        "partner_id": client.id,
        "order_line": [Command.create({
            "product_id": env.ref(f"quincaillerie_demo.{nom}").product_variant_id.id,
            "product_uom_qty": quantite,
        }) for nom, quantite in lignes],
    })


def _commande_en_cours(env, client):
    commande = _devis(env, client, [(nom, commandee) for nom, commandee, _livree in COMMANDE])
    commande.action_confirm()
    livrees = {env.ref(f"quincaillerie_demo.{nom}").product_variant_id: livree
               for nom, _commandee, livree in COMMANDE}
    livraison = commande.picking_ids
    for mouvement in livraison.move_ids:
        mouvement.write({"quantity": livrees[mouvement.product_id], "picked": True})
    # Livrée en partie : Odoo demande s'il faut un reliquat.
    question = livraison.button_validate()
    env[question["res_model"]].with_context(question["context"]).create({}).process()
    commande.action_quinc_creer_facture()
    commande.invoice_ids.action_quinc_enregistrer_reglement(PREMIER_VERSEMENT)
