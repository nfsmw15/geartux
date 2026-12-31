"""Mausprofile im Gerätespeicher (HID++ 0x8100): lesen, gezielt ändern, sichern, zurückspielen.

Geändert werden nur die Bytes der bearbeiteten Felder; alles Unbekannte bleibt wie gelesen.
Vor dem ersten Schreiben wird der komplette Profilbereich gesichert, nach jedem Schreiben
wird zurückgelesen und verglichen.
"""

from __future__ import annotations

import logging
import struct

from . import effects, keys
from .hidpp import CenturionDevice, FeatureDevice, HidppError, NotSupported
from .i18n import tr

log = logging.getLogger(__name__)
F = 0x8100
BUTTONS, GBUTTONS, NAME, LEDS = 32, 96, 160, 208

FUNCTIONS = {
    0x01: tr("Rad kippen links"), 0x02: tr("Rad kippen rechts"), 0x03: tr("DPI höher"), 0x04: tr("DPI niedriger"),
    0x05: tr("DPI durchschalten"), 0x06: tr("Standard-DPI"), 0x07: tr("DPI-Shift (gedrückt)"), 0x08: tr("Profil vor"),
    0x09: tr("Profil zurück"), 0x0A: tr("Profile durchschalten"), 0x0B: tr("G-Shift (gedrückt)"), 0x0C: tr("Akkustand anzeigen"),
    0x10: tr("Scrollen runter"), 0x11: tr("Scrollen hoch"),
}  # fmt: skip
MOUSE = {1: tr("Linksklick"), 2: tr("Rechtsklick"), 3: tr("Mittelklick"), 4: tr("Zurück"), 5: tr("Vorwärts")}


class FlashError(Exception):
    pass


def crc(data: bytes) -> int:
    c = 0xFFFF
    for b in data:
        c ^= b << 8
        for _ in range(8):
            c = (c << 1 ^ 0x1021 if c & 0x8000 else c << 1) & 0xFFFF
    return c


def seal(body: bytes) -> bytes:
    """Setzt die Prüfsumme in die letzten zwei Bytes."""
    return body[:-2] + struct.pack(">H", crc(body[:-2]))


def valid(sector: bytes) -> bool:
    return crc(sector[:-2]) == struct.unpack(">H", sector[-2:])[0]


def decode_button(b: bytes) -> dict:
    kind = b[0] >> 4
    if b[0] == 0xFF or b[:2] == b"\x80\x00":
        return {"type": "disabled", "label": tr("Ohne Funktion")}
    if b[0] == 0x80:
        code = struct.unpack(">H", b[2:4])[0]
        if b[1] == 1 and code and code & (code - 1) == 0:
            n = code.bit_length()
            return {"type": "mouse", "button": n, "label": MOUSE.get(n, tr("Maustaste {}", n))}
        if b[1] == 2 and (b[3] in keys.BY_HID or not b[3]):
            mods = [m for i, m in enumerate(keys.MODIFIERS) if b[2] >> i & 1]
            combo = [*mods, *([keys.BY_HID[b[3]]] if b[3] else [])]
            return {"type": "key", "combo": "+".join(combo), "label": " + ".join(keys.KEYS[k][2] for k in combo)}
        if b[1] == 3:
            return {"type": "consumer", "code": code, "label": keys.CONSUMER.get(code, tr("Medientaste 0x{:04X}", code))}
    if b[0] == 0x90 and b[1] in FUNCTIONS:
        return {"type": "function", "code": b[1], "label": FUNCTIONS[b[1]]}
    if kind == 0:
        return {"type": "raw", "raw": b.hex(), "label": tr("Makro im Gerätespeicher")}
    return {"type": "raw", "raw": b.hex(), "label": tr("Unbekannt ({})", b.hex())}


