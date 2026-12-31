"""Übersetzungen: vollständig, mit passenden Platzhaltern, und die Wahl der Sprache."""

import ast
import json
import os
import re
import string
import subprocess
import sys
from pathlib import Path

import pytest

from geartux import i18n, tools

SOURCE = Path(i18n.__file__).parent
SAME = {"Token-ID", "Down / Up"}  # in beiden Sprachen gleich


def used_texts():
    for path in SOURCE.rglob("*.py"):
        for x in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(x, ast.Call) and isinstance(x.func, ast.Name) and x.func.id == "tr":
                args = [x.args[0].body, x.args[0].orelse] if isinstance(x.args[0], ast.IfExp) else [x.args[0]]
                yield from ((path.name, a.value, len(x.args) - 1) for a in args if isinstance(a, ast.Constant))
    for title, items in tools.CATALOG.values():
        yield from (("tools.py", t, 0) for t in (title, *(t for row in items for t in row[:2])))


def fields(text):
    return [f"{conv or ''}{spec or ''}" for _t, name, spec, conv in string.Formatter().parse(text) if name is not None]


@pytest.mark.parametrize("path", sorted((SOURCE / "lang").glob("*.json")), ids=lambda p: p.stem)
def test_translation_is_complete(path):
    texts = json.loads(path.read_text(encoding="utf-8"))["texts"]
    used = list(used_texts())
    known_names = {t for _f, t, _n in used if t.isascii() and t not in texts}
    assert not [(f, t) for f, t, _n in used if t not in texts and not t.isascii()]
    # Was gleich bleibt, sind Namen und Fachwörter
    assert not [t for t in known_names if re.search(r"\b(der|die|das|und|nicht|kein|ist|von|bis|im|am|auf|mit)\b", t)]
    for _f, text, n in used:
        if n:
            other = texts.get(text, text)
            assert len(fields(text)) == n, text
            assert sorted(fields(other)) == sorted(fields(text)), text
            other.format(*[1.0 if "f" in s else 1 for s in fields(text)])
    assert not set(texts) - {t for _f, t, _n in used}


def run(code, tmp_path, **env):
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("LC_", "LANG", "GEARTUX"))}
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=SOURCE.parent,
                       env={**clean, "XDG_CONFIG_HOME": str(tmp_path), **env})  # fmt: skip
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


SHOW = "from geartux import i18n; i18n.SYSTEM_FILES = (); print(i18n.choose())"


def test_language_choice(tmp_path):
    assert run(SHOW, tmp_path, LANG="de_AT.UTF-8") == "de"
    assert run(SHOW, tmp_path, LANG="fr_FR.UTF-8") == "en"
    assert run(SHOW, tmp_path, LANG="en_US.UTF-8", LC_ALL="de_DE.UTF-8") == "de"
    assert run(SHOW, tmp_path, LANG="C.UTF-8") == "en"
    adopt = "from geartux import i18n; print(i18n.adopt_desktop(), i18n.adopt_desktop())"
    assert run(adopt, tmp_path, LANG="de_DE.UTF-8") == "False False"
    assert run(SHOW, tmp_path, LANG="C") == "de"  # der Dienst ohne eigene Sprache folgt dem Desktop
    assert run(adopt, tmp_path, LANG="en_GB.UTF-8") == "True False"
    assert run(SHOW, tmp_path, LANG="de_DE.UTF-8") == "en"
    (tmp_path / "geartux/app.json").write_text('{"language": "de"}')
    assert run(SHOW, tmp_path, LANG="en_GB.UTF-8") == "de"
    assert run(adopt, tmp_path, LANG="fr_FR.UTF-8") == "False False"


def test_english_everywhere(tmp_path):
    code = ("from geartux import lcd, keys, tools, prefs; print(lcd.PAGES['clock'], keys.pretty('strg+z'), lcd._size(2.5e9), "
            "tools.describe_action(tools.action_of('Linie', 'l')), prefs.CHOICES['overlay']['off'])")  # fmt: skip
    assert run(code, tmp_path, GEARTUX_LANG="en") == "Clock Ctrl+Z 2.5 GB Line Never"
    assert run(code, tmp_path, GEARTUX_LANG="de") == "Uhr Strg+Z 2,5 GB Linie Nie"
