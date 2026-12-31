# Quincaillerie

Gestion de deux quincailleries (stock, caisse, clients, livraison, comptabilité)
avec Odoo Community ; les vendeurs encaissent et scannent les articles depuis leur mobile.

## Prérequis

- Docker Desktop (conteneurs Linux), démarré
- git

## Démarrer

À la première installation, créer le fichier `.env` puis y remplacer les mots de passe
(`.env` n'est jamais versionné) :

```bash
cp .env.example .env        # PowerShell : Copy-Item .env.example .env
docker compose -f docker/docker-compose.yml up -d
```

Odoo répond sur <http://localhost:8069>. Au premier démarrage, la base `quinc` est créée
(sans données de démonstration), ce qui prend environ une minute.

Arrêter (les données sont conservées dans les volumes `quinc-db` et `quinc-filestore`) :

```bash
docker compose -f docker/docker-compose.yml down
```

Ne pas ajouter `-v` : cette option efface la base et les fichiers.

Le mot de passe de PostgreSQL est fixé à la création du volume `quinc-db` : le changer
ensuite dans `.env` ne suffit pas.

## Lancer les tests

```bash
docker compose -f docker/docker-compose.yml run --rm odoo-test
```

La commande recrée la base `quinc_test` depuis zéro, installe les modules `quincaillerie`
et `quincaillerie_demo` et lance leurs tests. Code de sortie 0 : tout passe. Elle échoue
aussi si l'un des modules n'a pas pu être installé.

## Données de démonstration

> **Ne jamais installer `quincaillerie_demo` en production.** Le dépôt est public et les
> mots de passe de ses comptes sont identiques aux identifiants : n'importe qui pourrait
> se connecter. N'exposez pas sur Internet un serveur qui a ce module.

Sur le poste d'essai, pile démarrée :

```bash
docker compose -f docker/docker-compose.yml run --rm -e ODOO_RC=/etc/odoo/odoo.conf odoo odoo -d quinc -i quincaillerie_demo --stop-after-init --load-language=fr_FR
docker compose -f docker/docker-compose.yml restart odoo
```

`--load-language=fr_FR` installe le français avant la création des comptes, qui sont alors
en français. Sans cette option, sur une base sans français, ils restent en anglais : il faut
ensuite ajouter la langue et la choisir sur chaque fiche utilisateur.

| Identifiant (et mot de passe) | Rôle | Magasin |
|---|---|---|
| `vendeur1` | Vendeur | Magasin 1 |
| `vendeur2` | Vendeur | Magasin 2 |
| `responsable1` | Responsable de magasin | Magasin 1 |
| `patron` | Propriétaire | tous |

Le module apporte environ 175 articles avec leurs codes-barres internes, un stock initial
dans chaque magasin (quelques ruptures au Magasin 2), 6 clients et 4 fournisseurs.

**Tout est fictif** : les noms des clients et des fournisseurs, les adresses, et surtout
les prix de vente et de revient, qui sont des ordres de grandeur inventés en Ariary et non
des tarifs du marché.

À la caisse, les articles se parcourent par famille (8 catégories de caisse).

Pour présenter la démonstration, ou ouvrir Odoo sur un téléphone, voir
[l'essai sur mobile](docs/essai-mobile.md). Les points à éclaircir sont dans les
[questions pour le propriétaire](docs/questions-proprietaire.md).

## Sécurité : limites connues

Chaque vendeur, magasinier ou responsable ne voit et ne modifie que les opérations des
magasins qui lui sont attribués (fiche utilisateur, onglet « Magasins »). Les prix d'achat
et les marges sont réservés au propriétaire. Limites :

- hors propriétaire, un envoi d'un magasin à l'autre doit passer par un emplacement de
  transit (flux construit à l'étape 2) ;
- la quantité **prévisionnelle** de l'autre magasin n'est pas fiable hors propriétaire ;
  la quantité en stock, elle, est juste ;
- le prix unitaire d'un mouvement de réception (`stock.move.price_unit`) reste lisible,
  par le personnel du magasin concerné ;
- les champs de valorisation des lots (`stock.lot`) ne sont pas protégés (les lots ne
  sont pas utilisés) ;
- une liste de prix « basée sur le coût » calculerait des prix faux à la caisse hors
  propriétaire (aucune n'est configurée) ;
- l'administrateur technique ne voit les coûts que s'il reçoit le rôle Propriétaire.

## Version d'Odoo

**Version retenue : 18.0** (vérifié le 31/12/2026).

Règle : la 19.0 n'est retenue que si les cinq modules OCA prévus existent sur la branche `19.0`.

| Dépôt OCA | Module | Étape | En 19.0 | En 18.0 |
|---|---|---|---|---|
| `stock-logistics-barcode` | `stock_barcodes` | 2 | **non** ([migration en cours](https://github.com/OCA/stock-logistics-barcode/pull/742)) | oui |
| `credit-control` | `account_financial_risk` | 3 | oui | oui |
| `credit-control` | `sale_financial_risk` | 3 | oui | oui |
| `account-financial-reporting` | `account_financial_report` | 4 | oui | oui |
| `mis-builder` | `mis_builder` | 4 | oui | oui |

## Structure du dépôt

| Chemin | Contenu |
|---|---|
| `addons/` | modules maison (montés sur `/mnt/extra-addons`) |
| `oca/` | modules de l'OCA (montés sur `/mnt/oca`) |
| `docker/` | image, services Compose et configuration d'Odoo |
| `docs/` | conception et plans |
| `.env.example` | modèle du fichier `.env` (version d'Odoo et mots de passe) |
