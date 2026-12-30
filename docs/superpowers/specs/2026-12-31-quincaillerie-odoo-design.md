# Gestion de deux quincailleries sous Odoo — document de conception

Date : 31 décembre 2026
Statut : en attente d'approbation

Légende : **[Décidé]** = choisi par le développeur pendant l'échange.
**[Proposition]** = choix de l'auteur du document, à corriger librement.
**[À valider propriétaire]** = hypothèse à confirmer avec le propriétaire des magasins.

---

## 1. Intention

Un propriétaire possède deux quincailleries à Talatamaty (Antananarivo,
Madagascar). Elles existent déjà et fonctionnent très probablement au cahier.
Le développeur (interlocuteur de ce projet) doit leur fournir un système de
gestion complet, utilisable par les vendeurs sur téléphone ou tablette.

Pourquoi : remplacer le cahier par un outil qui dit au propriétaire, chaque
jour et pour chaque magasin, ce qui a été vendu, ce qu'il y a en caisse, ce
qu'il reste en stock et ce que les clients lui doivent.

Le développeur ne connaît pas le métier et n'a pas encore pu interroger le
propriétaire. Le système est donc construit sur des hypothèses raisonnables,
toutes marquées, et doit pouvoir être ajusté par simple configuration une
fois les réponses obtenues.

## 2. Le métier en bref

- Des milliers d'articles : visserie, outillage, plomberie, électricité,
  peinture, ciment, fer, tôles.
- Unités multiples : acheté au rouleau, au carton ou à la tonne ; revendu
  au mètre, à la pièce, au kilo, au sac.
- Deux types de clients : le particulier qui paie comptant ; le
  professionnel (artisan, entreprise) qui demande un devis, achète à crédit
  et règle plus tard.
- Le stock est le point faible : ruptures, pertes, erreurs de comptage.
- Les matériaux lourds sont livrés sur chantier, parfois en plusieurs fois.
- Circuit : achat fournisseur → réception → vente → livraison →
  encaissement → comptabilité.

## 3. Buts, hors périmètre, échecs à éviter

### Buts
1. Vendre au comptoir depuis un téléphone ou une tablette, en scannant ou
   en cherchant l'article, y compris pendant une coupure de connexion.
2. Suivre le stock de chaque magasin, avec transferts entre les deux et
   inventaires.
3. Gérer les clients, dont le crédit des professionnels (plafond, reste dû).
4. Gérer devis, commandes et livraisons, y compris partielles.
5. Gérer les achats et les réceptions fournisseurs.
6. Tenir la caisse de chaque magasin : ouverture, clôture, écart.
7. Tenir une comptabilité conforme au PCG 2005 malgache.
8. Donner au propriétaire une vue d'ensemble des deux magasins.
9. Code et configuration versionnés sur GitHub, installation reproductible.

### Hors périmètre (pour cette version)
- Application mobile sur mesure (Android natif ou autre).
- Liaison automatique avec les opérateurs de mobile money.
- Site de vente en ligne.
- Paie et ressources humaines.
- Déclarations fiscales automatisées.

### Échecs à éviter
- Un outil plus lent que le cahier pour une vente simple.
- Une caisse qui s'arrête quand la connexion tombe.
- Une configuration faite à la main, impossible à refaire à l'identique.
- Des hypothèses métier codées en dur, impossibles à changer après la
  rencontre avec le propriétaire.

## 4. Contraintes

- **Lieu** : Talatamaty, Antananarivo. Monnaie Ariary (MGA), sans décimales.
  Interface en français.
- **Connexion** : données mobiles uniquement, pas d'internet fixe. Coupures
  de courant à prévoir.
- **Budget** : pas d'abonnement logiciel par utilisateur.
- **Données de départ** : aucune. Catalogue, clients et stock sont à créer.
- **Accès au propriétaire** : possible, mais pas immédiatement.
- **Poste de développement** : Windows 11.

## 5. Approches étudiées

