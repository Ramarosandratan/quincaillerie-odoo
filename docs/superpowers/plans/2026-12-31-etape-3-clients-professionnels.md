# Étape 3 « Clients professionnels » — plan de réalisation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Un client professionnel reçoit un devis à son tarif, achète à crédit dans la limite d'un plafond commun aux deux magasins, est livré en une ou plusieurs fois, reçoit sa facture et règle sa dette en plusieurs versements — chaque magasin ne voyant que ses propres devis, livraisons, factures et encaissements.

**Architecture:** Le parcours repose sur les ventes, la facturation et les paiements standard d'Odoo 18. Le module `quincaillerie` les cloisonne par magasin (un champ « magasin » porté par le devis, la facture et le paiement, avec des règles d'accès), réserve tarifs et remises selon le rôle, et ajoute trois petites choses : le blocage au dépassement du plafond de crédit avec validation par un responsable, un journal « Règlements clients » par magasin où le responsable encaisse sans autre accès comptable, et un état de fin de journée qui additionne caisse et règlements. Le plafond s'appuie sur les champs natifs d'Odoo 18 (`credit_limit`, `credit`, `credit_to_invoice`) : aucun module communautaire n'est ajouté à cette étape.

**Tech Stack:** Odoo Community 18.0, PostgreSQL 16, Docker Compose, tests `odoo.tests`, GitHub Actions. Modules standard ajoutés en dépendance explicite si besoin : `sale_management`, `sale_stock`, `account` (déjà présents).

**Spec:** `docs/superpowers/specs/2026-12-31-quincaillerie-odoo-design.md` — sections 9, 10.2, 10.5, 12 et 14. L'exécutant lit les deux documents, ainsi que `README.md` (« Sécurité : limites connues ») et `docs/guide-stock-achats.md`.

## Global Constraints

- Tout ce qui valait aux étapes 1 et 2 vaut encore : Odoo **Community 18.0** ; préfixe `quinc_` ; **aucune configuration faite uniquement à la main** ; rien ne suppose une seule société (recherches filtrées par `company_id`) ; monnaie MGA sans décimales ; interface en français ; commits en français à l'impératif ; dépôt **public** (aucun secret, aucun nom ni adresse de personne réelle) ; données de démonstration uniquement dans `quincaillerie_demo`.
- Les 354 tests existants restent verts **sans être affaiblis**. Un test existant ne change que si ce plan le dit, et le rapport de la tâche le signale.
- Commande de test, depuis la racine : `docker compose -f docker/docker-compose.yml run --rm odoo-test`. Elle échoue si aucun test ne tourne.
- Cloisonnement (conception § 9) : hors propriétaire, un utilisateur ne voit ni ne modifie les devis, commandes, livraisons, factures clients et encaissements **de l'autre magasin**. Clients, tarifs, catalogue et **solde de crédit** sont communs : un client a un seul plafond et une seule dette. Les règles d'accès sont dans `security/quinc_rules.xml` ; ce qu'une règle ne voit pas à l'écriture est contrôlé en Python.
- Prix d'achat, coûts et marges : propriétaire seulement. Aucun devis, facture, tarif ou rapport lisible par un autre rôle ne les expose — y compris par un tarif calculé à partir du coût.
- **Toute vente à crédit passe par devis → commande → facture, jamais par la caisse.** La caisse n'a aucun moyen de paiement « compte client ».
- Les règlements de dettes sont enregistrés par le responsable (ou le propriétaire) dans le journal « Règlements clients – Magasin X » de son magasin. Le responsable n'obtient **aucun autre accès comptable** (ni écritures, ni autres journaux, ni factures fournisseurs).
- La leçon de l'étape 2 s'applique à tout modèle touché ici : un rôle restreint ne doit rien obtenir par un appel technique que l'écran ne lui offre pas. Pour chaque règle, tester **en écriture directe, à la création, par duplication, par valeur par défaut (contexte `default_*`), et sur un lot mêlant les deux magasins**, avec chaque rôle restreint. Réutiliser les outils existants : `_decide_seul` (`models/product.py`), `Marque` et `traitement_d_odoo`, `sans_defauts` (`models/ecriture_directe.py`).
- Tout `sudo()` ajouté est placé dans une méthode privée (`_…`), après un contrôle explicite des droits de l'utilisateur, et couvert par un test joué avec un utilisateur restreint.
- Avant d'écrire du code qui touche un modèle standard, **lire son code source 18.0** : `docker run --rm odoo:18.0 cat /usr/lib/python3/dist-packages/odoo/addons/<module>/models/<fichier>.py`.
- La comptabilité reste livrée « à valider » : cette étape ne change ni le plan comptable ni les taxes installés à l'étape 1 (le plan malgache et le régime fiscal sont traités à l'étape 4).
- Les modules communautaires restent sous `oca/`, inchangés. `quincaillerie` (LGPL-3) ne dépend d'aucun d'eux.

