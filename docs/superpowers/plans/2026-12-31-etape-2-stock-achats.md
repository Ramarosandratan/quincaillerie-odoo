# Étape 2 « Stock et achats » — plan de réalisation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Chaque magasin reçoit ses achats, compte son stock, transfère de la marchandise à l'autre magasin, voit ce qu'il faut recommander et imprime ses étiquettes, sans jamais voir les opérations ni les prix d'achat qui ne le regardent pas.

**Architecture:** Tout repose sur les mécanismes standard d'Odoo 18 (achats, réceptions, routes de réassort entre entrepôts via l'emplacement de transit, règles de stock minimum, rapport d'étiquettes). Le module `quincaillerie` les configure, les cloisonne par magasin et ajoute trois petites choses : une demande de transfert entre magasins, la validation des écarts d'inventaire par le responsable, une planche de codes-barres. Le scan dans le stock vient du module communautaire `stock_barcodes`, branché par un module d'appoint séparé `quincaillerie_scan`, que l'on peut ne pas installer.

**Tech Stack:** Odoo Community 18.0, PostgreSQL 16, Docker Compose, modules OCA 18.0 (`stock_barcodes`, `stock_move_line_qty_picked`, `web_widget_numeric_step`), tests `odoo.tests`, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-31-quincaillerie-odoo-design.md` — sections 9, 10.3, 10.4, 11 et 12. L'exécutant lit les deux documents, ainsi que `README.md` (« Sécurité : limites connues »).

## Global Constraints

- Tout ce qui valait à l'étape 1 vaut encore : Odoo **Community 18.0** ; préfixe `quinc_` ; **aucune configuration faite uniquement à la main** ; rien ne suppose une seule société (recherches filtrées par `company_id`) ; monnaie MGA sans décimales ; interface en français ; commits en français à l'impératif ; dépôt **public** (aucun secret, aucun nom ni adresse de personne réelle).
- Les 90 tests existants restent verts **sans être affaiblis**. Un test de sécurité existant ne change que si ce plan le dit (tâche 1).
- Commande de test, depuis la racine : `docker compose -f docker/docker-compose.yml run --rm odoo-test`. Elle échoue si aucun test ne tourne.
- Cloisonnement (conception § 9) : hors propriétaire, un utilisateur ne voit ni ne modifie les réceptions, expéditions, inventaires, demandes de transfert et seuils de réassort **de l'autre magasin**. Le stock de l'autre magasin reste lisible. Les règles d'accès sont dans `security/quinc_rules.xml` (modifiable par `-u`) ; ce qu'une règle ne peut pas voir à l'écriture est contrôlé en Python par `stock.location._quinc_verifie_magasin()`.
- Prix d'achat, coûts et marges : propriétaire seulement. Un magasinier reçoit une commande **sans voir un seul prix**.
- Les commandes fournisseurs sont créées et confirmées par le **propriétaire seulement** (règle de l'étape 1, inchangée).
- D'un magasin à l'autre, la marchandise passe **toujours** par l'emplacement de transit de la société : une expédition par le magasin qui donne, une réception par celui qui reçoit.
- Tout `sudo()` ajouté est placé dans une méthode privée (`_…`), après un contrôle explicite des droits de l'utilisateur, et couvert par un test joué avec un utilisateur restreint.
- Avant d'écrire du code qui touche un modèle standard, **lire son code source 18.0** : `docker run --rm odoo:18.0 cat /usr/lib/python3/dist-packages/odoo/addons/<module>/models/<fichier>.py`.
- Les modules OCA sont **copiés dans `oca/`** à un commit précis, noté dans `oca/modules.txt`, et gardent leur licence. `quincaillerie` (LGPL-3) **ne dépend d'aucun module OCA** ; seul `quincaillerie_scan` (AGPL-3) en dépend.
- Données de démonstration : uniquement dans `quincaillerie_demo`.

## Review Focus

1. Réception partielle : 10 commandés, 6 reçus. Le stock monte de 6, un reliquat de 4 reste à recevoir, le coût moyen ne tient compte que des 6. → test tâche 2.
2. Achat dans une unité, stock dans une autre : 2 rouleaux de 100 m reçus donnent 200 m en stock et un coût **au mètre**. → test tâche 2.
3. Transfert dont l'expédition n'est pas encore validée : le magasin qui reçoit ne peut pas valider sa réception, et aucun stock n'apparaît chez lui. → test tâche 3.
4. Inventaire : un magasinier saisit un comptage différent du stock théorique. Tant que le responsable n'a pas validé, le stock ne change pas ; une vente faite entre-temps ne fausse pas l'écart. → test tâche 4.
5. Seuil minimum atteint dans un magasin alors que l'autre a du stock : le magasin en rupture voit l'alerte, l'autre non ; l'alerte ne crée aucune commande fournisseur sans le propriétaire. → test tâche 5.

---

## Structure des fichiers

```
oca/
  modules.txt                          dépôt, module, commit de chaque module copié
  stock_barcodes/ …                    copiés tels quels (tâche 7)
