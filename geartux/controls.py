"""Einstellungen, die ein Gerät anbietet - aus den gemeldeten HID++-Funktionen abgeleitet."""

from __future__ import annotations

import logging
import struct
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import effects
from .hidpp import CenturionDevice, DeviceOffline, FeatureDevice, HidppError, NotSupported
from .i18n import tr

log = logging.getLogger(__name__)
Dev = FeatureDevice | CenturionDevice

MODE_HINT = (
    tr("Das Gerät hat den Wert nicht übernommen. Im Modus „Gerätespeicher“ gibt das gespeicherte Profil "
    "die Werte vor: entweder dort ändern oder die Betriebsart auf „Software“ stellen.")
)


@dataclass
class Control:
    id: str
    label: str
    group: str
    kind: str  # range | choice | toggle | effect | color | eq
    write: Callable[[Any], None]
    read: Callable[[], Any] | None = None
    min: int = 0
    max: int = 0
    step: int = 1
    unit: str = ""
    choices: list[dict] = field(default_factory=list)
    bands: list[int] = field(default_factory=list)
    help: str = ""
    allowed: list[int] | None = None  # nicht gleichmäßig gestufte Bereiche
    persist: bool = True  # beim Verbinden wiederherstellen
    verify: bool = False
    snap: Callable[[Any], Any] | None = None  # rundet auf die nächste Auswahl
    value: Any = None

    def describe(self) -> dict:
        keys = ("id", "label", "group", "kind", "min", "max", "step", "unit", "choices", "bands", "help", "value")
        return {k: getattr(self, k) for k in keys}

    def normalize(self, v: Any) -> Any:
        """Prüft Eingaben, bevor irgendetwas ans Gerät geht."""
        if self.snap:
            v = self.snap(v)
        if self.kind == "range":
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise ValueError(tr("{}: Zahl erwartet", self.label))
            if not self.min <= v <= self.max:
                raise ValueError(tr("{}: erlaubt sind {} bis {}{}", self.label, self.min, self.max, self.unit and ' ' + self.unit))
            if self.allowed:
                return min(self.allowed, key=lambda a: abs(a - v))
            return min(self.max, self.min + round((v - self.min) / self.step) * self.step)
        if self.kind == "toggle":
            if not isinstance(v, bool):
                raise ValueError(tr("{}: an/aus erwartet", self.label))
        elif self.kind == "choice":
            if v not in [c["value"] for c in self.choices]:
                raise ValueError(tr("{}: möglich sind {}", self.label, ', '.join(str(c['value']) for c in self.choices)))
        elif self.kind == "color":
            return f"#{effects.parse_color(v):06x}"
        elif self.kind == "effect":
            if not isinstance(v, dict) or v.get("effect") not in [c["value"] for c in self.choices]:
                raise ValueError(tr("{}: Effekt wird vom Gerät nicht angeboten", self.label))
            effects.encode(v)
        elif self.kind == "eq":
            if not isinstance(v, list) or len(v) != len(self.bands):
                raise ValueError(tr("{}: {} Werte erwartet", self.label, len(self.bands)))
            if any(isinstance(x, bool) or not isinstance(x, int) or not self.min <= x <= self.max for x in v):
                raise ValueError(tr("{}: Werte zwischen {} und {} dB erwartet", self.label, self.min, self.max))
        return v

    def set(self, v: Any) -> Any:
        v = self.normalize(v)
        self.write(v)
        if self.verify and self.read:
            actual = self.read()
            self.value = actual
            if actual != v:
                raise ValueError(f"{self.label}: {MODE_HINT}")
        else:
            self.value = v
        return self.value

    def refresh(self) -> None:
        if self.read:
            self.value = self.read()


def _u16(b: bytes, o: int = 0) -> int:
    return int.from_bytes(b[o : o + 2], "big")


