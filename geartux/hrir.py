"""Raumimpulsantworten für virtuellen 7.1-Raumklang, selbst berechnet nach dem Kugelkopfmodell von Brown und Duda (1998).

Je Lautsprecher und Ohr: Laufzeit um den Kopf, Abschattung hoher Töne, Reflexionen der Ohrmuschel und ein wenig Raum,
damit der Klang außerhalb des Kopfes entsteht.
"""

from __future__ import annotations

import math
import struct
from pathlib import Path

RATE = 48000
LENGTH = 2048
SPEAKERS = {"FL": -30, "FR": 30, "FC": 0, "LFE": None, "RL": -145, "RR": 145, "SL": -95, "SR": 95}  # Winkel, 0 ist vorn
HEAD, SOUND = 0.0875, 343.0
OVERSAMPLE = 4  # feinere Laufzeiten als ein Abtastwert


def _tap(out: list[float], at: float, gain: float) -> None:
    """Impuls zwischen zwei Abtastwerten, auf vier Werte verteilt (Lagrange)."""
    i = int(at) - 1
    x = at - i
    w = (-(x - 1) * (x - 2) * (x - 3) / 6, x * (x - 2) * (x - 3) / 2, -x * (x - 1) * (x - 3) / 2, x * (x - 1) * (x - 2) / 6)
    for k, v in enumerate(w):
        if 0 <= i + k < len(out):
            out[i + k] += gain * v


def _shadow(x: list[float], angle: float) -> list[float]:
    """Kopfabschattung: ein Pol, eine Nullstelle. angle ist der Winkel zwischen Schall und Ohr in Grad."""
    alpha = 1.05 + 0.95 * math.cos(math.radians(angle) * 1.2)
    beta = 2 * SOUND / HEAD / RATE
    b0, b1, a1 = (2 * alpha + beta) / (2 + beta), (beta - 2 * alpha) / (2 + beta), (beta - 2) / (2 + beta)
    out, px, py = [], 0.0, 0.0
    for v in x:
        py = b0 * v + b1 * px - a1 * py
        px = v
        out.append(py)
    return out


def _lowpass(x: list[float], cut: float) -> list[float]:
    k, y, out = 1 - math.exp(-2 * math.pi * cut / RATE), 0.0, []
    for v in x:
        y += k * (v - y)
        out.append(y)
    return out


def _path(azimuth: float, ear: int, pinna: bool = True) -> tuple[list[float], float]:
    """Antwort eines Ohrs (-1 links, 1 rechts) auf Schall aus einer Richtung und deren Laufzeit in Abtastwerten."""
    between = abs((azimuth - ear * 90 + 180) % 360 - 180)
    r = math.radians(between)
    delay = HEAD / SOUND * (1 - math.cos(r) if between < 90 else 1 + r - math.pi / 2) * RATE
    x = [0.0] * 128
    _tap(x, 4, 1.0)
    if pinna:  # die Ohrmuschel spiegelt Schall von vorn stärker, daran unterscheidet man vorn und hinten
        front = max(0.0, math.cos(math.radians(azimuth)))
        for gain, base, depth in ((0.5, 2, 1), (-1.0, 4, 5), (0.5, 7, 5), (-0.25, 11, 5), (0.25, 13, 5)):
            _tap(x, 4 + (base + depth * math.cos(math.radians(azimuth) / 2) * 0.5) * RATE / 44100, gain * (0.25 + 0.45 * front))
    x = _shadow(x, between)
    if abs(azimuth) > 90:  # von hinten dämpft die Ohrmuschel die Höhen
        dull, amount = _lowpass(x, 5000), 0.55 * (abs(azimuth) - 90) / 90 + 0.25
        x = [a + (b - a) * amount for a, b in zip(x, dull, strict=True)]
    return x, delay


def response(azimuth: float | None, ear: int) -> list[float]:
    out = [0.0] * LENGTH
    if azimuth is None:  # der Tiefton hat keine Richtung
        out[4] = 1.0
        return _lowpass(_lowpass(out, 160), 160)
    # Direktschall und ein kleiner Raum: Wände spiegeln die Richtung, jeder Umweg kommt später und leiser
    for turn, late, gain, dull in ((azimuth, 0.0, 1.0, 0), (180 - azimuth, 0.0113, 0.20, 5000), (-azimuth, 0.0077, 0.24, 6000),
                                   (azimuth + 40, 0.0151, 0.1, 4500), (azimuth - 40, 0.0151, 0.1, 4500), (180 + azimuth, 0.0267, 0.09, 3000)):  # fmt: skip
        x, delay = _path((turn + 180) % 360 - 180, ear, pinna=not late)
        if dull:
            x = _lowpass(x, dull)
        start = delay + late * RATE
        whole, part = int(start), start - int(start)
        for i, v in enumerate(x):
            for k, w in ((0, 1 - part), (1, part)):
                if v and whole + i + k < LENGTH:
                    out[whole + i + k] += gain * v * w
    return out


def table() -> dict[str, tuple[list[float], list[float]]]:
    """Je Lautsprecher linkes und rechtes Ohr, gemeinsam so eingepegelt, dass Stereo nicht übersteuert."""
    raw = {name: (response(a, -1), response(a, 1)) for name, a in SPEAKERS.items()}
    energy = math.sqrt(sum(v * v for ear in raw["FL"] for v in ear) / 2)
    scale = 0.31 / energy  # lauter Stereoton bleibt gerade unter der Grenze
    return {name: tuple([v * scale for v in ear] for ear in pair) for name, pair in raw.items()}  # type: ignore[misc]


def write(path: Path, channels: list[list[float]], mask: int = 0) -> None:
    """WAV mit 32-Bit-Gleitkomma. mask ordnet den Kanälen ihre Lautsprecher zu."""
    n, frames = len(channels), len(channels[0])
    data = struct.pack(f"<{n * frames}f", *(c[i] for i in range(frames) for c in channels))
    sub = struct.pack("<HHIIHHHHI", 0xFFFE, n, RATE, RATE * n * 4, n * 4, 32, 22, 32, mask) + b"\3\0\0\0\0\0\x10\0\x80\0\0\xaa\0\x38\x9b\x71"
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(sub)) + sub + b"data" + struct.pack("<I", len(data)) + data
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
