# Essai du stock et des achats

Essai du 31/12/2026, Odoo Community 18.0, base de démonstration `quinc` recréée avec
`quincaillerie`, `quincaillerie_demo` et `quincaillerie_scan`.

## Conditions

- Navigateur Chromium piloté automatiquement sur le poste, fenêtre de **375 × 812 px**, à
  l'adresse <http://localhost:8069>. **Aucun téléphone réel, aucune douchette, aucune imprimante.**
  Le tactile n'était pas émulé, sauf pour l'appui long de la planche de codes.
- Les clics, la saisie et les menus sont ceux de l'écran, avec deux raccourcis. Après la première
  connexion, les changements de compte se sont faits par l'interface technique de connexion (le
  formulaire ne répondait plus sous l'automate).
- Ouverts **par leur adresse** et non par le menu : « Réceptions à faire » (point de départ après
  un changement de compte, les autres écrans étant ensuite ouverts par le menu), la réception
  `MAG1/IN/00001` pour le contrôle des prix du magasinier, et, pour `vendeur1`, les écrans
  « Réassort » et inventaire.
- L'essai a été joué une fois, par un automate qui lit le texte des pages : il ne dit pas si un
  magasinier s'y retrouve. La base a été recréée après l'essai.

## Parcours

| # | Rôle | Geste | Constat |
|---|---|---|---|
| 1 | `magasinier1` | « Réceptions à faire », ouvrir `MAG1/IN/00001`, mettre 6 au lieu de 10 interrupteurs, ⚙ « Valider », « Créer un reliquat » | Réussi. 6 reçus ; `MAG1/IN/00002` (4 interrupteurs) reste dans « Réceptions à faire » ; le message « Le reliquat MAG1/IN/00002 a été créé » est sur le bon |
| 2 | `patron` | Application « Inventaire », « Produits », chercher l'interrupteur, ouvrir la fiche | Coût passé de 3 100 Ar à **3 132,631579 Ar** (commande à 3 410 Ar, 10 % de plus) |
| 2 | `magasinier1` | Le bon reçu, puis la fiche de l'article depuis sa ligne | Aucun prix sur le bon ; la fiche montre le prix de vente, pas le coût ni le prix d'achat, et n'a pas d'onglet « Achats » |
| 3 | `magasinier1` | « Demander un transfert » : 5 « Marteau de coffreur 600 g » du Magasin 2 | Réception `MAG1/IN/00003` « En attente d'une autre opération ». ⚙ « Valider » avant l'expédition : refusé, « Vous ne pouvez pas valider un transfert si aucune quantité n'est réservée… Pour forcer le transfert, saisissez les quantités. » La saisie forcée n'a pas été essayée à l'écran (un test automatique vérifie qu'elle est refusée) |
| 3 | `magasinier2` | « Expéditions à faire », `MAG2/OUT/00001`, ⚙ « Valider » | Expédié |
| 3 | `magasinier1` | « Réceptions à faire », `MAG1/IN/00003`, ⚙ « Valider » | Reçu. Stocks lus dans la base : Magasin 2 14 → 9, Magasin 1 23 → 28, transit 0 |
| 4 | `magasinier1` | « Inventaire », famille « Serrurerie », compter 55 « Cadenas laiton 30 mm » (58 théoriques), « Enregistrer » | Écart −3 au nom du magasinier, pas de bouton « Appliquer », stock inchangé. Un seul article compté, pas toute la famille |
| 4 | `responsable1` | « Inventaire », filtre « Écarts à valider », famille, « Appliquer » | Stock du Magasin 1 : 55. La vente entre comptage et validation n'a pas été jouée |
| 5 | `responsable1` | « À recommander » | 4 articles du Magasin 1 seulement. « Commander » sur le ciment : refusé, « Seul le propriétaire commande aux fournisseurs… » |
| 5 | `patron` | « À recommander », « Commander » sur « Ciment CEM II 42,5 » | 12 lignes (4 + 8). Brouillon `P00002` : 18 sacs à 32 000 Ar. Aucune confirmation ni notification vue à l'écran ; brouillon non confirmé |
| 6 | `responsable1` | « Produits » en liste, famille « Serrurerie », appui long, « Tous » (17), ⚙ « Planche de codes » | **Le téléchargement a échoué sur ce poste** (voir défaut 1). Le même PDF, demandé directement au serveur avec le compte `responsable1`, est correct : 1 page, 17 articles, 17 codes, prix sans décimales |
| 7 | `vendeur1` | Chercher comment corriger un stock | Le menu « Stock du magasin » ne contient que « Consulter le stock », en lecture. L'adresse de l'inventaire renvoie à la messagerie. Par appel technique, modifier ou appliquer un comptage est refusé : « Vous n'êtes pas autorisé à modifier les enregistrements 'Quants' » |