## Review Focus

1. Client au plafond : dette 800 000 Ar, plafond 1 000 000 Ar, devis de 300 000 Ar. Le vendeur ne peut pas confirmer ; le responsable valide ; la dette et les commandes non facturées **de l'autre magasin** comptent dans le calcul. → tests tâche 5.
2. Livraison partielle puis facture : 10 commandés, 6 livrés. La facture porte sur 6 ; 4 restent à livrer ; la seconde livraison donne une seconde facture de 4. → tests tâches 6 et 7.
3. Règlement en plusieurs fois : facture de 300 000 Ar, deux versements de 100 000 Ar. Reste dû 100 000 Ar, la dette du client baisse d'autant, la facture reste ouverte. → test tâche 7.
4. Le vendeur du magasin 1 ne voit ni les devis ni les factures du magasin 2, mais voit le client et sa dette totale. → tests tâche 3.
5. Vente à crédit pendant une coupure : impossible à la caisse (aucun moyen de paiement « compte client »), et le guide le dit. → test tâche 5.

---

## Structure des fichiers

```
addons/quincaillerie/
  models/
    decisions_proprietaire.py     + familles, listes de prix, taxes (modifié)
    product.py                    + champs restants du catalogue (modifié)
    stock_quant.py                + comptages de l'autre magasin masqués (modifié)
    sale_order.py                 + magasin, tarif, remise, plafond (modifié)
    account_move.py               magasin de la facture, droits (nouveau)
    account_payment.py            règlements par magasin (nouveau)
    res_partner.py                plafond, dette, droits (nouveau)
    res_company.py                + journaux « Règlements clients », tarifs (modifié)
    res_users.py                  + magasin par défaut (modifié)
    quinc_fin_de_journee.py       état de fin de journée (nouveau)
  security/quinc_groups.xml, quinc_rules.xml, ir.model.access.csv   (modifiés)
  views/vente_menus.xml           menus « Ventes du magasin »
  views/stock_quant_views.xml     + inventaire sur petit écran (modifié)
  report/quinc_bon_livraison.xml  bon de livraison à signer
  migrations/18.0.1.4.0/          magasin des devis, factures et paiements existants
  tests/test_catalogue_reserve.py, test_ventes_magasin.py, test_tarifs.py,
        test_credit.py, test_livraison_client.py, test_facture_reglement.py,
        test_fin_de_journee.py
addons/quincaillerie_scan/i18n/fr.po   messages restés en anglais
addons/quincaillerie_demo/            + clients professionnels, tarif, plafonds, un devis
docs/guide-clients-pro.md             mode d'emploi par rôle
docs/essai-clients-pro.md             résultats de l'essai de bout en bout
```

---

### Task 1: Fermer les reports de sécurité de l'étape 2

**Files:**
- Create: `tests/test_catalogue_reserve.py`
- Modify: `models/decisions_proprietaire.py`, `models/product.py`, `models/stock_quant.py`, `security/quinc_rules.xml`, `views/product_views.xml`, `README.md`

**Interfaces:**
- Consumes: `_decide_seul`, `CHAMPS_RESERVES` (`models/product.py`), la garde des unités (`models/decisions_proprietaire.py`).
- Produces: pour tout utilisateur hors propriétaire —
  - `product.category` : `route_ids`, `parent_id` refusés en écriture ;
  - `product.pricelist` et `product.pricelist.item` : création, écriture, suppression refusées ;
  - `product.template` / `product.product` : `taxes_id`, `supplier_taxes_id` refusés sur un article existant ;
  - `product.combo` / `product.combo.item` (prix supplémentaire) : écriture refusée ;
  - `procurement.group.run_scheduler` : refusé hors propriétaire (le travail planifié, lui, tourne) ;
  - `stock.quant` de l'autre magasin : `inventory_quantity`, `inventory_diff_quantity`, `user_id`, `inventory_date` lus vides (la quantité en stock reste lisible) ;
  - les champs réservés apparaissent **grisés** (`readonly`) sur la fiche article pour un non-propriétaire.

- [ ] **Step 1: Écrire les tests qui échouent** (`test_catalogue_reserve.py`)