scripts/oca-fetch.sh                   recopie les modules listés dans oca/modules.txt
addons/quincaillerie/
  models/
    res_company.py                     + réassort entre magasins, coût moyen (modifié)
    stock_quant.py                     + validation des écarts (modifié)
    stock_move.py                      + prix d'achat réservé (modifié)
    stock_orderpoint.py                seuils par magasin (nouveau)
    quinc_transfert.py                 demande de transfert (nouveau)
  wizard/quinc_transfert_views.xml     écran de la demande
  report/quinc_planche_codes.xml       planche de codes-barres
  security/quinc_groups.xml, quinc_rules.xml, ir.model.access.csv   (modifiés)
  views/stock_menus.xml                menus « Stock du magasin »
  tests/test_achats.py, test_transfert.py, test_inventaire.py,
        test_reassort.py, test_etiquettes.py
addons/quincaillerie_scan/             module d'appoint (AGPL-3), tâche 7
addons/quincaillerie_demo/data/        + fournisseurs et prix d'achat, seuils, une commande
docs/guide-stock-achats.md             mode d'emploi par rôle
docs/essai-stock.md                    résultats de l'essai de bout en bout
```

---

### Task 1: Le vendeur consulte le stock, sans pouvoir le corriger

Aujourd'hui le rôle Vendeur contient `stock.group_stock_user`, qui permet d'ajuster l'inventaire, de mettre au rebut et de valider une réception. La conception ne lui donne que « caisse, devis, consulter le stock ».

**Files:**
- Modify: `addons/quincaillerie/security/quinc_groups.xml`, `security/quinc_rules.xml`, `security/ir.model.access.csv`
- Modify: `addons/quincaillerie/tests/test_security.py`
- Modify: `README.md` (retirer la limite « Vendeur et stock »), `docs/questions-proprietaire.md` (la question 15 devient : « confirmez-vous que… »)

**Interfaces:**
- Produces: un vendeur seul (`group_quinc_vendeur`, sans autre rôle) n'a plus aucun droit d'écriture sur `stock.quant`, `stock.scrap`, `stock.picking`, `stock.move`, `stock.move.line`. Le Responsable garde tout (il a aussi le rôle Magasinier). Les tâches suivantes s'appuient sur : « seuls Magasinier, Responsable et Propriétaire agissent sur le stock ».

- [ ] **Step 1: Écrire les tests qui échouent** dans `test_security.py`, joués avec un utilisateur `vendeur` du magasin 1 :

```python
def test_vendeur_ne_corrige_pas_le_stock(self):
    # inventaire : écrire inventory_quantity sur un quant de son magasin
    # rebut : créer un stock.scrap dans son magasin
    # réception : button_validate sur une réception de son magasin
    # → AccessError dans les trois cas ; le stock n'a pas bougé.

def test_vendeur_consulte_le_stock_des_deux_magasins(self):
    # product.with_user(vendeur).with_context(warehouse_id=...).qty_available
    # lisible pour MAG1 et pour MAG2.

def test_vendeur_vend_toujours_a_la_caisse(self):
    # ouverture de session, sync_from_ui d'une vente, clôture :
    # le stock de MAG1 baisse (reprendre l'aide existante des tests de caisse).
