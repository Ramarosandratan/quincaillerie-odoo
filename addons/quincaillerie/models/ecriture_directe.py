"""Ce qu'un utilisateur peut écrire lui-même sur les documents de stock.

Hors propriétaire, seuls les champs de `CHAMPS_SAISIS` s'écrivent directement,
depuis un écran ou par un appel technique (RPC). Tout le reste (état, liens entre
mouvements, commande d'origine, prix...) n'est écrit que par Odoo, pendant les
traitements marqués par `traitement_d_odoo` ou en superutilisateur.
"""
from functools import wraps

from odoo import SUPERUSER_ID, Command
from odoo.exceptions import AccessError, UserError
from odoo.models import BaseModel
from odoo.tools import clean_context

from .product import GROUPE_PROPRIETAIRE


class Marque(str):
    """Un texte qui n'est égal qu'à lui-même : rien de ce qui vient du navigateur
    n'est cet objet. Odoo réutilise l'environnement d'un contexte égal ; avec un
    texte ordinaire, une imitation prendrait la place de la marque, ou l'inverse."""
    __slots__ = ()

    def __eq__(self, autre):
        return self is autre

    def __ne__(self, autre):
        return self is not autre

    __hash__ = object.__hash__


CLE_TRAITEMENT = "quinc_traitement"
MARQUE_TRAITEMENT = Marque("traitement-odoo")

# Les champs que les écrans standard laissent remplir.
CHAMPS_SAISIS = {
    "stock.picking": {
        # L'en-tête du bon.
        "partner_id", "scheduled_date", "priority", "user_id", "note", "origin",
        "move_type", "picking_properties",
        # Son trajet, vérifié par `_quinc_garde_transfert` et `_quinc_verifie_trajet`.
        "location_id", "location_dest_id", "picking_type_id",
        # Ses articles : chaque mouvement est contrôlé à son tour.
        "move_ids", "move_ids_without_package",
        # À qui la marchandise a été remise, même après la validation.
        "quinc_recu_par", "quinc_recu_le",
    },
    "stock.move": {
        # Ce qui est demandé, et sa description.
        "product_id", "product_uom_qty", "product_uom", "product_packaging_id", "name",
        "description_picking", "origin", "partner_id", "date", "date_deadline", "sequence",
        # Ce qui est fait : chaque ligne est contrôlée à son tour.
        "quantity", "picked", "move_line_ids",
        # Son trajet, comme pour le bon.
        "location_id", "location_dest_id",
    },
    "stock.move.line": {
        "quantity", "picked", "product_uom_id", "date",
        # L'emplacement où prendre ou ranger, directement ou par le stock choisi.
        "location_id", "location_dest_id", "quant_id",
    },
    "stock.scrap": {
        "product_id", "scrap_qty", "product_uom_id", "location_id", "scrap_location_id",
        "picking_id", "origin", "scrap_reason_tag_ids", "should_replenish",
    },
    # Le magasin et le déclenchement sont vérifiés par `_quinc_verifie_seuils`.
    "stock.warehouse.orderpoint": {
        "product_id", "warehouse_id", "location_id", "route_id", "trigger", "active",
        "product_min_qty", "product_max_qty", "qty_multiple", "visibility_days",
        "qty_to_order", "qty_to_order_manual", "snoozed_until",
        # Calculés : la liste d'Odoo les renvoie, ils ne sont pas enregistrés.
        "qty_on_hand", "qty_forecast",
    },
    # Aucun écran : Odoo les écrit avec les droits de qui confirme une commande.
    "procurement.group": {"partner_id", "move_type"},
}

# Ceux qui ne se choisissent qu'à la création : le document auquel on se rattache
# (il doit être modifiable par l'utilisateur) et ce qui en découle.
CHAMPS_A_LA_CREATION = {
    "stock.picking": set(),
    "stock.move": {"picking_id", "picking_type_id", "company_id", "additional"},
    "stock.move.line": {"move_id", "picking_id", "product_id", "company_id"},
    "stock.scrap": {"company_id"},
    "stock.warehouse.orderpoint": {"name", "company_id"},
    "procurement.group": {"name", "sale_id"},
}