def encode_button(a: dict) -> bytes:
    t = a.get("type")
    if t == "disabled":
        return b"\xff\xff\xff\xff"
    if t == "mouse":
        n = a["button"]
        if not isinstance(n, int) or not 1 <= n <= 16:
            raise ValueError(tr("Maustaste muss zwischen 1 und 16 liegen"))
        return b"\x80\x01" + struct.pack(">H", 1 << n - 1)
    if t == "key":
        mods = usage = 0
        for part in str(a["combo"]).split("+"):
            k = keys.resolve(part)
            if k in keys.MODIFIERS:
                mods |= 1 << keys.MODIFIERS.index(k)
            elif usage:
                raise ValueError(tr("Der Mausspeicher kann nur eine Taste plus Strg/Umschalt/Alt/Super"))
            else:
                usage = keys.KEYS[k][1]
                if not usage:
                    raise ValueError(tr("Medientasten bitte als Medientaste zuweisen"))
        return bytes([0x80, 2, mods, usage])
    if t == "consumer":
        return b"\x80\x03" + struct.pack(">H", int(a["code"]))
    if t == "function":
        if a["code"] not in FUNCTIONS:
            raise ValueError(tr("Unbekannte Mausfunktion"))
        return bytes([0x90, a["code"], 0xFF, 0])
    if t == "raw":
        raw = bytes.fromhex(a["raw"])
        if len(raw) == 4:
            return raw
    raise ValueError(tr("Ungültige Tastenbelegung: {!r}", a))


