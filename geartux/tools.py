"""Werkzeuge bekannter Programme mit ihren voreingestellten Tastenkürzeln.

Quellen: SolidCraft docs/book/src/guide/shortcuts.md, FreeCAD src/Mod/Sketcher/Gui und src/Gui/CommandView.cpp.
KeePassXC docs/topics/KeyboardShortcuts.adoc und src/main.cpp, KeePass Help Center, Mumble src/mumble/main.cpp.
Ein Eintrag mit „$ “ davor ist ein Befehl statt einer Tastenfolge und wirkt aus jedem Programm heraus.
Wer im Programm eigene Kürzel vergeben hat, trägt sie unter „Tasten / Makro“ ein.
"""

from __future__ import annotations

from .i18n import tr
from .space import FUNCTIONS

Tool = tuple[str, str, str]  # Gruppe, Name, Tastenfolge

CATALOG: dict[str, tuple[str, list[Tool]]] = {
    "solidcraft": ("SolidCraft", [
        ("Skizze", "Linie", "l"), ("Skizze", "Rechteck", "r"), ("Skizze", "Kreis", "c"),
        ("Skizze", "Bemaßung", "d"), ("Skizze", "Trimmen", "t"), ("Skizze", "Versatz", "o"),
        ("Skizze", "Projizieren", "p"), ("Skizze", "Konstruktionslinie", "x"),
        ("Modell", "Extrudieren", "e"), ("Modell", "Drücken/Ziehen", "q"), ("Modell", "Abrunden", "f"),
        ("Modell", "Bohrung", "h"), ("Modell", "Verschieben/Kopieren", "m"), ("Modell", "Gelenk", "j"),
        ("Modell", "Messen", "i"), ("Modell", "Darstellung", "a"), ("Modell", "Ein-/Ausblenden", "v"),
        ("Ansicht", "Vorn", "ctrl+1"), ("Ansicht", "Hinten", "ctrl+2"), ("Ansicht", "Links", "ctrl+3"),
        ("Ansicht", "Rechts", "ctrl+4"), ("Ansicht", "Oben", "ctrl+5"), ("Ansicht", "Unten", "ctrl+6"),
        ("Ansicht", "Isometrisch", "ctrl+7"), ("Ansicht", "Senkrecht auf Auswahl", "ctrl+8"),
        ("Ansicht", "Ausgangsansicht", "home"), ("Ansicht", "Alles einpassen", "end"),
        ("Allgemein", "Befehl suchen", "s"), ("Allgemein", "Rückgängig", "ctrl+z"),
        ("Allgemein", "Wiederholen", "ctrl+shift+z"), ("Allgemein", "Speichern", "ctrl+s"),
        ("Allgemein", "Löschen", "delete"), ("Allgemein", "Abbrechen", "esc"),
    ]),
    "freecad": ("FreeCAD", [
        ("Skizze", "Linie", "g, l"), ("Skizze", "Linienzug", "g, m"), ("Skizze", "Kreis", "g, c"),
        ("Skizze", "Kreis durch 3 Punkte", "g, 3, c"), ("Skizze", "Bogen", "g, a"), ("Skizze", "Rechteck", "g, r"),
        ("Skizze", "Rechteck aus der Mitte", "g, v"), ("Skizze", "Langloch", "g, s"), ("Skizze", "Punkt", "g, y"),
        ("Skizze", "Trimmen", "g, t"), ("Skizze", "Verlängern", "g, q"), ("Skizze", "Abrunden", "g, f, f"),
        ("Skizze", "Fase", "g, f, c"), ("Skizze", "Externe Geometrie", "g, x"), ("Skizze", "Versatz", "z, t"),
        ("Bemaßung", "Bemaßung", "d"), ("Bemaßung", "Abstand", "k, d"), ("Bemaßung", "Waagerecht", "l"),
        ("Bemaßung", "Senkrecht", "i"), ("Bemaßung", "Radius", "k, r"), ("Bemaßung", "Durchmesser", "k, o"),
        ("Bemaßung", "Winkel", "k, a"),
        ("Bedingung", "Horizontal", "h"), ("Bedingung", "Vertikal", "v"), ("Bedingung", "Parallel", "p"),
        ("Bedingung", "Rechtwinklig", "n"), ("Bedingung", "Tangential", "t"), ("Bedingung", "Gleich", "e"),
        ("Bedingung", "Symmetrisch", "s"),
        ("Ansicht", "Vorn", "1"), ("Ansicht", "Oben", "2"), ("Ansicht", "Rechts", "3"), ("Ansicht", "Hinten", "4"),
        ("Ansicht", "Unten", "5"), ("Ansicht", "Links", "6"), ("Ansicht", "Isometrisch", "0"),
        ("Ansicht", "Alles einpassen", "v, f"), ("Ansicht", "Auswahl einpassen", "v, s"),
        ("Allgemein", "Rückgängig", "ctrl+z"), ("Allgemein", "Wiederholen", "ctrl+y"),
        ("Allgemein", "Speichern", "ctrl+s"),
    ]),
    "blender": ("Blender", [
        ("Bearbeiten", "Bewegen", "g"), ("Bearbeiten", "Drehen", "r"), ("Bearbeiten", "Skalieren", "s"),
        ("Bearbeiten", "Extrudieren", "e"), ("Bearbeiten", "Fläche einsetzen", "i"),
        ("Bearbeiten", "Abschrägen", "ctrl+b"), ("Bearbeiten", "Schleifenschnitt", "ctrl+r"),
        ("Bearbeiten", "Messer", "k"), ("Bearbeiten", "Fläche füllen", "f"),
        ("Bearbeiten", "Duplizieren", "shift+d"), ("Bearbeiten", "Bearbeitungsmodus", "tab"),
        ("Ansicht", "Vorn", "kp1"), ("Ansicht", "Rechts", "kp3"), ("Ansicht", "Oben", "kp7"),
        ("Ansicht", "Kamera", "kp0"), ("Ansicht", "Perspektive/Orthogonal", "kp5"),
        ("Ansicht", "Auswahl einpassen", "kpdot"),
        ("Allgemein", "Rückgängig", "ctrl+z"), ("Allgemein", "Wiederholen", "ctrl+shift+z"),
        ("Allgemein", "Speichern", "ctrl+s"), ("Allgemein", "Bild rendern", "f12"),
    ]),
    "keepassxc": ("KeePassXC", [
        ("Überall", "Alle Datenbanken sperren", "$ keepassxc --lock"),
        ("Eintrag", "Auto-Type", "ctrl+shift+v"), ("Eintrag", "Benutzername kopieren", "ctrl+b"),
        ("Eintrag", "Passwort kopieren", "ctrl+c"), ("Eintrag", "TOTP kopieren", "ctrl+t"),
        ("Eintrag", "Adresse kopieren", "ctrl+u"), ("Eintrag", "Adresse öffnen", "ctrl+shift+u"),
        ("Eintrag", "Neuer Eintrag", "ctrl+n"), ("Eintrag", "Bearbeiten", "ctrl+e"),
        ("Allgemein", "Suchen", "ctrl+f"), ("Allgemein", "Datenbank sperren", "ctrl+l"),
        ("Allgemein", "Speichern", "ctrl+s"), ("Allgemein", "Fenster verstecken", "ctrl+shift+m"),
    ]),
    "keepass": ("KeePass", [
        ("Überall", "Globales Auto-Type", "$ keepass2 --auto-type"),
        ("Überall", "Alle Datenbanken sperren", "$ keepass2 --lock-all"),
        ("Eintrag", "Auto-Type", "ctrl+v"),
    ]),
    "mumble": ("Mumble", [
        ("Überall", "Mikrofon stumm/an", "$ geartux mumble mikrofon"),
        ("Überall", "Ton und Mikrofon stumm/an", "$ geartux mumble ton"),
    ]),
    "teamspeak": ("TeamSpeak", [
        ("Version 3", "Mikrofon stumm/an", "$ geartux teamspeak mikrofon"),
        ("Version 3", "Ton stumm/an", "$ geartux teamspeak ton"),
        ("Version 3", "Abwesend/da", "$ geartux teamspeak abwesend"),
        ("Version 6", "Mikrofon stumm/an", "$ geartux teamspeak6 mikrofon"),
        ("Version 6", "Ton stumm/an", "$ geartux teamspeak6 ton"),
        ("Version 6", "Abwesend/da", "$ geartux teamspeak6 abwesend"),
    ]),
}  # fmt: skip


def for_program(program: str | None) -> list[tuple[str, str, str]]:
    """(Beschriftung in der Liste, deutscher Name, Tastenfolge). Ohne bekanntes Programm: alles, mit Programmname."""
    known = [k for k in CATALOG if program and k in program]
    known = [k for k in known if not any(k != other and k in other for other in known)]  # keepassxc ist nicht keepass
    out = []
    for key in known or CATALOG:
        title, items = CATALOG[key]
        for group, name, seq in items:
            shown = f"{tr(group)}: {tr(name)}"
            out.append((shown if known else f"{tr(title)} · {shown}", name, seq))
    return out


def action_of(name: str, seq: str) -> dict:
    kind, value = ("command", seq[2:]) if seq.startswith("$ ") else ("keys", seq)
    return {"type": kind, "value": value, "label": name}


def describe_action(a: dict | None) -> str:
    if not a:
        return "–"
    if a["type"] == "space":
        return FUNCTIONS[a["value"]][1]
    if a["type"] == "pass":
        return tr("nur das Programm")
    return {"keys": tr(a.get("label") or "") or a["value"], "text": tr("„{}“", a['value']), "command": tr(a.get("label") or "") or f"▸ {a['value']}"}[a["type"]]