```

- [ ] **Step 2: Lancer la suite**, attendu : les deux premiers nouveaux tests échouent.

- [ ] **Step 3: Retirer `stock.group_stock_user` du rôle Vendeur.** Les règles « magasin » du stock listent alors Magasinier seulement (le Responsable en hérite). Si la lecture du stock ou la vente à la caisse casse, ajouter au Vendeur des droits de **lecture seule** dans `ir.model.access.csv` (`stock.quant`, `stock.location`, `stock.warehouse`, `stock.picking.type`) — jamais d'écriture.

  **Règle de décision.** Si, après cela, un test de caisse existant échoue encore pour une raison qui exige `stock.group_stock_user` (lire la trace : quel modèle, quelle opération), ne pas forcer : remettre le groupe, et interdire à la place les trois gestes en Python (`stock.quant.write` en mode inventaire, `stock.scrap.create`, `stock.picking.button_validate`) pour un utilisateur qui a le rôle Vendeur sans le rôle Magasinier. Noter dans le rapport laquelle des deux voies a été prise et pourquoi.

- [ ] **Step 4: Adapter les tests existants** qui supposaient qu'un vendeur seul agit sur le stock : les rejouer avec un magasinier. Lister chaque test modifié dans le rapport. Aucun autre test de sécurité ne change.

- [ ] **Step 5: Lancer la suite**, attendu : `0 failed, 0 error(s)`.

- [ ] **Step 6: Mettre à jour README et questions, puis valider**

```bash
git add -A && git commit -m "Réserve les corrections de stock au magasinier et au responsable"
```

---

### Task 2: Achats et réceptions

**Files:**
- Modify: `addons/quincaillerie/models/res_company.py` (coût moyen), `models/stock_move.py` (prix réservé), `hooks.py` si besoin
- Modify: `addons/quincaillerie/__manifest__.py` (dépendance `purchase_stock` si elle n'est pas déjà tirée)
- Create: `addons/quincaillerie/views/stock_menus.xml`
- Create: `addons/quincaillerie/tests/test_achats.py`

**Interfaces:**
- Consumes: entrepôts `MAG1`/`MAG2` et leurs types d'opération « Réceptions » ; rôles ; `QuincCommon._cree_utilisateur(login, xmlid_groupe, codes_magasins)` ; unités `quincaillerie.uom_rouleau_100m`, etc.
- Produces: `res.company._quinc_setup_valorisation()` (appelée par `_quinc_setup_shops`) ; aide de test `QuincCommon._commande(fournisseur, entrepot, lignes)` où `lignes` est une liste de `(produit, quantité, unité, prix)` et qui renvoie la commande **confirmée** créée en propriétaire ; aide `QuincCommon._recoit(reception, utilisateur, quantites=None)` qui valide (avec reliquat si partiel) et renvoie la réception.

- [ ] **Step 1: Écrire les tests qui échouent** (`test_achats.py`)

```python
def test_cout_moyen_par_defaut(self):
    # toutes les catégories quincaillerie.categ_* : property_cost_method == "average"

def test_reception_au_rouleau_stock_au_metre(self):
    # article stocké au mètre, acheté au rouleau de 100 m (uom_po_id)
    # commande : 2 rouleaux à 180 000 Ar ; réception validée par le magasinier de MAG1
    # → stock MAG1 +200 m ; stock MAG2 inchangé ; standard_price == 1 800 (au mètre)

def test_cout_moyen_apres_deux_receptions(self):
    # 10 unités à 1 000, puis 10 à 2 000 → standard_price == 1 500

def test_reception_partielle(self):
    # 10 commandés, 6 reçus avec reliquat → stock +6 ; un reliquat de 4 en attente
    # dans le même magasin ; qty_received de la ligne == 6

def test_magasinier_recoit_sans_voir_les_prix(self):
    # en magasinier de MAG1 : lire la réception et ses mouvements via web_read des
    # vues formulaire réelles → aucun champ de prix renvoyé ;
    # move.with_user(magasinier).price_unit → AccessError ;
    # purchase.order : search([]) vide.

def test_reception_de_l_autre_magasin_invisible(self):
    # la réception de MAG2 n'est ni lisible ni validable par le magasinier de MAG1

def test_facture_fournisseur_sur_quantites_recues(self):
    # en propriétaire : action_create_invoice après réception partielle
    # → la facture porte 6, pas 10 ; elle se comptabilise sans erreur.
