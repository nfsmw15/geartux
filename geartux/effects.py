"""LED-Effekte: Kodierung der 10 Parameterbytes je Effekt-ID (gleich im Live-Betrieb und im Profil)."""

from __future__ import annotations

import re

from .i18n import tr

# Effekt-ID: (Name, {Parameter: (Offset, Länge, Vorgabe)})
EFFECTS: dict[int, tuple[str, dict[str, tuple[int, int, int]]]] = {
    0x00: (tr("Aus"), {}),
    0x01: (tr("Statisch"), {"color": (0, 3, 0)}),
    0x02: (tr("Pulsieren"), {"color": (0, 3, 0), "speed": (3, 1, 128)}),
    0x03: (tr("Farbwechsel"), {"period": (5, 2, 5000), "intensity": (7, 1, 100)}),
    0x04: (tr("Welle"), {"period": (6, 2, 5000)}),
    0x0A: (tr("Atmen"), {"color": (0, 3, 0), "period": (3, 2, 5000), "intensity": (6, 1, 100)}),
    0x0B: (tr("Tastenwelle"), {"color": (0, 3, 0), "period": (4, 2, 20)}),
    0x15: (tr("Farbwechsel"), {"saturation": (1, 1, 255), "period": (6, 2, 5000), "intensity": (8, 1, 100)}),
    0x16: (tr("Welle"), {"saturation": (1, 1, 255), "period": (6, 2, 5000), "intensity": (8, 1, 100)}),
    0x17: (tr("Tastenwelle"), {"color": (0, 3, 0), "saturation": (3, 1, 255), "period": (6, 2, 20)}),
}


def parse_color(value: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"#?[0-9a-fA-F]{6}", value):
        raise ValueError(tr("Farbe bitte als #RRGGBB angeben, nicht {!r}", value))
    return int(value.lstrip("#"), 16)


def rgb(value: str) -> tuple[int, int, int]:
    c = parse_color(value)
    return c >> 16, c >> 8 & 0xFF, c & 0xFF


def encode(effect: dict) -> bytes:
    """10 Parameterbytes für ein Effekt-Wörterbuch {"effect": id, "color": "#rrggbb", ...}."""
    eid = effect.get("effect")
    if eid not in EFFECTS:
        raise ValueError(tr("Unbekannter LED-Effekt: {!r}", eid))
    buf = bytearray(10)
    for name, (off, size, default) in EFFECTS[eid][1].items():
        if name == "color":
            v = parse_color(effect.get("color", "#ffffff"))
        else:
            v = max(0, min(int(effect.get(name, default)), (1 << 8 * size) - 1))
        buf[off : off + size] = v.to_bytes(size, "big")
    return bytes(buf)


def decode(eid: int, data: bytes) -> dict:
    out: dict = {"effect": eid}
    for name, (off, size, _) in EFFECTS.get(eid, ("", {}))[1].items():
        v = int.from_bytes(data[off : off + size], "big")
        out[name] = f"#{v:06x}" if name == "color" else v
    return out


def describe(eids: list[int]) -> list[dict]:
    """Auswahlliste für die Oberfläche."""
    return [{"value": e, "label": EFFECTS[e][0], "fields": list(EFFECTS[e][1])} for e in eids if e in EFFECTS]