class Onboard:
    """Profilspeicher einer Maus. NotSupported, wenn das Speicherformat nicht bekannt ist."""

    def __init__(self, dev: FeatureDevice | CenturionDevice):
        self.dev = dev
        info = dev.call(F, 0)
        memory, self.format, _macro, self.count, self.rom_count, self.buttons, self.sectors = info[:7]
        self.size = struct.unpack(">H", info[7:9])[0]
        if memory != 1 or self.format not in (1, 2, 3, 5):
            raise NotSupported(tr("Profilformat {}/{} wird nicht unterstützt", memory, self.format))
        if not 255 <= self.size <= 4096 or not 1 <= self.count <= 16:
            raise NotSupported(tr("Unplausible Angaben zum Profilspeicher"))
        self.buttons = min(self.buttons, 16)
        self.gshift = info[9] & 3 == 2
        self.has_leds = self.format >= 2 and self.size >= LEDS + 44 + 2 and (dev.has(0x8070) or dev.has(0x8071))
        self.rate_editable = not dev.has(0x8061)
        self._known: dict[int, dict] = {}  # schon gelesene Profile, bis geschrieben wird

    # -- Rohzugriff --------------------------------------------------------------------------
    def read_sector(self, sector: int) -> bytes:
        buf = bytearray(self.size)
        offsets = [*range(0, self.size - 15, 16)]
        if offsets[-1] + 16 < self.size:
            offsets.append(self.size - 16)  # über das Ende hinaus lesen lehnt die Firmware ab
        for o in offsets:
            buf[o : o + 16] = self.dev.call(F, 5, struct.pack(">HH", sector, o))[:16]
        return bytes(buf)

    def _write_raw(self, sector: int, data: bytes) -> None:
        self.dev.call(F, 6, struct.pack(">HHH", sector, 0, len(data)))
        for o in range(0, len(data), 16):
            self.dev.call(F, 7, data[o : o + 16].ljust(16, b"\xff"))
        self.dev.call(F, 8)

    def write_sector(self, sector: int, data: bytes) -> None:
        if not 0 <= sector <= self.count or sector >= self.sectors:
            raise FlashError(tr("Sektor {} liegt außerhalb des Profilbereichs", sector))
        if len(data) != self.size:
            raise FlashError(tr("Falsche Sektorgröße"))
        self._known.clear()
        if self._read_or_none(sector) == data:
            return
        for _ in range(2):
            self._write_raw(sector, data)
            if self.read_sector(sector) == data:
                return
        raise FlashError(
            tr("Prüfung nach dem Schreiben von Sektor {} fehlgeschlagen. Bitte die Sicherung zurückspielen.", sector)
        )

    def _read_or_none(self, sector: int) -> bytes | None:
        try:
            return self.read_sector(sector)
        except HidppError:  # G305 u. a.: nie beschriebene Sektoren sind nicht lesbar
            return None

    # -- Verzeichnis und Profile -------------------------------------------------------------
    def _directory(self) -> list[tuple[int, bool]] | None:
        d = self._read_or_none(0)
        if d is None or not valid(d):
            return None
        out = []
        for i in range(self.count):
            addr, enabled = struct.unpack(">HB", d[4 * i : 4 * i + 3])
            if addr == 0xFFFF:
                break
            out.append((addr, bool(enabled)))
        return out

    def _load(self, index: int, directory: list[tuple[int, bool]] | None) -> tuple[bytes, bool, bool]:
        """(Daten, aktiviert, stammt aus dem Werksspeicher)"""
        if directory is not None and index < len(directory):
            addr, enabled = directory[index]
            data = self._read_or_none(addr)
            if data and valid(data):
                return data, enabled, addr >= 0x100
        rom = 0x101 + (index if index < self.rom_count else 0)
        return self.read_sector(rom), directory is None and index < max(self.rom_count, 1), True

    def active(self) -> int:
        """Nummer (0-basiert) des aktiven Profils."""
        r = self.dev.call(F, 4)
        return max((r[1] or 1) - 1, 0)

    def current(self) -> dict:
        """Name und DPI-Stufen des aktiven Profils."""
        i = self.active()
        if i not in self._known:
            self._known[i] = self._decode(self._load(i, self._directory())[0])
        p = self._known[i]
        return {"profile": i + 1, "profile_name": p["name"] or tr("Profil {}", i + 1), "steps": [v for v in p["dpi"] if v]}

    def read(self) -> dict:
        directory = self._directory()
        profiles = []
        for i in range(self.count):
            data, enabled, rom = self._load(i, directory)
            profiles.append({"index": i, "enabled": enabled, "factory": rom, **self._decode(data)})
        return {
            "profiles": profiles, "active": self.active(), "gshift": self.gshift,
            "rate_editable": self.rate_editable, "has_leds": self.has_leds,
            "functions": [{"value": k, "label": v} for k, v in FUNCTIONS.items()],
            "consumer": [{"value": k, "label": v} for k, v in keys.CONSUMER.items()],
            "effects": effects.describe([0, 1, 3, 0x0A]),
        }  # fmt: skip

    def _decode(self, d: bytes) -> dict:
        def table(base: int) -> list[dict]:
            return [decode_button(d[base + 4 * i : base + 4 * i + 4]) for i in range(self.buttons)]

        dpis = [v if v != 0xFFFF else 0 for v in struct.unpack("<5H", d[3:13])]
        raw_name = d[NAME : NAME + 48]
        name = "" if raw_name == b"\xff" * 48 else raw_name.decode("utf-16le", "replace").split("\0")[0].rstrip("\uffff")
        out = {
            "name": name, "report_rate": 1000 // max(d[0], 1), "dpi": dpis, "default_dpi": d[1], "shift_dpi": d[2],
            "buttons": table(BUTTONS), "gbuttons": table(GBUTTONS) if self.gshift else [],
        }  # fmt: skip
        if self.has_leds:
            out["leds"] = [effects.decode(d[o], d[o + 1 : o + 11]) for o in (LEDS, LEDS + 11)]
        return out

    def _patch(self, data: bytes, changes: dict) -> bytes:
        d = bytearray(data)
        unknown = set(changes) - {"name", "report_rate", "dpi", "default_dpi", "shift_dpi", "buttons", "gbuttons", "leds", "enabled"}
        if unknown:
            raise ValueError(tr("Unbekannte Profilfelder: {}", ', '.join(sorted(unknown))))
        if "report_rate" in changes:
            if not self.rate_editable or changes["report_rate"] not in (125, 250, 500, 1000):
                raise ValueError(tr("Abtastrate wird im Profil nicht unterstützt"))
            d[0] = 1000 // changes["report_rate"]
        if "dpi" in changes:
            v = changes["dpi"]
            if len(v) != 5 or any(not isinstance(x, int) or (x and not 50 <= x <= 50000) for x in v) or not any(v):
                raise ValueError(tr("Fünf DPI-Stufen angeben (0 = unbenutzt, mindestens eine belegt)"))
            d[3:13] = struct.pack("<5H", *v)
        dpis = struct.unpack("<5H", d[3:13])
        for name, off in (("default_dpi", 1), ("shift_dpi", 2)):
            if name in changes:
                d[off] = changes[name]
            if (name in changes or "dpi" in changes) and (d[off] > 4 or dpis[d[off]] in (0, 0xFFFF)):
                if name in changes:
                    raise ValueError(tr("Die gewählte DPI-Stufe ist nicht belegt"))
                d[off] = next(i for i, x in enumerate(dpis) if x not in (0, 0xFFFF))
        for name, base in (("buttons", BUTTONS), ("gbuttons", GBUTTONS)):
            for idx, action in (changes.get(name) or {}).items():
                i = int(idx)
                if not 0 <= i < self.buttons or (name == "gbuttons" and not self.gshift):
                    raise ValueError(tr("Diese Taste gibt es nicht"))
                d[base + 4 * i : base + 4 * i + 4] = encode_button(action)
        if "buttons" in changes and not any(
            d[BUTTONS + 4 * i : BUTTONS + 4 * i + 4] == b"\x80\x01\0\x01" for i in range(self.buttons)
        ):
            raise ValueError(tr("Mindestens eine Taste muss Linksklick bleiben"))
        if "name" in changes:
            enc = str(changes["name"])[:23].encode("utf-16le")[:46]
            d[NAME : NAME + 48] = enc.ljust(48, b"\0") if enc else b"\xff" * 48
        for idx, eff in (changes.get("leds") or {}).items():
            i = int(idx)
            if not self.has_leds or i not in (0, 1):
                raise ValueError(tr("Diese LED gibt es nicht"))
            block = bytes([eff["effect"]]) + effects.encode(eff)
            for o in (LEDS + 11 * i, LEDS + 22 + 11 * i):  # auch für den Ruhezustand
                d[o : o + 11] = block
        return seal(bytes(d))

    def write(self, index: int, changes: dict) -> None:
        if not 0 <= index < self.count:
            raise ValueError(tr("Dieses Profil gibt es nicht"))
        directory = self._directory()
        data, enabled, _ = self._load(index, directory)
        new = self._patch(data, changes)
        # Leere Plätze bekommen ihre reguläre Adresse, bleiben aber abgeschaltet.
        table = [(i + 1, False) for i in range(self.count)]
        for i, (addr, on) in enumerate(directory or []):
            table[i] = (addr, on)
        table[index] = (index + 1, bool(changes.get("enabled", enabled or directory is None)))
        if not any(on for _, on in table):
            raise ValueError(tr("Mindestens ein Profil muss aktiviert bleiben"))
        self.write_sector(index + 1, new)  # erst die Daten, dann das Verzeichnis
        self._write_directory(table)
        self.activate(index if table[index][1] else next(i for i, t in enumerate(table) if t[1]))

    def _write_directory(self, table: list[tuple[int, bool]]) -> None:
        body = b"".join(struct.pack(">HBB", addr, on, 0) for addr, on in table) + b"\xff\xff\0\0"
        self.write_sector(0, seal(body.ljust(self.size, b"\xff")))

    def activate(self, index: int) -> None:
        directory = self._directory()
        addr = directory[index][0] if directory and index < len(directory) else 0x101 + index
        if directory and not (index < len(directory) and directory[index][1]):
            raise ValueError(tr("Dieses Profil ist nicht aktiviert"))
        self.dev.call(F, 1, 1)
        self.dev.call(F, 3, struct.pack(">H", addr))

    # -- Sicherung ---------------------------------------------------------------------------
    def backup(self) -> dict:
        raw = {s: self._read_or_none(s) for s in range(self.count + 1)}
        return {
            "format": self.format, "size": self.size, "count": self.count,
            "sectors": {str(s): d.hex() for s, d in raw.items() if d is not None},
        }  # fmt: skip

    def restore(self, backup: dict) -> None:
        if (backup.get("format"), backup.get("size"), backup.get("count")) != (self.format, self.size, self.count):
            raise ValueError(tr("Die Sicherung passt nicht zu diesem Gerät"))
        sectors = {int(k): bytes.fromhex(v) for k, v in backup["sectors"].items()}
        if any(len(d) != self.size or not 0 <= s <= self.count for s, d in sectors.items()):
            raise ValueError(tr("Die Sicherung ist beschädigt"))
        for s in sorted(sectors, reverse=True):  # Verzeichnis (0) zuletzt
            self.write_sector(s, sectors[s])
        self.dev.call(F, 1, 1)