```

- [ ] **Step 2: Lancer la suite**, attendu : échec des nouveaux tests.

- [ ] **Step 3: Écrire `_quinc_setup_valorisation()`** : coût moyen (`average`) sur les catégories du module, valorisation manuelle (pas d'écriture comptable de stock avant l'étape 4), contrôle des factures sur les quantités reçues. Idempotente.

- [ ] **Step 4: Réserver `stock.move.price_unit` au propriétaire** (`groups=`), comme les coûts à l'étape 1. Lire dans le code 18.0 (`stock_account`, `purchase_stock`) où ce champ est lu pendant une validation, et y passer en `sudo()` ciblé, dans des méthodes privées.

  **Règle de décision.** Si plus de trois surcharges sont nécessaires ou si une validation de réception par un magasinier échoue encore, ne pas réserver le champ : le retirer des vues pour les non-propriétaires et garder la limite dans le README. Le dire dans le rapport.

- [ ] **Step 5: Menus.** Un menu « Stock du magasin » visible du Magasinier : « Réceptions à faire », « Expéditions à faire », « Inventaire », « À recommander » (les trois derniers pointent vers des actions que les tâches 3 à 5 complètent ; créer ici les entrées avec des actions standard filtrées sur les magasins de l'utilisateur).

- [ ] **Step 6: Lancer la suite**, attendu : `0 failed, 0 error(s)`.

- [ ] **Step 7: Valider**

```bash
git add -A && git commit -m "Ajoute les achats et les réceptions par magasin"
```

---

### Task 3: Transfert entre magasins

**Files:**
- Modify: `addons/quincaillerie/models/res_company.py`
- Create: `addons/quincaillerie/models/quinc_transfert.py`, `wizard/quinc_transfert_views.xml`
- Modify: `security/ir.model.access.csv`, `security/quinc_rules.xml`, `views/stock_menus.xml`
- Create: `addons/quincaillerie/tests/test_transfert.py`

**Interfaces:**
- Consumes: `stock.warehouse.resupply_wh_ids` et `create_resupply_routes` (standard) ; `res.company.internal_transit_location_id` ; `_quinc_verifie_magasin()`.
- Produces:
  - `res.company._quinc_setup_reassort()` : chaque magasin peut être réapprovisionné par l'autre (les routes standard « MAGx : approvisionner depuis MAGy » existent) ; les noms des routes et règles des deux magasins sont en français (corrige les routes du magasin 1 restées en anglais).
  - Modèle transitoire `quinc.transfert.demande` : `warehouse_dest_id` (magasin qui reçoit, parmi ceux de l'utilisateur), `warehouse_src_id` (l'autre), `line_ids` (`product_id`, `quantity`, `uom_id`), et `action_demander()` qui renvoie l'action d'affichage de la réception créée.
  - Aide de test `QuincCommon._transfert(src, dest, produit, qte, utilisateur)` qui renvoie `(expedition, reception)`.

- [ ] **Step 1: Écrire les tests qui échouent** (`test_transfert.py`)

```python
def test_demande_cree_expedition_et_reception(self):
    # le magasinier de MAG1 demande 5 unités à MAG2
    # → une expédition de type « Livraisons » de MAG2 : stock MAG2 → transit
    # → une réception de type « Réceptions » de MAG1 : transit → stock MAG1
    # → aucun mouvement direct stock MAG2 → stock MAG1

def test_chacun_ne_voit_que_son_bon(self):
    # magasinier MAG1 : voit la réception, pas l'expédition ; l'inverse pour MAG2

def test_reception_impossible_avant_expedition(self):
    # tant que MAG2 n'a pas validé : la réception n'est pas « prête »,
    # button_validate par MAG1 échoue ou ne reçoit rien ; stock MAG1 inchangé

def test_transfert_complet(self):
    # MAG2 valide l'expédition, MAG1 valide la réception
    # → stock MAG2 -5, stock MAG1 +5, transit à 0 ; le coût de l'article ne change pas

def test_expedition_partielle(self):
    # MAG2 n'expédie que 3 → MAG1 ne peut recevoir que 3

def test_demande_refusee_hors_de_son_magasin(self):
    # magasinier de MAG1 demandant une livraison vers MAG2 → AccessError
    # vendeur seul → AccessError

def test_quantite_superieure_au_stock_de_l_autre(self):
    # demande de 50 quand MAG2 en a 5 : la demande est créée, l'expédition
    # reste en attente de stock ; aucun stock négatif

def test_reexecution_sans_doublon(self):
    # _quinc_setup_reassort() deux fois : même nombre de routes et de règles
