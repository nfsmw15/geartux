#!/bin/sh
# Baut dist/geartux_<Version>_all.deb
set -eu
cd "$(dirname "$0")/.."
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' geartux/__init__.py)
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT
umask 022
chmod 755 "$root"
sh packaging/stage.sh "$root"
[ -e "$root/usr/share/geartux/geartux/mumble-qt5-$(uname -m).so" ] || { echo "Zum Bauen fehlen g++, pkg-config oder qtbase5-dev." >&2; exit 1; }
[ -e "$root/usr/share/geartux/geartux/voice-$(uname -m).so" ] || { echo "Der Mikrofonfilter wurde nicht gebaut." >&2; exit 1; }
install -Dm644 LICENSE "$root/usr/share/doc/geartux/copyright"
{ echo; echo "mumble-plugin/MumblePlugin.h:"; cat mumble-plugin/LICENSE.mumble; } >> "$root/usr/share/doc/geartux/copyright"
install -Dm644 README.md "$root/usr/share/doc/geartux/README.md"
mkdir "$root/DEBIAN"
echo /etc/xdg/autostart/geartux.desktop > "$root/DEBIAN/conffiles"
cat > "$root/DEBIAN/control" <<EOF
Package: geartux
Version: $version
Section: utils
Priority: optional
Architecture: all
Maintainer: GearTux <geartux@localhost>
Installed-Size: $(du -sk "$root/usr" | cut -f1)
Depends: python3 (>= 3.10), python3-pyqt6, python3-pil, python3-usb, python3-websocket, python3-secretstorage, libxcb-cursor0, udev, systemd, kmod, fonts-dejavu-core, x11-utils, spacenavd, pulseaudio-utils
Recommends: pkexec | policykit-1, qt6-wayland, playerctl, iputils-ping
Conflicts: logipilot, pultwerk
Replaces: logipilot, pultwerk
Description: Logitech device manager (Verwaltung für Logitech-Geräte)
 Stellt Mäuse (DPI, Abtastrate, Tasten, LEDs), Tastaturen (G-Tasten,
 Beleuchtung, G19-Display) und Headsets (Mithörton, Equalizer, Akku) ein
 und testet Tasten und LEDs. Startet nach der Anmeldung von selbst.
EOF
{ echo '#!/bin/sh'; echo '[ "$1" = configure ] || exit 0'; tail -n +2 packaging/activate.sh; } > "$root/DEBIAN/postinst"
{ echo '#!/bin/sh'; echo '[ "$1" = remove ] || exit 0'; tail -n +2 packaging/deactivate.sh; } > "$root/DEBIAN/prerm"
cat > "$root/DEBIAN/postrm" <<'EOF'
#!/bin/sh
# Von Python erzeugte Zwischendateien
[ "$1" = remove ] && rm -rf /usr/share/geartux
[ -d /run/udev ] && udevadm control --reload 2>/dev/null
exit 0
EOF
chmod 755 "$root/DEBIAN/postinst" "$root/DEBIAN/prerm" "$root/DEBIAN/postrm"
mkdir -p dist
dpkg-deb --root-owner-group -Zxz --build "$root" "dist/geartux_${version}_all.deb"
