# Essai des clients professionnels

Essai du 01/01/2027, Odoo Community 18.0, base de démonstration `quinc` **mise à jour sur place**
(elle n'a pas été recréée) avec `quincaillerie`, `quincaillerie_demo` et `quincaillerie_scan`.

## Conditions

- Navigateur Chromium sans fenêtre, piloté automatiquement sur le poste, écran de **375 × 812 px**, tactile
  émulé, à l'adresse <http://localhost:8069>. **Aucun téléphone réel, aucun appareil photo, aucune
  douchette, aucune imprimante.**
- Les écrans sont ouverts par les menus, et les boutons touchés comme le ferait une personne. Un
  automate lit l'écran : il ne dit pas si un vendeur s'y retrouve.
- La console du navigateur et le journal d'Odoo ont été relevés pendant tout l'essai.
- Trois gestes (confirmer sous le plafond puis annuler, retour d'une livraison, acompte du
  propriétaire) ont été joués sur une copie de la démonstration, avec le même code.
- **Après l'essai, la démonstration a été remise dans son état de départ** : rien de ce qui suit ne
  s'y trouve.

## Parcours

| # | Rôle | Geste | Constat |
|---|---|---|---|
| 1 | `vendeur1` | Devis pour « Menuiserie Hazomanga » : 5 clés à molette | **OK.** Tarif « Professionnel » choisi tout seul : 21 850 Ar au lieu de 23 000. Prix et remise non modifiables. Dette (498 500 Ar) et plafond (600 000 Ar) affichés, bandeau jaune |
| 1 | `vendeur1` | ⚙ « Confirmer » | **OK, refusé** : « Plafond de crédit dépassé : à faire valider par le responsable » |
| 1 | `vendeur1` | Confirmer un devis sous le plafond, puis l'annuler (copie) | **OK.** La dette monte, puis revient à 0 |
| 2 | `responsable1` | Même devis : « Confirmer », puis « Valider le crédit » | **OK.** Le premier est refusé à lui aussi ; le second demande un accord, confirme, et garde son nom et la date |
| 2 | `responsable1` | Remise de 15 %, puis de 8 %, sur un devis | **OK.** 15 % refusés (« au plus 10 % »), 8 % acceptés |
| 3 | `magasinier1` | « Expéditions à faire », livrer 7 au lieu de 5 | **OK, refusé** : « La livraison dépasse la commande : faites augmenter la commande » |
| 3 | `magasinier1` | En livrer 3, « Créer un reliquat », noter « Reçu par », « Bon de livraison » | **OK.** Reliquat de 2. PDF d'une page : magasin, commande, client, livré 3, reste à livrer 2, cadre de signature ; **aucun prix** |
| 3 | `vendeur1` | Augmenter la quantité d'une commande confirmée | **OK.** Accepté sous le plafond ; au-delà, refusé avec « Faites un autre devis pour le supplément » |
| 3 | `magasinier1` | « Retour » sur une livraison (copie) | **OK.** Bon de réception créé et validé |
| 4 | `responsable1` | « Créer la facture » | **OK.** Les 3 clés livrées seulement : 65 550 Ar |
| 4 | `responsable1` | « Enregistrer un règlement » : 70 000, puis 20 000 deux fois | **OK.** 70 000 refusés (« Il ne reste que 65 550 Ar ») ; reste dû 45 550, puis 25 550 |
| 4 | `responsable1` | Imprimer la facture | **OK.** Les deux versements et le reste dû y figurent. Voir la gêne 3 |
| 4 | `responsable1` | « Crédits en cours » | **Défaut 1**, corrigé. Chiffres justes |
| 4 | `responsable1` | « Fin de journée » | **OK.** Après la clôture : caisse 440 120, règlements 145 550, total 585 670, écart de caisse −250, tous recomptés à la main |
| 5 | `vendeur2` | Devis, commandes, factures, crédits, règlements | **OK.** Cinq listes vides. Sur un devis au même client, il lit la dette (562 200 Ar) et le plafond |
| 6 | `patron` | Les mêmes écrans, plafond d'un client de 2 000 000 à 2 500 000 Ar | **OK.** Il voit le Magasin 1 **sans qu'aucune vente n'existe au Magasin 2** : la vue des deux magasins ensemble repose sur les tests automatiques |
| 6 | `patron` | Acompte de 50 000 Ar (copie) | **OK.** Brouillon de facture créé ; non validé |
| 7 | `magasinier1` | « Inventaire » en cartes : compter 21 ciments (23 théoriques) | **OK.** Nom entier, case « Compté » vide au départ, écart −2, pas de bouton « Appliquer ». `responsable1` l'a et l'applique |
| – | `magasinier1`, `responsable2` | Demander 2 clés au Magasin 2, les expédier | **OK.** Le bon affiche « Autre magasin : Magasin 2 », et l'inverse de l'autre côté |

## La caisse

| Rôle | Geste | Constat |
|---|---|---|
| `vendeur1` | Ouvrir avec 50 000 Ar | **OK** |
| `vendeur1` | Remise, prix, tarif | **OK.** « % » et « Prix » sont éteints ; toucher le tarif affiche « Seul un responsable en choisit un autre » |
| `vendeur1` | Choisir un client professionnel | **OK.** Les prix passent au tarif professionnel |
| `vendeur1` | Une vente et un retour sans ticket dans la même commande | **OK, refusé** avant le paiement : « Faites-le seul, ou à partir du ticket d'origine » |
| `vendeur1` | Le même retour, seul | **OK**, accepté (voir la question 36 au propriétaire) |
| `vendeur1` | Encaisser un devis remisé par le responsable (374 870 Ar, MVola) | **OK.** Remise gardée, commande confirmée, facture payée, livraison en attente annulée |
| `vendeur1` | Encaisser le reste d'une commande livrée en partie | **OK.** Seules les 2 clés restantes sont proposées |
| `vendeur1` | Acompte à la caisse | **OK, impossible** : aucun article d'acompte n'est réglé |
| `vendeur1` | Nouveau client | **Défaut 3** |
| `responsable1` | Remise de 15 %, puis 10 % | **OK.** 15 % refusés ; voir la gêne 5. 10 % encaissés |
| `responsable1` | Baisser un prix de 6 000 à 3 000 Ar | **OK, refusé** au paiement |
| `responsable1` | Rembourser un ticket | **OK** |
| `responsable1` | Clôturer en comptant 115 000 Ar (115 250 attendus) | **OK.** Écart de −250 annoncé, accepté, repris dans « Fin de journée » |
| `vendeur1` | **Coupure** : vendre sans réseau, puis le rétablir | **OK.** La caisse prévient, encaisse, et envoie la vente au retour du réseau. « Devis/Commande » n'ouvre rien pendant la coupure : aucun crédit possible |

## Noms des documents et droits

- La liste qui se déroule en cherchant une facture montre à `responsable1` des numéros seuls
  (« FAC/2027/00002 ») ; à `patron`, le numéro et son origine. Conforme.
- Tous les écrans des menus ont été ouverts un à un : `vendeur1` (28), `magasinier1` (23),
  `responsable1` (50), `patron` (99). **Aucune erreur d'accès.** Seule l'ouverture est vérifiée, pas
  chaque bouton.
- Les seuls refus relevés dans le journal d'Odoo sont ceux décrits ici. S'y ajoute une erreur interne
  sur la présence en ligne des utilisateurs (`bus_presence`), au redémarrage d'Odoo : sans effet.

## Défauts constatés

1. **Listes illisibles à 375 px.** « Crédits en cours », « Factures » et « Règlements clients »
   montraient le client et la date ; la somme était hors écran. **Corrigé** : elle est dans les trois
   premières colonnes. Revu à l'écran, avec un test.
2. **« Partager » (menu ⚙ d'une facture ou d'un devis) menait à une erreur d'accès** pour le
   vendeur et le responsable. Le refus est voulu : on n'envoie pas un document hors du magasin. **Corrigé** : seul
   le propriétaire voit l'entrée. Revu à l'écran, avec un test.
3. **Le vendeur remplit toute la fiche d'un nouveau client, puis l'enregistrement est refusé** :
   « Vous n'êtes pas autorisé à créer des enregistrements 'Contact' (res.partner) », appel
   `res.partner.web_save`, bouton « Client », « Nouveau » de la caisse. **Non corrigé** : c'est une règle
   de droits, à décider avec le propriétaire (question 32).

## Gênes

1. La liste des expéditions n'affiche pas le numéro de commande : deux bons du même client se
   ressemblent.
2. Le menu ⚙ d'une livraison a deux « Imprimer », en plus de « Bon de livraison ».
3. Sur une facture jamais imprimée, « Télécharger » donne un PDF marqué « PRO FORMA » ;
   « Imprimer » donne la vraie.
4. « Annuler » une commande ouvre deux fenêtres, dont un message au client ; dans la seconde, c'est
   « Annuler » qui annule, et « Ignorer » qui renonce.
5. À la caisse, une remise de 15 % refusée laisse 1 % (le premier chiffre tapé).
6. Un devis avec un article au poids s'affiche à la caisse en une ligne par kilo : 5 kg, 5 lignes.
7. La caisse propose « Appliquer un acompte », qui n'aboutit jamais.
8. Pendant une coupure, « Devis/Commande » ne dit pas pourquoi rien ne s'ouvre.
9. Le choix du client liste aussi les fournisseurs et les comptes des utilisateurs, avec une icône
   « $ » suivie d'un nombre de commandes, qu'on peut prendre pour de l'argent.
10. Des montants gardent « ,00 » (prix unitaires, totaux par client, dette sur la fiche du client).
11. « Générer un lien de paiement » et « Aperçu » s'affichent sans utilité ici.
12. Les documents portent le logo factice d'Odoo (question 14).

## Mise à jour d'une base existante

La démonstration déjà installée a été mise à jour, sans la recréer : les clients
professionnels, le compte `responsable2` et les ventes sont arrivés avec. Une base construite avec
l'ancienne version, avec des devis et des livraisons en cours, a aussi été mise à jour sans erreur.

Un cas à surveiller, seulement pour une commande de marchandise **facturée en entier avant d'être
toute livrée**, sous une version du module antérieure à 18.0.1.4.0. Après la mise à jour, elle peut
afficher une quantité à facturer **négative** : à sa livraison suivante si elle ne la solde pas, ou
quand la mise à jour recharge la fiche de l'article (cas vu, avec la démonstration). Les montants
restent justes : ce qui est déduit d'une facture est facturé de nouveau à la livraison, et le chiffre
revient à 0 quand tout est livré. Si le total à facturer n'est pas positif, « Créer la facture » est
refusé au responsable. Ce comportement est lu dans le code ; seule la quantité négative a été vue.

## Non essayé

- **Un téléphone réel**, l'installation de l'application sur l'écran d'accueil, la lisibilité au soleil.
- **L'appareil photo** (il demande HTTPS) et la **douchette**.
- **L'imprimante** : les PDF ont été lus à l'écran, rien n'a été imprimé, ni le ticket de caisse.
- Une vente **refusée au retour du réseau**, et sa reprise par le responsable sur le même appareil
  (le serveur est couvert par des tests ; les messages de la caisse, non).
- Deux vendeurs qui confirment en même temps pour le même client ; un prix changé caisse ouverte.
- Un vrai retard de paiement : toutes les factures datent du jour. Les tranches sont vérifiées par les
  tests seulement.
- L'avoir et l'annulation d'une facture par le propriétaire, la correction d'un moyen de paiement,
  l'envoi d'un devis par e-mail (aucun serveur d'e-mail n'est réglé).
- Un échange complet (retour, puis remplacement) et la confirmation d'une vente au Magasin 2.