```

- [ ] **Step 2: Lancer la suite**, attendu : échec des nouveaux tests.

- [ ] **Step 3: Écrire `_quinc_setup_reassort()`** (appelée par `_quinc_setup_shops`), en s'appuyant sur `resupply_wh_ids`. Créer les enregistrements dans la langue installée, comme la correction faite à l'étape 1 pour les types d'opération.

- [ ] **Step 4: Écrire `quinc.transfert.demande`.** `action_demander()` vérifie que l'utilisateur est Magasinier (ou plus) et que `warehouse_dest_id` est l'un de ses magasins, puis lance en `sudo()` l'approvisionnement standard (`procurement.group.run`) avec la route de réassort `dest ← src`. Les deux bons portent le même groupe d'approvisionnement et, dans leur origine, le nom du demandeur.

- [ ] **Step 5: Vérifier le transit partagé.** Les mouvements en transit ne doivent pas ouvrir de fuite : un magasinier de MAG1 ne lit pas les mouvements d'un transfert où MAG1 n'est ni l'origine ni la destination. Reprendre la note de l'étape 1 sur `_free_reservation` (annulation d'une expédition déjà réservée) : test d'annulation par le magasin qui donne.

- [ ] **Step 6: Lancer la suite**, attendu : `0 failed, 0 error(s)`.

- [ ] **Step 7: Valider**

```bash
git add -A && git commit -m "Ajoute le transfert de marchandise entre magasins"
```

---

### Task 4: Inventaire, écarts validés par le responsable

**Files:**
- Modify: `addons/quincaillerie/models/stock_quant.py`, `views/stock_menus.xml`, `security/quinc_rules.xml`
- Create: `addons/quincaillerie/views/stock_quant_views.xml`, `tests/test_inventaire.py`

**Interfaces:**
- Consumes: l'inventaire standard d'Odoo 18 (`stock.quant` en mode inventaire : `inventory_quantity`, `inventory_diff_quantity`, `action_apply_inventory`, `action_set_inventory_quantity`, `user_id`, `inventory_date`).
- Produces: règle métier — **saisir** un comptage : Magasinier ; **appliquer** un comptage qui diffère du stock théorique : Responsable ou Propriétaire. Action « Inventaire » du menu : quants des magasins de l'utilisateur, regroupables par famille d'article, avec un filtre « Écarts à valider ».

- [ ] **Step 1: Écrire les tests qui échouent** (`test_inventaire.py`)

```python
def test_magasinier_saisit_mais_n_applique_pas_un_ecart(self):
    # stock théorique 10 ; le magasinier saisit 8 → inventory_quantity == 8,
    # le stock reste 10 ; action_apply_inventory en magasinier → UserError
    # « Écart à faire valider par le responsable »

def test_magasinier_applique_un_comptage_sans_ecart(self):
    # il saisit 10 pour un théorique de 10 → application acceptée

def test_responsable_valide_l_ecart(self):
    # le responsable applique → stock 8 ; un mouvement d'inventaire de 2 existe,
    # avec le nom du compteur conservé

def test_vente_entre_comptage_et_validation(self):
    # théorique 10, compté 8, puis une sortie de 1 → à la validation le stock
    # final est 7 (l'écart de 2 est conservé), pas 8

def test_inventaire_de_l_autre_magasin(self):
    # magasinier et responsable de MAG1 : ni saisie ni application sur MAG2

def test_article_jamais_stocke(self):
    # créer un comptage pour un article sans quant dans le magasin : possible
    # dans son magasin, refusé dans l'autre

def test_ecriture_hors_mode_inventaire_refusee(self):
    # écrire `quantity` directement, ou un quant dans un emplacement non interne
    # (note reportée de l'étape 1) → refus pour tout rôle hors propriétaire
```

- [ ] **Step 2: Lancer la suite**, attendu : échec des nouveaux tests.

- [ ] **Step 3: Surcharger `action_apply_inventory`** : pour un utilisateur qui n'est ni Responsable ni Propriétaire, lever `UserError` si l'un des quants a un `inventory_diff_quantity` non nul. Lire dans le code 18.0 comment l'écart est recalculé quand le stock a bougé depuis le comptage, pour que `test_vente_entre_comptage_et_validation` décrive bien le comportement standard ; si le standard donne 8 et non 7, garder le standard, corriger l'attendu du test et l'écrire dans le rapport.

- [ ] **Step 4: Vue et action « Inventaire »** : liste modifiable, colonnes article, famille, emplacement, théorique (masqué au magasinier si le propriétaire le souhaite — laisser visible par défaut), compté, écart, compteur ; regroupement par défaut par famille.

- [ ] **Step 5: Lancer la suite**, attendu : `0 failed, 0 error(s)`.

- [ ] **Step 6: Valider**

```bash
git add -A && git commit -m "Fait valider les écarts d'inventaire par le responsable"
```

---

### Task 5: Seuils minimum et liste « À recommander »

**Files:**
- Create: `addons/quincaillerie/models/stock_orderpoint.py`, `tests/test_reassort.py`
- Modify: `security/quinc_rules.xml`, `security/ir.model.access.csv`, `views/stock_menus.xml`

**Interfaces:**
- Consumes: `stock.warehouse.orderpoint` (standard : `product_min_qty`, `product_max_qty`, `qty_to_order`, `trigger`, `route_id`, `action_replenish`) ; routes de la tâche 3 ; règle « commandes fournisseurs : propriétaire seulement ».
- Produces: seuils cloisonnés par `warehouse_id` ; créés et modifiés par Responsable et Propriétaire, lus par Magasinier ; déclenchement **manuel** par défaut (`trigger = "manual"`) ; action « À recommander » = seuils des magasins de l'utilisateur dont `qty_to_order > 0`.

- [ ] **Step 1: Écrire les tests qui échouent** (`test_reassort.py`)

```python
def test_alerte_sous_le_seuil(self):
    # seuil mini 10 / maxi 30 dans MAG1, stock 4 → qty_to_order == 26 ;
    # l'article apparaît dans « À recommander » de MAG1