```python
def test_famille_reservee(self):
    # responsable : écrire route_ids ou parent_id d'une famille → UserError
    # « Seul le propriétaire modifie … » ; le propriétaire le peut

def test_liste_de_prix_reservee(self):
    # responsable : create / write / unlink sur product.pricelist et
    # product.pricelist.item → refus ; lecture permise

def test_taxes_reservees(self):
    # responsable : taxes_id sur un article existant → refus ;
    # renvoyer la même valeur (enregistrement d'une fiche inchangée) → accepté

def test_supplement_de_menu_reserve(self):
    # responsable : extra_price d'une ligne de menu composé → refus

def test_calcul_des_reassorts_reserve(self):
    # vendeur, magasinier, responsable : run_scheduler → AccessError ;
    # le travail planifié (superutilisateur) passe

def test_comptage_de_l_autre_magasin_masque(self):
    # magasinier2 compte 5 ; magasinier1 et vendeur1 lisent le quant de MAG2 :
    # quantity lisible, inventory_quantity == 0, user_id vide ;
    # read_group et recherche sur ces champs ne révèlent rien non plus

def test_champs_reserves_grises(self):
    # get_view de la fiche article en responsable : list_price, uom_id,
    # uom_po_id, categ_id, taxes_id portent readonly ; en propriétaire non ;
    # à la création d'un article, le prix reste saisissable
```

- [ ] **Step 2: Lancer la suite**, attendu : échec des nouveaux tests.
- [ ] **Step 3: Étendre les gardes** dans `decisions_proprietaire.py` et `product.py`, sur le modèle des unités de mesure. La garde compare ancienne et nouvelle valeur : une fiche enregistrée sans changement n'est jamais refusée.
- [ ] **Step 4: Masquer les comptages de l'autre magasin** : surcharge de lecture dans `stock_quant.py` (champs remis à vide pour les quants hors des magasins de l'utilisateur), sans toucher à `quantity`.
- [ ] **Step 5: Griser les champs** par héritage de vue avec `readonly` conditionné au groupe.
- [ ] **Step 6: Mettre à jour le README** (« Sécurité : limites connues » : retirer les limites fermées).
- [ ] **Step 7: Lancer la suite**, attendu : `0 failed, 0 error(s)`.
- [ ] **Step 8: Valider**

```bash
git add -A && git commit -m "Réserve au propriétaire les familles, les tarifs et les taxes"
```

---

### Task 2: Inventaire sur téléphone et libellés

**Files:**
- Modify: `views/stock_quant_views.xml`, `models/stock_picking.py`, `tests/test_inventaire.py`, `tests/test_transfert.py`
- Create: `addons/quincaillerie_scan/i18n/fr.po`

**Interfaces:**
- Consumes: l'action « Inventaire » de l'étape 2 (liste regroupée par famille).
- Produces:
  - une vue **cartes** (kanban) de l'inventaire, première vue sur petit écran : nom complet de l'article sur deux lignes, quantité théorique, champ « Compté » et bouton de saisie visibles sans défilement horizontal ; aucune valeur présélectionnée à 0 ;
  - sur un bon de transfert entre magasins, le champ affiché comme contact montre **l'autre magasin** (champ calculé `quinc_autre_magasin`, lisible sur la liste, la carte et la fiche) ;
  - les messages de `stock_barcodes` listés dans le README de l'étape 2 comme restés en anglais sont traduits.

- [ ] **Step 1: Tests qui échouent**

```python
def test_inventaire_en_cartes(self):
    # l'action « Inventaire » propose kanban ; l'arch contient product_id,
    # quantity, inventory_quantity et un bouton de comptage ; sample="0"

def test_transfert_nomme_l_autre_magasin(self):
    # expédition MAG2 → MAG1 : quinc_autre_magasin == « Magasin 1 » ;
    # réception correspondante : « Magasin 2 » ; vide sur une livraison client

def test_messages_du_scan_en_francais(self):
    # (quincaillerie_scan) avec lang fr_FR, les messages « Product not
    # demanded » et « Quantities scanned are higher than necessary »
    # sortent traduits
```