# Ceux qui ne changent plus une fois le document confirmé.
CHAMPS_DU_BROUILLON = {
    "stock.picking": {"picking_type_id"},
    "stock.move": {"product_id"},
}

# Ceux qu'aucun écran ne remplit par une valeur par défaut. Une quantité ainsi
# fournie s'ajouterait aux mouvements qu'Odoo crée lui-même.
CHAMPS_SANS_DEFAUT = {
    # Le vendeur signerait sinon la livraison qu'Odoo crée pour sa commande.
    "stock.picking": {"quinc_recu_par", "quinc_recu_le"},
    "stock.move": {"product_uom_qty", "quantity", "picked"},
    "stock.move.line": {"quantity", "picked"},
    "stock.scrap": {"scrap_qty"},
    # Il rattacherait à une commande les transferts qu'Odoo crée ensuite.
    "procurement.group": {"sale_id"},
}

DOCUMENTS = ("picking_id", "move_id")

# Les deux clés du contexte qu'Odoo recopie dans le reliquat d'un mouvement : son
# origine et son unité. Odoo pose lui-même la seconde, après l'entrée du traitement.
CLES_RECOPIEES = {"source_location_id", "force_split_uom_id"}


def en_traitement(enregistrements):
    """Vrai pendant un traitement d'Odoo."""
    return enregistrements.env.context.get(CLE_TRAITEMENT) is MARQUE_TRAITEMENT


def pour_odoo(enregistrements):
    return enregistrements.with_context(**{CLE_TRAITEMENT: MARQUE_TRAITEMENT})


def sans_defauts(enregistrements):
    """Sans les `default_*` du contexte, ni les clés qu'Odoo recopie. Ils viennent du
    navigateur et vaudraient une écriture sur tout ce qu'Odoo crée ensuite, même en
    superutilisateur."""
    contexte = enregistrements.env.context
    propre = {cle: valeur for cle, valeur in clean_context(contexte).items()
              if cle not in CLES_RECOPIEES}
    return enregistrements if len(propre) == len(contexte) else (
        enregistrements.with_context(propre))


def contexte_neuf(enregistrements):
    """Avec la langue et les sociétés seulement. Pour écrire en superutilisateur à la demande
    d'un utilisateur : plusieurs clés du contexte changent ce qu'Odoo enregistre dans une
    facture, et elles peuvent venir du navigateur."""
    contexte = enregistrements.env.context
    return enregistrements.with_context({
        cle: contexte[cle] for cle in ("lang", "allowed_company_ids") if cle in contexte})


def ecriture_directe(enregistrements):
    """Vrai si c'est l'utilisateur qui écrit, et qu'il n'est pas propriétaire."""
    env = enregistrements.env
    return not (env.su or en_traitement(enregistrements)
                or env.user.has_group(GROUPE_PROPRIETAIRE))


def traitement_d_odoo(methode):
    """Décore une méthode dont Odoo écrit lui-même les champs techniques. Aucune
    valeur reçue de l'appelant ne doit y être écrite telle quelle : les valeurs par
    défaut du contexte sont retirées à l'entrée, pour tous. Celles qu'Odoo pose
    ensuite, pendant le traitement d'un utilisateur, restent."""
    @wraps(methode)
    def enveloppe(self, *args, **kwargs):
        if en_traitement(self):
            return methode(self, *args, **kwargs)
        propre = sans_defauts(self)
        resultat = methode(
            pour_odoo(propre) if ecriture_directe(self) else propre, *args, **kwargs)
        if isinstance(resultat, BaseModel):
            return resultat.with_env(self.env)
        if isinstance(resultat, dict) and CLE_TRAITEMENT in (resultat.get("context") or ()):
            # Une action pour le navigateur reprend souvent le contexte courant.
            resultat["context"] = {
                cle: v for cle, v in resultat["context"].items() if cle != CLE_TRAITEMENT}
        return resultat
    return enveloppe