def test_alerte_propre_a_chaque_magasin(self):
    # MAG2 a 50 en stock et le même seuil : rien à recommander pour MAG2 ;
    # le responsable de MAG1 ne voit pas les seuils de MAG2

def test_magasinier_lit_sans_modifier(self):
    # écriture de product_min_qty en magasinier → AccessError

def test_responsable_ne_cree_pas_de_commande_fournisseur(self):
    # action_replenish en responsable sur un article à acheter → refus clair
    # (UserError « Seul le propriétaire commande aux fournisseurs »),
    # aucune purchase.order créée

def test_responsable_reassort_depuis_l_autre_magasin(self):
    # seuil dont la route est « approvisionner depuis MAG2 » : action_replenish
    # en responsable de MAG1 crée l'expédition MAG2 et la réception MAG1

def test_proprietaire_commande(self):
    # action_replenish en propriétaire → un brouillon de commande chez le
    # fournisseur de l'article, livré aux « Réceptions » du bon magasin,
    # dans l'unité d'achat (26 m demandés, rouleau de 100 m → 1 rouleau)

def test_reception_en_attente_comptee(self):
    # une réception de 30 déjà en attente → plus rien à recommander
```

- [ ] **Step 2: Lancer la suite**, attendu : échec des nouveaux tests.

- [ ] **Step 3: Écrire les règles d'accès** des seuils et la surcharge d'`action_replenish` (contrôle du rôle selon la route ; note reportée de l'étape 1 : la lecture du prix fournisseur pendant le réassort passe par les surcharges `sudo()` existantes de `product.supplierinfo` — vérifier qu'elles suffisent, test à l'appui).

- [ ] **Step 4: Action et menu « À recommander ».**

- [ ] **Step 5: Lancer la suite**, attendu : `0 failed, 0 error(s)`.

- [ ] **Step 6: Valider**

```bash
git add -A && git commit -m "Ajoute les seuils minimum et la liste à recommander par magasin"
```

---

### Task 6: Étiquettes et planche de codes-barres

**Files:**
- Create: `addons/quincaillerie/report/quinc_planche_codes.xml`, `tests/test_etiquettes.py`
- Modify: `addons/quincaillerie/views/product_views.xml`, `models/product.py`, `__manifest__.py`

**Interfaces:**
- Consumes: `action_quinc_generate_barcode()` (étape 1) ; le rapport d'étiquettes standard (`product.label.layout`).
- Produces: rapport QWeb PDF `quincaillerie.action_report_planche_codes` sur `product.template` : une page A4, grille de 3 colonnes, par article : nom, unité de vente, prix de vente en Ar sans décimales, code-barres EAN-13 dessiné et écrit en chiffres ; les articles sont regroupés par famille de caisse. Action « Planche de codes » dans le menu Imprimer de la liste des articles.

- [ ] **Step 1: Écrire les tests qui échouent** (`test_etiquettes.py`)

```python
def test_planche_rendue_par_un_magasinier(self):
    # _render_qweb_html en magasinier sur 3 articles avec code → le HTML contient
    # les 3 noms, les 3 codes, les prix de vente ; aucune erreur d'accès

def test_planche_sans_prix_d_achat(self):
    # le HTML ne contient pas le coût de l'article (valeur reconnaissable, ex. 777)

def test_article_sans_code_signale(self):
    # un article sans code-barres apparaît avec la mention « sans code », sans
    # faire échouer le rapport

