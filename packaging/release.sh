#!/bin/sh
# Läuft nur bei GitHub Actions: legt die Veröffentlichung an und hängt das Paket an.
set -eu
version=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' geartux/__init__.py)
tag="v$version"
exists() { gh release view "$tag" >/dev/null 2>&1; }

if [ "$GITHUB_REF_TYPE" = branch ] && exists; then
    echo "$tag ist schon veröffentlicht"
    exit 0
fi
awk -v v="## $version" '$0 == v {on=1; next} /^## / {on=0} on' CHANGELOG.md > notes.md
grep -q . notes.md || { echo "Zu $version steht nichts in CHANGELOG.md" >&2; exit 1; }
# Auf der Webseite angelegte Veröffentlichungen gibt es hier schon, dann kommt nur das Paket dazu
exists || gh release create "$tag" --target "$GITHUB_SHA" --title "GearTux $version" --notes-file notes.md "dist/geartux_${version}_all.deb"
gh release upload "$tag" "dist/geartux_${version}_all.deb" --clobber