- [ ] **Step 2: Lancer la suite**, attendu : échec.
- [ ] **Step 3: Écrire la vue cartes, le champ calculé et les traductions.**
- [ ] **Step 4: Essai dans un navigateur à 375 px** avec `magasinier1` : compter trois articles sans défilement horizontal ; noter ce qui a été vu dans le rapport de tâche (pas dans la documentation tant que la tâche 8 ne l'a pas rejoué).
- [ ] **Step 5: Lancer la suite**, attendu : `0 failed, 0 error(s)`.
- [ ] **Step 6: Valider**

```bash
git add -A && git commit -m "Rend l'inventaire utilisable sur téléphone et nomme l'autre magasin"
```

---

### Task 3: Devis et commandes par magasin

**Files:**
- Create: `tests/test_ventes_magasin.py`, `views/vente_menus.xml`, `migrations/18.0.1.4.0/post-migration.py`
- Modify: `models/sale_order.py`, `models/res_users.py`, `security/quinc_rules.xml`, `security/quinc_groups.xml`, `__manifest__.py` (version `18.0.1.4.0`)

**Interfaces:**
- Consumes: `res.users.quinc_warehouse_ids`, `res.users._quinc_domaine_magasins(champ)`, `MARQUE_FLUX_DEVIS`.
- Produces:
  - `res.users.quinc_magasin_defaut_id` (Many2one `stock.warehouse`, pris parmi `quinc_warehouse_ids`) ; `sale.order.warehouse_id` vaut ce magasin par défaut et ne peut être, hors propriétaire, qu'un des magasins de l'utilisateur ;
  - règles : `sale.order` et `sale.order.line` limités à `warehouse_id in quinc_warehouse_ids` pour vendeur, magasinier, responsable — lecture **et** écriture ; tout pour le propriétaire ;
  - dans son magasin, un vendeur voit et encaisse à la caisse les devis **de tous les vendeurs du magasin** (la règle standard « ses propres documents » est remplacée par celle du magasin) ;
  - le magasin d'une commande confirmée ne change plus (hors propriétaire) ;
  - menu « Ventes du magasin » : Devis, Commandes à livrer.

- [ ] **Step 1: Tests qui échouent** (`test_ventes_magasin.py`)

```python
def test_magasin_par_defaut(self):
    # vendeur1 crée un devis sans préciser : warehouse_id == MAG1

def test_devis_de_l_autre_magasin_invisible(self):
    # vendeur1 : search et read d'un devis de MAG2 → rien / AccessError ;
    # même chose pour ses lignes, pour le magasinier et le responsable

def test_devis_dans_l_autre_magasin_refuse(self):
    # vendeur1 : create avec warehouse_id MAG2, write, copy(default),
    # contexte default_warehouse_id, lot mêlant les deux magasins → refus

def test_client_et_dette_communs(self):
    # vendeur1 lit le client d'un devis de MAG2 et son champ credit

def test_vendeur_encaisse_le_devis_d_un_collegue(self):
    # devis de vendeur1b (même magasin) : vendeur1 le charge à la caisse et
    # l'encaisse ; stock et commande corrects

def test_magasin_fige_apres_confirmation(self):
    # responsable1 (deux magasins autorisés dans ce test) : changer
    # warehouse_id d'une commande confirmée → refus ; propriétaire : accepté

def test_flux_existants_intacts(self):
    # devis → caisse (étape 1), annulation de son propre devis, retour :
    # mêmes résultats qu'avant
```

- [ ] **Step 2: Lancer la suite**, attendu : échec.
- [ ] **Step 3: Écrire le champ, les règles et les contrôles Python** (création, écriture, duplication, valeurs par défaut).
- [ ] **Step 4: Migration** : renseigner `quinc_magasin_defaut_id` (premier magasin autorisé) pour les utilisateurs existants ; aucun devis existant ne doit devenir invisible à son magasin. Rejouer la mise à jour depuis la version de `main` et le noter dans le rapport.
- [ ] **Step 5: Menus.**
- [ ] **Step 6: Lancer la suite**, attendu : `0 failed, 0 error(s)`.
- [ ] **Step 7: Valider**

```bash
git add -A && git commit -m "Cloisonne les devis et les commandes par magasin"
```

---

### Task 4: Tarifs et remises

**Files:**
- Create: `tests/test_tarifs.py`
- Modify: `models/sale_order.py`, `models/pos_order_line.py`, `models/res_company.py`, `models/res_partner.py` (création), `views/vente_menus.xml`

**Interfaces:**
- Consumes: la réservation des listes de prix (tâche 1) ; `pos.config` de l'étape 1.
- Produces:
  - `res.company._quinc_setup_tarifs()` : crée, si absents, le tarif « Public » (prix de la fiche) et le tarif « Professionnel » (remise en pourcentage sur le prix de vente, **jamais calculé sur le coût**), et active les listes de prix ; appelée à l'installation ;
  - personne, pas même le propriétaire, ne crée de règle de tarif basée sur le coût (`base = "standard_price"`) : refus clair. Un prix calculé sur le coût le révélerait à tous ceux qui lisent un devis ;
  - `res.partner.property_product_pricelist` : modifié par responsable et propriétaire, lu par le vendeur ;
  - sur un devis : le **vendeur** ne change ni `price_unit`, ni `discount`, ni `pricelist_id` (le prix vient du tarif du client) ; le **responsable** accorde une remise jusqu'à `res.company.quinc_remise_max_responsable` (pourcentage, 10 par défaut, réglable par le propriétaire) ; au-delà, propriétaire seulement ;
  - à la caisse : mêmes plafonds de remise ; le contrôle des prix est réservé au responsable (`restrict_price_control`), et la remise est revérifiée côté serveur à la validation de la commande.

- [ ] **Step 1: Tests qui échouent** (`test_tarifs.py`)

```python
def test_prix_du_tarif_du_client(self):
    # client au tarif « Professionnel » (-5 %) : article à 10 000 Ar → ligne à
    # 9 500 Ar ; client sans tarif particulier → 10 000 Ar

def test_vendeur_ne_change_ni_prix_ni_remise(self):
    # vendeur : write price_unit / discount / pricelist_id, à la création de
    # la ligne, par contexte default_discount → refus ; quantité : accepté

def test_remise_du_responsable_plafonnee(self):
    # responsable : discount 10 → accepté ; 11 → refus avec le plafond dans le
    # message ; propriétaire : 30 → accepté

def test_remise_a_la_caisse_verifiee_par_le_serveur(self):
    # commande de caisse envoyée par un vendeur avec discount 20 sur une ligne
    # → refusée à la validation ; par un responsable avec 10 → acceptée

def test_tarif_sur_le_cout_refuse(self):
    # propriétaire : règle base="standard_price" sur un tarif → UserError
    # « Un tarif ne se calcule pas sur le coût »

def test_cout_jamais_lisible_par_le_devis(self):
    # vendeur, responsable : aucun champ de sale.order(.line) lisible ne vaut
    # le coût ni une marge (purchase_price, margin absents ou refusés)
```

- [ ] **Step 2: Lancer la suite**, attendu : échec.
- [ ] **Step 3: Écrire `_quinc_setup_tarifs`, les contrôles de prix et de remise** (devis et caisse).
- [ ] **Step 4: Lancer la suite**, attendu : `0 failed, 0 error(s)`.
- [ ] **Step 5: Valider**

```bash
git add -A && git commit -m "Applique le tarif du client et plafonne les remises par rôle"
```

---

### Task 5: Plafond de crédit

**Files:**
- Create: `tests/test_credit.py`
- Modify: `models/res_partner.py`, `models/sale_order.py`, `models/res_company.py`, `models/pos_config.py`, `views/vente_menus.xml`

**Interfaces:**
- Consumes: champs natifs d'Odoo 18 — `res.partner.credit_limit`, `use_partner_credit_limit`, `credit` (dû facturé), `credit_to_invoice` (commandes confirmées non facturées) ; réglage société `account_use_credit_limit`.
- Produces:
  - `res.company._quinc_setup_credit()` : active le plafond de crédit ; plafond par défaut **0** (aucun crédit tant que le propriétaire n'en accorde pas) ;
  - `res.partner.credit_limit` et `use_partner_credit_limit` : écrits par le **propriétaire seulement**, lus par tous les rôles ; `res.partner.quinc_dette` (calculé, lisible par tous, **toutes boutiques confondues** par un `sudo()` privé) = `credit + credit_to_invoice` ;
  - `sale.order.quinc_depasse_plafond` (calculé) ; `sale.order.action_confirm()` : si la dette + le montant du devis dépasse le plafond, refus pour le vendeur avec le message « Plafond de crédit dépassé : à faire valider par le responsable » ;
  - seule exception : la confirmation déclenchée par l'**encaissement du devis à la caisse** (`pos_sale` appelle `action_confirm` quand la vente est payée) — elle est payée comptant, donc sans crédit. L'exception est reconnue par un marqueur d'identité (`Marque`) posé autour de cet appel, jamais par une clé de contexte qu'un client pourrait envoyer ;
  - `sale.order.action_quinc_valider_credit()` : réservé au responsable (de ce magasin) et au propriétaire ; enregistre `quinc_credit_valide_par` et `quinc_credit_valide_le`, puis confirme ; la validation tombe si le montant du devis augmente ensuite ;
  - la caisse ne propose aucun moyen de paiement « compte client » : contrainte sur `pos.payment.method` (pas de méthode de type « pay later » sur une caisse du projet).

- [ ] **Step 1: Tests qui échouent** (`test_credit.py`)

```python
def test_sous_le_plafond(self):
    # plafond 1 000 000, dette 0, devis 300 000 : le vendeur confirme

def test_blocage_au_depassement(self):
    # dette 800 000 (facture ouverte), devis 300 000 : action_confirm en
    # vendeur → UserError ; la commande reste en devis

def test_validation_par_le_responsable(self):
    # action_quinc_valider_credit en responsable1 → commande confirmée,
    # quinc_credit_valide_par == responsable1 ; en vendeur → AccessError ;
    # en responsable2 (autre magasin) → refus

def test_dette_commune_aux_deux_magasins(self):
    # commande confirmée non facturée de 800 000 dans MAG2 : le devis de
    # 300 000 dans MAG1 est bloqué, bien que vendeur1 ne voie pas la
    # commande de MAG2

def test_plafond_reserve_au_proprietaire(self):
    # responsable : write credit_limit, par création du client, par contexte
    # default_credit_limit → refus ou sans effet ; propriétaire : accepté

def test_validation_perdue_si_le_devis_grossit(self):
    # devis validé puis ligne ajoutée avant confirmation → à revalider

def test_aucun_credit_a_la_caisse(self):
    # créer ou rattacher à une caisse une méthode de paiement « compte
    # client » → ValidationError ; les caisses des deux magasins n'en ont pas

def test_sans_plafond_pas_de_credit(self):
    # client au plafond 0 : confirmer un devis en vendeur → refus ; il faut
    # la validation du responsable

def test_devis_encaisse_a_la_caisse_sans_blocage(self):
    # client au plafond 0 : le devis chargé à la caisse et payé en espèces est
    # confirmé sans validation ; un vendeur qui envoie lui-même la clé de
    # contexte ou appelle action_confirm directement reste bloqué
```

- [ ] **Step 2: Lancer la suite**, attendu : échec.
- [ ] **Step 3: Écrire le calcul, le blocage, la validation et la contrainte de caisse.** Le contrôle se fait dans `action_confirm` (toutes les voies de confirmation y passent : bouton, paiement en ligne désactivé, RPC) et ne peut être évité par un contexte.
- [ ] **Step 4: Bouton « Valider le crédit »** sur le devis (visible du responsable quand `quinc_depasse_plafond`), dette et plafond affichés sur le devis et la fiche client.
- [ ] **Step 5: Lancer la suite**, attendu : `0 failed, 0 error(s)`.
- [ ] **Step 6: Valider**

```bash
git add -A && git commit -m "Bloque les commandes au-delà du plafond de crédit"
```

---

### Task 6: Préparation et livraison

**Files:**
- Create: `tests/test_livraison_client.py`, `report/quinc_bon_livraison.xml`
- Modify: `models/stock_picking.py`, `views/stock_menus.xml`, `addons/quincaillerie_scan/tests/test_scan.py`

**Interfaces:**
- Consumes: livraisons créées par la commande (`sale_stock`) ; liste « Expéditions à faire » et scan de l'étape 2 ; règles de duplication et d'écriture directe de l'étape 2.
- Produces:
  - la livraison d'une commande part **du magasin de la commande** ; le magasinier de ce magasin la prépare (au scan si `quincaillerie_scan` est installé) ; livraison partielle avec reliquat ;
  - `quincaillerie.action_report_bon_livraison` : PDF « Bon de livraison » — magasin, client, articles, quantités livrées et restant à livrer, **sans aucun prix**, cadre « Reçu par (nom, date, signature) » ;
  - `stock.picking.quinc_recu_par` (texte) et `quinc_recu_le` (date), saisis par le magasinier à la remise ;
  - politique de facturation des articles stockés : **quantités livrées** (`invoice_policy = "delivery"`) posée par défaut sur les familles du projet par `_quinc_setup_valorisation` ou une méthode voisine, et sur les articles existants par migration.

- [ ] **Step 1: Tests qui échouent** (`test_livraison_client.py`)

```python
def test_livraison_depuis_le_magasin_de_la_commande(self):
    # commande MAG1 : une livraison MAG1/OUT ; magasinier2 ne la voit pas

def test_livraison_partielle(self):
    # 10 commandés, magasinier1 en livre 6 avec reliquat : stock -6,
    # qty_delivered == 6, un reliquat de 4 en attente

def test_reliquat_livre_ensuite(self):
    # le reliquat de 4 est livré : qty_delivered == 10

def test_bon_de_livraison_sans_prix(self):
    # rendu HTML du rapport en magasinier : articles, 6 livrés, 4 restants,
    # cadre de signature ; ni prix de vente, ni coût, ni total

def test_recu_par(self):
    # magasinier1 écrit quinc_recu_par sur sa livraison validée → accepté ;
    # sur celle de l'autre magasin → refus

def test_facturation_sur_le_livre(self):
    # familles du projet : invoice_policy == "delivery"

# quincaillerie_scan/tests/test_scan.py
def test_preparation_au_scan(self):
    # magasinier1 prépare une livraison client de trois lignes en lisant les
    # codes : quantités lues, validation, reliquat proposé si incomplet
```

- [ ] **Step 2: Lancer la suite**, attendu : échec.
- [ ] **Step 3: Écrire le rapport, les deux champs (ajoutés à la liste des champs qu'un non-propriétaire peut écrire) et la politique de facturation.**
- [ ] **Step 4: Lancer la suite**, attendu : `0 failed, 0 error(s)`.
- [ ] **Step 5: Valider**

```bash
git add -A && git commit -m "Ajoute le bon de livraison et la facturation sur les quantités livrées"
```

---

### Task 7: Factures, règlements et fin de journée

**Files:**
- Create: `models/account_move.py`, `models/account_payment.py`, `models/quinc_fin_de_journee.py`, `tests/test_facture_reglement.py`, `tests/test_fin_de_journee.py`
- Modify: `models/res_company.py`, `models/sale_order.py`, `security/quinc_groups.xml`, `security/quinc_rules.xml`, `security/ir.model.access.csv`, `views/vente_menus.xml`, `migrations/18.0.1.4.0/post-migration.py`

**Interfaces:**
- Consumes: `sale.order._create_invoices()`, `account.payment.register` (assistant de paiement standard), journaux de l'étape 1 (`_quinc_setup_journals`), rapport de caisse de l'étape 1 (`report_pos_order.py`).
- Produces:
  - `res.company._quinc_setup_reglements()` : un journal de trésorerie « Règlements clients – Magasin 1 » et « … Magasin 2 », chacun portant `quinc_warehouse_id` ;
  - `account.move.quinc_warehouse_id` (repris de la commande ou de la session de caisse) et `account.payment.quinc_warehouse_id` (repris du journal), stockés, indexés ;
  - règles **globales par groupe** : factures clients, lignes et paiements limités aux magasins de l'utilisateur pour vendeur et responsable — ce qui ferme aussi la limite connue de l'étape 1 sur les factures et lignes de caisse de l'autre magasin ; le propriétaire voit tout ;
  - droits : le **responsable** crée la facture d'une commande livrée de son magasin, enregistre un paiement **dans le journal de règlements de son magasin seulement**, et lit les factures clients de son magasin ; il n'a accès ni aux écritures diverses, ni aux factures fournisseurs, ni aux autres journaux, ni à la configuration comptable ; le **vendeur** lit les factures de son magasin (pour répondre à un client) sans rien créer ;
  - action « Crédits en cours » : factures clients ouvertes des magasins de l'utilisateur, regroupées par client, avec le reste dû et l'ancienneté (0-30, 31-60, 61-90, > 90 jours) ; le propriétaire a les deux magasins ;
  - `quinc.fin.de.journee` (modèle transitoire) : pour un magasin et un jour — ventes de caisse par moyen de paiement, écarts de clôture, règlements clients encaissés, total à trouver (caisse + règlements), nouveaux crédits accordés ; responsable pour son magasin, propriétaire pour les deux.

- [ ] **Step 1: Tests qui échouent**

```python
# test_facture_reglement.py
def test_facture_de_ce_qui_est_livre(self):
    # 10 commandés, 6 livrés : responsable1 crée la facture → 6 unités ;
    # après la livraison des 4 restants, une seconde facture de 4

def test_magasin_de_la_facture(self):
    # facture.quinc_warehouse_id == MAG1 ; vendeur2 et responsable2 ne la
    # voient pas ; vendeur1 la lit sans pouvoir la modifier ni en créer

def test_reglement_en_plusieurs_fois(self):
    # facture de 300 000 : responsable1 enregistre 100 000 puis 100 000 dans
    # « Règlements clients – Magasin 1 » → amount_residual == 100 000,
    # payment_state == "partial", dette du client == 100 000

def test_reglement_dans_un_autre_journal_refuse(self):
    # responsable1 : journal de MAG2, journal de banque, journal de caisse du
    # comptoir, par valeur par défaut de l'assistant → refus

def test_responsable_sans_autre_acces_comptable(self):
    # responsable1 : créer une écriture diverse, lire une facture fournisseur,
    # modifier un journal, remettre une facture en brouillon, annuler un
    # paiement d'un autre jour → AccessError / UserError

def test_factures_de_caisse_de_l_autre_magasin_invisibles(self):
    # facture née d'une vente de caisse de MAG2 : invisible de vendeur1 et
    # responsable1 (limite connue de l'étape 1, désormais fermée)

def test_credits_en_cours(self):
    # facture échue depuis 45 jours : apparaît dans la tranche 31-60 du
    # magasin 1, pas dans celle du magasin 2

# test_fin_de_journee.py
def test_total_a_trouver(self):
    # session de caisse MAG1 : 50 000 espèces, 20 000 MVola ; règlement client
    # de 100 000 → caisse 70 000, règlements 100 000, total 170 000

def test_fin_de_journee_par_magasin(self):
    # responsable1 ne peut pas demander l'état de MAG2 ; le propriétaire si
```

- [ ] **Step 2: Lancer la suite**, attendu : échec.
- [ ] **Step 3: Journaux, champs « magasin » et migration** (factures et paiements existants rattachés à leur magasin ; rien ne devient invisible à son magasin).
- [ ] **Step 4: Groupe et règles du responsable.** Lui donner le droit de facturation le plus étroit qui suffise (`account.group_account_invoice`), puis **refermer** tout ce que ce groupe ouvre de trop, test à l'appui pour chaque modèle comptable accessible (`account.move`, `account.move.line`, `account.payment`, `account.journal`, `account.account`, `account.tax`, `account.bank.statement*`, `account.partial.reconcile`). Si refermer demande plus d'une poignée de gardes, passer par des méthodes privées en `sudo()` appelées par deux boutons (« Créer la facture », « Enregistrer un règlement ») sans donner le groupe, et le dire dans le rapport.
- [ ] **Step 5: « Crédits en cours » et état de fin de journée.**
- [ ] **Step 6: Lancer la suite**, attendu : `0 failed, 0 error(s)`.
- [ ] **Step 7: Valider**

```bash
git add -A && git commit -m "Ajoute les factures, les règlements par magasin et la fin de journée"
```

---

### Task 8: Démonstration, essai de bout en bout et guide

**Files:**
- Modify: `addons/quincaillerie_demo/` (données et crochet), `addons/quincaillerie_demo/tests/test_demo.py`, `README.md`, `docs/questions-proprietaire.md`
- Create: `docs/guide-clients-pro.md`, `docs/essai-clients-pro.md`

**Interfaces:**
- Consumes: tout ce qui précède ; comptes de démonstration `vendeur1/2`, `magasinier1/2`, `responsable1`, `patron`.
- Produces:
  - démonstration : compte `responsable2` ; quatre clients professionnels fictifs (deux au tarif « Professionnel ») avec plafonds, dont un proche de son plafond ; un devis prêt à confirmer dans MAG1 ; une commande livrée en partie et facturée, avec un premier versement ; créés par le crochet au nom du propriétaire ou du responsable, dans la langue de l'utilisateur ;
  - `docs/guide-clients-pro.md` : mode d'emploi par rôle (vendeur, magasinier, responsable, propriétaire), avec ce que chacun ne peut pas faire et vers qui se tourner ; la règle « pas de crédit pendant une coupure » ;
  - `docs/essai-clients-pro.md` : uniquement ce qui a été fait et vu, rôle par rôle ; le reste sous « Non essayé » ;
  - questions au propriétaire ajoutées : montant des plafonds et qui les décide ; plafond de remise du responsable (10 % proposé) ; écart de prix entre tarif public et professionnel ; qui encaisse les dettes ; délai de paiement accordé ; livraison payante ou non.

- [ ] **Step 1: Tests de la démonstration** (`test_demo.py`) : clients, plafonds, tarif, devis, commande partiellement livrée et facturée présents ; aucun nom, téléphone ou adresse réels (`@example.com` seulement).
- [ ] **Step 2: Écrire les données et le crochet.**
- [ ] **Step 3: Mettre la démonstration à niveau** : mettre à jour la base `quinc` ou la recréer si la mise à jour ne suffit pas (le crochet ne rejoue pas à la mise à jour), et le dire ; laisser la démonstration en marche sur http://localhost:8069. Ne jamais supprimer de volume.
- [ ] **Step 4: Essai dans un navigateur à 375 px**, pour de vrai, avec les comptes de démonstration :
  1. `vendeur1` : devis pour un client professionnel, prix du tarif, confirmation refusée au-delà du plafond ;
  2. `responsable1` : validation du crédit ;
  3. `magasinier1` : préparation, livraison partielle, bon de livraison ;
  4. `responsable1` : facture, deux versements, « Crédits en cours », fin de journée ;
  5. `vendeur2` : ne voit rien de tout cela, mais voit la dette du client ;
  6. `patron` : les deux magasins, plafond d'un client ;
  7. `magasinier1` : inventaire en cartes (tâche 2).
- [ ] **Step 5: Écrire le guide et le compte rendu d'essai** ; chaque affirmation du guide sur « qui peut faire quoi » est vérifiée dans le code ou jouée.
- [ ] **Step 6: Lancer la suite**, attendu : `0 failed, 0 error(s)`.
- [ ] **Step 7: Valider**

```bash
git add -A && git commit -m "Complète la démonstration et documente les clients professionnels"
```

---

## Après la dernière tâche

- Relecture de l'ensemble de la branche, puis une seule vague de corrections.
- Pousser la branche `etape-3-clients-professionnels` et ouvrir une pull request vers `main` ; les tests GitHub doivent passer. La fusion est décidée par le développeur ; si elle est demandée, elle se fait **localement avec l'identité masquée du dépôt**, puis par un envoi de `main` (une fusion faite par GitHub signe avec l'adresse du compte).
- Hors de cette étape, par choix (étape 4) : plan comptable malgache et taxes, rapports comptables (grand livre, balance, balance âgée complète), rôle Comptable, paiement des factures fournisseurs, modèles d'import et premier inventaire, serveur en ligne et HTTPS, sauvegardes, dates modifiables sur un bon validé, affichage des décimales.
- Encore ouvert après cette étape, à noter dans le README : essai sur un vrai téléphone, douchette, lecture par caméra.