def _refuse(modele, champ):
    raise AccessError(modele.env._(
        "Seul le propriétaire peut écrire directement « %(libelle)s » (%(champ)s) : Odoo "
        "remplit ce champ lui-même. Utilisez les boutons du document.",
        libelle=modele._fields[champ].get_description(modele.env, ["string"])["string"],
        champ=champ))


def _sans_effet(champ, valeur):
    """Ce que le navigateur envoie d'office pour un document neuf."""
    return (not valeur or (champ == "state" and valeur == "draft")
            or isinstance(valeur, (list, tuple)) and all(
                isinstance(c, (list, tuple)) and (
                    c[0] == Command.CLEAR or c[0] == Command.SET and not c[2])
                for c in valeur))


def _verifie_commandes(enregistrements, champ, commandes, creation):
    """Les documents créés ou modifiés à travers celui-ci. En rattacher ou en
    détacher reviendrait à changer `picking_id` ou `move_id`."""
    if creation and _sans_effet(champ, commandes):
        return commandes
    # Un document neuf n'a encore rien à modifier ni à supprimer.
    modele = enregistrements.env[enregistrements._fields[champ].comodel_name]
    verifiees = []
    for commande in commandes if isinstance(commandes, (list, tuple)) else [None]:
        code = commande[0] if isinstance(commande, (list, tuple)) and commande else None
        if code == Command.CREATE:
            verifiees.append(Command.create(valeurs_saisies(modele, commande[2], creation=True)))
        elif code == Command.UPDATE and not creation:
            verifiees.append(Command.update(
                commande[1], valeurs_saisies(modele.browse(commande[1]), commande[2])))
        elif code == Command.DELETE and not creation:
            verifiees.append(commande)
        else:
            _refuse(enregistrements, champ)
    return verifiees


def valeurs_saisies(enregistrements, vals, creation=False):
    """Les valeurs, si l'utilisateur a le droit de les écrire lui-même ; à la
    création, sans celles qui n'auraient pas d'effet. Sinon, un refus."""
    nom = enregistrements._name
    permis = CHAMPS_SAISIS[nom] | (CHAMPS_A_LA_CREATION[nom] if creation else set())
    brouillon = CHAMPS_DU_BROUILLON.get(nom, set())
    verifiees = {}
    for champ, valeur in vals.items():
        # Un champ inconnu est l'affaire d'Odoo.
        if champ in enregistrements._fields and champ not in permis:
            # Le prix a son propre contrôle : à la création, il est mis à zéro.
            if creation and (_sans_effet(champ, valeur) or champ == "price_unit"):
                continue
            _refuse(enregistrements, champ)
        if not creation and champ in brouillon and enregistrements.sudo().filtered(
                lambda e: e.state != "draft" and e[champ].id != valeur):
            _refuse(enregistrements, champ)
        definition = enregistrements._fields.get(champ)
        if definition and definition.type == "one2many":
            valeur = _verifie_commandes(enregistrements, champ, valeur, creation)
        verifiees[champ] = valeur
    return verifiees


def _trajets(enregistrements):
    """Ces documents et ceux qu'ils contiennent, avec leurs emplacements."""
    documents = enregistrements.sudo()
    contenus = {
        "stock.picking": lambda: (documents, documents.move_ids, documents.move_line_ids),
        "stock.move": lambda: (documents, documents.move_line_ids),
        "stock.move.line": lambda: (documents,),
    }.get(enregistrements._name, tuple)()
    return {document: document.location_id | document.location_dest_id
            for groupe in contenus for document in groupe}