| | Approche | Avantages | Inconvénients |
|---|---|---|---|
| 1 | Odoo standard utilisé dans le navigateur du mobile + module maison léger | Rapide, peu de code, caisse hors connexion fournie | Ergonomie d'Odoo, non taillée sur mesure |
| 2 | Odoo en arrière-plan + application mobile sur mesure | Ergonomie idéale | Plusieurs mois de plus, deux logiciels, hors connexion à réécrire |
| 3 | Tout sur mesure sans Odoo | Liberté totale | Refaire stock et comptabilité ; contraire à la demande |

**[Décidé] Approche 1.** Raison : les habitudes réelles des vendeurs sont
inconnues ; une application sur mesure serait conçue à l'aveugle. L'approche
1 met vite un système réel entre les mains du propriétaire. L'approche 2
reste possible plus tard sans rien perdre.

Édition d'Odoo : **[Décidé] Community (gratuite)**, complétée par des
modules de l'OCA (Odoo Community Association). Enterprise a été écartée à
cause de la licence mensuelle par utilisateur.

## 6. Architecture

### 6.1 Vue d'ensemble

```
 Téléphones / tablettes des vendeurs (navigateur, données mobiles)
 Poste du propriétaire (navigateur)
                │  HTTPS
                ▼
 Serveur cloud (un seul)
   ├─ proxy HTTPS
   ├─ Odoo Community
   │    ├─ modules standard
   │    ├─ modules OCA
   │    └─ module maison « quincaillerie »
   ├─ PostgreSQL
   └─ sauvegardes quotidiennes vers un stockage externe
```

- **[Proposition] Un seul Odoo, une seule base, pour les deux magasins.**
  Un seul propriétaire : il doit tout voir au même endroit.
- **[Proposition] Serveur dans le cloud** (petit serveur Linux loué). Un
  serveur placé dans un magasin serait injoignable depuis l'autre sans
  internet fixe et s'arrêterait aux coupures de courant.
- **[Proposition] Tout tourne dans Docker**, à l'identique sur le poste de
  développement Windows et sur le serveur.

### 6.2 Version d'Odoo

**[Proposition] Odoo 19.0**, sous réserve d'une vérification en tout début
de réalisation : chaque module OCA retenu (§ 7.2) doit exister en 19.0.
Si un module indispensable manque, repli sur **18.0**.
Raison : 19.0 est corrigée jusqu'en septembre 2028, 18.0 seulement
jusqu'en septembre 2027 ; 20.0 vient de sortir et les modules OCA n'y
sont pas encore assez nombreux. À la date de rédaction, la disponibilité
des modules OCA est confirmée en 18.0 et non confirmée en 19.0.

### 6.3 Une société ou deux

**[À valider propriétaire]** Les deux magasins sont-ils une seule entreprise
légale ou deux (deux numéros fiscaux NIF/STAT) ?

**[Proposition] Hypothèse de départ : une seule société, deux magasins.**
Concrètement : une société, deux entrepôts, deux points de vente, deux
journaux de caisse, un axe analytique par magasin pour comparer leurs
résultats.

**[Proposition] Seule la variante « une société » est construite et
testée.** La variante « deux sociétés » n'est pas construite d'avance :
elle doublerait le travail de configuration et de test à chaque étape.

Si la réponse est « deux entreprises » : passer à deux sociétés dans la
même base (catalogue et clients partagés). Ce n'est pas un simple
paramètre : il faut un plan comptable, des journaux et des taxes par
société, le crédit client se calcule par société, et les transferts entre
magasins deviennent des ventes et achats entre sociétés. C'est une
reprise partielle des étapes 1 à 3. Pour limiter ce risque, cette question
est la première à poser au propriétaire, si possible avant la fin de
l'étape 1, et le module maison ne doit rien coder qui suppose qu'il
n'existera jamais qu'une seule société.

## 7. Composants

### 7.1 Modules standard d'Odoo
Point de vente, Ventes, Stock, Achats, Facturation/Comptabilité de base,
Contacts.

### 7.2 Modules OCA (liste indicative, à confirmer pour la version retenue)
- Rapports comptables : grand livre, balance, balance âgée
  (`account_financial_report`), bilan et compte de résultat (`mis_builder`
  ou équivalent).
