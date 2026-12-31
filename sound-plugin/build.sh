#!/bin/sh
# Baut den Mikrofonfilter nach $1/voice-<Maschine>.so
set -eu
cd "$(dirname "$0")"
cc -std=gnu11 -O3 -ffast-math -fno-finite-math-only -Wall -Wextra -fPIC -shared -s -fvisibility=hidden -o "$1/voice-$(uname -m).so" voice.c -lm
