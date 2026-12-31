"""Tastentabelle (evdev <-> USB-HID) und Zeichenbelegungen für Textmakros."""

from __future__ import annotations

from .i18n import tr

# name: (evdev-Code, HID-Usage oder 0, Beschriftung)
KEYS: dict[str, tuple[int, int, str]] = {
    "esc": (1, 0x29, "Esc"),
    "minus": (12, 0x2D, "ß / -"),
    "equal": (13, 0x2E, "´ / ="),
    "backspace": (14, 0x2A, tr("Rücktaste")),
    "tab": (15, 0x2B, "Tab"),
    "leftbrace": (26, 0x2F, "Ü / ["),
    "rightbrace": (27, 0x30, "+ / ]"),
    "enter": (28, 0x28, "Enter"),
    "semicolon": (39, 0x33, "Ö / ;"),
    "apostrophe": (40, 0x34, "Ä / '"),
    "grave": (41, 0x35, "^ / `"),
    "backslash": (43, 0x31, "# / \\"),
    "comma": (51, 0x36, ","),
    "dot": (52, 0x37, "."),
    "slash": (53, 0x38, "- / /"),
    "102nd": (86, 0x64, "< >"),
    "space": (57, 0x2C, tr("Leertaste")),
    "capslock": (58, 0x39, tr("Feststelltaste")),
    "numlock": (69, 0x53, "Num"),
    "scrolllock": (70, 0x47, tr("Rollen-Taste")),
    "sysrq": (99, 0x46, tr("Druck")),
    "pause": (119, 0x48, "Pause"),
    "home": (102, 0x4A, tr("Pos1")),
    "up": (103, 0x52, tr("Hoch")),
    "pageup": (104, 0x4B, tr("Bild auf")),
    "left": (105, 0x50, tr("Links")),
    "right": (106, 0x4F, tr("Rechts")),
    "end": (107, 0x4D, tr("Ende")),
    "down": (108, 0x51, tr("Runter")),
    "pagedown": (109, 0x4E, tr("Bild ab")),
    "insert": (110, 0x49, tr("Einfg")),
    "delete": (111, 0x4C, tr("Entf")),
    "menu": (127, 0x65, tr("Kontextmenü")),
    "ctrl": (29, 0xE0, tr("Strg")),
    "shift": (42, 0xE1, tr("Umschalt")),
    "alt": (56, 0xE2, "Alt"),
    "super": (125, 0xE3, "Super"),
    "rightctrl": (97, 0xE4, tr("Strg rechts")),
    "rightshift": (54, 0xE5, tr("Umschalt rechts")),
    "altgr": (100, 0xE6, "AltGr"),
    "rightsuper": (126, 0xE7, tr("Super rechts")),
    "kpasterisk": (55, 0x55, "Num *"),
    "kpminus": (74, 0x56, "Num -"),
    "kpplus": (78, 0x57, "Num +"),
    "kpdot": (83, 0x63, tr("Num ,")),
    "kpenter": (96, 0x58, "Num Enter"),
    "kpslash": (98, 0x54, "Num /"),
    "mute": (113, 0, tr("Stumm")),
    "volumedown": (114, 0, tr("Leiser")),
    "volumeup": (115, 0, tr("Lauter")),
    "nextsong": (163, 0, tr("Nächster Titel")),
    "playpause": (164, 0, tr("Wiedergabe/Pause")),
    "previoussong": (165, 0, tr("Vorheriger Titel")),
    "stopcd": (166, 0, tr("Stopp")),
    "calc": (140, 0, tr("Taschenrechner")),
    "mail": (155, 0, tr("E-Mail")),
    "homepage": (172, 0, tr("Browser-Startseite")),
    "micmute": (248, 0, tr("Mikrofon stumm")),
    "brightnessdown": (224, 0, tr("Bildschirm dunkler")),
    "brightnessup": (225, 0, tr("Bildschirm heller")),
}

for _i, _c in enumerate("1234567890"):
    KEYS[_c] = (2 + _i, 0x1E + _i, _c)
for _row, _start in (("qwertyuiop", 16), ("asdfghjkl", 30), ("zxcvbnm", 44)):
    for _i, _c in enumerate(_row):
        KEYS[_c] = (_start + _i, 0x04 + ord(_c) - ord("a"), _c.upper())
for _i in range(1, 11):
    KEYS[f"f{_i}"] = (58 + _i, 0x39 + _i, f"F{_i}")
KEYS["f11"] = (87, 0x44, "F11")
KEYS["f12"] = (88, 0x45, "F12")
for _i in range(13, 25):
    KEYS[f"f{_i}"] = (183 + _i - 13, 0x68 + _i - 13, f"F{_i}")
for _n, _e in zip("7894561230", (71, 72, 73, 75, 76, 77, 79, 80, 81, 82)):
    KEYS[f"kp{_n}"] = (_e, 0x62 if _n == "0" else 0x58 + int(_n), f"Num {_n}")

ALIASES = {
    "strg": "ctrl", "control": "ctrl", "umschalt": "shift", "meta": "super", "win": "super",
    "return": "enter", "entf": "delete", "del": "delete", "einfg": "insert", "ins": "insert",
    "pos1": "home", "ende": "end", "bildauf": "pageup", "bildab": "pagedown", "leertaste": "space",
    "rücktaste": "backspace", "druck": "sysrq", "play": "playpause", "next": "nextsong",
    "prev": "previoussong", "volup": "volumeup", "voldown": "volumedown",
}  # fmt: skip

