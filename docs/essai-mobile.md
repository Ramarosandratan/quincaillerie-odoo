# Essai de la caisse sur mobile

Essai du 31/12/2026, Odoo Community 18.0, base de démonstration `quinc`.

**Conditions de l'essai.** Les écrans ont été parcourus dans un navigateur Chromium piloté
automatiquement sur le poste, réglé comme un téléphone Android (375 × 812 px, tactile), à
l'adresse <http://localhost:8069>. **Aucun téléphone réel, aucune douchette et aucune caméra
n'ont été utilisés.** La douchette est simulée par la frappe du code au clavier suivie
d'Entrée, et la coupure réseau par le mode hors ligne du navigateur.

Une vérification complémentaire a été faite le même jour avec `patron` et `vendeur2`, sur une
base recréée, dans un navigateur **à la taille d'un ordinateur** (1280 × 900 px). Voir
[Comptes `patron` et `vendeur2`](#comptes-patron-et-vendeur2).

## Ouvrir Odoo sur un téléphone

Le téléphone et le poste doivent être sur **le même réseau Wi-Fi**, et la pile démarrée.

1. Sur le poste, ouvrir PowerShell et taper `ipconfig`. Relever l'« Adresse IPv4 » de la
   carte Wi-Fi (par exemple `192.168.1.20`). Elle peut changer d'un jour à l'autre.
2. Sur le téléphone, ouvrir Chrome (ou Safari) à l'adresse `http://ADRESSE_DU_POSTE:8069`.
3. Se connecter avec un compte de démonstration.

Si la page ne s'affiche pas, vérifier que le pare-feu Windows autorise le port 8069 sur le
réseau privé. Cette connexion depuis un téléphone **reste à essayer** : depuis le poste,
seule la page de connexion a été ouverte par son adresse réseau.

> Les mots de passe de démonstration sont identiques aux identifiants : toute personne sur
> le même Wi-Fi peut se connecter. N'utiliser qu'un réseau de confiance.

### Ajouter le raccourci à l'écran d'accueil

Manipulations habituelles des téléphones, **non essayées** ici :

- **Android (Chrome)** : menu ⋮ puis « Ajouter à l'écran d'accueil ».
- **iPhone (Safari)** : bouton de partage puis « Sur l'écran d'accueil ».

Sans HTTPS, il ne faut attendre qu'un raccourci vers le site, pas une installation comme
une application (déduit, non essayé). Le menu de la caisse propose aussi « Installer l'application » ; cette
entrée n'a pas été essayée.

## Comment faire la démonstration

Comptes (mot de passe identique à l'identifiant) :

| Compte | Rôle | Sert à montrer |
|---|---|---|
| `vendeur1` | vendeur, Magasin 1 | la vente |
| `responsable1` | responsable, Magasin 1 | la clôture de caisse |
| `vendeur2` | vendeur, Magasin 2 | qu'il ne voit que son magasin |
| `patron` | propriétaire | les deux magasins |

Ordre proposé :

1. `vendeur1` : menu ☰ en haut à gauche, « Toutes les applications », « Point de Vente ».
   Faire remarquer que seule « Caisse Magasin 1 » apparaît.
2. « Ouvrir la caisse », saisir le fonds de caisse.
3. Choisir une famille (« Électricité »), toucher « Câble électrique souple 2 x 1,5 mm² »,
   puis « Panier » et taper `3` `,` `5` : 3,5 m à 2 800 Ar font 9 800 Ar.
4. « Paiement », « Espèces », « Valider » : montrer le reçu, puis « Nouvelle commande ».
5. Couper le Wi-Fi du téléphone et faire une vente. Après le reçu, le message « Connexion
   perdue » apparaît : toucher « Continuer avec des fonctionnalités réduites ». Rétablir le
   Wi-Fi, puis montrer la vente : menu ☰ en haut à droite, « Commandes », puis remplacer
   « Toutes les commandes actives » par « Payé » (écran ouvert avec `vendeur2` après une
   vente en ligne, pas après une coupure). **Ne pas fermer ni recharger la page pendant la coupure.**
6. Déconnecter `vendeur1` avant de se connecter en `responsable1` (à l'adresse
   `…:8069/web/session/logout`), ou utiliser un autre appareil. Puis, avec `responsable1` : « Continuer la vente », menu ☰ en haut à droite, « Fermer la caisse »,
   saisir le montant compté et montrer la différence.

La base a été recréée après l'essai. Elle contient une seule vente (2 800 Ar en espèces, par
`vendeur2`) et la session de « Caisse Magasin 2 » est restée ouverte, avec 50 000 Ar de fonds
de caisse. La caisse du Magasin 1 n'a pas encore servi.

### Repartir d'une base neuve

Depuis la racine du dépôt. **Cela efface toute la base `quinc`** :

```bash
docker compose -f docker/docker-compose.yml stop odoo
docker compose -f docker/docker-compose.yml exec db dropdb -U odoo --force --if-exists quinc
docker compose -f docker/docker-compose.yml run --rm -e ODOO_RC=/etc/odoo/odoo.conf odoo odoo -d quinc -i quincaillerie,quincaillerie_demo --stop-after-init --load-language=fr_FR
docker compose -f docker/docker-compose.yml up -d
```

Sous Windows, lancer ces commandes dans PowerShell (dans Git Bash, préfixer la troisième
par `MSYS_NO_PATHCONV=1`). Après avoir recréé la base, le navigateur peut afficher
« Session expirée » : effacer les cookies du site, puis se reconnecter.

## Résultats

### Vente comptant

| Point vérifié | Constat |
|---|---|
| Connexion `vendeur1` | réussie ; on arrive sur la messagerie, pas sur la caisse |
| Caisses visibles | « Caisse Magasin 1 » seulement (idem pour `responsable1`) |
| Ouverture | fonds de caisse de 50 000 Ar saisi |
| Code-barres tapé au clavier (`2000000001593`) | le boulon M8 est ajouté, 700 Ar |
| Quantité 3,5 au pavé de la caisse | câble : 3,50 × 2 800 Ar / m = 9 800 Ar |
| Total et paiement en espèces | 10 500 Ar, sans décimales ; reçu affiché |
| Stock du câble (lu dans la base) | Magasin 1 : 198 → **194,50** ; Magasin 2 : 119, inchangé |
| Stock du boulon (lu dans la base) | Magasin 1 : 360 → 359 |

Nombre de touches pour une vente simple d'un article avec une douchette (simulée) : 4
(« Payer », « Espèces », « Valider », « Nouvelle commande »). Sans douchette, il faut en plus
toucher l'article, soit 5 : ce total est calculé, cet enchaînement n'a pas été joué d'un
seul tenant. Une quantité particulière ajoute « Panier » et les chiffres.

### Vente hors connexion

- La vente (700 Ar) est acceptée, le reçu s'affiche, puis un message « Connexion perdue »
  demande de toucher « Continuer avec des fonctionnalités réduites ».
- Une fois le message fermé et le réseau rétabli, la vente est arrivée sur le serveur
  **sans autre manipulation** (vérifié 20 secondes après).
- **Recharger la page hors connexion ne fonctionne pas** : le navigateur affiche sa page
  d'erreur. On en déduit qu'un vendeur qui ferme l'onglet ne pourrait plus vendre avant le
  retour du réseau.
  Le sort d'une vente non encore envoyée après fermeture de l'onglet n'a pas été essayé.
- Le logo du reçu ne s'affiche pas hors connexion.

### Scan par la caméra

- **Le bouton existe** dans la version 18.0 : l'icône code-barres en haut de la caisse. En
  `http://localhost`, la toucher passe en mode scan (bouton « Fin » pour en sortir).
- **La lecture d'un code n'a pas été vérifiée** : le navigateur d'essai n'a pas de caméra,
  la zone d'image est restée vide.
- **Sur un téléphone en `http://adresse-du-poste:8069`, le bouton ne devrait pas
  apparaître.** À cette adresse, seule la page de connexion a été ouverte, depuis le poste :
  le navigateur n'y donnait pas accès à la caméra (pas de HTTPS). Que le bouton soit alors
  masqué est déduit du code d'Odoo ; l'écran de caisse n'y a pas été vu.

### Clôture de caisse

`responsable1` a clôturé la session : attendu 61 200 Ar (50 000 + 11 200 de ventes en
espèces), compté 61 200 Ar, **différence 0**. La session est clôturée et les écritures
comptables sont passées.

### Comptes `patron` et `vendeur2`

Constaté sur la base recréée, à la taille d'un écran d'ordinateur :

| Point vérifié | `patron` | `vendeur2` |
|---|---|---|
| Inventaire, « Vue d'ensemble » | les 4 types d'opération de chacun des deux magasins | ceux du Magasin 2 seulement |
| Noms des types d'opération | « Réceptions », « Transferts internes », « Bons de livraison », « Commandes du PdV » | les mêmes |
| Caisses visibles | « Caisse Magasin 1 » et « Caisse Magasin 2 » | « Caisse Magasin 2 » seulement |

`vendeur2` a vendu 1 m de câble (2 800 Ar) en espèces à « Caisse Magasin 2 » : le reçu porte
« Quincaillerie Démo (fictif) » et le bon de sortie est `MAG2/POS/00001`, terminé.

## Gênes observées (comportement standard d'Odoo)

- Après connexion, trois touches sont nécessaires pour atteindre le Point de Vente.
- Seules 4 des 8 familles sont visibles à l'écran : « Peinture », « Ciment, fer et tôles »,
  « Serrurerie » et « Divers » sont dans la partie masquée d'un cadre défilant (le
  défilement lui-même n'a pas été essayé).
- À la clôture, le montant attendu est affiché avant le comptage.
- Le champ d'envoi du reçu par courriel montre un exemple en anglais
  (« e.g. john.doe@example.com ») ; aucun envoi de courriel n'est configuré.

## Défauts constatés

Relevés pendant le premier essai, corrigés par le commit `160d0d6`, puis vérifiés sur la base
recréée.

1. **Corrigé : les bons de sortie de la caisse du Magasin 1 étaient numérotés `WH/POS/…`.**
   La séquence est maintenant `MAG1/POS/…` (vérifié dans la base et par un test automatique ;
   aucune vente n'a été refaite au Magasin 1). Au Magasin 2, une vente a bien donné
   `MAG2/POS/00001`. Les types d'opération du Magasin 2, qui étaient en anglais, sont en
   français.
2. **Corrigé dans la démonstration : le reçu portait « My Company ».** Il porte maintenant
   « Quincaillerie Démo (fictif) », vu sur le reçu de `vendeur2`. **Le logo factice « Your
   logo » reste** : le nom exact, l'adresse, le NIF/STAT et le logo sont à demander au
   propriétaire ([question 14](questions-proprietaire.md)).

## Limites connues et points non essayés

- Pas de HTTPS avant le serveur d'essai : le bouton de scan par la caméra ne devrait pas
  apparaître sur les téléphones (déduit, voir « Scan par la caméra »).
- Non essayés : téléphone réel, douchette Bluetooth, imprimante de tickets, paiements
  MVola, Orange Money, Airtel Money et chèque, choix d'un client, recherche par nom,
  comptes `vendeur2` et `patron` à la taille d'un téléphone.