def verifie_trajets(enregistrements, avant=None):
    """Les emplacements que l'utilisateur vient de donner, quel qu'en soit le moyen :
    champ, document enfant, stock choisi ou valeur par défaut du contexte."""
    for document, emplacements in _trajets(enregistrements).items():
        choisis = emplacements - (avant or {}).get(document, emplacements.browse())
        if choisis:
            choisis.with_env(enregistrements.env)._quinc_verifie_trajet(document)


def cree_directement(modele, vals_list):
    """La création demandée par l'utilisateur, puis le contrôle du document auquel
    il s'est rattaché, y compris par une valeur par défaut du contexte."""
    vals_list = [valeurs_saisies(modele, vals, creation=True) for vals in vals_list]
    crees = pour_odoo(modele).create(vals_list).with_env(modele.env)
    verifie_documents(crees)
    verifie_trajets(crees)
    return crees


def ecrit_directement(enregistrements, vals):
    vals = valeurs_saisies(enregistrements, vals)
    avant = _trajets(enregistrements)
    resultat = pour_odoo(sans_defauts(enregistrements)).write(vals)
    if vals.keys() & set(DOCUMENTS):
        verifie_documents(enregistrements)
    verifie_trajets(enregistrements, avant)
    return resultat


def copie_directement(enregistrements, default):
    if enregistrements._name in ("stock.picking", "stock.move"):
        mouvements = (enregistrements if enregistrements._name == "stock.move"
                      else enregistrements.move_ids)
        if mouvements._quinc_non_duplicables():
            # Validée de nouveau, la copie fausserait la commande et le coût moyen.
            raise UserError(enregistrements.env._(
                "Seul le propriétaire duplique une réception d'achat, une livraison de "
                "vente ou un transfert entre magasins."))
    default = dict(default or {})
    valeurs_saisies(enregistrements, default, creation=True)
    if default.get("price_unit"):
        del default["price_unit"]
    copies = pour_odoo(sans_defauts(enregistrements)).copy(default).with_env(enregistrements.env)
    verifie_documents(copies)
    verifie_trajets(copies)
    return copies


def verifie_documents(enregistrements):
    for champ in DOCUMENTS:
        if champ in enregistrements._fields:
            enregistrements.sudo()[champ].with_env(enregistrements.env).check_access("write")


def defauts_permis(nom):
    """Les champs de ce modèle qu'une valeur par défaut peut remplir ; `None` s'il n'a pas de
    liste fermée."""
    if nom not in CHAMPS_SAISIS:
        return None
    return (CHAMPS_SAISIS[nom] | CHAMPS_A_LA_CREATION[nom]) - CHAMPS_SANS_DEFAUT.get(nom, set())


def defauts_saisis(modele, defauts, permis=None):
    """Ces valeurs par défaut, sans celles que l'utilisateur ne pourrait pas écrire
    lui-même. Il les fournit par le contexte du navigateur ou par un `ir.default`
    personnel : elles vaudraient une écriture. Odoo reprend alors celle du champ.

    Vaut aussi quand Odoo crée en superutilisateur au nom de l'utilisateur ; aucun
    `ir.default` ne s'applique dans ce cas. Les documents enfants (one2many) ne
    viennent jamais d'une valeur par défaut."""
    env = modele.env
    if env.uid == SUPERUSER_ID or env.user.has_group(GROUPE_PROPRIETAIRE):
        return defauts
    if permis is None:
        permis = defauts_permis(modele._name)
    personnels = env["ir.default"]._get_model_defaults(modele._name) if env.su else {}
    filtres = {}
    for nom, valeur in defauts.items():
        champ = modele._fields.get(nom)
        if champ and (
                nom not in permis or champ.type == "one2many"
                or nom in personnels and f"default_{nom}" not in env.context):
            if not champ.default:
                continue
            valeur = champ.convert_to_write(champ.convert_to_record(
                champ.convert_to_cache(champ.default(modele), modele, validate=False),
                modele), modele)
        filtres[nom] = valeur
    return filtres
