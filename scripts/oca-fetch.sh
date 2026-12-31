#!/usr/bin/env bash
# Recopie dans oca/ les modules listés dans oca/modules.txt, chacun à son commit.
# À lancer dans Git Bash, un terminal Linux ou macOS. Aucun module n'est modifié à la main.
set -euo pipefail

racine="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
travail="$(mktemp -d)"
trap 'rm -rf "$travail"' EXIT

while read -r depot module commit; do
    [[ -z "$depot" || "$depot" == \#* ]] && continue
    if [[ ! "$depot" =~ ^[a-z0-9-]+$ || ! "$module" =~ ^[a-z0-9_]+$ \
          || ! "$commit" =~ ^[0-9a-f]{40}$ ]]; then
        echo "ERREUR : ligne incorrecte dans oca/modules.txt : $depot $module $commit" >&2
        exit 1
    fi
    echo "$module ($depot, $commit)"
    copie="$travail/$module"
    git init -q "$copie"
    # Les fichiers sont copiés à l'octet près, avec des chemins longs sous Windows.
    git -C "$copie" config core.autocrlf false
    git -C "$copie" config core.longpaths true
    git -C "$copie" remote add origin "https://github.com/OCA/$depot.git"
    git -C "$copie" sparse-checkout set "$module"
    git -C "$copie" fetch -q --depth 1 --filter=blob:none origin "$commit"
    git -C "$copie" checkout -q FETCH_HEAD
    if [[ ! -f "$copie/$module/__manifest__.py" ]]; then
        echo "ERREUR : $module est introuvable dans $depot à ce commit." >&2
        exit 1
    fi
    rm -rf "${racine:?}/oca/$module"
    cp -R "$copie/$module" "$racine/oca/$module"
done < <(tr -d '\r' < "$racine/oca/modules.txt")