- Crédit client : plafond et blocage (`account_financial_risk`,
  `sale_financial_risk`).
- Scan pour le stock : réceptions, préparations, inventaires
  (`stock_barcodes`).
- Extensions de caisse au besoin (dépôt `OCA/pos`).

Le choix exact des modules est laissé au réalisateur, à condition de
couvrir ces fonctions. Tout module tiers hors OCA doit être lu et jugé
avant adoption.

### 7.3 Module maison `quincaillerie`
Contient uniquement ce qui est propre au projet :
- Configuration des deux magasins (entrepôts, points de vente, journaux).
- Unités de mesure et conversions courantes (m, kg, pièce, sac, rouleau,
  carton, barre, tonne).
- Catégories d'articles de quincaillerie.
- Moyens de paiement à la caisse : espèces, MVola, Orange Money, Airtel
  Money, chèque. Le mobile money est saisi à la main avec la référence de
  la transaction. La vente à crédit ne passe pas par la caisse (§ 10.2).
- Étiquettes code-barres maison pour les articles sans code fabricant.
- Rôles et droits d'accès (§ 9).
- Plan comptable malgache s'il n'est pas repris d'un module existant
  (§ 7.4).
- Données de démonstration (§ 11).

### 7.4 Comptabilité malgache
Odoo ne fournit pas de plan comptable malgache officiel. Un module tiers
existe sur la boutique d'applications Odoo (`softeam_l10n_mg`, PCG 2005,
468 comptes, TVA, annoncé pour les versions 16 à 20).

**[Proposition]** Évaluer ce module (licence, qualité, compatibilité
Community). S'il convient, l'utiliser ; sinon créer le plan comptable
PCG 2005 et la TVA à 20 % dans le module maison.
**[À valider propriétaire]** Le plan comptable, le régime fiscal réel du
commerce (assujetti à la TVA ou non, impôt synthétique) et les rapports
attendus doivent être validés par son comptable. Tant que ce n'est pas
fait, la comptabilité est livrée comme « à valider », pas comme conforme.

## 8. Dépôt GitHub et installation reproductible

**[Proposition]** Un dépôt privé, structuré ainsi :

```
/addons/quincaillerie/     module maison
/oca/                      modules OCA, versions épinglées
/docker/                   image Odoo, docker-compose dev et production
/scripts/                  création de base, sauvegarde, restauration
/docs/                     ce document, guide d'installation,
                           guide utilisateur, questions au propriétaire
```

Règles :
- **Aucune configuration faite uniquement à la main dans l'interface.**
  Tout réglage est porté par le module maison ou par un script, pour
  qu'une commande reconstruise une base complète et identique.
- Mots de passe et secrets hors du dépôt.
- Le nom du dépôt et le compte GitHub sont à indiquer par le développeur
  au moment de la création.

## 9. Utilisateurs et droits

**[Proposition] [À valider propriétaire]**

| Rôle | Voit | Peut faire |
|---|---|---|
| Vendeur | Son magasin | Caisse, devis, consulter le stock |
| Magasinier | Son magasin | Réceptions, préparations, inventaires, transferts |
| Responsable de magasin | Son magasin | Tout ce qui précède, clôture de caisse, remises, validation du crédit |
| Propriétaire | Les deux magasins | Tout, rapports, prix, comptabilité |
| Comptable | Les deux magasins | Comptabilité uniquement |

Les prix d'achat et les marges ne sont visibles que du propriétaire et du
comptable.

