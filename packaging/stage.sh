#!/bin/sh
# Legt alle Dateien unter dem Zielordner $1 ab. Genutzt vom .deb und von install.sh.
set -eu
src=$(cd "$(dirname "$0")/.." && pwd)
to=$1
app=$to/usr/share/geartux
mkdir -p "$app"
(cd "$src" && find geartux -type f \( -name '*.py' -o -name '*.png' -o -name '*.json' \)) | while read -r f; do
    install -Dm644 "$src/$f" "$app/$f"
done
# Erweiterung für Mumble, GearTux legt sie bei Bedarf in dessen persönlichen Ordner
sh "$src/mumble-plugin/build.sh" "$app/geartux" || echo "Ohne C++-Compiler und Qt-5-Entwicklungsdateien geht Mumble nur eingeschränkt." >&2
sh "$src/sound-plugin/build.sh" "$app/geartux" || echo "Ohne C-Compiler fehlt der Mikrofonfilter." >&2
chmod 644 "$app/geartux/"*.so 2>/dev/null || true
install -Dm755 "$src/data/geartux.sh" "$to/usr/bin/geartux"
install -Dm755 "$src/data/install-update" "$app/install-update"
install -Dm644 "$src/data/geartux.policy" "$to/usr/share/polkit-1/actions/io.github.nfsmw15.geartux.policy"
install -Dm644 "$src/data/70-geartux.rules" "$to/usr/lib/udev/rules.d/70-geartux.rules"
install -Dm644 "$src/data/geartux-modules.conf" "$to/usr/lib/modules-load.d/geartux.conf"
install -Dm644 "$src/data/geartux.service" "$to/usr/lib/systemd/user/geartux.service"
install -Dm644 "$src/data/geartux.desktop" "$to/usr/share/applications/geartux.desktop"
install -Dm644 "$src/data/geartux.svg" "$to/usr/share/icons/hicolor/scalable/apps/geartux.svg"
install -Dm644 "$src/data/geartux-autostart.desktop" "$to/etc/xdg/autostart/geartux.desktop"
for size in 48 128; do
    install -Dm644 "$src/data/geartux-$size.png" "$to/usr/share/icons/hicolor/${size}x$size/apps/geartux.png"
done
for ext in geartux@geartux geartux-legacy@geartux; do
    for f in metadata.json extension.js; do
        install -Dm644 "$src/data/gnome/$ext/$f" "$to/usr/share/gnome-shell/extensions/$ext/$f"
    done
done