## Défauts constatés

1. **Planche de codes : « Oups ! Un problème est survenu » au téléchargement, sur ce poste.** Le
   serveur répond 200 et journalise le PDF généré ; le navigateur reçoit une réponse 204. Un
   gestionnaire de téléchargements installé sur le poste intercepte les PDF : c'est la cause
   probable, **non prouvée** (il n'a pas été arrêté). À refaire avec lui désactivé, avant de
   montrer la démonstration depuis ce poste.
2. **Listes vides remplies de données d'exemple d'Odoo** : `magasinier2`, sans réception à faire,
   voyait dans « Réceptions à faire » des bons `REF0001` à `REF0010` avec des noms de personnes
   inventés. **Corrigé après l'essai** dans « Réceptions à faire » et « Expéditions à faire »
   (revu à 375 px et à 1280 px : la liste vide ne montre plus que le message).
3. **Inventaire illisible à 375 px** : les noms d'articles sont tronqués (« Cadenas la… » deux
   fois), la case « Compté » est hors écran et, une fois atteinte, on ne voit plus le nom. Toucher
   ailleurs ouvre la saisie d'une autre ligne avec « 0,00 » présélectionné : risque d'un comptage
   à zéro par mégarde. Même troncature dans « Consulter le stock » et « À recommander ».
4. **Transfert : le bon affiche la société, pas l'autre magasin.** « Recevoir de » et « Adresse de
   livraison » montrent « Quincaillerie Démo (fictif) » ; rien en tête du bon ne dit « Magasin 2 ».
5. **Coût affiché avec 6 décimales** (« 3 132,631579 Ar ») ; prix de vente avec « ,00 » sur les
   fiches et dans la liste des produits, alors que l'Ariary est réglé sans décimales.
6. **Après « Appliquer »** sous le filtre « Écarts à valider » : « Votre stock est actuellement
   vide ».
7. **Anglais résiduel** : « Partners/Vendors » (emplacement des fournisseurs), « This transfer has
   been created from: P00001 » dans l'historique du bon (ce second message est **corrigé après
   l'essai** dans la démonstration : il est maintenant en français).
8. **Le menu ⚙ propose des gestes ensuite refusés** ou réservés : « Dupliquer » sur une réception
   (magasinier), « Archiver » et « Supprimer » sur les articles (responsable). Les refus
   eux-mêmes n'ont pas été rejoués ici.

## Scan d'une réception (rejoué après l'essai)

`magasinier1`, lecture simulée au clavier : « Scanner », « Réceptions », bouton code-barres de la
carte `MAG1/IN/00001`, lecture de `2000000000299` (1 / 10, bouton « + 9 »), « ✓ », « Ok »
(« Le transfert sera validé. Continuer ? »), « Créer un reliquat » : retour à la liste, avec
`MAG1/IN/00002`.

## Gênes

- Sur un téléphone, « Valider » est caché dans le menu ⚙.
- Corriger une quantité reçue demande de toucher l'article, puis sa ligne, deux « Enregistrer »
  et le nuage.
- La liste d'articles n'a pas de cases à cocher : il faut connaître l'appui long pour imprimer.
- Après connexion on arrive sur la messagerie ; le magasinier a deux applications de stock
  (« Stock du magasin » et « Inventaire »).
- Choisir un article dans « Demander un transfert » ouvre une liste plein écran (avec les prix de
  vente) ; il a fallu toucher la case deux fois.
- `vendeur1` peut ouvrir, en tapant son adresse, l'écran « Réassort » avec les seuils de son
  magasin (lecture seule ; ceux de l'autre magasin ne sont pas visibles : 0 par appel technique).

## Non essayé

- L'appareil photo, et le scan des expéditions et de l'inventaire (voir ci-dessous pour les
  réceptions).
- Une vente qui déclenche un seuil automatique, la fenêtre de conflit d'inventaire, les retours,
  l'annulation d'un transfert, la création ou la modification d'un seuil, la génération d'un
  code-barres, la confirmation d'un brouillon de commande.
- L'impression sur papier et la lecture des codes imprimés.
- Le délai d'environ 35 secondes vu deux fois pendant l'essai du scan : **pas revu** ici.