**[Proposition] Sens exact de « son magasin »**
- Cloisonnement réel (règles d'accès, pas de simples filtres) sur les
  opérations : caisse, sessions, commandes, préparations, réceptions et
  inventaires de l'autre magasin ne sont ni visibles ni modifiables.
- Le stock de l'autre magasin reste consultable en lecture, pour pouvoir
  dire à un client que l'article est disponible là-bas.
- Clients, tarifs, catalogue et solde de crédit sont communs aux deux
  magasins : un client a un seul plafond et une seule dette.
- Ce cloisonnement est conçu dès l'étape 1.

## 10. Parcours principaux

### 10.1 Vente comptant
1. Le vendeur ouvre la session de caisse de son magasin (fonds de caisse).
2. Il scanne l'article ou le cherche par nom.
3. Il saisit la quantité dans l'unité de vente (3,5 m, 2 kg).
4. Il choisit le moyen de paiement et encaisse.
5. Ticket imprimé ou envoyé. Le stock du magasin baisse.

```
┌──────────────────────────┐
│ Caisse – Magasin 1       │
│ [ Scanner ]  [ Chercher ]│
├──────────────────────────┤
│ Câble 2,5mm²  3,5 m      │
│ Pointes 70mm  2 kg       │
│ Marteau       1 u        │
├──────────────────────────┤
│ TOTAL           ……  Ar   │
│ [ Client ]   [ Payer ]   │
└──────────────────────────┘
```

Si la connexion tombe : les ventes continuent et sont envoyées au retour
de la connexion. Une session doit avoir été ouverte en ligne auparavant.

### 10.2 Client professionnel et livraison
1. Devis au nom du client, avec son tarif.
2. Validation : le devis devient commande. Si le plafond de crédit est
   dépassé, la commande est bloquée jusqu'à validation par un responsable.
3. Le magasinier prépare en scannant. Livraison partielle possible ; le
   reste demeure à livrer.
4. Bon de livraison signé par le client.
5. Facture. Le reste dû apparaît dans la balance âgée.
6. Encaissement des règlements, en une ou plusieurs fois.

**[Proposition] [À valider propriétaire] Règles du crédit**
- Toute vente à crédit passe par ce parcours (devis → commande →
  facture), jamais par la caisse. Elle demande une connexion : pas de
  vente à crédit pendant une coupure. Raison : le plafond ne peut pas être
  contrôlé hors connexion, et la caisse d'Odoo Community ne sait pas le
  faire sans développement.
- Les règlements de dettes sont enregistrés sur la facture par le
  responsable de magasin (ou le propriétaire), dans un journal propre au
  magasin (« Règlements clients – Magasin X »), distinct de la caisse du
  comptoir. Le responsable reçoit pour cela le droit d'enregistrer des
  paiements, sans accès au reste de la comptabilité.
- Le rapport de fin de journée additionne la caisse du comptoir et ce
  journal, pour que l'argent compté corresponde.

### 10.3 Achat et réception
Commande fournisseur → réception en scannant → contrôle des quantités →
facture fournisseur → paiement. Le prix de revient est mis à jour.

### 10.4 Stock
- Transfert entre magasins : expédition par l'un, réception par l'autre.
- Inventaire : comptage par scan, par rayon ou catégorie ; écarts
  validés par le responsable.
- Alerte de réapprovisionnement sous un seuil minimum par article et par
  magasin.

### 10.5 Fin de journée
Le responsable compte la caisse, saisit le montant, l'écart est enregistré
et la session clôturée. Le propriétaire consulte par magasin : ventes,
encaissements par moyen de paiement, écarts, ruptures, crédits en cours.

## 11. Scan et matériel

- **[Proposition] Mode de scan de référence : douchette Bluetooth** reliée
  au téléphone ou à la tablette. Elle se comporte comme un clavier et
  fonctionne avec la caisse d'Odoo sans module supplémentaire.
- **Scan par la caméra du téléphone** : souhaité, mais non garanti dans la
  caisse d'Odoo Community. À vérifier en réalisation ; si un module fiable
  existe ou si l'ajout est simple, l'activer. Sinon, la douchette reste la
  solution.
- **Étiquettes** : les articles sans code-barres fabricant reçoivent un
  code interne et une étiquette imprimée. Les articles en vrac (vis au
  kilo, fer) sont étiquetés sur le rayon ou sur une planche de codes au
  comptoir.
- **Impression** des tickets et des étiquettes : **[À valider
  propriétaire]** selon le matériel disponible. Par défaut : tickets et
  étiquettes en PDF, imprimables sur toute imprimante ; imprimante
  thermique Bluetooth en option.
- **Installation sur le téléphone** : raccourci sur l'écran d'accueil
  ouvrant Odoo en plein écran.

## 12. Données

- **Démonstration** : le module maison fournit un jeu d'essai réaliste
  (environ 150 à 300 articles typiques de quincaillerie avec unités et
  prix fictifs, quelques clients et fournisseurs) pour présenter le
  système au propriétaire. Il n'est jamais chargé en production.
- **Mise en service** : modèles de fichiers d'import (articles, clients,
  fournisseurs, stock initial) et procédure de premier inventaire. La
  saisie du catalogue réel et le comptage sont un travail des magasins,
  hors du code.

