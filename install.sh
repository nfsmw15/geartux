#!/bin/sh
# Installation für Fedora, Arch und openSUSE. Für Debian, Ubuntu und Mint gibt es das .deb.
#   sudo ./install.sh              installieren oder aktualisieren
#   sudo ./install.sh --uninstall  entfernen
set -eu
cd "$(dirname "$0")"
[ "$(id -u)" = 0 ] || { echo "Bitte mit sudo starten: sudo ./install.sh" >&2; exit 1; }
if [ "${1:-}" = --uninstall ]; then
    sh packaging/deactivate.sh
    rm -rf /usr/share/geartux
    rm -f /usr/bin/geartux /usr/lib/udev/rules.d/70-geartux.rules /usr/lib/modules-load.d/geartux.conf \
        /usr/lib/systemd/user/geartux.service /usr/share/applications/geartux.desktop \
        /usr/share/icons/hicolor/scalable/apps/geartux.svg \
        /usr/share/polkit-1/actions/io.github.nfsmw15.geartux.policy
    rm -f /etc/xdg/autostart/geartux.desktop /usr/share/icons/hicolor/48x48/apps/geartux.png \
        /usr/share/icons/hicolor/128x128/apps/geartux.png
    rm -rf /usr/share/gnome-shell/extensions/geartux@geartux \
        /usr/share/gnome-shell/extensions/geartux-legacy@geartux
    echo "GearTux wurde entfernt."
    exit 0
fi
if command -v dnf >/dev/null; then
    dnf install -y python3-pyqt6 python3-pillow python3-pyusb dejavu-sans-fonts xprop spacenavd pulseaudio-utils
elif command -v pacman >/dev/null; then
    pacman -S --needed --noconfirm python-pyqt6 python-pillow python-pyusb ttf-dejavu xorg-xprop libpulse
elif command -v zypper >/dev/null; then
    zypper --non-interactive install python3-PyQt6 python3-Pillow python3-pyusb dejavu-fonts xprop spacenavd pulseaudio-utils
else
    echo "Paketverwaltung unbekannt. Nötig sind PyQt6, Pillow und pyusb für Python 3." >&2
fi
rm -rf /usr/share/geartux
sh packaging/stage.sh ""
sh packaging/activate.sh
systemctl enable --now spacenavd.service >/dev/null 2>&1 ||
    echo "Für eine SpaceMouse fehlt noch spacenavd (unter Arch im AUR)."
echo "Fertig. GearTux steht im Startmenü und startet nach jeder Anmeldung von selbst."
