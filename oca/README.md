# Modules OCA

Modules de l'[Odoo Community Association](https://github.com/OCA), copiés **sans modification**
depuis la branche `18.0`. Ce dossier est monté sur `/mnt/oca`.

| Module | Version | Dépôt | Commit | Licence |
|---|---|---|---|---|
| `stock_barcodes` | 18.0.1.6.4 | [stock-logistics-barcode](https://github.com/OCA/stock-logistics-barcode) | `6be42a49f0768976bd0598329606a63b5cbbca9c` | AGPL-3 |
| `stock_move_line_qty_picked` | 18.0.1.5.0 | [stock-logistics-workflow](https://github.com/OCA/stock-logistics-workflow) | `d198f0fdc686eb9daf5fc125769b58ad576b188d` | AGPL-3 |
| `web_widget_numeric_step` | 18.0.1.0.2 | [web](https://github.com/OCA/web) | `623fd5ea0a689eddef92721582d419ae9ffbfc05` | AGPL-3 |

`stock_barcodes` dépend des deux autres. Un seul module maison en dépend,
`addons/quincaillerie_scan`, lui aussi sous AGPL-3. `quincaillerie`, sous LGPL-3, ne doit jamais
en dépendre. L'AGPL demande de proposer le code source aux utilisateurs du serveur : le dépôt
public y répond, tant que le serveur fait tourner ce qui y est publié.

## Mettre à jour

1. Changer le commit dans `modules.txt` (une ligne par module : dépôt, module, commit complet).
2. Lancer le script, dans Git Bash sous Windows. Il remplace chaque dossier par la copie du
   commit demandé :

   ```bash
   bash scripts/oca-fetch.sh
   ```

3. Relire le `git diff` de `oca/`, en particulier les fichiers `security/`, les `sudo()` et les
   méthodes que `addons/quincaillerie_scan/models/` complète.
4. Relancer tous les tests, corriger le tableau ci-dessus, puis versionner le tout.

Ne pas modifier ces copies : la mise à jour suivante effacerait le changement. Les adaptations
vont dans `quincaillerie_scan`.