def test_etiquette_standard_par_un_magasinier(self):
    # product.label.layout en magasinier : process() renvoie une action de rapport

def test_bouton_generer_reserve(self):
    # le bouton « Générer un code-barres » n'est présent dans la vue que pour les
    # rôles qui ont le droit de l'utiliser (get_view en vendeur : absent ;
    # en responsable : présent)
```

- [ ] **Step 2: Lancer la suite**, attendu : échec des nouveaux tests.

- [ ] **Step 3: Écrire le rapport.** Prix affiché avec le symbole de la société. Le code-barres utilise le générateur d'images d'Odoo (`/report/barcode`).

- [ ] **Step 4: Droits.** Responsable et Propriétaire génèrent un code interne ; le Magasinier imprime. Corriger la visibilité du bouton (note reportée de l'étape 1).

- [ ] **Step 5: Lancer la suite**, attendu : `0 failed, 0 error(s)`.

- [ ] **Step 6: Valider**

```bash
git add -A && git commit -m "Ajoute la planche de codes-barres et ouvre les étiquettes au magasin"
```

---

### Task 7: Scan dans le stock (module communautaire)

Odoo Community n'a pas d'écran de scan pour le stock. `stock_barcodes` (OCA) en fournit un pour les réceptions, les expéditions et l'inventaire. Vérifié le 31/12/2026 sur la branche 18.0 : `stock_barcodes` 18.0.1.6.3 (dépôt `OCA/stock-logistics-barcode`), qui dépend de `stock_move_line_qty_picked` (`OCA/stock-logistics-workflow`) et de `web_widget_numeric_step` (`OCA/web`), tous AGPL-3.

**Files:**
- Create: `oca/modules.txt`, `scripts/oca-fetch.sh`, `oca/<trois modules>/`
- Create: `addons/quincaillerie_scan/__manifest__.py`, `__init__.py`, `security/…`, `tests/test_scan.py`
- Modify: `oca/README.md`, `README.md`, `docker/services.yml` (le service `odoo-test` installe aussi `quincaillerie_scan`)

**Interfaces:**
- Produces: `oca/modules.txt`, une ligne par module : `<dépôt OCA> <module> <commit>` ; `scripts/oca-fetch.sh` recopie chaque module à son commit (sans dossier `.git`) ; module `quincaillerie_scan` (AGPL-3, dépend de `quincaillerie` et `stock_barcodes`), qui ne contient que le branchement : droits des rôles sur les écrans de scan, entrée « Scanner » dans le menu « Stock du magasin ».

- [ ] **Step 1: Copier les trois modules** avec le script, au dernier commit de la branche 18.0 ; noter les commits. Lire le code de `stock_barcodes` avant de poursuivre : modèles ajoutés, groupes, tout `sudo()`.

- [ ] **Step 2: Écrire les tests qui échouent** (`quincaillerie_scan/tests/test_scan.py`)

```python
def test_modules_installes(self):
    # les trois modules OCA et quincaillerie_scan sont à l'état « installed »

def test_reception_par_scan(self):
    # en magasinier de MAG1 : ouvrir l'écran de scan d'une réception de MAG1,
    # lire le code-barres de l'article (méthode de lecture du module), valider
    # → la réception est faite, stock MAG1 augmenté

def test_scan_refuse_sur_l_autre_magasin(self):
    # même geste sur une réception de MAG2 → AccessError

def test_inventaire_par_scan_respecte_la_validation(self):
    # un comptage par scan qui crée un écart ne s'applique pas sans le responsable
    # (règle de la tâche 4)

def test_scan_sans_voir_les_prix(self):
    # les écrans de scan lus en magasinier ne renvoient ni coût ni prix d'achat
