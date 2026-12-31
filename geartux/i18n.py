"""Sprache der Texte. Im Quelltext stehen sie auf Deutsch, Übersetzungen liegen als JSON in lang/ (Deutsch -> andere Sprache).

Die Sprache steht beim Start fest: Viele Texte entstehen schon beim Laden der Module. Wer sie wechselt, startet neu.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .config import config_dir, write_atomic

FOLDER = Path(__file__).with_name("lang")
SYSTEM_FILES = ("/etc/default/locale", "/etc/locale.conf")


def _from_environment() -> str:
    return next((v for k in ("LC_ALL", "LC_MESSAGES", "LANG") if (v := os.environ.get(k))), "")


def _from_system() -> str:
    """Der Hintergrunddienst startet vor dem Desktop, ihm fehlt oft die Sprache der Sitzung."""
    for path in SYSTEM_FILES:
        try:
            if m := re.search(r'^LANG="?([\w.@-]+)', Path(path).read_text(encoding="utf-8"), re.MULTILINE):
                return m[1]
        except (OSError, ValueError):
            pass
    return ""


def _settings() -> dict:
    try:
        saved = json.loads((config_dir() / "app.json").read_text(encoding="utf-8"))
        return saved if isinstance(saved, dict) else {}
    except (OSError, ValueError):
        return {}


def _found_file() -> Path:
    return config_dir() / "language"


def _found() -> str:
    try:
        return _found_file().read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return ""


def available() -> dict[str, str]:
    """Kürzel -> Name der Sprache in ihr selbst."""
    out = {"de": "Deutsch"}
    for path in sorted(FOLDER.glob("*.json")):
        out[path.stem] = json.loads(path.read_text(encoding="utf-8"))["name"]
    return out


def _is_neutral(name: str) -> bool:
    return name.split(".")[0] in ("", "C", "POSIX")


def adopt_desktop() -> bool:
    """Nur für die Oberfläche: Sprache des Desktops merken. True, wenn dafür ein Neustart nötig ist."""
    name = _from_environment()
    if os.environ.get("GEARTUX_LANG") or _settings().get("language") in available() or _is_neutral(name) or name == _found():
        return False
    try:
        write_atomic(_found_file(), name)
    except OSError:
        return False
    return choose() != LANGUAGE


def choose() -> str:
    known, saved = {"de", *(p.stem for p in FOLDER.glob("*.json"))}, _settings()
    for want in (os.environ.get("GEARTUX_LANG"), saved.get("language")):
        if want in known:
            return str(want)
    name = _found() or _from_environment()  # was die Oberfläche auf dem Desktop vorfand, gilt auch für den Dienst
    if _is_neutral(name):
        name = _from_system()
    code = re.split(r"[_.@]", name)[0].lower()
    return code if code in known else "en"


def load(language: str) -> dict[str, str]:
    return {} if language == "de" else json.loads((FOLDER / f"{language}.json").read_text(encoding="utf-8"))["texts"]


LANGUAGE = choose()
TEXTS = load(LANGUAGE)


def tr(text: str, *values: object) -> str:
    text = TEXTS.get(text, text)
    return text.format(*values) if values else text


def decimal(text: str) -> str:
    """Zahl mit dem Dezimalzeichen der Sprache."""
    return text.replace(".", ",") if LANGUAGE == "de" else text