## 13. Exploitation

- HTTPS obligatoire. Un compte nominatif par personne.
- Sauvegarde quotidienne automatique de la base et des fichiers vers un
  stockage externe au serveur ; restauration testée au moins une fois
  avant la mise en service.
- Pages allégées autant que possible pour les données mobiles (pas
  d'images lourdes dans le catalogue de la caisse).
- Fournisseur d'hébergement, taille du serveur et nom de domaine : au
  choix du réalisateur, avec accord du développeur sur le coût.

## 14. Vérification

- Tests automatisés du module maison : installation sur base vide,
  présence des deux magasins, conversions d'unités, blocage au dépassement
  du plafond de crédit, cloisonnement des droits entre magasins.
- Scénarios de bout en bout joués sur la base de démonstration : les
  parcours 10.1 à 10.5, dont une vente pendant une coupure simulée.
- Essai réel sur un téléphone Android en données mobiles.

## 15. Ordre de réalisation

**[Proposition]** Quatre étapes, chacune livrant un système utilisable :

1. **Socle** : dépôt GitHub, Docker, Odoo, module maison, deux magasins,
   unités, catalogue de démonstration, caisse et scan.
2. **Stock et achats** : réceptions, transferts, inventaires, étiquettes,
   réapprovisionnement.
3. **Clients professionnels** : devis, tarifs, crédit, livraisons,
   factures, encaissements.
4. **Comptabilité et mise en ligne** : plan comptable, rapports, droits,
   serveur cloud, sauvegardes, guides.

Chaque étape fait l'objet de son propre plan de réalisation. La
démonstration au propriétaire est possible dès la fin de l'étape 1.

**[Proposition] Serveur d'essai dès l'étape 1.** La démonstration et
l'essai sur un vrai téléphone en données mobiles exigent un serveur
joignable en HTTPS. Un petit serveur cloud d'essai est donc monté à la
fin de l'étape 1 (proxy, HTTPS, déploiement). L'étape 4 le transforme en
serveur de production : sauvegardes, durcissement, données réelles.
En attendant l'accord sur le coût, le développement se fait entièrement
sur le poste Windows.

## 16. Questions pour le propriétaire

À poser dès que possible ; aucune ne bloque le démarrage.

1. Une entreprise ou deux sur le plan légal ? Assujetti à la TVA ?
2. Qui tient la comptabilité aujourd'hui ? Peut-on lui parler ?
3. Combien de vendeurs par magasin ? Qui encaisse ?
4. Fait-il crédit ? À qui, avec quelles limites, comment suit-il les
   dettes ?
5. Remises : qui a le droit d'en accorder, et jusqu'où ?
6. Les prix sont-ils les mêmes dans les deux magasins ?
7. Combien d'articles environ ? Lesquels se vendent le plus ?
8. Livre-t-il ? Avec quel véhicule, payant ou gratuit ?
9. Quels moyens de paiement accepte-t-il réellement ?
10. Quel matériel existe déjà (téléphones, ordinateur, imprimante) ?
11. Les vendeurs lisent-ils le français à l'aise, ou faut-il du malgache ?
12. Qu'est-ce qui lui fait perdre le plus d'argent ou de temps aujourd'hui ?

## 17. Laissé au réalisateur

- Choix exact des modules OCA et de leurs versions.
- Structure interne du module maison.
- Hébergeur, proxy, outil de sauvegarde.
- Contenu précis du jeu de démonstration.
- Méthode de valorisation du stock (par défaut : coût moyen).
- Mise en forme des tickets, étiquettes et documents.
