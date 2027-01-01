"""Nul ne se rattache, hors propriétaire, à une fiche qu'il ne peut pas lire.

`onchange` s'appelle sur tout modèle sans qu'Odoo y contrôle le moindre droit. Il accepte un lien
vers n'importe quelle fiche, dans ses valeurs ou par une valeur par défaut du contexte, puis rend
des champs calculés en superutilisateur : le total d'un achat, le montant d'une facture. Écrire un
tel lien revient au même, la fiche écrite étant relue ensuite. Le contrôle est donc ici, pour tous
les modèles, présents et à venir.
"""
from ast import literal_eval
from collections import defaultdict

from odoo import Command, api, models
from odoo.exceptions import AccessError
from odoo.models import BaseModel, NewId
from odoo.tools import ormcache

from .ecriture_directe import defauts_permis, ecriture_directe, en_traitement
from .product import _decide_seul

# Des identifiants rangés dans un nombre ou un texte ordinaires, et le modèle qu'ils visent.
RATTACHEMENTS = ("res_id", "res_ids")
MODELES_DE_RATTACHEMENT = ("res_model", "model")


def _identifiant(modele, valeur):
    """L'identifiant d'une fiche enregistrée, ou `None` pour une fiche neuve. Un nombre écrit
    autrement (« 5 », 5.0) viserait la même fiche dans la base."""
    if isinstance(valeur, NewId):
        valeur = valeur.origin
    if not valeur or isinstance(valeur, str) and valeur[0].isalpha():
        # Le navigateur nomme les lignes neuves « virtual_1 ».
        return None
    if type(valeur) is not int:
        _refuse(modele)
    return valeur


def _refuse(modele):
    raise AccessError(modele.env._(
        "Vous ne pouvez pas vous rattacher à une fiche que vous n'avez pas le droit de lire "
        "(« %(modele)s », %(technique)s). Si vous en avez besoin, demandez au propriétaire.",
        modele=_libelle(modele), technique=modele._name))


def _libelle(modele):
    return modele.env["ir.model"]._get(modele._name).name


def _ajoute(liens, modele, valeur):
    if isinstance(valeur, BaseModel):
        valeur = list(valeur._ids)
    for fiche in valeur if isinstance(valeur, (list, tuple, set)) else [valeur]:
        if identifiant := _identifiant(modele, fiche):
            liens[modele._name].add(identifiant)


def _ajoute_commandes(liens, modele, commandes):
    """Les lignes nommées par une valeur x2many, et ce que leurs propres valeurs nomment."""
    if isinstance(commandes, BaseModel):
        return _ajoute(liens, modele, commandes)
    for commande in commandes if isinstance(commandes, (list, tuple)) else ():
        if isinstance(commande, dict):
            _ajoute_valeurs(liens, modele, commande)
        elif not isinstance(commande, (list, tuple)):
            _ajoute(liens, modele, commande)
        elif commande[0] == Command.SET:
            _ajoute(liens, modele, commande[2])
        elif commande[0] == Command.CREATE:
            _ajoute_valeurs(liens, modele, commande[2])
        elif commande[0] != Command.CLEAR:
            _ajoute(liens, modele, commande[1])
            if commande[0] == Command.UPDATE:
                ligne = modele.browse(_identifiant(modele, commande[1]))
                _ajoute_valeurs(liens, ligne, commande[2])


def _ajoute_texte(liens, modeles, texte):
    try:
        valeur = int(texte)
    except ValueError:
        try:
            valeur = literal_eval(texte.strip())
        except (ValueError, SyntaxError):
            # Odoo ne saurait pas le lire non plus.
            return
    for modele in modeles:
        _ajoute(liens, modele, valeur)


def _ajoute_rattachements(liens, modele, valeurs):
    """Un `res_id` ne dit rien sans son modèle. L'un et l'autre viennent de ces valeurs, sinon de
    la fiche modifiée, ou du contexte pour une fiche neuve."""
    contexte = modele.env.context
    for nom, nom_du_modele in modele._quinc_rattachements():
        # Le nom du modèle se déduit souvent d'un lien vers `ir.model`, comme pour une activité.
        cles = {nom_du_modele, "res_model_id"} & modele._fields.keys()
        if modele and valeurs.keys().isdisjoint({nom, *cles}):
            continue
        modifiees = modele.sudo().exists()
        if nom in valeurs:
            fiches = [valeurs[nom]]
        else:
            fiches = modifiees.mapped(nom) if modele else [contexte.get(f"default_{nom}")]
        if not any(fiches):
            continue
        if modele and valeurs.keys().isdisjoint(cles):
            types = [valeur for cle in cles for valeur in modifiees.mapped(cle)]
        else:
            types = [valeurs.get(cle, not modele and contexte.get(f"default_{cle}"))
                     for cle in cles]
        types = [t for t in types if t] or [contexte.get("active_model")]
        noms = {t if isinstance(t, str) else _nom_du_modele(modele, t) for t in types}
        vises = [modele.env[n] for n in noms if n in modele.env]
        _ajoute_fiches(liens, vises, fiches)


def _ajoute_fiches(liens, modeles, fiches):
    for fiche in fiches:
        if isinstance(fiche, str):
            _ajoute_texte(liens, modeles, fiche)
        elif fiche:
            for modele in modeles:
                _ajoute(liens, modele, fiche)


def _nom_du_modele(modele, valeur):
    if not isinstance(valeur, BaseModel):
        valeur = modele.env["ir.model"].browse(_identifiant(modele, valeur))
    return valeur.sudo().model


