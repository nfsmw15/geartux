"""Einstellungen des Programms selbst (Autostart, Leistensymbol, Fenster)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from . import i18n
from .config import config_dir, write_atomic
from .i18n import tr

DEFAULTS: dict[str, Any] = {
    "language": "auto",
    "autostart": True,  # Dienst und Leistensymbol bei der Anmeldung starten
    "tray": True,  # Symbol im Infobereich
    "window_at_login": False,  # Fenster bei der Anmeldung öffnen
    "close_to_tray": True,  # Schließen blendet nur aus
    "taskbar": True,  # Fenster in der Leiste neben den anderen Programmen zeigen
    "battery_warning": True,
    "updates": True,  # täglich bei GitHub nach einer neuen Fassung sehen
    "overlay": "change",  # Einblendung für DPI und Mausprofil
    "overlay_corner": "bottom",
}
CHOICES = {
    "language": {"auto": tr("Wie der Desktop"), **i18n.available()},
    "overlay": {"change": tr("Kurz beim Umschalten"), "always": tr("Immer"), "off": tr("Nie")},
    "overlay_corner": {"bottom": tr("Unten Mitte"), "top": tr("Oben Mitte"), "top-left": tr("Oben links"), "top-right": tr("Oben rechts"),
                       "bottom-left": tr("Unten links"), "bottom-right": tr("Unten rechts")},
}  # fmt: skip


def load() -> dict[str, Any]:
    try:
        saved = json.loads((config_dir() / "app.json").read_text(encoding="utf-8"))
        out = {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}
        return {k: v if (v in CHOICES[k] if k in CHOICES else isinstance(v, bool)) else DEFAULTS[k] for k, v in out.items()}
    except (OSError, ValueError, AttributeError, TypeError):
        return dict(DEFAULTS)


def save(values: dict[str, Any]) -> None:
    write_atomic(config_dir() / "app.json", dict(values))


def _marker() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "geartux-wanted"


def want_service() -> None:
    """Das Fenster wurde geöffnet: bis zum Abmelden darf der Dienst laufen, auch ohne Autostart."""
    try:
        _marker().touch()
    except OSError:
        pass


def service_may_start() -> bool:
    return load()["autostart"] or _marker().exists()
