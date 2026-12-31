"""Kommandozeile. Ohne Argumente startet die Oberfläche."""

from __future__ import annotations

import argparse
import json
import socket
import sys
from typing import Any

from . import __version__, prefs
from .config import socket_path
from .i18n import LANGUAGE, tr

ENGLISH = {"mic": "mikrofon", "sound": "ton", "away": "abwesend", "room": "raum"}  # die Befehle gehen in beiden Sprachen


def call(method: str, **params: Any) -> Any:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(str(socket_path()))
    except OSError:
        raise SystemExit(tr("Der GearTux-Dienst läuft nicht. Oberfläche öffnen oder: systemctl --user start geartux"))
    with s, s.makefile("rw", encoding="utf-8") as f:
        f.write(json.dumps({"id": 1, "method": method, "params": params}) + "\n")
        f.flush()
        r = json.loads(f.readline())
    if "error" in r:
        raise SystemExit(tr("Fehler: {}", r['error']))
    return r["result"]


def find(text: str) -> str:
    hits = [d for d in call("status")["devices"] if text.lower() in (d["id"] + " " + d["name"]).lower()]
    if len(hits) != 1:
        raise SystemExit(tr("{} Geräte passen zu {!r}, siehe: geartux list", len(hits), text))
    return hits[0]["id"]


def parse_value(kind: str, text: str) -> Any:
    if kind == "effect":
        return {"effect": 0} if text in ("off", "aus") else {"effect": 1, "color": text}
    if kind == "toggle":
        return {"an": True, "on": True, "aus": False, "off": False}.get(text, text)
    if kind == "eq":
        return [int(x) for x in text.split(",")]
    try:
        return int(text)
    except ValueError:
        return text


def main() -> None:
    p = argparse.ArgumentParser(prog="geartux", description=tr("Logitech-Geräte unter Linux verwalten"))
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("gui", help=tr("Oberfläche öffnen (Standard)"))
    s.add_argument("--login", action="store_true", help=argparse.SUPPRESS)  # Aufruf bei der Anmeldung
    sub.add_parser("may-start")
    s = sub.add_parser("overlay")  # von der Oberfläche gestartet
    s.add_argument("--preview", action="store_true")
    sub.add_parser("demo", help=tr("Oberfläche mit simulierten Geräten"))
    sub.add_parser("daemon", help=tr("Hintergrunddienst"), add_help=False)
    sub.add_parser("list", help=tr("Geräte und Hinweise anzeigen"))
    s = sub.add_parser("show", help=tr("Einstellungen eines Geräts"))
    s.add_argument("device")
    s = sub.add_parser("set", help=tr("Einstellung ändern, z. B.: set g502 dpi 1600"))
    for name in ("device", "control", "value"):
        s.add_argument(name)
    s = sub.add_parser("led-test", help=tr("LEDs der Reihe nach durchschalten"))
    s.add_argument("device")
    for name, title, what in (("teamspeak", "TeamSpeak 3", ["mikrofon", "ton", "abwesend", "raum"]),
                              ("teamspeak6", "TeamSpeak 6", ["mikrofon", "ton", "abwesend"]), ("mumble", "Mumble", ["mikrofon", "ton", "raum"])):  # fmt: skip
        s = sub.add_parser(name, help=tr("In {} umschalten", title) + (tr(" oder den Raum wechseln, z. B.: {} raum Werkstatt", name) if "raum" in what else ""))
        s.add_argument("what", choices=[*what, *(k for k, v in ENGLISH.items() if v in what)], metavar="|".join(what if LANGUAGE == "de" else [k for k, v in ENGLISH.items() if v in what]))
        s.add_argument("room", nargs="*", help=tr("Name des Raums"))
    a, rest = p.parse_known_args()
    if rest and a.cmd != "daemon":
        p.error(tr("unbekannte Argumente: {}", ' '.join(rest)))

    if a.cmd in (None, "gui", "demo"):
        from .gui.app import run

        raise SystemExit(run(demo=a.cmd == "demo", login=getattr(a, "login", False)))
    if a.cmd == "overlay":
        from .gui.overlay import run as overlay

        raise SystemExit(overlay(a.preview))
    if a.cmd == "may-start":  # ExecCondition des Dienstes
        raise SystemExit(0 if prefs.service_may_start() else 1)
    if a.cmd == "daemon":
        from .daemon import main as daemon

        daemon(rest)
    elif a.cmd == "list":
        st = call("status")
        for d in st["devices"]:
            b = d["battery"]
            extra = tr("  Akku {} %", b['percent']) if b and b["percent"] is not None else ""
            print(f"{d['id']:<14} {d['name']}{extra}{'' if d['online'] else '  (' + tr('getrennt') + ')'}")
        for i in st["issues"]:
            print(tr("Problem:"), i, file=sys.stderr)
        for u in st["unsupported"]:
            print(tr("Nicht steuerbar:"), u, file=sys.stderr)
    elif a.cmd == "show":
        for c in call("device", dev_id=find(a.device))["controls"]:
            rng = f"[{c['min']}..{c['max']} {c['unit']}]" if c["kind"] in ("range", "eq") else ""
            rng = rng or ", ".join(str(x["value"]) for x in c["choices"])
            print(f"{c['id']:<16} {c['label']:<28} {c['value']!s:<20} {rng}")
    elif a.cmd == "set":
        dev = find(a.device)
        c = next((c for c in call("device", dev_id=dev)["controls"] if c["id"] == a.control), None)
        if not c:
            raise SystemExit(tr("Keine Einstellung {!r}, siehe: geartux show {}", a.control, a.device))
        print(call("set_control", dev_id=dev, control=a.control, value=parse_value(c["kind"], a.value)))
    elif a.cmd in ("teamspeak", "teamspeak6", "mumble"):
        print(call("voice", program=a.cmd, what=ENGLISH.get(a.what, a.what), room=" ".join(a.room)))
    elif a.cmd == "led-test":
        call("led_test", dev_id=find(a.device))


if __name__ == "__main__":
    main()
