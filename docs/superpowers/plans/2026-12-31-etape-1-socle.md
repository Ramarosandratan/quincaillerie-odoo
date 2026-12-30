# Étape 1 « Socle » — plan de réalisation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Un Odoo Community qui démarre en une commande sur le poste Windows, avec un module maison `quincaillerie` créant deux magasins, leurs caisses, les unités de vente, les rôles cloisonnés par magasin et un catalogue de démonstration scannable.

**Architecture:** Odoo et PostgreSQL tournent dans Docker Compose. Toute la configuration métier est portée par le module `quincaillerie` (données XML + une méthode de mise en place idempotente appelée à l'installation), de sorte qu'une base vide + `-i quincaillerie` donne un système complet. Les vendeurs utilisent la caisse standard d'Odoo dans le navigateur du mobile.

**Tech Stack:** Odoo Community 19.0 (repli 18.0, décidé en tâche 1), PostgreSQL 16, Docker Compose, Python (tests `odoo.tests`), Git + GitHub.

**Spec:** `docs/superpowers/specs/2026-12-31-quincaillerie-odoo-design.md` — l'exécutant lit les deux documents.

## Global Constraints

- Odoo **Community** uniquement ; aucun module Enterprise.
- Version : 19.0 si la tâche 1 le confirme, sinon 18.0. Partout ailleurs le plan écrit `${ODOO_VERSION}`.
- Nom technique du module : `quincaillerie`. Préfixe de tout champ, méthode ou identifiant ajouté à un modèle standard : `quinc_`.
- **Aucune configuration faite uniquement à la main dans l'interface.** Tout réglage est dans le module ou un script.
- Une seule société, mais rien dans le code ne doit supposer qu'il n'y en aura jamais qu'une : toute recherche est filtrée par `company_id`, toute création reçoit la société en paramètre.
- Monnaie MGA, arrondi 1 (pas de décimales). Pays Madagascar. Langue `fr_FR`.
- Moyens de paiement à la caisse : Espèces, MVola, Orange Money, Airtel Money, Chèque. **Pas** de « crédit client » à la caisse.
- Les données de démonstration vivent dans un module compagnon `quincaillerie_demo` (dépend de `quincaillerie`, données dans sa clé `data`), jamais installé en production. Les données de démonstration **standard d'Odoo ne sont jamais chargées** (ni en test ni en démonstration) : elles ajouteraient des caisses et des articles étrangers au projet.
- Mots de passe et secrets hors du dépôt (`.env` ignoré par git, `.env.example` versionné).
- Avant d'écrire du code qui touche un modèle standard (unités, caisse, groupes), **lire le code source de ce modèle dans l'image Odoo de la version retenue** : plusieurs modèles ont changé entre 18.0 et 19.0 (unités de mesure, catégories de groupes).
- Textes de l'interface en français. Messages de commit en français, à l'impératif.

## Review Focus

1. Réinstallation / mise à jour du module (`-u quincaillerie`) sur une base déjà configurée : rien ne doit être créé en double (magasins, caisses, journaux, moyens de paiement). → test tâche 3.
2. Utilisateur vendeur sans aucun magasin attribué : il ne doit voir aucune caisse, sans erreur à l'écran. → test tâche 5.
3. Article vendu dans une unité plus petite que l'unité d'achat (acheté au rouleau de 100 m, vendu 3,5 m) : le stock baisse de 3,5 m, pas de 3,5 rouleaux. → test tâche 4.
4. Deux articles avec le même code-barres interne, ou génération d'un code pour un article qui en a déjà un : refus net ou conservation du code existant, jamais d'écrasement. → test tâche 6.
5. Montants en Ariary : un prix avec décimales (ex. 1 250,50) doit être arrondi à l'unité sur la ligne de vente, sans écart de centimes en caisse. → test tâche 3.

---

## Structure des fichiers

```
.gitignore
.env.example
README.md
docker/
  Dockerfile                 image Odoo + dépendances Python des modules
  docker-compose.yml         services db, odoo, odoo-test
  odoo.conf                  addons_path, réglages serveur
addons/quincaillerie/
  __manifest__.py
  __init__.py
  hooks.py                   post_init_hook
  models/
    __init__.py
    res_company.py           _quinc_setup_shops()
    res_users.py             quinc_warehouse_ids
    product.py               code-barres interne
  security/
    quinc_groups.xml         les 4 groupes
    quinc_rules.xml          règles de cloisonnement
    ir.model.access.csv
  data/
    uom_data.xml             unités de quincaillerie
    product_category_data.xml
    ir_sequence_data.xml     séquence des codes-barres internes
  views/
    res_users_views.xml
    product_views.xml
  tests/
    __init__.py
    common.py                classe de base des tests
    test_setup.py
    test_uom.py
    test_security.py
    test_barcode.py
addons/quincaillerie_demo/   jeu d'essai, jamais installé en production
oca/                         vide à l'étape 1, avec un README
docs/
  questions-proprietaire.md
  essai-mobile.md
```

---

### Task 1: Choix de la version et environnement Docker

**Files:**
- Create: `.gitignore`, `.env.example`, `README.md`, `docker/Dockerfile`, `docker/docker-compose.yml`, `docker/odoo.conf`, `oca/README.md`

**Interfaces:**
- Produces:
  - `docker compose -f docker/docker-compose.yml up -d` → Odoo sur `http://localhost:8069`.
  - `docker compose -f docker/docker-compose.yml run --rm odoo-test` → crée la base `quinc_test` depuis zéro, installe `quincaillerie` **sans** les données de démonstration standard d'Odoo, lance les tests marqués `/quincaillerie`, sort avec le code 0 si tout passe.
  - Variable `ODOO_VERSION` dans `.env` (lue par Compose pour le tag de l'image `odoo:${ODOO_VERSION}`).
  - `/mnt/extra-addons/quincaillerie` et `/mnt/oca` dans le conteneur.

- [ ] **Step 1: Initialiser le dépôt git local**

`git init -b main` à la racine du projet, puis premier commit contenant le dossier `docs/` existant.

- [ ] **Step 2: Vérifier la disponibilité des modules OCA en 19.0**

Pour chaque couple dépôt/module, vérifier que le dossier du module existe sur la branche `19.0` (par exemple `gh api repos/OCA/<dépôt>/contents/<module>?ref=19.0`) :

| Dépôt OCA | Module | Sert à l'étape |
|---|---|---|
| `stock-logistics-barcode` | `stock_barcodes` | 2 |
| `credit-control` | `account_financial_risk` | 3 |
| `credit-control` | `sale_financial_risk` | 3 |
| `account-financial-reporting` | `account_financial_report` | 4 |
| `mis-builder` | `mis_builder` | 4 |

Règle de décision : si les cinq existent en 19.0 → `ODOO_VERSION=19.0`. Si un seul manque → `ODOO_VERSION=18.0`. Écrire le résultat (tableau module / présent ou non / version retenue / date) dans la section « Version d'Odoo » du `README.md`.

- [ ] **Step 3: Écrire les fichiers Docker**

- `docker/Dockerfile` : `FROM odoo:${ODOO_VERSION}` (argument de build), rien d'autre pour l'instant.
- `docker/docker-compose.yml` : service `db` (`postgres:16`, volume nommé `quinc-db`), service `odoo` (port `8069:8069`, monte `../addons` sur `/mnt/extra-addons`, `../oca` sur `/mnt/oca`, `./odoo.conf` sur `/etc/odoo/odoo.conf`, volume `quinc-filestore`), service `odoo-test` (même image, profil `test`, commande : supprimer la base `quinc_test` si elle existe puis `odoo -d quinc_test -i quincaillerie --test-tags /quincaillerie --stop-after-init --load-language=fr_FR`, données de démonstration standard désactivées).
- `docker/odoo.conf` : `addons_path = /mnt/extra-addons,/mnt/oca` plus le chemin des addons standard de l'image, `list_db = False`, `db_name = quinc`.
- `.env.example` : `ODOO_VERSION`, `POSTGRES_PASSWORD`, `ODOO_ADMIN_PASSWD` avec des valeurs factices. `.gitignore` : `.env`, `__pycache__/`, `*.pyc`.
- La façon de désactiver les données de démonstration standard diffère selon la version (`--without-demo=all` en 18.0, désactivées par défaut en 19.0) : vérifier avec `odoo --help` dans l'image.

- [ ] **Step 4: Vérifier que la pile démarre**

Run: `docker compose -f docker/docker-compose.yml up -d` puis `curl -sI http://localhost:8069/web/login`
Expected: réponse `HTTP/1.1 200` (ou `303` vers le sélecteur de base si la base `quinc` n'existe pas encore).

- [ ] **Step 5: Écrire le `README.md`**

Sections : but du projet (2 lignes), prérequis (Docker Desktop, git), démarrer, lancer les tests, version d'Odoo (résultat du step 2), structure du dépôt.

- [ ] **Step 6: Commit**

```bash
git add .gitignore .env.example README.md docker oca
git commit -m "Ajoute l'environnement Docker et fixe la version d'Odoo"
```

---

### Task 2: Squelette du module et harnais de test

**Files:**
- Create: `addons/quincaillerie/__manifest__.py`, `__init__.py`, `hooks.py`, `models/__init__.py`, `tests/__init__.py`, `tests/common.py`, `tests/test_setup.py`, `security/ir.model.access.csv` (en-tête seul)

**Interfaces:**
- Produces:
  - Manifeste : `name = "Quincaillerie"`, `depends = ["point_of_sale", "stock", "sale_management", "purchase", "account"]`, `post_init_hook = "post_init_hook"`, `license = "LGPL-3"`, `application = True`.
  - `hooks.post_init_hook(env)` — vide à cette tâche.
  - `tests/common.py` : `class QuincCommon(TransactionCase)` avec, dans `setUpClass`, `cls.company = cls.env.company`. Toutes les classes de test du module en héritent et portent `@tagged("post_install", "-at_install")`.

- [ ] **Step 1: Écrire le test qui échoue**

Dans `tests/test_setup.py` :

```python
@tagged("post_install", "-at_install")
class TestSetup(QuincCommon):
    def test_module_installe(self):
        module = self.env["ir.module.module"].search([("name", "=", "quincaillerie")])
        self.assertEqual(module.state, "installed")
```

- [ ] **Step 2: Vérifier l'échec**

Run: `docker compose -f docker/docker-compose.yml run --rm odoo-test`
Expected: échec, module `quincaillerie` introuvable.

- [ ] **Step 3: Écrire le manifeste, les `__init__.py`, `hooks.py` et `tests/common.py`**

- [ ] **Step 4: Vérifier le succès**

Run: `docker compose -f docker/docker-compose.yml run --rm odoo-test`
Expected: `0 failed, 0 error(s)`, code de sortie 0.

- [ ] **Step 5: Commit**

```bash
git add addons/quincaillerie
git commit -m "Crée le squelette du module quincaillerie"
```

---

### Task 3: Société, deux magasins, caisses et moyens de paiement

**Files:**
- Create: `addons/quincaillerie/models/res_company.py`
- Modify: `addons/quincaillerie/hooks.py`, `models/__init__.py`
- Test: `addons/quincaillerie/tests/test_setup.py`

**Interfaces:**
- Produces:
  - `res.company._quinc_setup_shops(self) -> None` — idempotente, opère sur `self` (une société). `post_init_hook` l'appelle sur `env.company`.
  - Constante de module `QUINC_SHOPS = [("Magasin 1", "MAG1"), ("Magasin 2", "MAG2")]` dans `res_company.py`.
  - Après exécution, pour la société :
    - devise MGA active, arrondi `1.0` ; pays `base.mg` ; plan comptable générique d'Odoo chargé si la société n'en a aucun (le PCG 2005 le remplacera à l'étape 4) ;
    - deux `stock.warehouse` : noms et codes de `QUINC_SHOPS`. L'entrepôt par défaut de la société est renommé en « Magasin 1 / MAG1 », pas doublé ;
    - par magasin : un journal de caisse « Espèces Magasin N » (type `cash`) et un `pos.config` « Caisse Magasin N » dont le type d'opération est celui de l'entrepôt du magasin ;
    - journaux de banque communs : « MVola », « Orange Money », « Airtel Money », « Chèque » ;
    - par caisse, cinq `pos.payment.method` : « Espèces » (journal de caisse du magasin), « MVola », « Orange Money », « Airtel Money », « Chèque ».
  - Recherche des enregistrements existants par (`company_id`, code ou nom) avant toute création.

- [ ] **Step 1: Écrire les tests qui échouent**

Dans `TestSetup` :

```python
def test_deux_magasins(self):
    wh = self.env["stock.warehouse"].search([("company_id", "=", self.company.id)])
    self.assertEqual(sorted(wh.mapped("code")), ["MAG1", "MAG2"])

def test_devise_ariary_sans_decimales(self):
    self.assertEqual(self.company.currency_id.name, "MGA")
    self.assertEqual(self.company.currency_id.rounding, 1.0)
    self.assertEqual(self.company.currency_id.round(1250.50), 1250.0)

def test_une_caisse_par_magasin(self):
    configs = self.env["pos.config"].search([("company_id", "=", self.company.id)])
    self.assertEqual(sorted(configs.mapped("name")), ["Caisse Magasin 1", "Caisse Magasin 2"])
    self.assertEqual(
        sorted(configs.mapped("picking_type_id.warehouse_id.code")), ["MAG1", "MAG2"])

def test_moyens_de_paiement(self):
    for config in self.env["pos.config"].search([("company_id", "=", self.company.id)]):
        self.assertEqual(
            sorted(config.payment_method_ids.mapped("name")),
            ["Airtel Money", "Chèque", "Espèces", "MVola", "Orange Money"])
        cash = config.payment_method_ids.filtered(lambda m: m.name == "Espèces")
        self.assertIn(config.picking_type_id.warehouse_id.name, cash.journal_id.name)

def test_pas_de_credit_a_la_caisse(self):
    noms = self.env["pos.payment.method"].search([]).mapped("name")
    self.assertFalse([n for n in noms if "rédit" in n])

def test_mise_en_place_idempotente(self):
    compte = lambda m: self.env[m].search_count([("company_id", "=", self.company.id)])
    avant = {m: compte(m) for m in
             ["stock.warehouse", "pos.config", "account.journal", "pos.payment.method"]}
    self.company._quinc_setup_shops()
    self.company._quinc_setup_shops()
    self.assertEqual(avant, {m: compte(m) for m in avant})
```

- [ ] **Step 2: Vérifier l'échec**

Run: `docker compose -f docker/docker-compose.yml run --rm odoo-test`
Expected: échecs sur les six nouveaux tests (`MAG2` absent, etc.).

- [ ] **Step 3: Implémenter `_quinc_setup_shops` et l'appeler depuis `post_init_hook`**

Découper en méthodes privées d'une responsabilité chacune : `_quinc_setup_currency`, `_quinc_setup_warehouses`, `_quinc_setup_journals`, `_quinc_setup_pos`. Changer la devise d'une société n'est possible que tant qu'elle n'a aucune écriture : le faire en premier.

- [ ] **Step 4: Vérifier le succès**

Run: `docker compose -f docker/docker-compose.yml run --rm odoo-test`
Expected: `0 failed, 0 error(s)`.

- [ ] **Step 5: Commit**

```bash
git add addons/quincaillerie
git commit -m "Configure la société, les deux magasins et leurs caisses"
```

---

### Task 4: Unités de vente et catégories d'articles

**Files:**
- Create: `addons/quincaillerie/data/uom_data.xml`, `data/product_category_data.xml`, `tests/test_uom.py`
- Modify: `__manifest__.py` (clé `data`), `tests/__init__.py`

**Interfaces:**
- Produces (identifiants XML, module `quincaillerie`) :
  - Unités : `uom_sac_50kg` (« Sac 50 kg » = 50 kg), `uom_rouleau_100m` (« Rouleau 100 m » = 100 m), `uom_barre_12m` (« Barre 12 m » = 12 m), `uom_barre_6m` (« Barre 6 m » = 6 m). Les unités mètre, kilogramme, unité et tonne sont celles d'Odoo (`uom.product_uom_meter`, `uom.product_uom_kgm`, `uom.product_uom_unit`, `uom.product_uom_ton`).
  - Catégories, toutes sous `categ_quincaillerie` (« Quincaillerie ») : `categ_visserie` « Visserie et fixation », `categ_outillage` « Outillage », `categ_plomberie` « Plomberie », `categ_electricite` « Électricité », `categ_peinture` « Peinture », `categ_gros_oeuvre` « Ciment, fer et tôles », `categ_serrurerie` « Serrurerie », `categ_divers` « Divers ».
- La manière de déclarer une unité relative à une autre diffère entre 18.0 et 19.0 : lire le modèle `uom.uom` de la version retenue.

- [ ] **Step 1: Écrire les tests qui échouent**

```python
@tagged("post_install", "-at_install")
class TestUom(QuincCommon):
    def _convertit(self, qte, xmlid_de, xmlid_vers):
        de, vers = self.env.ref(xmlid_de), self.env.ref(xmlid_vers)
        return de._compute_quantity(qte, vers)

    def test_conversions(self):
        self.assertEqual(self._convertit(1, "quincaillerie.uom_sac_50kg", "uom.product_uom_kgm"), 50)
        self.assertEqual(self._convertit(1, "quincaillerie.uom_rouleau_100m", "uom.product_uom_meter"), 100)
        self.assertEqual(self._convertit(2, "quincaillerie.uom_barre_12m", "uom.product_uom_meter"), 24)
        self.assertEqual(self._convertit(3, "quincaillerie.uom_barre_6m", "uom.product_uom_meter"), 18)

    def test_vente_au_metre_dun_rouleau(self):
        # Review Focus 3 : acheté au rouleau, stocké et vendu au mètre
        metre = self.env.ref("uom.product_uom_meter")
        cable = self.env["product.product"].create({
            "name": "Câble test", "is_storable": True, "uom_id": metre.id})
        mag1 = self.env["stock.warehouse"].search(
            [("code", "=", "MAG1"), ("company_id", "=", self.company.id)])
        self.env["stock.quant"]._update_available_quantity(cable, mag1.lot_stock_id, 100)
        # sortie de 3,5 m par un mouvement de stock validé vers l'emplacement client
        self._sortir(cable, mag1, 3.5, metre)
        self.assertEqual(cable.with_context(warehouse_id=mag1.id).qty_available, 96.5)

    def test_categories(self):
        racine = self.env.ref("quincaillerie.categ_quincaillerie")
        self.assertEqual(len(racine.child_id), 8)
```

`_sortir(produit, entrepot, qte, uom)` est un utilitaire à écrire dans `tests/common.py` : crée et valide un `stock.move` de l'emplacement de stock de l'entrepôt vers l'emplacement clients. Le champ qui rend un article stockable s'appelle `is_storable` en 18.0/19.0 ; le vérifier.

- [ ] **Step 2: Vérifier l'échec**

Run: `docker compose -f docker/docker-compose.yml run --rm odoo-test`
Expected: échec, `quincaillerie.uom_sac_50kg` introuvable.

- [ ] **Step 3: Écrire les deux fichiers de données et les déclarer dans le manifeste**

- [ ] **Step 4: Vérifier le succès**

Run: `docker compose -f docker/docker-compose.yml run --rm odoo-test`
Expected: `0 failed, 0 error(s)`.

- [ ] **Step 5: Commit**

```bash
git add addons/quincaillerie
git commit -m "Ajoute les unités et catégories de quincaillerie"
```

---

### Task 5: Rôles et cloisonnement par magasin

**Files:**
- Create: `addons/quincaillerie/models/res_users.py`, `security/quinc_groups.xml`, `security/quinc_rules.xml`, `views/res_users_views.xml`, `tests/test_security.py`
- Modify: `__manifest__.py`, `models/__init__.py`, `tests/__init__.py`

**Interfaces:**
- Produces:
  - Champ `res.users.quinc_warehouse_ids` : `Many2many("stock.warehouse")`, libellé « Magasins autorisés », visible et modifiable sur la fiche utilisateur par un administrateur.
  - Groupes (identifiants XML) et groupes standard impliqués :

    | Identifiant | Libellé | Implique |
    |---|---|---|
    | `group_quinc_vendeur` | Vendeur | `point_of_sale.group_pos_user`, `sales_team.group_sale_salesman`, lecture du stock (`stock.group_stock_user`) |
    | `group_quinc_magasinier` | Magasinier | `stock.group_stock_user` |
    | `group_quinc_responsable` | Responsable de magasin | `group_quinc_vendeur`, `group_quinc_magasinier`, `point_of_sale.group_pos_manager` |
    | `group_quinc_proprietaire` | Propriétaire | `group_quinc_responsable`, `stock.group_stock_manager`, `sales_team.group_sale_manager`, `purchase.group_purchase_manager`, `account.group_account_manager` |

    Le groupe Comptable est créé à l'étape 4.
  - Règles d'accès (`ir.rule`) appliquées aux groupes Vendeur, Magasinier et Responsable, avec `W = user.quinc_warehouse_ids.ids` :

    | Modèle | Domaine |
    |---|---|
    | `pos.config` | `[("picking_type_id.warehouse_id", "in", W)]` |
    | `pos.session` | `[("config_id.picking_type_id.warehouse_id", "in", W)]` |
    | `pos.order` | `[("config_id.picking_type_id.warehouse_id", "in", W)]` |
    | `stock.picking` | `[("picking_type_id.warehouse_id", "in", W)]` |
    | `stock.picking.type` | `[("warehouse_id", "in", W)]` |

  - Une règle par modèle pour le groupe Propriétaire avec le domaine `[(1, "=", 1)]`, pour lever la restriction héritée.
  - Aucune règle sur `stock.quant`, `product.*`, `res.partner` : stock de l'autre magasin lisible, catalogue et clients communs.
  - Le prix d'achat (`standard_price`) n'est visible que du Propriétaire : attribut `groups="quincaillerie.group_quinc_proprietaire"` sur le champ, par héritage du modèle dans `models/product.py` (fichier créé ici s'il n'existe pas encore).

- [ ] **Step 1: Écrire les tests qui échouent**

Dans `tests/common.py`, ajouter l'utilitaire `_cree_utilisateur(login, xmlid_groupe, codes_magasins) -> res.users`. Puis :

```python
@tagged("post_install", "-at_install")
class TestSecurity(QuincCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.vendeur1 = cls._cree_utilisateur("v1", "quincaillerie.group_quinc_vendeur", ["MAG1"])
        cls.vendeur0 = cls._cree_utilisateur("v0", "quincaillerie.group_quinc_vendeur", [])
        cls.patron = cls._cree_utilisateur("p", "quincaillerie.group_quinc_proprietaire", [])

    def test_vendeur_ne_voit_que_sa_caisse(self):
        configs = self.env["pos.config"].with_user(self.vendeur1).search([])
        self.assertEqual(configs.mapped("name"), ["Caisse Magasin 1"])

    def test_vendeur_sans_magasin_ne_voit_aucune_caisse(self):
        # Review Focus 2
        self.assertFalse(self.env["pos.config"].with_user(self.vendeur0).search([]))

    def test_vendeur_ne_voit_pas_les_operations_de_lautre_magasin(self):
        types = self.env["stock.picking.type"].with_user(self.vendeur1).search([])
        self.assertEqual(set(types.mapped("warehouse_id.code")), {"MAG1"})

    def test_vendeur_ne_peut_pas_ecrire_sur_lautre_caisse(self):
        autre = self.env["pos.config"].search([("name", "=", "Caisse Magasin 2")])
        with self.assertRaises(AccessError):
            autre.with_user(self.vendeur1).write({"name": "x"})

    def test_vendeur_lit_le_stock_de_lautre_magasin(self):
        mag2 = self.env["stock.warehouse"].search([("code", "=", "MAG2")])
        article = self.env["product.product"].create({"name": "Vis test", "is_storable": True})
        self.env["stock.quant"]._update_available_quantity(article, mag2.lot_stock_id, 7)
        vu = article.with_user(self.vendeur1).with_context(warehouse_id=mag2.id)
        self.assertEqual(vu.qty_available, 7)

    def test_proprietaire_voit_les_deux_caisses(self):
        self.assertEqual(len(self.env["pos.config"].with_user(self.patron).search([])), 2)

    def test_vendeur_ne_voit_pas_le_prix_dachat(self):
        article = self.env["product.product"].create({"name": "Vis test", "standard_price": 100})
        with self.assertRaises(AccessError):
            article.with_user(self.vendeur1).read(["standard_price"])
        article.with_user(self.patron).read(["standard_price"])
```

- [ ] **Step 2: Vérifier l'échec**

Run: `docker compose -f docker/docker-compose.yml run --rm odoo-test`
Expected: échec, groupe `quincaillerie.group_quinc_vendeur` introuvable.

- [ ] **Step 3: Implémenter le champ, les groupes, les règles et la vue utilisateur**

La déclaration de la catégorie des groupes diffère entre 18.0 (`ir.module.category`) et 19.0 (`res.groups.privilege`) : suivre le modèle d'un module standard de la version retenue (par exemple `point_of_sale/security`). Les règles sont dans un bloc `noupdate="1"`.

- [ ] **Step 4: Vérifier le succès**

Run: `docker compose -f docker/docker-compose.yml run --rm odoo-test`
Expected: `0 failed, 0 error(s)`. Si masquer `standard_price` casse un écran standard pour le vendeur (erreur d'accès à l'ouverture de la caisse ou d'un devis), le noter dans le rapport de tâche : le correctif sera de masquer le champ dans les vues plutôt que sur le modèle.

- [ ] **Step 5: Commit**

```bash
git add addons/quincaillerie
git commit -m "Ajoute les rôles et le cloisonnement par magasin"
```

---

### Task 6: Codes-barres internes

**Files:**
- Create or modify: `addons/quincaillerie/models/product.py`
- Create: `data/ir_sequence_data.xml`, `views/product_views.xml`, `tests/test_barcode.py`
- Modify: `__manifest__.py`, `tests/__init__.py`

**Interfaces:**
- Produces:
  - Séquence `quincaillerie.seq_quinc_barcode`, code `quinc.barcode`, numérique, 9 chiffres, sans préfixe.
  - `product.product._quinc_ean13_checksum(code12: str) -> str` (méthode de modèle, `@api.model`) : chiffre de contrôle EAN-13.
  - `product.product.action_quinc_generate_barcode(self) -> None` : pour chaque article **sans** code-barres, attribue `"200" + 9 chiffres de la séquence + chiffre de contrôle` (EAN-13, préfixe 200 réservé à l'usage interne en magasin). Un article qui a déjà un code-barres n'est pas modifié.
  - Bouton « Générer un code-barres interne » sur la fiche article, visible quand le champ code-barres est vide, et action groupée dans la liste des articles.

- [ ] **Step 1: Écrire les tests qui échouent**

```python
@tagged("post_install", "-at_install")
class TestBarcode(QuincCommon):
    def test_chiffre_de_controle(self):
        P = self.env["product.product"]
        self.assertEqual(P._quinc_ean13_checksum("200000000001"), "5")
        self.assertEqual(P._quinc_ean13_checksum("400638133393"), "1")

    def test_generation(self):
        a = self.env["product.product"].create({"name": "Pointe 70"})
        a.action_quinc_generate_barcode()
        self.assertEqual(len(a.barcode), 13)
        self.assertTrue(a.barcode.startswith("200"))
        self.assertEqual(a.barcode[-1], a._quinc_ean13_checksum(a.barcode[:12]))

    def test_code_existant_conserve(self):
        # Review Focus 4
        a = self.env["product.product"].create({"name": "Marteau", "barcode": "4006381333931"})
        a.action_quinc_generate_barcode()
        self.assertEqual(a.barcode, "4006381333931")

    def test_codes_distincts(self):
        lot = self.env["product.product"].create([{"name": f"Art {i}"} for i in range(20)])
        lot.action_quinc_generate_barcode()
        self.assertEqual(len(set(lot.mapped("barcode"))), 20)

    def test_doublon_refuse(self):
        # Review Focus 4
        self.env["product.product"].create({"name": "A", "barcode": "2000000000992"})
        with self.assertRaises(ValidationError):
            self.env["product.product"].create({"name": "B", "barcode": "2000000000992"})

    def test_recherche_par_code_barres(self):
        a = self.env["product.product"].create({"name": "Scie"})
        a.action_quinc_generate_barcode()
        self.assertEqual(self.env["product.product"].search([("barcode", "=", a.barcode)]), a)
```

Le refus des doublons est déjà assuré par Odoo ; `test_doublon_refuse` le verrouille. S'il lève une autre exception que `ValidationError` dans la version retenue, ajuster l'exception attendue, pas le comportement.

- [ ] **Step 2: Vérifier l'échec**

Run: `docker compose -f docker/docker-compose.yml run --rm odoo-test`
Expected: échec, `_quinc_ean13_checksum` inexistant.

- [ ] **Step 3: Implémenter la séquence, les deux méthodes et les vues**

- [ ] **Step 4: Vérifier le succès**

Run: `docker compose -f docker/docker-compose.yml run --rm odoo-test`
Expected: `0 failed, 0 error(s)`.

- [ ] **Step 5: Commit**

```bash
git add addons/quincaillerie
git commit -m "Ajoute la génération de codes-barres internes"
```

---

### Task 7: Données de démonstration

**Files:**
- Create: module `addons/quincaillerie_demo/` : `__manifest__.py` (`depends = ["quincaillerie"]`, `post_init_hook`), `__init__.py`, `hooks.py`, `data/product.template.csv`, `data/quinc_demo_partners.xml`, `data/quinc_demo_users.xml`, `tests/__init__.py`, `tests/test_demo.py`
- Modify: `docker/docker-compose.yml` (le service `odoo-test` installe `quincaillerie,quincaillerie_demo` et lance les tests `/quincaillerie,/quincaillerie_demo`)

**Interfaces:**
- Consumes: catégories et unités de la tâche 4, groupes et `quinc_warehouse_ids` de la tâche 5, `action_quinc_generate_barcode` de la tâche 6.
- Produces:
  - **Articles** : entre 150 et 200 `product.template`, tous stockables, disponibles en caisse (`available_in_pos`), répartis sur les 8 catégories avec au moins 12 articles par catégorie. Chaque article a un nom français réaliste, un prix de vente en Ariary entier, un prix de revient inférieur au prix de vente, une unité de vente cohérente. Au moins 10 articles vendus au mètre, 10 au kilo, et au moins 5 dont l'unité d'achat est plus grande que l'unité de vente (rouleau 100 m → mètre, sac 50 kg → kilo, barre 12 m → mètre). Les prix sont fictifs et marqués comme tels dans le README.
  - **Codes-barres et stock de démonstration** : dans le `post_init_hook` de `quincaillerie_demo`, appeler `action_quinc_generate_barcode()` sur les articles de démonstration et placer un stock initial dans chaque magasin (quantités différentes entre MAG1 et MAG2, et au moins 5 articles à zéro dans MAG2).
  - **Tiers** : 6 clients (3 particuliers, 3 professionnels avec `is_company`), 4 fournisseurs, adresses à Antananarivo, noms fictifs.
  - **Utilisateurs** (identifiants XML dans le module `quincaillerie_demo` ; mot de passe de démonstration identique au login) :

    | Identifiant XML | Login | Groupe | Magasins |
    |---|---|---|---|
    | `demo_user_vendeur1` | `vendeur1` | Vendeur | MAG1 |
    | `demo_user_vendeur2` | `vendeur2` | Vendeur | MAG2 |
    | `demo_user_responsable1` | `responsable1` | Responsable | MAG1 |
    | `demo_user_proprietaire` | `patron` | Propriétaire | — |

- [ ] **Step 1: Écrire les tests qui échouent**

```python
@tagged("post_install", "-at_install")
class TestDemo(QuincCommon):
    def setUp(self):
        super().setUp()
        self.articles = self.env["product.template"].search(
            [("categ_id", "child_of", self.env.ref("quincaillerie.categ_quincaillerie").id)])

    def test_volume_et_repartition(self):
        self.assertTrue(150 <= len(self.articles) <= 200)
        for categ in self.env.ref("quincaillerie.categ_quincaillerie").child_id:
            self.assertGreaterEqual(len(self.articles.filtered(lambda a: a.categ_id == categ)), 12)

    def test_articles_vendables_et_scannables(self):
        for a in self.articles:
            self.assertTrue(a.available_in_pos, a.name)
            self.assertTrue(a.barcode, a.name)
            self.assertEqual(a.list_price, round(a.list_price), a.name)
            self.assertLess(a.standard_price, a.list_price, a.name)

    def test_unites(self):
        metre, kg = self.env.ref("uom.product_uom_meter"), self.env.ref("uom.product_uom_kgm")
        self.assertGreaterEqual(len(self.articles.filtered(lambda a: a.uom_id == metre)), 10)
        self.assertGreaterEqual(len(self.articles.filtered(lambda a: a.uom_id == kg)), 10)

    def test_stock_dans_les_deux_magasins(self):
        for code in ("MAG1", "MAG2"):
            wh = self.env["stock.warehouse"].search([("code", "=", code)])
            en_stock = self.articles.mapped("product_variant_id").with_context(
                warehouse_id=wh.id).filtered(lambda p: p.qty_available > 0)
            self.assertGreater(len(en_stock), 100, code)

    def test_utilisateurs_de_demo(self):
        v1 = self.env.ref("quincaillerie_demo.demo_user_vendeur1")
        self.assertEqual(v1.quinc_warehouse_ids.mapped("code"), ["MAG1"])
        self.assertEqual(
            self.env["pos.config"].with_user(v1).search([]).mapped("name"), ["Caisse Magasin 1"])
```

- [ ] **Step 2: Vérifier l'échec**

Run: `docker compose -f docker/docker-compose.yml run --rm odoo-test`
Expected: échec, module `quincaillerie_demo` introuvable ou `TestDemo` en échec ; les tests de `quincaillerie` passent.

- [ ] **Step 3: Écrire le module `quincaillerie_demo` et son `post_init_hook`**

`TestDemo` hérite de `QuincCommon` importé depuis `odoo.addons.quincaillerie.tests.common`.

Le nom du champ d'unité d'achat sur l'article a changé entre versions (`uom_po_id` en 18.0) : vérifier dans la version retenue ; s'il n'existe plus, porter l'unité d'achat sur le prix fournisseur (`product.supplierinfo`).

- [ ] **Step 4: Vérifier le succès**

Run: `docker compose -f docker/docker-compose.yml run --rm odoo-test`
Expected: `0 failed, 0 error(s)`, `TestDemo` exécuté.

- [ ] **Step 5: Commit**

```bash
git add addons/quincaillerie_demo docker README.md
git commit -m "Ajoute le catalogue et les utilisateurs de démonstration"
```

---

### Task 8: Parcours de vente à la caisse, de bout en bout

**Files:**
- Create: `docs/essai-mobile.md`, `docs/questions-proprietaire.md`
- Modify: `README.md`

**Interfaces:**
- Consumes: tout ce qui précède, sur la base `quinc` créée avec données de démonstration.

- [ ] **Step 1: Créer la base de démonstration**

Run: `docker compose -f docker/docker-compose.yml run --rm odoo odoo -d quinc -i quincaillerie,quincaillerie_demo --stop-after-init --load-language=fr_FR` (sans les données de démonstration standard), puis `docker compose -f docker/docker-compose.yml up -d`.
Expected: `http://localhost:8069` affiche la page de connexion ; connexion `vendeur1` / `vendeur1` réussie.

- [ ] **Step 2: Jouer la vente comptant dans le navigateur, en largeur mobile (375 px)**

En tant que `vendeur1` : ouvrir « Caisse Magasin 1 », fonds de caisse 50 000 Ar, ajouter un article par saisie de son code-barres (une douchette Bluetooth envoie les mêmes frappes clavier), ajouter un article au mètre en quantité 3,5, payer en Espèces, valider.
Expected: ticket affiché, total entier en Ariary ; dans Stock, la quantité de l'article au mètre a baissé de 3,5 dans Magasin 1 et n'a pas bougé dans Magasin 2 ; `vendeur1` ne voit pas « Caisse Magasin 2 ».

- [ ] **Step 3: Jouer une vente hors connexion**

Session ouverte, couper le réseau dans les outils du navigateur (mode hors ligne), faire une vente, rétablir le réseau.
Expected: la vente est acceptée hors ligne, puis apparaît dans les commandes de la caisse côté serveur après le retour du réseau.

- [ ] **Step 4: Vérifier le scan par caméra**

Dans la caisse en largeur mobile, chercher un bouton de scan par caméra. Noter dans `docs/essai-mobile.md` : présent ou non dans la version retenue, et s'il fonctionne en `http://localhost` (la caméra exige HTTPS hors localhost). Ne rien développer : c'est un constat pour décider de la suite.

- [ ] **Step 5: Clôturer la caisse**

En tant que `responsable1` : clôturer la session en déclarant le montant compté.
Expected: session clôturée, écart de caisse égal à 0 si le montant déclaré = fonds de caisse + ventes en espèces.

- [ ] **Step 6: Rédiger les deux documents**

- `docs/essai-mobile.md` : comment ouvrir Odoo sur un téléphone du même réseau Wi-Fi que le poste (adresse IP du poste, port 8069), comment ajouter le raccourci à l'écran d'accueil, résultats des steps 2 à 5, limite connue (pas de HTTPS avant le serveur d'essai).
- `docs/questions-proprietaire.md` : les 12 questions de la section 16 du document de conception, la question « une entreprise ou deux » en tête et marquée prioritaire, avec une ligne vide « Réponse : » sous chacune.

- [ ] **Step 7: Commit**

```bash
git add docs README.md
git commit -m "Documente l'essai de la caisse et les questions au propriétaire"
```

---

### Task 9: Publication sur GitHub — *attend les réponses du développeur*

Cette tâche ne démarre que lorsque le développeur a indiqué le compte ou l'organisation et le nom du dépôt.

- [ ] **Step 1:** Créer le dépôt **privé** avec `gh repo create <compte>/<nom> --private --source . --remote origin`.
- [ ] **Step 2:** `git push -u origin main`.
- [ ] **Step 3:** Ajouter un workflow GitHub Actions `.github/workflows/tests.yml` qui, à chaque push, copie `.env.example` en `.env` et lance `docker compose -f docker/docker-compose.yml run --rm odoo-test`.
  Expected: exécution verte dans l'onglet Actions.
- [ ] **Step 4:** Commit et push du workflow.

### Hors de ce plan

- **Serveur d'essai cloud en HTTPS** (fin d'étape 1 dans le document de conception) : fera l'objet d'un plan court dès que le développeur aura donné son accord sur le coût mensuel.
- Étiquettes imprimables, réceptions, inventaires : étape 2.
- Devis, crédit, livraisons : étape 3.
- Plan comptable PCG 2005, groupe Comptable, sauvegardes : étape 4.
