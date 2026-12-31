#!/bin/sh
# Baut die Erweiterung nach $1/mumble-<Maschine>.so und den Teil für den Raumbaum nach $1/mumble-qt5-<Maschine>.so.
# Letzterer braucht die Entwicklungsdateien von Qt 5 (qtbase5-dev). Verknüpft wird nicht: Qt bringt Mumble selbst mit.
set -eu
cd "$(dirname "$0")"
cc -std=gnu11 -O2 -Wall -Wextra -fPIC -shared -s -fvisibility=hidden -pthread -o "$1/mumble-$(uname -m).so" geartux.c -ldl
# shellcheck disable=SC2046
c++ -std=c++17 -O2 -Wall -Wextra -fPIC -shared -s -fvisibility=hidden -pthread \
    $(pkg-config --cflags Qt5Widgets) -o "$1/mumble-qt5-$(uname -m).so" tree.cpp