def _dpi_values(d: Dev, fid: int, fn: int, skip: int) -> list[int]:
    raw, last = b"", None
    for page in range(16):
        r = d.call(fid, fn, 0, 0, page)[skip:]
        if r == last:
            break
        last = r
        raw += r[: len(r) // 2 * 2]
        if any(raw[i : i + 2] == b"\0\0" for i in range(0, len(raw), 2)):
            break
    out: list[int] = []
    i = 0
    while i + 1 < len(raw) and (v := _u16(raw, i)):
        if v >> 13 == 7:
            step, end = v & 0x1FFF, _u16(raw, i + 2)
            if not out or not step:
                break
            out += range(out[-1] + step, end + 1, step)
            i += 4
        else:
            out.append(v)
            i += 2
    return out


def _dpi_control(values: list[int], read: Callable[[], int], write: Callable[[int], None], label: str) -> Control:
    steps = {b - a for a, b in zip(values, values[1:])}
    step = min(steps) if steps else 1
    return Control(
        "dpi", label, tr("Zeiger"), "range", write, read, min(values), max(values), step, "DPI",
        allowed=None if len(steps) == 1 else values, verify=True,
        help=tr("Mausgeschwindigkeit. Wirkt sofort; die DPI-Tasten der Maus schalten weiterhin um."),
    )  # fmt: skip


def dpi(d: Dev) -> list[Control]:
    if d.has(0x2202):
        caps = d.call(0x2202, 1, 0)[2]
        values = _dpi_values(d, 0x2202, 2, 3)

        def read2() -> int:
            r = d.call(0x2202, 5, 0)
            return _u16(r, 1) or _u16(r, 3)

        def write2(v: int) -> None:
            lod = d.call(0x2202, 5, 0)[9] if caps & 2 else 0
            d.call(0x2202, 6, 0, struct.pack(">HHB", v, v if caps & 1 else 0, lod))

        return [_dpi_control(values, read2, write2, tr("Empfindlichkeit"))]
    values = _dpi_values(d, 0x2201, 1, 1)

    def read() -> int:
        r = d.call(0x2201, 2, 0)
        return _u16(r, 1) or _u16(r, 3)

    return [
        _dpi_control(values, read, lambda v: void(d.call(0x2201, 3, 0, struct.pack(">H", v))), tr("Empfindlichkeit"))
    ]


def void(_: object) -> None:
    return None


def pointer_speed(d: Dev) -> list[Control]:
    def write(v: int) -> None:
        d.call(0x2205, 1, struct.pack(">H", round(v * 256 / 100)))

    return [
        Control("pointer_speed", tr("Zeigergeschwindigkeit"), tr("Zeiger"), "range", write,
                lambda: round(_u16(d.call(0x2205, 0)) * 100 / 256), 20, 199, 1, "%")
    ]  # fmt: skip


def report_rate(d: Dev) -> list[Control]:
    if d.has(0x8061):
        fid, rd, wr = 0x8061, 2, 3
        table = {0: 125, 1: 250, 2: 500, 3: 1000, 4: 2000, 5: 4000, 6: 8000}
        flags = _u16(d.call(fid, 1))
        avail = {i: hz for i, hz in table.items() if flags >> i & 1}
    else:
        fid, rd, wr = 0x8060, 1, 2
        flags = d.call(fid, 0)[0]
        avail = {i + 1: 1000 // (i + 1) for i in range(8) if flags >> i & 1}
    back = {hz: raw for raw, hz in avail.items()}
    return [
        Control("report_rate", tr("Abtastrate"), tr("Zeiger"), "choice",
                lambda v: void(d.call(fid, wr, back[v])), lambda: avail.get(d.call(fid, rd)[0]),
                choices=[{"value": hz, "label": f"{hz} Hz"} for hz in sorted(back)], verify=True,
                help=tr("Wie oft die Maus pro Sekunde ihre Position meldet."))
    ]  # fmt: skip


def onboard_mode(d: Dev) -> list[Control]:
    names = {1: "onboard", 2: "software"}
    return [
        Control("mode", tr("Betriebsart"), tr("Allgemein"), "choice",
                lambda v: void(d.call(0x8100, 1, 1 if v == "onboard" else 2)),
                lambda: names.get(d.call(0x8100, 2)[0]),
                choices=[{"value": "onboard", "label": tr("Gerätespeicher")}, {"value": "software", "label": "Software"}],
                verify=True,
                help=tr("Gerätespeicher: Tastenbelegung und DPI-Stufen aus dem Mausprofil gelten. "
                     "Software: das Profil ist abgeschaltet, Sondertasten arbeiten dann nur mit Grundbelegung."))
    ]  # fmt: skip


ZONES = {1: tr("Hauptzone"), 2: tr("Logo"), 3: tr("links"), 4: tr("rechts"), 5: tr("gesamt")}


def leds(d: Dev) -> list[Control]:
    rgbfx = d.has(0x8071)
    fid = 0x8071 if rgbfx else 0x8070
    count = d.call(fid, 0, 0xFF, 0xFF, 0)[2] if rgbfx else d.call(fid, 0)[0]
    out = []
    for zone in range(count):
        if rgbfx:
            info = d.call(fid, 0, zone, 0xFF, 0)[1:]
        else:
            info = d.call(fid, 1, zone, 0xFF, 0)
        location, n = _u16(info, 1), info[3]
        slots: dict[int, int] = {}
        for i in range(n):
            eid = _u16(d.call(fid, 0 if rgbfx else 2, zone, i, 0), 2)
            slots.setdefault(eid, i)

        def write(v: dict, zone: int = zone, slots: dict[int, int] = slots) -> None:
            take_led_control(d, True)
            params = bytes([zone, slots[v["effect"]]]) + effects.encode(v)
            # Letztes Byte: nur flüchtig setzen, damit der Flash-Speicher geschont wird
            d.call(fid, 1 if rgbfx else 3, params + bytes([1 if rgbfx else 0]))

        ids = [e for e in slots if e in effects.EFFECTS]
        if ids:
            out.append(
                Control(f"led.{zone}", f"LED {ZONES.get(location, f'Zone {zone + 1}')}", tr("Beleuchtung"), "effect",
                        write, choices=effects.describe(ids))
            )  # fmt: skip
    return out


def take_led_control(d: Dev, on: bool) -> None:
    """LED-Steuerung übernehmen oder an die Firmware zurückgeben."""
    try:
        if d.has(0x8071):
            d.call(0x8071, 5, 1, 3 if on else 0, 4 if on else 0)
        elif d.has(0x8070):
            d.call(0x8070, 8, 1 if on else 0)
    except HidppError as e:
        log.debug("LED-Steuerung: %s", e)  # ältere Firmware kennt den Aufruf nicht


def brightness(d: Dev) -> list[Control]:
    r = d.call(0x8040, 0)
    lo, hi, on_off = _u16(r, 4), _u16(r, 0), bool(r[3] & 4)

    def read() -> int:
        if on_off and not d.call(0x8040, 3)[0] & 1:
            return 0
        return _u16(d.call(0x8040, 1))

    def write(v: int) -> None:
        if on_off:
            d.call(0x8040, 4, 0 if v < lo or not v else 1)
            if v < lo or not v:
                return
        d.call(0x8040, 2, struct.pack(">H", v))

    return [Control("brightness", tr("Helligkeit"), tr("Beleuchtung"), "range", write, read, 0 if on_off else lo, hi, 1, "%" if hi == 100 else "")]


def gkeys(d: Dev) -> list[Control]:
    return [
        Control("gkeys", tr("G-Tasten über GearTux"), tr("Allgemein"), "toggle",
                lambda v: void(d.call(0x8010, 2, 1 if v else 0)),
                help=tr("Leitet die G-Tasten an GearTux um. Nötig für eigene Belegungen und den Tastentest."))
    ]  # fmt: skip


def _bit_toggle(d: Dev, cid: str, label: str, group: str, fid: int, byte: int, mask: int, size: int) -> Control:
    def read() -> bool:
        return bool(d.call(fid, 1)[byte] & mask)

    def write(v: bool) -> None:
        cur = bytearray(d.call(fid, 1)[:size])
        cur[byte] = cur[byte] & ~mask | (mask if v else 0)
        d.call(fid, 2, bytes(cur))

    return Control(cid, label, group, "toggle", write, read)


def wheel(d: Dev) -> list[Control]:
    return [
        _bit_toggle(d, "wheel_invert", tr("Mausrad umkehren"), tr("Mausrad"), 0x2121, 0, 4, 1),
        _bit_toggle(d, "wheel_hires", tr("Hochauflösendes Scrollen"), tr("Mausrad"), 0x2121, 0, 2, 1),
    ]


def thumbwheel(d: Dev) -> list[Control]:
    return [_bit_toggle(d, "thumb_invert", tr("Daumenrad umkehren"), tr("Mausrad"), 0x2150, 1, 1, 2)]


def smartshift(d: Dev) -> list[Control]:
    fid, rd, wr = (0x2111, 1, 2) if d.has(0x2111) else (0x2110, 0, 1)

    def write(v: int) -> None:
        d.call(fid, wr, 0, 255 if v >= 50 else v)

    return [
        Control("smartshift", tr("Freilauf-Schwelle"), tr("Mausrad"), "range", write,
                lambda: min(max(d.call(fid, rd)[1], 1), 50), 1, 50,
                help=tr("Ab welcher Drehgeschwindigkeit das Rad in den Freilauf wechselt. 50 = immer gerastert."))
    ]  # fmt: skip


def fn_swap(d: Dev) -> list[Control]:
    if d.has(0x40A3):
        return [Control("fn_swap", tr("F-Tasten ohne Fn"), tr("Allgemein"), "toggle",
                        lambda v: void(d.call(0x40A3, 1, 0xFF, int(v))),
                        lambda: bool(d.call(0x40A3, 0, 0xFF)[1] & 1))]  # fmt: skip
    fid = 0x40A2 if d.has(0x40A2) else 0x40A0
    return [Control("fn_swap", tr("F-Tasten ohne Fn"), tr("Allgemein"), "toggle",
                    lambda v: void(d.call(fid, 1, int(v))), lambda: bool(d.call(fid, 0)[0] & 1))]  # fmt: skip


def sidetone(d: Dev) -> list[Control]:
    return [
        Control("sidetone", tr("Mithörton"), tr("Audio"), "range", lambda v: void(d.call(0x8300, 1, v)),
                lambda: d.call(0x8300, 0)[0], 0, 100, 1, "%",
                help=tr("Mithören: wie laut du deine eigene Stimme im Headset hörst."))
    ]  # fmt: skip


def equalizer(d: Dev) -> list[Control]:
    count, db, _, lo, hi = struct.unpack(">BBBbb", d.call(0x8310, 0)[:5])
    lo, hi = lo or -db, hi or db
    freqs: list[int] = []
    while len(freqs) < count:
        r = d.call(0x8310, 1, len(freqs))
        freqs += [_u16(r, 1 + 2 * i) for i in range(min(7, count - len(freqs)))]
    return [
        Control("equalizer", tr("Equalizer"), tr("Audio"), "eq",
                lambda v: void(d.call(0x8310, 3, 2, struct.pack(f"{count}b", *v))),
                lambda: list(struct.unpack(f"{count}b", d.call(0x8310, 2, 0)[:count])),
                lo, hi, 1, "dB", bands=freqs)
    ]  # fmt: skip


def adc_power(d: Dev) -> list[Control]:
    if d.feature(0x1F20)[1] < 2:
        return []
    # Solange niemand etwas gesetzt hat, meldet das PRO X Wireless 0 und geht trotzdem nach 30 Minuten aus. Erst eine gesetzte 0 heißt nie.
    return [_sleep(lambda v: void(d.call(0x1F20, 2, v)), lambda: d.call(0x1F20, 1)[0] or 30)]


MINUTES = (1, 2, 5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 240)


def _minutes(v: Any) -> int:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 255:
        raise ValueError(tr("{}: Zahl erwartet", tr("Automatisch ausschalten")))
    return min(MINUTES, key=lambda m: abs(m - v)) if v else 0


def _sleep(write: Callable[[int], None], read: Callable[[], int]) -> Control:
    names = [{"value": 0, "label": tr("Nie")}, *({"value": m, "label": tr("{} Min. ohne Ton", m)} for m in MINUTES)]
    return Control("auto_off", tr("Automatisch ausschalten"), tr("Energie"), "choice", write, lambda: _minutes(read()), choices=names, snap=_minutes)


def c_sidetone(d: Dev) -> list[Control]:
    v2 = d.feature(0x0604)[1] > 1
    steps = 101
    if v2:
        try:
            steps = max(d.call(0x0604, 2)[2], 2)
        except (HidppError, IndexError):
            pass

    def write(v: int) -> None:
        raw = round(v * (steps - 1) / 100)
        d.call(0x0604, 1, bytes([1, 0xFF, raw]) if v2 else bytes([1, raw]))

    return [Control("sidetone", tr("Mithörton"), tr("Audio"), "range", write,
                    lambda: round(d.call(0x0604, 0)[3 if v2 else 2] * 100 / (steps - 1)), 0, 100, 1, "%")]  # fmt: skip


def c_mic_gain(d: Dev) -> list[Control]:
    lo, hi = struct.unpack("bb", d.call(0x0611, 0)[:2])
    if hi <= lo:
        return []
    return [Control("mic_gain", tr("Mikrofonpegel"), tr("Audio"), "range",
                    lambda v: void(d.call(0x0611, 2, struct.pack("b", v))),
                    lambda: struct.unpack("b", d.call(0x0611, 1)[:1])[0], lo, hi, 1, "dB")]  # fmt: skip


def c_mic_mute(d: Dev) -> list[Control]:
    return [Control("mic_mute", tr("Mikrofon stumm"), tr("Audio"), "toggle", lambda v: void(d.call(0x0601, 2, int(v))),
                    lambda: bool(d.call(0x0601, 1)[0]), persist=False)]  # fmt: skip


def c_auto_sleep(d: Dev) -> list[Control]:
    size = {3: 2}.get(d.feature(0x0108)[1], 3 if d.feature(0x0108)[1] >= 4 else 1)

    def write(v: int) -> None:
        cur = bytearray(d.call(0x0108, 0)[:size])  # weitere Zeitfelder neuerer Firmware unverändert lassen
        cur[0] = v
        d.call(0x0108, 1, bytes(cur))

    return [_sleep(write, lambda: d.call(0x0108, 0)[0])]


# Reihenfolge = Reihenfolge beim Wiederherstellen: Betriebsart zuerst.
BUILDERS: list[tuple[tuple[int, ...], Callable[[Dev], list[Control]]]] = [
    ((0x8100,), onboard_mode), ((0x2201, 0x2202), dpi), ((0x2205,), pointer_speed),
    ((0x8060, 0x8061), report_rate), ((0x2121,), wheel), ((0x2150,), thumbwheel),
    ((0x2110, 0x2111), smartshift), ((0x40A0, 0x40A2, 0x40A3), fn_swap), ((0x8010,), gkeys),
    ((0x8040,), brightness), ((0x8070, 0x8071), leds), ((0x8300,), sidetone), ((0x8310,), equalizer),
    ((0x1F20,), adc_power),
]  # fmt: skip
CENTURION_BUILDERS: list[tuple[tuple[int, ...], Callable[[Dev], list[Control]]]] = [
    ((0x0604,), c_sidetone), ((0x0611,), c_mic_gain), ((0x0601,), c_mic_mute), ((0x0108,), c_auto_sleep),
]  # fmt: skip


def build(d: Dev) -> list[Control]:
    out: list[Control] = []
    for fids, builder in CENTURION_BUILDERS if d.centurion else BUILDERS:
        try:
            if not any([d.has(f) for f in fids]):  # Liste: alle Funktionen werden erfasst
                continue
            for c in builder(d):
                try:
                    c.refresh()
                except (HidppError, IndexError, struct.error) as e:
                    log.warning("%s nicht lesbar: %s", c.id, e)
                out.append(c)
        except (HidppError, NotSupported, ValueError, IndexError, struct.error) as e:
            # Eine unerwartete Antwort darf nur diese eine Einstellung kosten, nicht das ganze Gerät.
            log.warning("Einstellung %s nicht verfügbar: %s", builder.__name__, e)
    return out


_CURVE = [(4186, 100), (4067, 90), (3989, 80), (3922, 70), (3859, 60), (3811, 50), (3778, 40), (3751, 30),
          (3717, 20), (3671, 10), (3646, 5), (3579, 2), (3500, 0)]  # fmt: skip


def millivolt_to_percent(mv: int) -> int:
    if mv >= _CURVE[0][0]:
        return 100
    for (vh, ph), (vl, pl) in zip(_CURVE, _CURVE[1:]):
        if mv >= vl:
            return round(pl + (ph - pl) * (mv - vl) / (vh - vl))
    return 0


def battery(d: Dev) -> dict | None:
    """{"percent": int|None, "charging": bool}, None = kein Akku."""
    try:
        if d.centurion:
            if not d.has(0x0104):
                return None
            r = d.call(0x0104, 0)
            return {"percent": r[0], "charging": len(r) > 2 and r[2] in (1, 2)}
        if d.has(0x1004):
            r = d.call(0x1004, 1)
            approx = {8: 90, 4: 55, 2: 20, 1: 5}.get(r[1])
            return {"percent": r[0] or approx, "charging": r[2] in (1, 2, 3)}
        if d.has(0x1000):
            r = d.call(0x1000, 0)
            return {"percent": r[0] or None, "charging": r[2] in (1, 2, 3, 4)}
        if d.has(0x1001):
            r = d.call(0x1001, 0)
            return {"percent": millivolt_to_percent(_u16(r)), "charging": bool(r[2] & 0x80)}
        if d.has(0x1F20):
            r = d.call(0x1F20, 0)
            if not r[2] & 1:
                raise DeviceOffline(tr("Headset ausgeschaltet"))
            return {"percent": millivolt_to_percent(_u16(r)), "charging": bool(r[2] & 2)}
    except (HidppError, IndexError) as e:
        log.debug("Akku nicht lesbar: %s", e)
        return {"percent": None, "charging": False}
    return None