```

- [ ] **Step 3: Écrire `quincaillerie_scan`** et brancher `odoo-test` dessus. Lancer la suite **entière** : les tests de rôles de `quincaillerie` doivent rester verts avec les modules OCA installés (ils ajoutent des champs et des vues au stock).

- [ ] **Step 4: Essai à l'écran**, largeur 375 px, en magasinier : une réception de trois lignes par saisie du code-barres au clavier (une douchette Bluetooth se comporte comme un clavier). Noter le nombre de gestes et toute gêne.

  **Règle de décision.** Garder le scan si les cinq tests passent, si aucun test de `quincaillerie` n'a dû être affaibli et si la réception d'essai se fait sans blocage sur 375 px. Sinon : ne pas installer `quincaillerie_scan` par défaut (le retirer de `odoo-test`, garder le code), écrire dans `docs/essai-stock.md` ce qui a échoué, et documenter le repli : réception dans l'écran standard, où le champ de recherche d'article accepte un code-barres scanné. Statut `DONE_WITH_CONCERNS`.

- [ ] **Step 5: Documenter** dans `README.md` et `oca/README.md` : origine, commits, licences, commande d'installation avec et sans scan, mise à jour par le script.

- [ ] **Step 6: Valider**

```bash
git add -A && git commit -m "Ajoute le scan des réceptions et des inventaires"
```

---

### Task 8: Démonstration, essai de bout en bout et guide

**Files:**
- Modify: `addons/quincaillerie_demo/` (données et tests), `README.md`, `docs/questions-proprietaire.md`
- Create: `docs/guide-stock-achats.md`, `docs/essai-stock.md`

**Interfaces:**
- Consumes: tout ce qui précède ; comptes de démonstration `vendeur1`, `vendeur2`, `responsable1`, `patron`.
- Produces: comptes `magasinier1` et `magasinier2` (mot de passe = identifiant, comme les autres) ; pour chaque article du catalogue, un fournisseur fictif, un prix d'achat et, quand elle diffère, l'unité d'achat ; des seuils minimum pour une trentaine d'articles courants dans chaque magasin ; une commande fournisseur confirmée, à recevoir au magasin 1.

- [ ] **Step 1: Tests du jeu d'essai** (dans `quincaillerie_demo/tests/`) : chaque article a un fournisseur et un prix d'achat inférieur au prix de vente ; les deux magasiniers existent, chacun sur son magasin ; au moins un article est sous son seuil dans un magasin et pas dans l'autre ; la commande à recevoir existe. Les voir échouer, écrire les données, les voir passer.

- [ ] **Step 2: Recréer la base de démonstration** (procédure du README) et jouer à l'écran, en largeur 375 px pour les rôles de magasin, en notant ce qui est **réellement vu** :
  1. `magasinier1` reçoit la commande, partiellement ; le reliquat reste visible.
  2. `patron` voit le coût mis à jour ; `magasinier1` ne voit aucun prix.
  3. `magasinier1` demande 5 unités d'un article au magasin 2 ; `magasinier2` expédie ; `magasinier1` reçoit.
  4. `magasinier1` compte une famille d'articles avec un écart ; `responsable1` le valide.
  5. `responsable1` ouvre « À recommander » ; `patron` transforme une ligne en commande.
  6. `responsable1` imprime une planche de codes d'une famille.
  7. `vendeur1` tente de corriger un stock : refus.

- [ ] **Step 3: Écrire `docs/essai-stock.md`** : constats par parcours, gênes, défauts constatés (décrits précisément, **non corrigés dans cette tâche**), ce qui n'a pas été essayé. Un défaut qui bloque un parcours entier → statut `BLOCKED` avec les preuves.

- [ ] **Step 4: Écrire `docs/guide-stock-achats.md`**, pour quelqu'un qui ne connaît pas le métier : une page par rôle (« ce que je fais le matin, quand une livraison arrive, quand un rayon est vide, en fin de mois »), avec le vocabulaire expliqué en une phrase (réception, reliquat, transit, écart d'inventaire, seuil minimum, coût moyen).

- [ ] **Step 5: Questions pour le propriétaire**, à ajouter au même format : qui commande aux fournisseurs aujourd'hui ; les magasins s'échangent-ils déjà de la marchandise, et qui le décide ; à quelle fréquence compte-t-on le stock ; les magasiniers peuvent-ils voir le stock théorique pendant un comptage ; quelle imprimante pour les étiquettes.

- [ ] **Step 6: Lancer la suite, puis valider**

```bash
git add -A && git commit -m "Complète la démonstration et documente le stock et les achats"
```

---

## Après la dernière tâche

- Relecture de l'ensemble de la branche, puis une seule vague de corrections.
- Pousser la branche `etape-2-stock-achats` et ouvrir une pull request vers `main` ; les tests GitHub doivent passer. La fusion est décidée par le développeur.
- Hors de cette étape, par choix : le paiement des factures fournisseurs et les modèles de fichiers d'import avec la procédure de premier inventaire (conception § 10.3 et § 12) sont traités à l'étape 4, avec le plan comptable malgache.
- Notes à reporter au plan de l'étape 3 : cloisonnement des devis et des factures de caisse, magasin par défaut de chaque utilisateur, listes de prix basées sur le coût.
