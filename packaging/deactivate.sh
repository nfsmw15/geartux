#!/bin/sh
# Vor der Deinstallation: Dienst beenden und Autostart entfernen.
if [ -d /run/systemd/system ]; then
    for dir in /run/user/[0-9]*; do
        [ -S "$dir/bus" ] || continue
        name=$(id -nu "${dir##*/}" 2>/dev/null) || continue
        timeout 15 systemctl --user --machine="$name@.host" stop geartux.service >/dev/null 2>&1 || true
        # Die Erweiterung liegt im persönlichen Ordner von Mumble
        home=$(getent passwd "$name" | cut -d: -f6)
        for dir2 in "$home/.local/share" "$home/.var/app/info.mumble.Mumble/data"; do
            runuser -u "$name" -- rm -f "$dir2/Mumble/Mumble/Plugins/libgeartux-mumble.so" "$dir2/Mumble/Mumble/Plugins/geartux/qt5.so" 2>/dev/null || true
            runuser -u "$name" -- rmdir "$dir2/Mumble/Mumble/Plugins/geartux" 2>/dev/null || true
        done
    done
fi
systemctl --global disable geartux.service >/dev/null 2>&1 || true
exit 0