def _ajoute_valeurs(liens, modele, valeurs):
    """Ajoute à `liens` ({modèle: identifiants}) toutes les fiches que nomment ces valeurs."""
    for nom, valeur in (valeurs or {}).items():
        champ = modele._fields.get(nom)
        if not champ or not valeur or nom in modele._quinc_liens_libres:
            continue
        if champ.type == "many2one":
            comodele = modele.env[champ.comodel_name]
            if isinstance(valeur, dict):
                # La fiche qui contient celle de l'écran, avec ses propres valeurs.
                _ajoute(liens, comodele, valeur.get("id"))
                _ajoute_valeurs(
                    liens, comodele.browse(_identifiant(comodele, valeur.get("id"))), valeur)
            else:
                _ajoute(liens, comodele, valeur[:1] if isinstance(valeur, (list, tuple))
                        else valeur)
        elif champ.type in ("one2many", "many2many"):
            _ajoute_commandes(liens, modele.env[champ.comodel_name], valeur)
        elif champ.type == "reference":
            if isinstance(valeur, str):
                vise, _, fiche = valeur.partition(",")
                if vise in modele.env:
                    _ajoute_texte(liens, [modele.env[vise]], fiche)
            elif isinstance(valeur, BaseModel):
                _ajoute(liens, valeur, valeur)
    _ajoute_rattachements(liens, modele, valeurs or {})


def _defauts_du_contexte(modele):
    return {cle[len("default_"):]: valeur for cle, valeur in modele.env.context.items()
            if cle.startswith("default_")}


def _defauts_retenus(modele):
    """Sans ceux que les listes de `ecriture_directe.py` écartent ensuite."""
    permis = defauts_permis(modele._name)
    return {nom: valeur for nom, valeur in _defauts_du_contexte(modele).items()
            if permis is None or nom in permis}


def verifie_liens(modele, *listes_de_valeurs, fiches_actives=True):
    """Refuse si ces valeurs, ou les fiches d'où l'on ouvre l'écran (`active_id`, `active_ids`),
    nomment une fiche que l'utilisateur ne peut pas lire. Ses droits sont les siens même quand
    Odoo agit en superutilisateur. Un contrôle par modèle visé."""
    liens = defaultdict(set)
    contexte = modele.env.context
    actif = contexte.get("active_model")
    if fiches_actives and isinstance(actif, str) and actif in modele.env:
        _ajoute_fiches(liens, [modele.env[actif]], [
            contexte.get("active_id"), contexte.get("active_ids")])
    for valeurs in listes_de_valeurs:
        _ajoute_valeurs(liens, modele, valeurs)
    for nom, identifiants in liens.items():
        vise = modele.env(su=False)[nom]
        if vise._abstract:
            continue
        fiches = vise.browse(identifiants).exists()
        if fiches and not fiches.has_access("read"):
            _refuse(vise)


class Base(models.AbstractModel):
    _inherit = "base"

    # Les champs, sans danger, par lesquels un écran se rattache à une fiche que son utilisateur
    # ne lit pas. Chaque modèle concerné dit les siens.
    _quinc_liens_libres = frozenset()

    @api.model
    @ormcache()
    def _quinc_rattachements(self):
        """Les champs qui portent l'identifiant d'une fiche de n'importe quel modèle, et celui qui
        dit lequel."""
        defaut = next((n for n in MODELES_DE_RATTACHEMENT if n in self._fields), None)
        return tuple(
            (nom, getattr(champ, "model_field", None) or defaut)
            for nom, champ in self._fields.items()
            if champ.type == "many2one_reference" or nom in RATTACHEMENTS)

    def onchange(self, values, field_names, fields_spec):
        if not _decide_seul(self.env) and not en_traitement(self):
            propre = self.with_env(self.env(su=False))
            if not (propre.browse().has_access("read") or propre.browse().has_access("create")):
                raise AccessError(self.env._(
                    "Votre rôle n'ouvre pas cet écran (« %(modele)s », %(technique)s).",
                    modele=_libelle(self), technique=self._name))
            if self:
                propre.check_access("read")
            verifie_liens(self, values, _defauts_du_contexte(self))
        return super().onchange(values, field_names, fields_spec)

    @api.model
    def default_get(self, fields_list):
        if not _decide_seul(self.env) and not en_traitement(self):
            verifie_liens(self, _defauts_retenus(self))
        return super().default_get(fields_list)

    @api.model_create_multi
    def create(self, vals_list):
        if ecriture_directe(self):
            verifie_liens(self, *vals_list)
        return super().create(vals_list)

    def write(self, vals):
        if ecriture_directe(self):
            verifie_liens(self, vals, fiches_actives=False)
        return super().write(vals)


# Le type d'un document, dont seul le nom se voit. Le document lui-même est contrôlé, par `res_id`.

class MailActivity(models.Model):
    """Programmer une activité."""
    _inherit = "mail.activity"
    _quinc_liens_libres = frozenset({"res_model_id"})


class MailActivitySchedule(models.TransientModel):
    """La fenêtre « Activité » d'un document."""
    _inherit = "mail.activity.schedule"
    _quinc_liens_libres = frozenset({"res_model_id"})


class MailTemplate(models.Model):
    """La fenêtre d'envoi d'un document enregistre un texte comme modèle."""
    _inherit = "mail.template"
    _quinc_liens_libres = frozenset({"model_id"})