MODIFIERS = ("ctrl", "shift", "alt", "super", "rightctrl", "rightshift", "altgr", "rightsuper")

BY_CODE = {v[0]: k for k, v in KEYS.items()}
BY_HID = {v[1]: k for k, v in KEYS.items() if v[1]}

# HID-Consumer-Codes, die Mäuse im Gerätespeicher ablegen können
CONSUMER = {
    0x00E9: tr("Lauter"), 0x00EA: tr("Leiser"), 0x00E2: tr("Stumm"), 0x00CD: tr("Wiedergabe/Pause"),
    0x00B5: tr("Nächster Titel"), 0x00B6: tr("Vorheriger Titel"), 0x00B7: tr("Stopp"),
    0x0192: tr("Taschenrechner"), 0x018A: tr("E-Mail"), 0x0223: tr("Browser-Startseite"),
}  # fmt: skip


def resolve(name: str) -> str:
    """Normalisiert einen Tastennamen, ValueError bei unbekannten Tasten."""
    n = name.strip().lower()
    n = ALIASES.get(n, n)
    if n not in KEYS:
        raise ValueError(tr("Unbekannte Taste: {!r}", name))
    return n


def pretty(sequence: str) -> str:
    """"ctrl+z" -> "Strg+Z"."""
    parts = [[KEYS[resolve(k)][2] for k in p.split("+")] for p in map(str.strip, sequence.split(","))]
    return ", ".join("+".join(p) for p in parts)


def swap(name: str, layout: str) -> str:
    """Aufgedruckter Name <-> Position: auf deutschen Tastaturen sind Y und Z vertauscht."""
    return {"y": "z", "z": "y"}.get(name, name) if layout == "de" else name


def code(name: str, layout: str = "us") -> int:
    """evdev-Code. Mit Layout ist die Taste gemeint, auf der der Buchstabe steht."""
    return KEYS[swap(resolve(name), layout)][0]


def _charmap_us() -> dict[str, tuple[str, ...]]:
    m: dict[str, tuple[str, ...]] = {c: (c,) for c in "abcdefghijklmnopqrstuvwxyz1234567890"}
    m |= {c.upper(): ("shift", c) for c in "abcdefghijklmnopqrstuvwxyz"}
    m |= {s: ("shift", d) for s, d in zip("!@#$%^&*()", "1234567890")}
    pairs = {
        "minus": "-_", "equal": "=+", "leftbrace": "[{", "rightbrace": "]}", "backslash": "\\|",
        "semicolon": ";:", "apostrophe": "'\"", "grave": "`~", "comma": ",<", "dot": ".>", "slash": "/?",
    }  # fmt: skip
    for key, (plain, shifted) in pairs.items():
        m[plain], m[shifted] = (key,), ("shift", key)
    return m | {" ": ("space",), "\n": ("enter",), "\t": ("tab",)}


def _charmap_de() -> dict[str, tuple[str, ...]]:
    m = {c: k for c, k in _charmap_us().items() if c.isalnum() or c.isspace()}
    m |= {"y": ("z",), "z": ("y",), "Y": ("shift", "z"), "Z": ("shift", "y")}
    m |= {s: ("shift", d) for s, d in zip('!"§$%&/()=', "1234567890")}
    pairs = {
        "minus": "ß?", "leftbrace": "üÜ", "rightbrace": "+*", "semicolon": "öÖ", "apostrophe": "äÄ",
        "backslash": "#'", "comma": ",;", "dot": ".:", "slash": "-_", "102nd": "<>",
    }  # fmt: skip
    for key, (plain, shifted) in pairs.items():
        m[plain], m[shifted] = (key,), ("shift", key)
    m |= {
        "@": ("altgr", "q"), "€": ("altgr", "e"), "{": ("altgr", "7"), "[": ("altgr", "8"),
        "]": ("altgr", "9"), "}": ("altgr", "0"), "\\": ("altgr", "minus"), "~": ("altgr", "rightbrace"),
        "|": ("altgr", "102nd"), "µ": ("altgr", "m"), "²": ("altgr", "2"), "³": ("altgr", "3"),
        "°": ("shift", "grave"),
    }  # fmt: skip
    # Tottasten: erst die Tottaste, danach Leerzeichen
    return m


CHARMAPS = {"de": _charmap_de(), "us": _charmap_us()}
DEAD = {"de": {"^": ("grave",), "`": ("shift", "equal"), "´": ("equal",)}, "us": {}}


def type_text(text: str, layout: str) -> list[tuple[str, ...]]:
    """Zerlegt Text in Tastenkombinationen für das eingestellte Layout."""
    out: list[tuple[str, ...]] = []
    for ch in text:
        if ch in CHARMAPS[layout]:
            out.append(CHARMAPS[layout][ch])
        elif ch in DEAD[layout]:
            out += [DEAD[layout][ch], ("space",)]
        else:
            raise ValueError(tr("Zeichen {!r} ist mit Layout {!r} nicht tippbar", ch, layout))
    return out
