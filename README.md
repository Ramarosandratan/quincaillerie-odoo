# Quincaillerie

Gestion de deux quincailleries (stock, caisse, clients, livraison, comptabilité)
avec Odoo Community ; les vendeurs encaissent et scannent les articles depuis leur mobile.

## Prérequis

- Docker Desktop (conteneurs Linux), démarré, avec Docker Compose 2.20 ou plus récent
  (`docker compose version`)
- git

Sous Windows, lancer les commandes de ce document dans **PowerShell**. Dans Git Bash,
les commandes qui contiennent `-e ODOO_RC=/etc/odoo/odoo.conf` échouent (Git Bash
transforme ce chemin) : les préfixer par `MSYS_NO_PATHCONV=1`.

## Démarrer

À la première installation, créer le fichier `.env` puis y remplacer les mots de passe
(`.env` n'est jamais versionné) :

```bash
cp .env.example .env        # PowerShell : Copy-Item .env.example .env
docker compose -f docker/docker-compose.yml up -d --build
```

Odoo répond sur <http://localhost:8069>. Au premier démarrage, la base `quinc` est créée
(sans données de démonstration), ce qui prend environ une minute. C'est un Odoo nu : il faut
ensuite y installer **l'un des deux**, le module seul (ci-dessous) ou
[la démonstration](#données-de-démonstration).

### Installer le module, sans la démonstration

```bash
docker compose -f docker/docker-compose.yml run --rm -e ODOO_RC=/etc/odoo/odoo.conf odoo odoo -d quinc -i quincaillerie --stop-after-init --load-language=fr_FR
docker compose -f docker/docker-compose.yml restart odoo
```

### Avec ou sans le scan dans le stock

La commande ci-dessus installe le module **sans** les écrans de scan. Pour les ajouter
(réceptions, expéditions et inventaire à la douchette) :

```bash
docker compose -f docker/docker-compose.yml run --rm -e ODOO_RC=/etc/odoo/odoo.conf odoo odoo -d quinc -i quincaillerie_scan --stop-after-init --load-language=fr_FR
docker compose -f docker/docker-compose.yml restart odoo
```

`quincaillerie_scan` installe aussi `quincaillerie` s'il manque, et peut s'ajouter après la
démonstration. Ses modules viennent de l'OCA et sont [versionnés dans `oca/`](oca/README.md) :
rien à télécharger. Sans lui, tout le reste fonctionne ; la réception se fait dans l'écran
standard. Voir [Scanner dans le stock](#scanner-dans-le-stock).

**À installer sur une base vide**, sans comptabilité déjà en place : les taxes par défaut du
plan comptable générique ne sont retirées que si c'est ce module qui charge le plan.

### Mettre à jour une base existante

Après avoir récupéré une nouvelle version du code. Sauvegarder d'abord la base,
hors du dépôt :

```bash
docker compose -f docker/docker-compose.yml exec db pg_dump -U odoo -Fc -f /tmp/quinc.dump quinc
docker compose -f docker/docker-compose.yml cp db:/tmp/quinc.dump ../quinc.dump
```

Puis mettre à jour les modules installés, et ajouter le scan s'il manque :

```bash
docker compose -f docker/docker-compose.yml stop odoo
docker compose -f docker/docker-compose.yml run --rm -e ODOO_RC=/etc/odoo/odoo.conf odoo odoo -d quinc -u quincaillerie,quincaillerie_demo --stop-after-init --load-language=fr_FR
docker compose -f docker/docker-compose.yml run --rm -e ODOO_RC=/etc/odoo/odoo.conf odoo odoo -d quinc -i quincaillerie_scan --stop-after-init --load-language=fr_FR
docker compose -f docker/docker-compose.yml up -d odoo
```

Sans la démonstration, écrire `-u quincaillerie`. Si le scan est déjà installé, l'ajouter à la liste
de `-u` et sauter la troisième commande. Une mise à jour **ajoute** à la démonstration les clients
professionnels et leurs ventes, mais **pas** les fournisseurs, les seuils ni la commande à recevoir :
ils ne sont créés que sur une [base neuve](docs/essai-mobile.md#repartir-dune-base-neuve). Elle remet
aussi les articles de la démonstration à leurs valeurs de départ.

En venant d'une version du module antérieure à 18.0.1.4.0, **un devis pas encore confirmé qui n'est pas
dans un magasin de son vendeur passe au magasin de ce vendeur**. Une commande confirmée garde le
sien, d'où part la marchandise : si ce n'est pas un magasin de son vendeur, celui-ci ne la voit plus.
Le journal de la mise à jour donne les numéros.

### Compte administrateur

Une base neuve a un seul compte : identifiant `admin`, mot de passe `admin`. Le port 8069
est publié sur **toutes les interfaces réseau** du poste, pas seulement sur `localhost` :
**changer ce mot de passe avant d'ouvrir le pare-feu** pour l'essai sur téléphone.

### Arrêter

Les données sont conservées dans les volumes `quinc-db` et `quinc-filestore` :

```bash
docker compose -f docker/docker-compose.yml down
```

Ne pas ajouter `-v` : cette option efface la base et les fichiers.

Les noms des volumes Docker sont fixes : un second clone du dépôt sur le même poste
partage la même base, même avec l'option `-p`.

Le mot de passe de PostgreSQL est fixé à la création du volume `quinc-db` : le changer
ensuite dans `.env` ne suffit pas.

## Lancer les tests

```bash
docker compose -f docker/docker-compose.yml run --rm odoo-test
```

La commande recrée la base `quinc_test` depuis zéro, installe les modules `quincaillerie`,
`quincaillerie_demo` et `quincaillerie_scan` et lance leurs tests. Code de sortie 0 : tout passe. Elle échoue
aussi si l'un des modules n'a pas pu être installé ou si aucun test n'a tourné.

GitHub Actions lance la même commande à chaque envoi et à chaque demande de fusion
(`.github/workflows/tests.yml`).

## Données de démonstration

> **Ne jamais installer `quincaillerie_demo` en production.** Le dépôt est public et les
> mots de passe de ses comptes sont identiques aux identifiants : n'importe qui pourrait
> se connecter. Avant de montrer la démonstration sur un serveur accessible depuis Internet,
> changer les mots de passe de tous ses comptes (à prévoir dans le plan du serveur d'essai).

Sur le poste d'essai, pile démarrée, sur une base **neuve** (les fournisseurs, les seuils et la
commande à recevoir ne sont créés qu'à l'installation : une démonstration plus ancienne est à
[recréer](docs/essai-mobile.md#repartir-dune-base-neuve)) :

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
| `responsable2` | Responsable de magasin | Magasin 2 |
| `magasinier1` | Magasinier | Magasin 1 |
| `magasinier2` | Magasinier | Magasin 2 |
| `patron` | Propriétaire | tous |

Le module apporte environ 175 articles avec leurs codes-barres internes, un stock initial
dans chaque magasin (quelques ruptures au Magasin 2), 7 clients et 4 fournisseurs. Chaque article
a un fournisseur et un prix d'achat ; trente articles ont un seuil minimum dans chaque magasin
(quatre sont sous leur seuil au Magasin 1, huit au Magasin 2) ; une commande fournisseur
confirmée attend d'être reçue au Magasin 1.

Quatre clients sont des professionnels, avec un plafond de crédit. Au Magasin 1, un devis attend
d'être confirmé (« Entreprise de bâtiment Vatolampy »), et une commande est livrée en partie,
facturée et réglée en partie (« Menuiserie Hazomanga »), tout près de son plafond : un devis de plus
montre le refus.

**Tout est fictif** : les noms des clients et des fournisseurs, les adresses, et surtout
les prix de vente et de revient, qui sont des ordres de grandeur inventés en Ariary et non
des tarifs du marché.

À la caisse, les articles se parcourent par famille (8 catégories de caisse).

Le stock et les achats sont expliqués, rôle par rôle, dans
[le mode d'emploi](docs/guide-stock-achats.md) ; ce qui a été essayé est dans
[l'essai du stock](docs/essai-stock.md). De même pour les devis, les livraisons, les factures et le
crédit : [mode d'emploi](docs/guide-clients-pro.md) et [essai](docs/essai-clients-pro.md). Pour présenter la caisse, ou ouvrir Odoo sur un
téléphone, voir [l'essai sur mobile](docs/essai-mobile.md). Les points à éclaircir sont dans les
[questions pour le propriétaire](docs/questions-proprietaire.md).

## Scanner dans le stock

Menu « Stock du magasin », « Scanner » (magasinier, responsable, propriétaire). Une douchette
Bluetooth ou USB se comporte comme un clavier : il n'y a pas de champ à toucher avant de lire.

- **Recevoir ou expédier** : choisir « Réceptions » ou « Expéditions », toucher le code-barres du
  bon, lire les articles, puis « ✓ » en bas et « Ok ». Une lecture compte **une unité de stock** :
  pour un rouleau de 100 m, utiliser le bouton « + » de la ligne, qui remplit ce qui reste. Le crayon
  permet de taper la quantité, la corbeille d'annuler ce qui a été lu. Un article qui n'est pas
  sur le bon est refusé ; s'il en manque, Odoo propose un reliquat.
- **Compter** : choisir « Inventaire », lire les articles ou taper la quantité au crayon. Le
  comptage n'est appliqué qu'après l'accord du responsable (menu « Inventaire »).

La lecture avec l'appareil photo du téléphone demande HTTPS ; elle n'a pas été essayée. Des messages rares
de l'OCA peuvent encore s'afficher en anglais.

Avec ce module, Odoo valide la **quantité lue** d'une ligne (« Quantité lue » dans les opérations
détaillées). Corriger la quantité d'une ligne déjà cochée corrige aussi la quantité lue. Une seule
exception : si le propriétaire **augmente** la quantité directement sur une ligne détaillée déjà
cochée, il doit aussi augmenter la quantité lue.

## Sécurité : limites connues

Chaque vendeur, magasinier ou responsable ne voit et ne modifie que les opérations des
magasins qui lui sont attribués (fiche utilisateur, onglet « Magasins »). Les devis et les
commandes en font partie (menu « Ventes du magasin ») : ceux de tous les vendeurs du magasin se
voient, se modifient et s'encaissent, ceux de l'autre magasin non. Il en va de même des
factures et des paiements, caisse comprise. Le responsable facture ce qui est livré (bouton
« Créer la facture » de la commande) et encaisse les règlements (bouton « Enregistrer un
règlement » de la facture), toujours dans le journal « Règlements clients » de son magasin ; il
n'a aucun autre accès à la comptabilité. Un devis se fait dans le
« Magasin par défaut » de l'utilisateur. Les clients et leur dette sont communs. Le vendeur consulte
le stock des deux magasins (menu « Stock du magasin », « Consulter le stock ») sans pouvoir
le corriger. Le magasinier compte le stock (menu « Inventaire ») ; un écart n'est appliqué que
par le responsable du magasin ou le propriétaire. Le menu « À recommander » montre les articles
passés sous leur seuil minimum ; le responsable tient les seuils de son magasin (fiche article,
« Règles de réapprovisionnement ») et peut faire venir la marchandise de l'autre magasin. Les
prix d'achat et les marges sont réservés au propriétaire : le magasinier reçoit les commandes
sans voir leurs prix.

**Ne pas enregistrer de vraie vente avant l'étape 4**, qui remplacera le plan comptable
générique par le plan malgache (PCG 2005).

Limites :

- **une facture ou un règlement saisi par erreur se corrige avec le propriétaire** : lui seul
  annule, remet en brouillon ou fait un avoir, y compris quand une marchandise déjà facturée
  revient. Il lui revient aussi de choisir le magasin d'une facture faite à la main : sans
  magasin, aucun vendeur ni responsable ne la voit ;
- **hors propriétaire, un document ne porte que son numéro** quand un autre écran le cite : Odoo y
  ajouterait le montant, le client, la référence du fournisseur ou l'article, même pour un
  document que l'utilisateur ne peut pas ouvrir. Un montant, un prix d'achat ou un coût n'y figure
  jamais. La référence du fournisseur, que porte aussi son bon de livraison, peut en revanche se
  lire dans le texte d'un message. Les messages et les activités ne peuvent plus se regrouper par
  nom de document ;
- **hors propriétaire, nul ne se rattache à une fiche qu'il ne peut pas lire**, par un écran, la
  fiche d'où on l'ouvre, une valeur par défaut ou un appel technique (RPC) : Odoo en rendrait les
  montants sans contrôler aucun droit. De même, un écran dont le modèle est fermé au rôle ne
  répond pas. Le contrôle est commun à tous les modèles
  (`addons/quincaillerie/models/liens_illisibles.py`) ; un module ajouté plus tard dont un écran a
  besoin d'un tel lien, sans danger, le déclare dans `_quinc_liens_libres` ;
- **la valeur du stock** est au coût : hors propriétaire, elle ne se lit ni sur un stock, ni en total
  d'une liste groupée ou par un appel technique (RPC) ;
- **coûts** : tout code, standard ou communautaire, qui lit le coût avec les droits de
  l'utilisateur peut provoquer une erreur d'accès pour les rôles restreints. Cas connus non
  couverts : un réapprovisionnement « à la commande » déclenché par un utilisateur, la
  validation d'une facture en comptabilité anglo-saxonne. Relancer les tests des parcours par
  rôle après l'ajout de chaque module communautaire ;
- **le magasin d'une commande confirmée ne change plus**, sauf par le propriétaire : la livraison
  part de là. Se tromper de magasin s'annule (« Annuler », puis « Mettre en devis ») tant que
  rien n'est livré ;
- **une route choisie sur une ligne de devis** qui ferait partir la marchandise de l'autre magasin
  est refusée hors propriétaire. Si le propriétaire en pose une, lui seul peut confirmer le devis :
  les autres reçoivent un message qui le dit ;
- un vendeur peut, par un appel technique (RPC) construit à travers **un devis de son magasin**,
  changer la demande, la date ou l'adresse de la livraison en attente de ce devis sans changer
  le devis ; il ne peut ni la valider, ni toucher aux quantités sorties ;
- d'un magasin à l'autre, la marchandise passe par l'emplacement de transit de la société
  (menu « Stock du magasin », « Demander un transfert ») : un magasin ne reçoit que ce que
  l'autre a expédié. Annuler l'expédition annule la réception attendue, et inversement, tant
  que rien n'est parti. Une fois la marchandise en transit, la réception ne peut être ni
  annulée, ni supprimée, ni validée « sans reliquat » : il faut la recevoir, ou demander au
  magasin qui l'a expédiée de la reprendre (« Retour » sur son expédition). Personne d'autre ne
  peut la sortir du transit, sauf le propriétaire. Lui seul peut aussi changer l'origine ou la destination
  d'un transfert, ou mettre de la marchandise en transit sans qu'une réception l'attende (un
  magasin peut y rendre ce qu'il a reçu, par « Retour »). Changer le contact d'un transfert
  n'en change pas le trajet ;
- **sur les documents de stock, seuls les champs des écrans s'écrivent directement** hors
  propriétaire. L'état, les liens entre mouvements, la commande d'origine ou le prix sont
  remplis par Odoo ; un appel technique (RPC) qui les écrit est refusé, avec le nom du champ. La
  liste des champs permis est dans `addons/quincaillerie/models/ecriture_directe.py` : un module
  ajouté plus tard qui a besoin d'un autre champ demandera de la compléter. Les valeurs par
  défaut du contexte ou de l'utilisateur sont filtrées de même. Elles sont retirées avant
  toute validation : une quantité, en particulier, n'est jamais prise dans le contexte. Hors
  propriétaire, on ne peut enregistrer de valeur par défaut personnelle sur aucun document ;
- **les ventes se font en ariary** : le tarif en dollars qu'Odoo installe est archivé, et seul le
  propriétaire confirme un devis dans une autre monnaie ;
- **la fin de journée** ne compte ni le fond de caisse, ni les écarts sur les moyens de paiement
  autres que les espèces, ni les paiements que le propriétaire enregistre dans un autre journal ;
- **un ticket de caisse se facture avant la clôture** ; après, seul le propriétaire le peut ;
- **commander à un fournisseur est réservé au propriétaire**, depuis « À recommander » comme
  depuis le bouton « Réapprovisionner » d'une fiche article. Lui seul peut aussi rendre un seuil
  automatique. Quand une sortie, faite par n'importe qui, fait ensuite passer l'article sous le
  minimum, Odoo prépare un brouillon de commande au prix du fournisseur (ou complète celui qui
  existe) ; l'auteur de la sortie ne peut ni le confirmer, ni en changer le contenu. Pour les
  ventes de la caisse, cela se fait à la clôture de la session. Les autres ne modifient plus ce
  seuil ;
- **archiver ou désarchiver un article est réservé au propriétaire** : l'article est commun aux
  deux magasins. L'archiver archive aussi ses seuils, dans les deux magasins. Pour la même
  raison, un responsable ne peut ni retirer une valeur d'attribut dont la variante a déjà servi,
  ni remettre une valeur dont la variante est archivée, ni ajouter un attribut à plusieurs valeurs
  à un article simple qui a déjà servi : le propriétaire s'en charge ;
- **prix de vente, unités et réglages des articles sont réservés au propriétaire** : sur un article
  existant, lui seul change le prix de vente (et le supplément de prix d'une variante), les taxes,
  les unités de vente et d'achat, la famille, le type, le suivi, les routes et les règles de
  facturation des achats et des ventes ; ces champs sont grisés pour les autres sur la fiche article. Lui seul crée
  ou modifie une unité de mesure, une liste de prix ou un menu composé, et règle la méthode de coût,
  la valorisation, les comptes de stock, les routes et la famille parente d'une famille. Lui seul lance
  à la main le calcul des réassorts (`run_scheduler`). Un responsable crée un article avec son prix de
  vente, et modifie ensuite son nom, son code-barres, sa description ou sa famille de caisse ;
- **les réglages comptables des fiches sont réservés au propriétaire**, à la création comme ensuite :
  les comptes d'un article, les comptes et la stratégie d'enlèvement d'une famille, et, sur un contact,
  ses comptes, ses délais de paiement et sa position fiscale. Un responsable crée et modifie toujours
  un client ordinaire. Il crée une famille sans famille parente ni routes, et peut la renommer. Un
  contact prend les réglages de sa société ; une fiche copiée par un responsable reprend ceux de la
  société ou de la famille ;
- **une variante utilisée dans un menu composé ne se supprime pas par un responsable** : Odoo
  supprimerait aussi sa ligne du menu. Le propriétaire le fait ;
- **supprimer un article supprime ses seuils** : un responsable ne supprime donc pas un article, ou
  une variante, qui a un seuil dans un autre magasin ou un seuil automatique, même archivé. Le
  propriétaire le fait ;
- un seuil créé par Odoo lui-même (écran « Réassort » du propriétaire, ou données chargées par un
  module) est supprimé une fois servi ; un seuil saisi par un utilisateur reste ;
- **réservés au propriétaire** : dupliquer une réception d'achat, une livraison de vente ou un
  transfert entre magasins, « Annuler l'ajustement » dans l'historique des mouvements, et
  déplacer un stock sans bon (« Relocaliser », méthode `move_quants` de `stock.quant`) ;
- **seul le propriétaire corrige un mouvement de stock déjà validé** (quantité, ligne ajoutée).
  Odoo ne laisse personne supprimer une ligne d'un document validé : le propriétaire met sa
  quantité à zéro. Les autres font un « Retour », ou un comptage que le responsable valide ;
- la quantité **prévisionnelle** de l'autre magasin n'est pas fiable hors propriétaire ;
  la quantité en stock, elle, est juste ;
- un magasinier ou un responsable ne peut ni lire ni choisir le prix d'un mouvement de stock,
  ni le rattacher lui-même à une commande fournisseur. Une fois une réception validée, seul le
  propriétaire peut en changer les quantités ;
- un magasinier peut toujours sortir du stock sans comptage, par une mise au rebut ou un bon
  de sortie, et en entrer par une réception sans commande : ces opérations laissent un
  mouvement à son nom, mais ne passent pas par la validation du responsable ;
- les familles d'articles du module sont au coût moyen ; une famille créée ensuite par le
  propriétaire reste au coût standard tant qu'il n'y choisit pas « Coût moyen » ;
- les champs de valorisation des lots (`stock.lot`) ne sont pas protégés (les lots ne
  sont pas utilisés) ;
- **les prix de vente suivent le tarif du client**, « Public » ou « Professionnel » (5 % de moins
  que le prix de la fiche, réglable par le propriétaire). Le responsable choisit le tarif d'un
  client, sur sa fiche. Le vendeur ne change ni le prix, ni la remise, ni le tarif d'un devis ; le
  responsable accorde jusqu'à 10 % sous le tarif (menu « Ventes du magasin », « Remise maximum du
  responsable », réservé au propriétaire) ; au-delà, c'est le propriétaire. La limite porte sur le
  prix payé, qu'on baisse le prix ou qu'on saisisse une remise. Un vendeur garde une remise déjà
  accordée en changeant la quantité ; une copie, ou un changement de client, reprend le tarif.
  Hors propriétaire, un devis porte la date du jour et n'a pas de quantité négative ;
- **les acomptes se font avec le propriétaire**, sur un devis, sur une facture ou à la caisse. Lui
  seul encaisse donc à la caisse un devis qui a déjà un acompte ;
- **une commande à crédit tient dans le plafond du client**, commun aux deux magasins. Le
  propriétaire accorde ce plafond sur la fiche du client ; sans lui il est de 0, et tout crédit est
  à valider. La dette compte les factures ouvertes et les commandes confirmées pas encore facturées
  des deux magasins. Au-delà, personne ne confirme le devis tel quel : le responsable du magasin
  clique sur « Valider le crédit », qui garde son nom et la date. La validation vaut pour ce client
  et ce montant ; elle tombe si le devis grossit, change de client ou est annulé. Un devis facturé à
  un autre client que l'acheteur est toujours à valider ;
- **un devis payé en entier à la caisse n'est pas à crédit**. Payé en partie, le reste l'est : s'il
  dépasse le plafond, la caisse refuse la vente tant que le responsable n'a pas validé le devis.
  Rembourser à la caisse un devis encaissé rouvre la dette : annulez aussi la commande. La caisse
  n'a pas de « compte client », et personne ne peut lui en ajouter ;
- **la dette d'une commande confirmée reste à son client** : hors propriétaire, on ne change ni le
  client ni l'adresse de facturation, et on ne détache pas de sa société un contact qui a un
  plafond. Une commande annulée après livraison compte encore pour ce qui est livré ;
- **on ne livre que ce qui est commandé** : hors propriétaire, une livraison plus grande que la
  commande, ou avec un article ajouté, est refusée. Le vendeur augmente d'abord la commande, ce qui
  contrôle le crédit. Pour un échange, recevez le retour avant de livrer le remplacement. La
  quantité livrée ne se saisit pas à la main sur la commande : un service (pose, transport) qui se
  facture à la quantité livrée demande donc le propriétaire ;
- **un bon ne désigne que les emplacements de son type d'opération** : hors propriétaire, ceux du
  magasin, le client ou le fournisseur du bon et le transit de la société. Le transit entre
  sociétés, un emplacement archivé ou d'une autre société sont refusés. Une sortie faite à la main,
  sans commande, reste possible vers un client ou un fournisseur : elle n'entre dans aucune dette.
  Les emplacements de stock d'un contact sont réservés au propriétaire, et une mise au rebut ne va
  que dans un emplacement de rebut de la société ou du magasin ;
- **une marchandise se facture sur les quantités livrées**, un service sur les quantités commandées.
  Un article créé par un responsable suit toujours cette règle ; le propriétaire peut en choisir une
  autre, article par article ou pour tous dans les réglages des ventes ;
- **le bon de livraison** s'imprime depuis la livraison, sans aucun prix. Le magasinier ou le
  responsable du magasin y note ensuite qui a reçu la marchandise, et quand ; le vendeur le lit sans
  pouvoir l'écrire. Ce nom peut être corrigé, et l'historique de la livraison garde l'ancien ;
- **aucun SMS ne part au client à la livraison** : ce service payant d'Odoo est éteint, et ne
  s'active que dans les réglages de l'inventaire, avec les droits d'administration d'Odoo ;
- **une vente encaissée ne change plus**, sauf par le propriétaire : ni ses articles, ni ses prix, ni
  ses paiements. Un paiement s'enregistre seulement sur l'écran de caisse. Une erreur de moyen de
  paiement se corrige donc avec le propriétaire, et un remboursement se fait à la caisse : commencé
  depuis la liste des commandes (« Retourner les produits »), il ne peut pas y être payé ;
- **le propriétaire règle les caisses** (tarif proposé, moyens de paiement, coupures de monnaie,
  imprimantes…) : les autres rôles les ouvrent, vendent et les clôturent, sans pouvoir changer leurs
  réglages ;
- **un tarif ne se calcule jamais sur le coût**, même par le propriétaire : le prix annoncé au
  client laisserait deviner le coût. Un nouveau tarif doit être ajouté aux tarifs proposés dans les
  réglages de chaque caisse ; sinon la caisse vend au prix public à ses clients ;
- **à la caisse, le serveur contrôle chaque vente** selon l'utilisateur connecté. Un prix convenu
  sur un devis ou payé à l'achat (retour) est admis. Un article suivi en stock peut être repris sans
  son ticket, au plus au prix du tarif ; un service, seulement à partir de son ticket. Hors
  propriétaire, un retour sans ticket se fait seul, jamais dans la même commande qu'une vente. Il n'y
  a pas de pourboire. Une vente faite hors connexion n'est contrôlée qu'au retour du réseau : si elle
  est refusée, elle **reste sur l'appareil**, un message le dit, et la caisse ne se clôture pas depuis
  cet appareil. Le responsable ou le propriétaire se connecte sur
  ce même appareil et ouvre la caisse : la vente part alors à son nom. Ne pas vider les données du
  navigateur avant, et ne pas clôturer depuis un autre appareil ;
- **un prix changé pendant qu'une caisse est ouverte** ne bloque pas les ventes faites à l'ancien
  prix : elles sont acceptées et signalées dans l'historique de la commande de caisse. Deux prix sont
  admis, celui du moment et celui de l'ouverture de la caisse, que ce soit la fiche de l'article ou
  une règle de tarif qui a changé (le module garde toutes les anciennes valeurs des règles). Un prix
  changé deux fois dans la journée n'est donc plus admis à sa valeur intermédiaire, ni les anciens
  suppléments d'une variante ou d'un menu composé : changer les prix caisses fermées ;
- **le vendeur ne crée ni ne modifie un client** : la caisse lui montre un bouton « Nouveau », refusé à
  l'enregistrement. Le responsable le fait. « Partager » un document est réservé au propriétaire ;
- **les taxes sont celles de l'article**, selon la position fiscale du client : hors propriétaire, ni
  les unes ni l'autre ne se changent sur un devis ou à la caisse. Une ligne déjà faite garde ses taxes
  quand sa quantité change, même si l'article en a changé depuis ; une copie, ou un autre client,
  reprend celles du jour. À la caisse, seules les taxes du moment sont admises : les changer caisses
  fermées ;
- l'administrateur technique ne voit les coûts que s'il reçoit le rôle Propriétaire ;
- l'inscription libre est ouverte sur la page de connexion (réglage par défaut d'Odoo) :
  à fermer avant tout serveur accessible depuis internet.

Avec le scan dans le stock (`quincaillerie_scan`) :

- les écrans de scan agissent avec les droits de l'utilisateur : les limites ci-dessus
  s'appliquent. Deux champs s'ajoutent à la liste des champs permis sur une ligne de bon, la
  quantité lue (`qty_picked`) et l'état de lecture (`barcode_scan_state`) ; sur une ligne validée,
  la quantité lue est réservée au propriétaire ;
- les options de scan ne se modifient qu'avec le compte administrateur technique : l'une d'elles
  est du code Python exécuté avec les droits de l'utilisateur qui scanne.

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
| `oca/` | modules de l'OCA (montés sur `/mnt/oca`), [origine et mise à jour](oca/README.md) |
| `scripts/` | copie des modules de l'OCA aux versions retenues |
| `docker/` | image, services Compose et configuration d'Odoo |
| `docs/essai-mobile.md` | guide et résultats de l'essai de la caisse sur mobile |
| `docs/guide-stock-achats.md` | mode d'emploi du stock et des achats, par rôle |
| `docs/essai-stock.md` | résultats de l'essai du stock et des achats |
| `docs/guide-clients-pro.md` | mode d'emploi des devis, livraisons, factures et crédits, par rôle |
| `docs/essai-clients-pro.md` | résultats de l'essai des clients professionnels |
| `docs/questions-proprietaire.md` | questions à poser au propriétaire |
| `docs/superpowers/specs/` | document de conception |
| `docs/superpowers/plans/` | plans de réalisation, par étape |
| `.github/workflows/` | tests automatiques sur GitHub |
| `.env.example` | modèle du fichier `.env` (version d'Odoo et mots de passe) |
