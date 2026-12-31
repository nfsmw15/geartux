"""Seiten für das 320x240-Farbdisplay der G19."""

from __future__ import annotations

import datetime
import math
import os
import shutil
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

from PIL import Image, ImageChops, ImageDraw, ImageFont

from . import feeds, mumble, online, teamspeak, teamspeak6
from .feeds import Feed

W, H = 320, 240
PAGES = {"clock": "Uhr", "system": "System", "media": "Medien", "devices": "Geräte", "mouse": "Maus", "gkeys": "G-Tasten",
         "procs": "Prozesse", "disks": "Laufwerke", "servers": "Server", "homeassistant": "Home Assistant", "proxmox": "Proxmox", "teamspeak": "TeamSpeak 3", "teamspeak6": "TeamSpeak 6", "mumble": "Mumble", "stopwatch": "Stoppuhr", "timer": "Timer",
         "command": "Eigene Anzeige", "image": "Bild"}  # fmt: skip
DEFAULTS = {"pages": ["clock", "system", "media", "devices", "mouse", "gkeys"], "page": "clock", "accent": "#4db8ff", "theme": "dark", "blue": 100,
            "image": "", "servers": "", "command": "", "command_every": 10,
            "ha_url": "", "ha_token": "", "ha_cert": "", "ha_entities": "",
            "pve_url": "", "pve_token_id": "", "pve_token": "", "pve_cert": ""}  # fmt: skip
SECRETS = ("ha_token", "pve_token")  # verlassen den Dienst nicht
MENU_ROWS = 6
VOICE = ("teamspeak", "teamspeak6", "mumble")
VOICE_ROWS = 5
VOICE_MENU = {"mikrofon": ("Mikrofon", "an", "stumm"), "ton": ("Ton", "an", "stumm"), "abwesend": ("Abwesend", "nein", "ja"),
              "raum": ("Raum wechseln", "", "")}  # fmt: skip
SCROLL = {"proxmox": 1, "servers": 6, "disks": 4, "devices": 5, **dict.fromkeys(VOICE, VOICE_ROWS)}  # sichtbare Zeilen der Seiten, die rollen
Color = tuple[int, int, int]


class Look(NamedTuple):
    """Farben einer Darstellung. Das Panel ist kontrastarm: dunkle Grautöne verschwinden darauf."""

    label: str
    bg: Color
    fg: Color
    dim: Color
    bar: Color
    box: Color
    red: Color
    green: Color
    amber: Color
    accent: Color | None = None  # statt der voreingestellten Akzentfarbe
    bold: bool = False


THEMES = {
    "dark": Look("Dunkel", (8, 10, 14), (255, 255, 255), (192, 202, 214), (66, 79, 98), (36, 44, 57),
                 (255, 110, 98), (92, 224, 146), (255, 196, 84)),
    "light": Look("Hell", (246, 248, 250), (14, 18, 24), (78, 88, 102), (200, 208, 218), (226, 231, 237),
                  (196, 36, 26), (18, 128, 62), (164, 96, 0)),
    # Für gealterte Displays mit Blaustich: dunkle Flächen ganz ohne Blau, Schrift durchgehend fett
    "contrast": Look("Kontrast", (0, 0, 0), (255, 255, 255), (255, 236, 190), (92, 72, 0), (44, 36, 0),
                     (255, 84, 60), (70, 255, 60), (255, 170, 0), accent=(255, 214, 0), bold=True),
}  # fmt: skip
DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
MONTHS = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
          "November", "Dezember")  # fmt: skip


def _luminance(c: Color) -> float:
    r, g, b = ((v / 255) ** 2.2 for v in c)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def readable(color: Color, bg: Color) -> Color:
    """Gewählte Farbe so weit abdunkeln oder aufhellen, dass sie sich vom Hintergrund abhebt."""
    back, to = _luminance(bg), 0 if _luminance(bg) > 0.4 else 255
    for step in range(21):
        r, g, b = (round(v + (to - v) * step / 20) for v in color)
        light, dark = sorted((_luminance((r, g, b)), back), reverse=True)
        if (light + 0.05) / (dark + 0.05) >= 4.5:
            break
    return r, g, b


def to_rgb565(img: Image.Image, blue: int = 100) -> bytes:
    """Pixeldaten im G19-Format: spaltenweise von links, je Pixel RGB565 little-endian. blue: Blauanteil in Prozent."""
    r, g, b = img.convert("RGB").transpose(Image.Transpose.TRANSPOSE).split()
    if blue != 100:
        b = b.point([v * blue // 100 for v in range(256)])
    high = ImageChops.add(r.point([v & 0xF8 for v in range(256)]), g.point([v >> 5 for v in range(256)]))
    low = ImageChops.add(g.point([(v & 0x1C) << 3 for v in range(256)]), b.point([v >> 3 for v in range(256)]))
    return Image.merge("LA", (low, high)).tobytes()


@lru_cache
def _font_file(bold: bool) -> str | None:
    try:
        r = subprocess.run(["fc-match", "-f", "%{file}", "sans:bold" if bold else "sans"],
                           capture_output=True, text=True, timeout=3)  # fmt: skip
        return r.stdout or None
    except (OSError, subprocess.SubprocessError):
        return None


@lru_cache
def font(size: int, bold: bool = False) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    path = _font_file(bold)
    if path:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default()


def fit(d: ImageDraw.ImageDraw, text: str, f: ImageFont.ImageFont | ImageFont.FreeTypeFont, width: int) -> str:
    if d.textlength(text, f) <= width:
        return text
    while text and d.textlength(text + "…", f) > width:
        text = text[:-1]
    return text + "…"


class Stats:
    """Sammelt Systemwerte im Hintergrund, damit das Zeichnen nie blockiert."""

    def __init__(self) -> None:
        self.cpu = self.mem = 0.0
        self.temp: float | None = None
        self.gpu: tuple[int, int | None] | None = None
        self.down = self.up = 0.0
        self.history: deque[float] = deque([0.0] * 100, maxlen=100)
        self.media: dict[str, str] | None = None
        self._cpu_last = self._net_last = (0, 0)
        self._net_time = 0.0
        self._nvidia = shutil.which("nvidia-smi")
        self._playerctl = shutil.which("playerctl")

    def update(self, page: str = "system") -> None:
        """Jede Sekunde. Fremde Programme (nvidia-smi, playerctl) laufen nur, wenn ihre Seite zu sehen ist."""
        if page == "system":
            self.gpu = self._read_gpu()
        elif page == "media":
            self.media = self._read_media()
        if time.monotonic() - self._net_time < 0.9:
            return  # nur wegen eines Seitenwechsels aufgerufen, die Messspanne wäre zu kurz
        f = [int(x) for x in Path("/proc/stat").read_text().split("\n", 1)[0].split()[1:9]]
        total, idle = sum(f), f[3] + f[4]
        dt = total - self._cpu_last[0]
        if self._cpu_last[0] and dt:
            self.cpu = 100 * (1 - (idle - self._cpu_last[1]) / dt)
        self._cpu_last = (total, idle)
        self.history.append(self.cpu)
        mem = dict(line.split(":") for line in Path("/proc/meminfo").read_text().splitlines())
        kb = {k: int(mem[k].split()[0]) for k in ("MemTotal", "MemAvailable")}
        self.mem = 100 * (1 - kb["MemAvailable"] / kb["MemTotal"])
        rx = tx = 0
        for line in Path("/proc/net/dev").read_text().splitlines()[2:]:
            name, data = line.split(":")
            if (Path("/sys/class/net") / name.strip() / "device").exists():  # nur echte Schnittstellen
                v = data.split()
                rx, tx = rx + int(v[0]), tx + int(v[8])
        now = time.monotonic()
        if self._net_time:
            span = max(now - self._net_time, 0.1)
            self.down, self.up = max(rx - self._net_last[0], 0) / span, max(tx - self._net_last[1], 0) / span
        self._net_last, self._net_time = (rx, tx), now
        self.temp = self._read_temp()

    @staticmethod
    def _read_temp() -> float | None:
        for hw in Path("/sys/class/hwmon").glob("hwmon*"):
            try:
                if (hw / "name").read_text().strip() in ("coretemp", "k10temp", "zenpower", "cpu_thermal"):
                    return int((hw / "temp1_input").read_text()) / 1000
            except (OSError, ValueError):
                continue
        return None

    def _read_gpu(self) -> tuple[int, int | None] | None:
        for busy in Path("/sys/class/drm").glob("card?/device/gpu_busy_percent"):
            try:
                temps = [int(t.read_text()) // 1000 for t in busy.parent.glob("hwmon/hwmon*/temp1_input")]
                return int(busy.read_text()), temps[0] if temps else None
            except (OSError, ValueError):
                continue
        if self._nvidia:
            out = _run(self._nvidia, "--query-gpu=utilization.gpu,temperature.gpu", "--format=csv,noheader,nounits")
            try:
                load, temp = out.splitlines()[0].split(",")
                return int(load), int(temp)
            except (IndexError, ValueError):
                pass
        return None

    def _read_media(self) -> dict[str, str] | None:
        if not self._playerctl:
            return None
        out = _run(self._playerctl, "metadata", "--format", "{{status}}\t{{title}}\t{{artist}}\t{{position}}\t{{mpris:length}}")
        parts = out.rstrip("\n").split("\t")
        return dict(zip(("status", "title", "artist", "pos", "len"), parts)) if len(parts) == 5 else None


def _run(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


COLORS = [
    ("#ffffff", "Weiß"), ("#ff0000", "Rot"), ("#ff7a00", "Orange"), ("#ffd500", "Gelb"),
    ("#00ff00", "Grün"), ("#00ff90", "Türkis"), ("#00d5ff", "Hellblau"), ("#0040ff", "Blau"),
    ("#b400ff", "Violett"), ("#ff00a0", "Pink"), ("#ff7090", "Rosa"), ("#000000", "Aus"),
]  # fmt: skip


def _swatch_of(color: str) -> int | None:
    return next((i for i, (c, _) in enumerate(COLORS) if c == color), None)


class Display:
    """Zeichnet die aktuelle Seite und reagiert auf die Displaytasten."""

    def __init__(self, config: dict, devices: Callable[[], list[dict]], changed: Callable[[str, object], None],
                 bindings: Callable[[], dict[str, str]] = dict):  # fmt: skip
        self.stats = Stats()
        self._bindings = bindings
        self._watch: tuple[float, float | None] = (0.0, None)  # Stoppuhr: gesammelte Zeit, läuft seit
        self._timer_len = 300.0
        self._timer_left = 300.0
        self._timer_end: float | None = None
        self._timer_rang = False
        self._servers: list[tuple[str, str, int | None]] = []
        self._command = ""
        self._online: dict[str, Any] = {}
        self._online_config: dict[str, dict] = {}
        self.voice: dict[str, Any] = {"teamspeak": teamspeak.TeamSpeak(), "teamspeak6": teamspeak6.TeamSpeak6(), "mumble": mumble.Mumble()}
        self._detail: tuple[str, str] = ("", "")  # Proxmox: Art und Name der gezeigten Einzelheiten
        self._stats_due = 0.0
        self._mumble_due = 0.0
        self._rooms: Any = None  # Liste, online.Problem oder noch nicht geladen
        self._cursor = {"homeassistant": 0, **dict.fromkeys(SCROLL, 0)}
        self.feeds = {
            "disks": Feed(feeds.disks, 10), "procs": Feed(feeds.Processes(), 2),
            "servers": Feed(lambda: feeds.check_servers(self._servers), 10),
            "command": Feed(lambda: feeds.command_output(self._command), 10),
            "homeassistant": Feed(online.safe(lambda: self._online["homeassistant"].read()), 5),
            "proxmox": Feed(online.safe(lambda: self._online["proxmox"].read()), 10),
            **{page: Feed(online.safe(v.read), 0.2) for page, v in self.voice.items()},
        }  # fmt: skip
        self._devices = devices
        self._changed = changed  # (Name, Wert): Helligkeit und Farbe wirken auf das Gerät
        self._lock = threading.RLock()
        self._views: list[str] = []  # offene Menüebenen: menu, settings, color
        self._row = 0
        self._swatch: int | None = None  # None: Farbe stammt aus der freien Wahl am Rechner
        self._before = "#ffffff"
        self.bank, self.color, self.brightness = 1, "#ffffff", 100
        self.program = "Auto (Standard)"
        self._toast: tuple[str, float] | None = None
        self._image: tuple[str, float, Image.Image] | None = None
        self.wake = threading.Event()  # neu zeichnen
        self.refresh = threading.Event()  # Daten der Seite gleich holen
        self.configure(config)

    def configure(self, config: dict) -> None:
        with self._lock:
            pages = [p for p in config.get("pages") or DEFAULTS["pages"] if p in PAGES]
            self.pages = pages or ["clock"]
            self.page = config.get("page") if config.get("page") in self.pages else self.pages[0]
            self.theme = config.get("theme") if config.get("theme") in THEMES else "dark"
            self.look = THEMES[self.theme]
            self.blue = config.get("blue", 100)
            accent = config.get("accent", DEFAULTS["accent"])
            r, g, b = (int(accent[i : i + 2], 16) for i in (1, 3, 5))
            own = self.look.accent if accent == DEFAULTS["accent"] else None
            self.accent = own or readable((r, g, b), self.look.bg)
            self.image = config.get("image", "")
            try:
                servers = feeds.parse_servers(config.get("servers", ""))
            except ValueError:
                servers = []
            if servers != self._servers:
                self._servers = servers
                self.feeds["servers"].reset()
            if config.get("command", "") != self._command:
                self._command = config.get("command", "")
                self.feeds["command"].reset()
            for page, prefix in online.PREFIX.items():
                part = {k: v for k, v in config.items() if k.startswith(f"{prefix}_")}
                if part != self._online_config.get(page):
                    self._online_config[page] = part
                    try:
                        self._online[page] = online.build(page, config)
                    except ValueError:
                        self._online[page] = None
                    self.feeds[page].reset()
            self.feeds["command"].every = config.get("command_every", 10)
        self.refresh.set()
        self.wake.set()

    @property
    def pace(self) -> float:
        """Abstand zwischen zwei collect(). Wer spricht, soll man sofort sehen."""
        return 0.25 if self.page in VOICE else 1.0

    def collect(self) -> None:
        """Läuft jede Sekunde (siehe pace) neben dem Zeichnen und gleich nach einem Seitenwechsel."""
        page = self.page
        if (feed := self.feeds.get(page)) and self._online.get(page, True):
            feed.poll(self.wake.set)
        if page != "mumble" and "mumble" in self.pages and time.monotonic() >= self._mumble_due:
            self._mumble_due = time.monotonic() + 15  # auch nebenbei, damit sich neue Räume für die Liste merken lassen
            self.feeds["mumble"].poll()
        if page not in VOICE or time.monotonic() >= self._stats_due:
            self._stats_due = time.monotonic() + 0.95
            self.stats.update(page)
        if page in ("system", "media"):
            self.wake.set()
        with self._lock:
            rang = self._timer_end is not None and time.monotonic() >= self._timer_end
            if rang:
                self._timer_end, self._timer_left, self._timer_rang = None, 0.0, True
        if rang:
            if "timer" in self.pages:
                self._go("timer")
            self._changed("notice", "Timer abgelaufen")
            self.wake.set()

    def _key_page(self, name: str) -> bool:
        """Tasten, die auf der gezeigten Seite etwas Eigenes tun."""
        now = time.monotonic()
        if self.page == "stopwatch" and name in ("OK", "DOWN"):
            total, since = self._watch
            if name == "DOWN":
                self._watch = (0.0, None if since is None else now)
            else:
                self._watch = (total, now) if since is None else (total + now - since, None)
        elif self.page == "timer" and name in ("OK", "UP", "DOWN"):
            if self._timer_rang:
                self._timer_rang, self._timer_left = False, self._timer_len
            elif name == "OK":
                if self._timer_end is None:
                    self._timer_end = now + self._timer_left
                else:
                    self._timer_left, self._timer_end = max(self._timer_end - now, 1.0), None
            else:
                step = 60 if name == "UP" else -60
                if self._timer_end is not None:
                    self._timer_end = max(self._timer_end + step, now + 1)
                else:
                    whole = self._timer_left // 60 * 60 if self._timer_left % 60 else self._timer_left
                    self._timer_left = self._timer_len = min(max(whole + step, 60.0), 5940.0)
        elif self.page == "media" and name in ("OK", "UP", "DOWN"):
            what = {"OK": "play-pause", "UP": "next", "DOWN": "previous"}[name]
            threading.Thread(target=_run, args=("playerctl", what), daemon=True).start()
        elif self.page == "proxmox" and name in ("UP", "DOWN", "OK") and (rows := self._online_rows("proxmox")):
            at = min(self._cursor["proxmox"], len(rows) - 1)
            if name == "OK":
                self._show_detail(rows[at])
                self._views = ["proxmox"]
            else:
                self._cursor["proxmox"] = max(0, min(at + (1 if name == "DOWN" else -1), len(rows) - 1))
        elif self.page in VOICE and name == "OK":  # nichts schaltet direkt, ein Fehlgriff soll niemanden stumm machen
            self._views, self._row = ["voice"], 0
        elif self.page in self._cursor and name in ("UP", "DOWN"):
            last = self._row_count(self.page) - SCROLL.get(self.page, 1)
            step = 1 if name == "DOWN" else -1
            self._cursor[self.page] = max(0, min(self._cursor[self.page] + step, last))
        elif self.page == "homeassistant" and name == "OK" and (row := self._selected()) and row["switch"]:
            threading.Thread(target=self._toggle, args=(self._online[self.page], row), daemon=True).start()
        elif self.page in self.feeds and name == "OK":
            self.feeds[self.page].again()
            self.refresh.set()
        else:
            return False
        return True

    def _row_count(self, page: str) -> int:
        if page == "devices":
            return len(self._devices())
        if page in VOICE:
            return len(self._people())
        return len(self._online_rows(page) if page in online.PREFIX else self.feeds[page].value or [])

    def _first(self, page: str, rows: int) -> int:
        """Oberste sichtbare Zeile, auch wenn inzwischen Zeilen weggefallen sind."""
        return max(0, min(self._cursor[page], rows - SCROLL[page]))

    def _online_rows(self, page: str) -> list[Any]:
        value = self.feeds[page].value
        if page == "homeassistant":
            return value if isinstance(value, list) else []
        if not isinstance(value, dict):
            return []
        return [*(("node", n) for n in value["nodes"]), *(("store", s) for s in value["full"]), *(("backup", b) for b in value["backup"]),
                *(("guest", g) for g in value["guests"]), *(("store", s) for s in value["stores"])]  # fmt: skip

    def _show_detail(self, row: tuple[str, dict]) -> None:
        kind, r = row
        self._detail = kind, str(r.get("id", r["name"]))
        if source := self._online.get("proxmox"):
            source.detail = r["name"] if kind == "node" else ""
        if kind == "node" and not r["more"]:
            self.feeds["proxmox"].again()
            self.refresh.set()

    def _detail_at(self, rows: list[Any]) -> int | None:
        return next((i for i, (k, r) in enumerate(rows) if (k, str(r.get("id", r["name"]))) == self._detail), None)

    def _key_proxmox(self, name: str) -> None:
        rows = self._online_rows("proxmox")
        if name in ("OK", "BACK") or not rows:
            self._views = []
        elif name in ("UP", "DOWN"):
            at = self._detail_at(rows) or 0
            self._cursor["proxmox"] = at = (at + (1 if name == "DOWN" else -1)) % len(rows)
            self._show_detail(rows[at])

    def _view_proxmox(self, d: ImageDraw.ImageDraw) -> None:
        rows = self._online_rows("proxmox")
        at = self._detail_at(rows)
        if at is None:
            self._head(d, "Proxmox")
            if self._online_ready(d, "proxmox"):
                self._hint(d, "Nicht mehr vorhanden")
            return
        kind, r = rows[at]
        self._head(d, {"node": "Knoten", "store": "Speicher", "backup": "Sicherungen", "guest": r.get("kind", "")}[kind])
        d.text((W / 2 + 20, 20), f"{at + 1} von {len(rows)}", self.look.dim, self._font(15), anchor="mm")
        if kind != "backup":
            d.text((14, 50), fit(d, r["name"], self._font(20, True), W - 28), self.look.fg, self._font(20, True), anchor="lm")
        top = 48 if kind == "backup" else 80
        for i, (label, text, color) in enumerate(self._proxmox_lines(kind, r)):
            y, f = top + i * 26, self._font(16)
            d.text((W - 14, y), fit(d, text, f, 206), color or self.look.fg, f, anchor="rm")
            room = int(W - 40 - min(206, d.textlength(text, f)))
            d.text((14, y), fit(d, label, f, room), self.look.dim, f, anchor="lm")

    def _proxmox_lines(self, kind: str, r: dict) -> list[tuple[str, str, Color | None]]:
        """Bis zu sechs Zeilen (Beschriftung, Wert, Farbe) für die Einzelansicht."""

        def part(used: float, total: float) -> tuple[str, Color | None]:
            share = 100 * used / total if total else 0
            return f"{_size(used)} von {_size(total)}", self.look.red if share >= 90 else None

        if kind == "store":
            return [("Belegt", f"{r['share']:.0f} %", self.look.red if r["share"] >= 90 else None), ("Benutzt", _size(r["disk"]), None),
                    ("Frei", _size(r["disk_total"] - r["disk"]), None), ("Größe", _size(r["disk_total"]), None)]  # fmt: skip
        if kind == "backup":
            guests = {str(g["id"]): g["name"] for k, g in self._online_rows("proxmox") if k == "guest"}
            out = []
            for t in r["tasks"][:7]:
                ok = online.task_ok(t)
                who = guests.get(str(t.get("id")), str(t.get("id") or "") or "Alle")
                text = f"{_when(t['starttime'])}  {'läuft' if not t.get('endtime') else 'ok' if ok else 'Fehler'}"
                out.append((who, text, None if ok or not t.get("endtime") else self.look.red))
            return out
        if not r["on"]:
            out = [("Zustand", "offline" if kind == "node" else "aus", self.look.red if kind == "node" else self.look.dim)]
        else:
            out = [("Läuft seit", _duration(r["uptime"]), None), ("CPU", f"{r['cpu']:.0f} % von {r['cores']} Kernen", self.look.red if r["cpu"] >= 90 else None),
                   ("RAM", *part(r["used"], r["total"]))]  # fmt: skip
        if kind == "node":
            more = r["more"]
            if load := more.get("loadavg"):
                out.append(("Last 1/5/15 min", "  ".join(str(x).replace(".", ",") for x in load), None))
            if (root := more.get("rootfs")) and root.get("total"):
                out.append(("Systemplatte", *part(root["used"], root["total"])))
            if version := str(more.get("pveversion", "")):
                out.append(("Version", version.split("/")[1] if "/" in version else version, None))
            return out
        if r["disk_total"]:  # bei virtuellen Maschinen kennt Proxmox nur die Größe
            out.append(("Platte", *part(r["disk"], r["disk_total"])) if r["disk"] else ("Platte", _size(r["disk_total"]), None))
        if r["net"]:
            out.append(("Down / Up", "  /  ".join(_rate(v) for v in r["net"]), None))
        if t := r["backup"]:
            ok = online.task_ok(t) or not t.get("endtime")
            out.append(("Sicherung", _when(t["starttime"]) + ("" if ok else "  Fehler"), None if ok else self.look.red))
        if not r["on"] or len(out) < 6:
            out.append(("Knoten", r["node"], None))
        return out

    def _selected(self) -> dict | None:
        rows = self._online_rows("homeassistant")
        return rows[min(self._cursor["homeassistant"], len(rows) - 1)] if rows else None

    def _toggle(self, source: online.HomeAssistant, row: dict) -> None:
        try:
            source.toggle(row["entity"])
            self.toast(row["name"])
        except online.Problem as e:
            self.toast(str(e))
        for wait in (0.3, 1.5):  # manche Geräte melden den neuen Zustand erst nach einem Moment
            time.sleep(wait)
            self.feeds["homeassistant"].again()
            self.refresh.set()

    def _people(self) -> list[dict]:
        value = self.feeds[self.page].value
        people = value["people"] if isinstance(value, dict) else []
        if len(people) > VOICE_ROWS:  # sonst spräche jemand außerhalb des Bildes
            people = sorted(people, key=lambda p: not p["talking"])
        return people

    def _voice_menu(self) -> list[str]:
        client = self.voice[self.page]
        return [k for k in VOICE_MENU if k in client.switches or k == "raum" and client.rooms]

    def _key_voice(self, name: str) -> None:
        menu, page = self._voice_menu(), self.page
        if name in ("UP", "DOWN"):
            self._row = (self._row + (1 if name == "DOWN" else -1)) % len(menu)
        elif name == "BACK":
            self._views = []
        elif name == "OK" and (what := menu[self._row]) == "raum":
            self._views.append("rooms")
            self._row, self._rooms = 0, None
            threading.Thread(target=self._load_rooms, args=(self.voice[page],), daemon=True).start()
        elif name == "OK":  # das Menü bleibt offen und zeigt den neuen Zustand
            threading.Thread(target=self.voice_toggle, args=(page, what), daemon=True).start()

    def _view_voice(self, d: ImageDraw.ImageDraw) -> None:
        self._head(d, PAGES[self.page])
        value, menu = self.feeds[self.page].value, self._voice_menu()
        for i, what in enumerate(menu):
            label, off, on = VOICE_MENU[what]
            y, selected = 44 + i * 36, i == self._row
            self._line(d, y, label, selected)
            if on and isinstance(value, dict) and value["connected"]:
                active = value[what]
                color = self.look.bg if selected else self.look.red if active else self.look.fg
                d.text((W - 20, y + 15), on if active else off, color, self._font(18, selected or active), anchor="rm")
        d.text((W / 2, 220), "OK: Räume zeigen" if menu[self._row] == "raum" else "OK: umschalten", self.look.dim, self._font(15), anchor="mm")

    def _load_rooms(self, client: Any) -> None:
        rooms = online.safe(client.rooms)()
        with self._lock:
            self._rooms = rooms
            if isinstance(rooms, list) and self._views[-1:] == ["rooms"]:
                self._row = next((i for i, r in enumerate(rooms) if r["here"]), 0)
        self.wake.set()

    def _key_rooms(self, name: str) -> None:
        rooms = self._rooms if isinstance(self._rooms, list) else []
        step = {"UP": -1, "DOWN": 1, "LEFT": -MENU_ROWS, "RIGHT": MENU_ROWS}.get(name)
        if step and rooms:
            row = self._row + step
            self._row = row % len(rooms) if abs(step) == 1 else max(0, min(row, len(rooms) - 1))
        elif name == "BACK":
            self._views.pop()
            self._row = len(self._voice_menu()) - 1
        elif name == "OK" and rooms:
            room, page = rooms[self._row], self.page

            def join() -> str:
                self.voice[page].join(room["cid"])
                return room["name"]

            threading.Thread(target=self._voice_act, args=(page, join), daemon=True).start()
            self._views = []

    def _view_rooms(self, d: ImageDraw.ImageDraw) -> None:
        self._head(d, "Raum wechseln")
        rooms = self._rooms
        if not isinstance(rooms, list) or not rooms:
            self._hint(d, "Wird geladen …" if rooms is None else str(rooms) if rooms else "Keine Räume gefunden")
            return
        d.text((W / 2 + 34, 20), f"{self._row + 1} von {len(rooms)}", self.look.dim, self._font(15), anchor="mm")
        first = max(0, min(self._row - MENU_ROWS // 2, len(rooms) - MENU_ROWS))
        for i, r in enumerate(rooms[first : first + MENU_ROWS]):
            y, on = 40 + i * 32, first + i == self._row
            if on:
                d.rounded_rectangle((10, y, W - 10, y + 30), 6, fill=self.accent)
            x, f = 22 + 14 * min(r["depth"], 4), self._font(18, on)
            color = self.look.bg if on else self.accent if r["here"] else self.look.fg
            count = str(r["people"]) if r["people"] else ""
            self._branches(d, rooms, first + i, y, self.look.bg if on else self.look.dim)
            d.text((W - 20, y + 15), count, self.look.bg if on else self.look.dim, f, anchor="rm")
            d.text((x, y + 15), fit(d, r["name"], f, int(W - 34 - x - d.textlength(count, f))), color, f, anchor="lm")
        if self.page == "mumble" and not self.voice["mumble"].plugin and len(rooms) < 5:
            for y, text in ((204, "Alle Räume: In Mumble unter"), (224, "Plugins „GearTux“ einschalten")):
                d.text((W / 2, y), text, self.look.dim, self._font(15), anchor="mm")
        self._more(d, first, len(rooms))

    @staticmethod
    def _branches(d: ImageDraw.ImageDraw, rooms: list[dict], at: int, y: int, color: Any) -> None:
        """Linien vom Raum zu dem darüber, damit man Unterräume auch erkennt, wenn der Hauptraum schon weggerollt ist."""
        depth = min(rooms[at]["depth"], 4)
        for level in range(1, depth + 1):
            later = next((r["depth"] for r in rooms[at + 1 :] if r["depth"] <= level), 0) == level
            x = 22 + 14 * (level - 1) + 4
            if later or level == depth:
                d.line((x, y - 1, x, y + (31 if later else 15)), fill=color)
            if level == depth:
                d.line((x, y + 15, x + 6, y + 15), fill=color)

    def voice_toggle(self, page: str, what: str) -> str:
        return self._voice_act(page, lambda: self.voice[page].toggle(what))

    def voice_join(self, page: str, name: str) -> str:
        return self._voice_act(page, lambda: self.voice[page].join_name(name))

    def _voice_act(self, page: str, act: Callable[[], str]) -> str:
        try:
            text = act()
        except online.Problem as e:
            text = str(e).replace("\n", " ")
        self.toast(text if len(text) < 34 else text[:32] + "…")
        self.feeds[page].again()
        self.refresh.set()
        return text

    def close(self) -> None:
        for client in self.voice.values():
            client.close()

    def toast(self, text: str) -> None:
        self._toast = (text, time.monotonic() + 1.8)
        self.wake.set()

    @property
    def in_menu(self) -> bool:
        return bool(self._views)

    def set_color(self, bank: int, color: str) -> None:
        """Von der G19 gemeldet: aktive Ebene und ihre Farbe."""
        with self._lock:
            if bank != self.bank and self._views[-1:] == ["color"]:  # M-Taste bei offener Farbwahl
                self._before = color
                self._swatch = _swatch_of(color)
            self.bank, self.color = bank, color
        self.wake.set()

    def set_brightness(self, v: int) -> None:
        self.brightness = v
        self.wake.set()

    def key(self, name: str) -> None:
        with self._lock:
            if name == "MENU":
                if self._views:
                    self._close()
                else:
                    self._views, self._row = ["menu"], self.pages.index(self.page)
            elif name == "SETTINGS":
                if "settings" in self._views:
                    self._close()
                else:
                    self._views, self._row = ["settings"], 0
            elif self._views:
                getattr(self, f"_key_{self._views[-1]}")(name)
            elif self._key_page(name):
                pass
            elif name in ("LEFT", "RIGHT"):
                self._go(self.pages[(self.pages.index(self.page) + (1 if name == "RIGHT" else -1)) % len(self.pages)])
            elif name == "BACK":
                self._go(self.pages[0])
        self.wake.set()

    def _close(self) -> None:
        if self._views[-1] == "color":
            self._discard_color()
        self._views = []

    def _key_menu(self, name: str) -> None:
        rows = len(self.pages) + 1
        if name in ("UP", "DOWN"):
            self._row = (self._row + (1 if name == "DOWN" else -1)) % rows
        elif name == "OK" and self._row == rows - 1:
            self._views.append("settings")
            self._row = 0
        elif name in ("OK", "BACK"):
            if name == "OK":
                self._go(self.pages[self._row])
            self._views = []

    def _key_settings(self, name: str) -> None:
        if name in ("UP", "DOWN"):
            self._row = (self._row + (1 if name == "DOWN" else -1)) % 4
        elif name == "BACK":
            self._views.pop()
            self._row = len(self.pages)  # im Menü steht „Einstellungen“ ganz unten
        elif self._row == 0 and name in ("OK", "RIGHT"):
            self._views.append("color")
            self._before = self.color
            self._swatch = _swatch_of(self.color)
        elif self._row == 1 and name in ("LEFT", "RIGHT"):
            self._changed("lcd_brightness_step", 10 if name == "RIGHT" else -10)
        elif self._row == 2 and name in ("LEFT", "RIGHT"):
            self._changed("program_step", 1 if name == "RIGHT" else -1)
        elif self._row == 3 and name in ("LEFT", "RIGHT", "OK"):
            names = list(THEMES)
            self._changed("theme", names[(names.index(self.theme) + (-1 if name == "LEFT" else 1)) % len(names)])

    def _key_color(self, name: str) -> None:
        """Die Tasten leuchten schon beim Blättern in der gewählten Farbe."""
        step = {"LEFT": -1, "RIGHT": 1, "UP": -4, "DOWN": 4}.get(name)
        if step:
            self._swatch = 0 if self._swatch is None else (self._swatch + step) % len(COLORS)
            self._changed("color", (self.bank, COLORS[self._swatch][0]))
        elif name in ("OK", "BACK"):
            if name == "BACK":
                self._discard_color()
            self._views.pop()

    def _discard_color(self) -> None:
        if self._swatch != _swatch_of(self._before):
            self._changed("color", (self.bank, self._before))

    def _go(self, page: str) -> None:
        if page != self.page:
            self.page = page
            self.refresh.set()
            self._changed("page", page)

    # -- Zeichnen ----------------------------------------------------------------------------
    def render(self) -> Image.Image:
        # Vor der Sperre: das Nachfragen beim Manager kann dauern, Tastendrücke sollen darauf nicht warten
        self._shown = (self._devices() if self.page == "devices" else [], self._bindings() if self.page == "gkeys" else {})
        with self._lock:
            img = Image.new("RGB", (W, H), self.look.bg)
            d = ImageDraw.Draw(img)
            if self._views:
                getattr(self, f"_view_{self._views[-1]}")(d)
            else:
                getattr(self, f"_draw_{self.page}")(img, d)
            if self._toast and time.monotonic() < self._toast[1]:
                f = self._font(17, True)
                w = d.textlength(self._toast[0], f)
                d.rounded_rectangle(((W - w) / 2 - 14, 198, (W + w) / 2 + 14, 230), 8, fill=self.accent)
                d.text((W / 2, 214), self._toast[0], self.look.bg, f, anchor="mm")
            return img

    def _font(self, size: int, bold: bool = False) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
        return font(size, bold or self.look.bold)

    def _head(self, d: ImageDraw.ImageDraw, title: str) -> None:
        d.text((14, 20), title, self.look.dim, self._font(15, True), anchor="lm")
        d.text((W - 14, 20), time.strftime("%H:%M"), self.look.dim, self._font(15), anchor="rm")

    def _line(self, d: ImageDraw.ImageDraw, y: int, text: str, selected: bool) -> None:
        if selected:
            d.rounded_rectangle((10, y, W - 10, y + 30), 6, fill=self.accent)
        d.text((22, y + 15), text, self.look.bg if selected else self.look.fg, self._font(18, selected), anchor="lm")

    def _view_menu(self, d: ImageDraw.ImageDraw) -> None:
        self._head(d, "Menü")
        rows = [*(PAGES[p] for p in self.pages), "Einstellungen"]
        first = max(0, min(self._row - MENU_ROWS // 2, len(rows) - MENU_ROWS))
        for i, text in enumerate(rows[first : first + MENU_ROWS]):
            self._line(d, 40 + i * 32, text, first + i == self._row)
        self._more(d, first, len(rows))

    def _view_settings(self, d: ImageDraw.ImageDraw) -> None:
        self._head(d, "Einstellungen")
        self._line(d, 48, f"Tastenfarbe M{self.bank}", self._row == 0)
        d.rounded_rectangle((W - 62, 54, W - 20, 72), 4, fill=self.color, outline=self.look.bg if self._row == 0 else self.look.dim)
        self._line(d, 88, "Displayhelligkeit", self._row == 1)
        d.text((W - 20, 103), f"{self.brightness} %", self.look.bg if self._row == 1 else self.look.fg, self._font(18), anchor="rm")
        self._line(d, 128, "Belegung", self._row == 2)
        f = self._font(16)
        d.text((W - 20, 143), fit(d, self.program, f, 180), self.look.bg if self._row == 2 else self.look.fg, f, anchor="rm")
        self._line(d, 168, "Design", self._row == 3)
        d.text((W - 20, 183), self.look.label, self.look.bg if self._row == 3 else self.look.fg, self._font(18), anchor="rm")
        hint = "OK: Farbe wählen" if self._row == 0 else "Links/Rechts: ändern"
        d.text((W / 2, 220), hint, self.look.dim, self._font(15), anchor="mm")

    def _view_color(self, d: ImageDraw.ImageDraw) -> None:
        self._head(d, f"Tastenfarbe M{self.bank}")
        for i, (color, _name) in enumerate(COLORS):
            x, y = 18 + i % 4 * 73, 40 + i // 4 * 47
            d.rounded_rectangle((x, y, x + 64, y + 38), 6, fill=color, outline=self.look.bar)
            if i == self._swatch:
                d.rounded_rectangle((x - 4, y - 4, x + 68, y + 42), 9, outline=self.look.fg, width=3)
        name = "Eigene Farbe" if self._swatch is None else COLORS[self._swatch][1]
        d.text((W / 2, 192), name, self.look.fg, self._font(18, True), anchor="mm")
        d.text((W / 2, 218), "OK: übernehmen   Zurück: verwerfen", self.look.dim, self._font(15), anchor="mm")

    def _draw_clock(self, _img: Image.Image, d: ImageDraw.ImageDraw) -> None:
        t = time.localtime()
        d.text((W / 2, 98), time.strftime("%H:%M", t), self.look.fg, self._font(88, True), anchor="mm")
        d.rectangle((40, 157, 280, 160), fill=self.look.bar)
        d.rectangle((40, 157, 40 + 240 * t.tm_sec / 59, 160), fill=self.accent)
        d.text((W / 2, 188), DAYS[t.tm_wday], self.look.fg, self._font(21), anchor="mm")
        d.text((W / 2, 214), f"{t.tm_mday}. {MONTHS[t.tm_mon - 1]} {t.tm_year}", self.look.dim, self._font(16), anchor="mm")

    def _bar(self, d: ImageDraw.ImageDraw, y: int, name: str, pct: float, extra: str = "") -> None:
        d.text((14, y), name, self.look.fg, self._font(17, True), anchor="lm")
        d.rounded_rectangle((66, y - 7, 206, y + 7), 4, fill=self.look.bar)
        if pct >= 3:
            color = self.look.red if pct > 90 else self.accent
            d.rounded_rectangle((66, y - 7, 66 + 1.4 * min(pct, 100), y + 7), 4, fill=color)
        d.text((254, y), f"{pct:.0f} %", self.look.fg, self._font(16), anchor="rm")
        d.text((W - 14, y), extra, self.look.dim, self._font(16), anchor="rm")

    def _draw_system(self, _img: Image.Image, d: ImageDraw.ImageDraw) -> None:
        s = self.stats
        self._head(d, "System")
        self._bar(d, 52, "CPU", s.cpu, f"{s.temp:.0f}°" if s.temp is not None else "")
        self._bar(d, 80, "RAM", s.mem)
        y = 108
        if s.gpu:
            self._bar(d, y, "GPU", s.gpu[0], f"{s.gpu[1]}°" if s.gpu[1] is not None else "")
            y += 28
        for x, tip, rate in ((14, 6, s.down), (164, -6, s.up)):  # gezeichnet, viele Schriften haben keine Pfeile
            d.line((x + 6, y - tip, x + 6, y), fill=self.accent, width=3)
            d.polygon([(x, y), (x + 12, y), (x + 6, y + tip + (1 if tip > 0 else -1))], fill=self.accent)
            d.text((x + 20, y), _rate(rate), self.look.fg, self._font(15), anchor="lm")
        top, bottom = y + 18, 228
        d.rectangle((14, top, W - 14, bottom), fill=self.look.box)
        n = len(s.history) - 1
        pts = [(14 + i * (W - 28) / n, bottom - v / 100 * (bottom - top - 2)) for i, v in enumerate(s.history)]
        d.polygon([(14, bottom), *pts, (W - 14, bottom)], fill=tuple(c // 4 for c in self.accent))
        d.line(pts, fill=self.accent, width=2)

    def _draw_media(self, _img: Image.Image, d: ImageDraw.ImageDraw) -> None:
        self._head(d, "Medien")
        m = self.stats.media
        if not m:
            hint = "Keine Wiedergabe" if self.stats._playerctl else "Paket „playerctl“ fehlt"
            d.text((W / 2, 120), hint, self.look.dim, self._font(18), anchor="mm")
            return
        d.text((14, 92), fit(d, m["title"] or "Ohne Titel", self._font(24, True), W - 28), self.look.fg, self._font(24, True), anchor="lm")
        d.text((14, 124), fit(d, m["artist"], self._font(18), W - 28), self.look.dim, self._font(18), anchor="lm")
        try:
            pos, length = int(float(m["pos"])) // 10**6, int(m["len"]) // 10**6
        except ValueError:
            pos = length = 0
        if length:
            d.rounded_rectangle((14, 160, W - 14, 168), 4, fill=self.look.bar)
            d.rounded_rectangle((14, 160, 14 + max(8, (W - 28) * min(pos / length, 1)), 168), 4, fill=self.accent)
            d.text((14, 186), f"{pos // 60}:{pos % 60:02}", self.look.dim, self._font(15), anchor="lm")
            d.text((W - 14, 186), f"{length // 60}:{length % 60:02}", self.look.dim, self._font(15), anchor="rm")
        d.text((W / 2, 214), ("OK: Pause" if m["status"] == "Playing" else "OK: Wiedergabe") + "   Hoch/Runter: Titel", self.accent, self._font(15), anchor="mm")

    def _draw_devices(self, _img: Image.Image, d: ImageDraw.ImageDraw) -> None:
        self._head(d, "Geräte")
        devices = self._shown[0]
        first = self._first("devices", len(devices))
        self._more(d, first, len(devices), SCROLL["devices"])
        for i, dev in enumerate(devices[first : first + SCROLL["devices"]]):
            y = 56 + i * 36
            b = dev.get("battery")
            if not dev.get("online"):
                state = "getrennt"
            elif b and b.get("percent") is not None:
                state = f"{b['percent']} %" + (" lädt" if b.get("charging") else "")
            else:
                state = "verbunden"
            if dev.get("online") and (dev.get("mic") or {}).get("muted"):
                state = "stumm · " + state
            f = self._font(17)
            d.text((W - 14, y), state, self.accent if dev.get("online") else self.look.dim, f, anchor="rm")
            d.text((14, y), fit(d, dev["name"], f, int(W - 40 - d.textlength(state, f))), self.look.fg, f, anchor="lm")

    def _hint(self, d: ImageDraw.ImageDraw, *lines: str) -> None:
        for i, text in enumerate(lines):
            d.text((W / 2, 120 + 26 * (i - (len(lines) - 1) / 2)), text, self.look.dim, self._font(17), anchor="mm")

    def _draw_mouse(self, _img: Image.Image, d: ImageDraw.ImageDraw) -> None:
        mice = [x for x in self._devices() if x.get("mouse")]
        m = next((x for x in mice if x["online"]), mice[0] if mice else None)
        if not m:
            self._head(d, "Maus")
            self._hint(d, "Keine Maus mit DPI-Anzeige")
            return
        self._head(d, "Maus" if len(m["name"]) > 22 else m["name"])
        s = m["mouse"]
        d.text((W / 2, 92), str(s["dpi"] or "–"), self.look.fg, self._font(64, True), anchor="mm")
        d.text((W / 2, 136), "DPI", self.look.dim, self._font(16), anchor="mm")
        steps = s["steps"]
        for i, v in enumerate(steps):
            w = min(56, (W - 28) // len(steps) - 6)
            x = W / 2 + (i - (len(steps) - 1) / 2) * (w + 6) - w / 2
            on = i == s["step"]
            d.rounded_rectangle((x, 156, x + w, 180), 5, fill=self.accent if on else self.look.bar)
            d.text((x + w / 2, 168), str(v), self.look.bg if on else self.look.fg, self._font(14, on), anchor="mm")
        text = s["profile_name"] if s["profile"] else "Profile abgeschaltet"
        d.text((W / 2, 212), fit(d, text, self._font(19, True), W - 28), self.look.fg if s["profile"] else self.look.dim, self._font(19, True), anchor="mm")

    def _draw_gkeys(self, _img: Image.Image, d: ImageDraw.ImageDraw) -> None:
        self._head(d, f"M{self.bank}")
        name = self.program.removeprefix("Auto (").removesuffix(")") if self.program.startswith("Auto (") else self.program
        d.text((W / 2, 20), fit(d, name, self._font(15, True), 170), self.look.fg, self._font(15, True), anchor="mm")
        labels = self._shown[1]
        for i in range(12):
            x, y = 8 + i % 3 * 103, 38 + i // 3 * 50
            text = labels.get(f"G{i + 1}", "")
            d.rounded_rectangle((x, y, x + 98, y + 45), 6, fill=self.look.bar if text else self.look.box)
            d.text((x + 7, y + 12), f"G{i + 1}", self.accent if text else self.look.dim, self._font(13, True), anchor="lm")
            d.text((x + 7, y + 31), fit(d, text or "–", self._font(14), 86), self.look.fg if text else self.look.dim, self._font(14), anchor="lm")

    def _draw_procs(self, _img: Image.Image, d: ImageDraw.ImageDraw) -> None:
        self._head(d, "Prozesse")
        rows = self.feeds["procs"].value
        if not rows:
            self._hint(d, "Wird gemessen …")
        for i, (name, load, mem) in enumerate(rows or []):
            y, f = 54 + i * 32, self._font(17)
            d.text((14, y), fit(d, name, f, 150), self.look.fg, f, anchor="lm")
            d.text((226, y), f"{load:.0f} %", self.accent if load >= 1 else self.look.dim, f, anchor="rm")
            d.text((W - 14, y), _size(mem), self.look.dim, f, anchor="rm")

    def _draw_disks(self, _img: Image.Image, d: ImageDraw.ImageDraw) -> None:
        self._head(d, "Laufwerke")
        rows = self.feeds["disks"].value
        if not rows:
            self._hint(d, "Wird gelesen …" if rows is None else "Kein örtliches Laufwerk gefunden")
        rows = rows or []
        first = self._first("disks", len(rows))
        self._more(d, first, len(rows), SCROLL["disks"])
        for i, (mount, used, total) in enumerate(rows[first : first + SCROLL["disks"]]):
            y, share = 52 + i * 48, used / total
            free, f = f"{_size(total - used)} frei", self._font(16)
            d.text((W - 14, y), free, self.look.dim, f, anchor="rm")
            d.text((14, y), fit(d, mount, f, int(W - 40 - d.textlength(free, f))), self.look.fg, f, anchor="lm")
            d.rounded_rectangle((14, y + 13, W - 14, y + 23), 4, fill=self.look.bar)
            color = self.look.red if share > 0.9 else self.accent
            d.rounded_rectangle((14, y + 13, 14 + max(8, (W - 28) * share), y + 23), 4, fill=color)

    def _draw_servers(self, _img: Image.Image, d: ImageDraw.ImageDraw) -> None:
        self._head(d, "Server")
        rows = self.feeds["servers"].value
        if not self._servers:
            self._hint(d, "Noch keine Server eingetragen", "(am Rechner unter „Display“)")
            return
        if rows is None:
            self._hint(d, "Wird geprüft …")
            return
        down = [r for r in rows if r[1] is None]  # Ausfälle zuerst, damit sie nie abgeschnitten werden
        first = self._first("servers", len(rows))
        self._more(d, first, len(rows))
        for i, (name, ms) in enumerate((down + [r for r in rows if r[1] is not None])[first : first + MENU_ROWS]):
            y, f = 54 + i * 32, self._font(17)
            state = "nicht erreichbar" if ms is None else f"{ms:.0f} ms"
            color = self.look.red if ms is None else self.look.green
            d.ellipse((14, y - 6, 26, y + 6), fill=color)
            d.text((W - 14, y), state, color if ms is None else self.look.dim, f, anchor="rm")
            d.text((36, y), fit(d, name, f, int(W - 62 - d.textlength(state, f))), self.look.fg, f, anchor="lm")

    def _online_ready(self, d: ImageDraw.ImageDraw, page: str) -> bool:
        value = self.feeds[page].value
        if page in online.PREFIX and not self._online.get(page):
            self._hint(d, "Noch nicht eingerichtet", "(am Rechner unter „Display“)")
        elif isinstance(value, online.Problem):
            self._hint(d, *str(value).split("\n"))
        elif value is None:
            self._hint(d, "Wird geladen …")
        else:
            return True
        return False

    def _more(self, d: ImageDraw.ImageDraw, first: int, rows: int, shown: int = MENU_ROWS) -> None:
        for y, tip, more in ((36, -5, first > 0), (234, 5, first + shown < rows)):
            if more:
                d.polygon([(W / 2 - 7, y), (W / 2 + 7, y), (W / 2, y + tip)], fill=self.look.dim)

    def _draw_homeassistant(self, _img: Image.Image, d: ImageDraw.ImageDraw) -> None:
        self._head(d, "Home Assistant")
        if not self._online_ready(d, "homeassistant"):
            return
        rows = self._online_rows("homeassistant")
        if not rows:
            self._hint(d, "Noch keine Entitäten gewählt", "(am Rechner unter „Display“)")
            return
        at = min(self._cursor["homeassistant"], len(rows) - 1)
        first = max(0, min(at - MENU_ROWS // 2, len(rows) - MENU_ROWS))
        for i, r in enumerate(rows[first : first + MENU_ROWS]):
            y, f = 55 + i * 32, self._font(17)
            if first + i == at:
                d.rounded_rectangle((6, y - 15, W - 6, y + 15), 6, fill=self.look.bar)
            if r["switch"]:  # Ring: mit OK schaltbar
                d.ellipse((14, y - 6, 26, y + 6), fill=self.accent if r["on"] else None, outline=self.accent, width=2)
            text = fit(d, r["text"], f, 170)
            color = self.look.red if r["bad"] else self.accent if r["on"] else self.look.fg
            d.text((W - 14, y), text, color, f, anchor="rm")
            d.text((36, y), fit(d, r["name"], f, int(W - 62 - d.textlength(text, f))), self.look.fg, f, anchor="lm")
        self._more(d, first, len(rows))

    def _voice_page(self, d: ImageDraw.ImageDraw) -> None:
        self._head(d, PAGES[self.page])
        if not self._online_ready(d, self.page):
            return
        v = self.feeds[self.page].value
        if not v["connected"]:
            self._hint(d, "Mit keinem Server verbunden")
            return
        f = self._font(15)
        d.text((W - 14, 50), "OK: Menü", self.look.dim, f, anchor="rm")
        d.text((14, 50), fit(d, v["channel"], self._font(19, True), W - 40 - int(d.textlength("OK: Menü", f))), self.look.fg, self._font(19, True), anchor="lm")
        people = self._people()
        first = self._first(self.page, len(people))
        for i, p in enumerate(people[first : first + VOICE_ROWS]):
            y, f = 80 + i * 26, self._font(17, p["talking"])
            d.ellipse((14, y - 6, 26, y + 6), fill=self.look.green if p["talking"] else None, outline=self.look.green if p["talking"] else self.look.dim, width=2)
            state = "abwesend" if p["away"] else "Ton aus" if p["sound_off"] else "stumm" if p["mic_off"] else ""
            d.text((W - 14, y), state, self.look.dim, self._font(15), anchor="rm")
            room = int(W - 62 - d.textlength(state, self._font(15)))
            d.text((36, y), fit(d, p["name"], f, room), self.accent if p["me"] else self.look.fg, f, anchor="lm")
        if len(people) > VOICE_ROWS:
            at = f"{first + 1}–{first + VOICE_ROWS} von {len(people)}"
            d.text((W / 2 + 20, 20), at, self.look.dim, self._font(15), anchor="mm")
        if not people and v.get("only_talking"):
            d.text((14, 80), "Gerade spricht niemand", self.look.dim, self._font(17), anchor="lm")
        for x, muted, name in ((14, v["mikrofon"], "Mikrofon"), (164, v["ton"], "Ton")):
            d.rounded_rectangle((x, 204, x + 142, 232), 6, fill=self.look.red if muted else self.look.bar)
            text = f"{name} {'stumm' if muted else 'an'}"
            d.text((x + 71, 218), text, self.look.bg if muted else self.look.fg, self._font(16, muted), anchor="mm")

    def _draw_teamspeak(self, _img: Image.Image, d: ImageDraw.ImageDraw) -> None:
        self._voice_page(d)

    _draw_teamspeak6 = _draw_mumble = _draw_teamspeak

    def _draw_proxmox(self, _img: Image.Image, d: ImageDraw.ImageDraw) -> None:
        value = self.feeds["proxmox"].value
        guests = value["guests"] if isinstance(value, dict) else []
        self._head(d, f"Proxmox · {sum(g['on'] for g in guests)} von {len(guests)} an" if guests else "Proxmox")
        if not self._online_ready(d, "proxmox"):
            return
        rows = self._online_rows("proxmox")
        at = min(self._cursor["proxmox"], len(rows) - 1)
        first = max(0, min(at - MENU_ROWS // 2, len(rows) - MENU_ROWS))
        for i, (kind, r) in enumerate(rows[first : first + MENU_ROWS]):
            y, f = 55 + i * 32, self._font(16, kind == "node")
            if first + i == at:
                d.rounded_rectangle((6, y - 15, W - 6, y + 15), 6, fill=self.look.bar)
            name, color = r["name"], self.look.fg
            if kind == "store":
                share = r["share"]
                text, dot = f"{share:.0f} % belegt", self.look.red if share >= 90 else self.look.amber if share >= 80 else self.look.green
                color = self.look.red if share >= 90 else self.look.fg
            elif kind == "backup":
                state, when = online.backup_state(r["tasks"])
                text = "läuft gerade" if state == "run" else f"{'Fehler ' if state == 'bad' else ''}{_when(when)}"
                dot = {"ok": self.look.green, "bad": self.look.red, "run": self.look.amber}[state]
                color = self.look.red if state == "bad" else self.look.fg
            elif not r["on"]:
                text = "offline" if kind == "node" else "aus"
                color = dot = self.look.red if kind == "node" else self.look.dim
            else:
                color, dot = self.look.fg if kind == "node" else self.look.dim, self.look.green
                text = f"{r['cpu']:.0f} %  RAM {r['mem']:.0f} %" if kind == "node" else f"{r['cpu']:.0f} %  {_size(r['mem'])}"
            d.ellipse((14, y - 6, 26, y + 6), fill=dot)
            d.text((W - 14, y), text, color, f, anchor="rm")
            d.text((36, y), fit(d, name, f, int(W - 62 - d.textlength(text, f))), self.look.fg, f, anchor="lm")
        self._more(d, first, len(rows))

    def _draw_stopwatch(self, _img: Image.Image, d: ImageDraw.ImageDraw) -> None:
        self._head(d, "Stoppuhr")
        total, since = self._watch
        self._big_time(d, total + (time.monotonic() - since if since is not None else 0), self.look.fg)
        d.text((W / 2, 200), "OK: " + ("Pause" if since is not None else "Start") + "   Runter: auf null", self.look.dim, self._font(15), anchor="mm")

    def _draw_timer(self, _img: Image.Image, d: ImageDraw.ImageDraw) -> None:
        self._head(d, "Timer")
        if self._timer_rang:
            d.rounded_rectangle((20, 70, W - 20, 160), 12, fill=self.look.red)
            d.text((W / 2, 115), "Abgelaufen", self.look.bg, self._font(40, True), anchor="mm")
            d.text((W / 2, 200), "OK: zurücksetzen", self.look.dim, self._font(15), anchor="mm")
            return
        running = self._timer_end is not None
        left = max(self._timer_end - time.monotonic(), 0) if self._timer_end is not None else self._timer_left
        self._big_time(d, math.ceil(left), self.accent if running else self.look.fg)
        d.text((W / 2, 200), "OK: " + ("Pause" if running else "Start") + "   Hoch/Runter: 1 Minute", self.look.dim, self._font(15), anchor="mm")

    @staticmethod
    def _big_time(d: ImageDraw.ImageDraw, seconds: float, color: tuple) -> None:
        s = int(seconds)
        text = f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02}" if s >= 3600 else f"{s // 60:02}:{s % 60:02}"
        d.text((W / 2, 115), text, color, font(68 if s >= 3600 else 88, True), anchor="mm")

    def _draw_command(self, _img: Image.Image, d: ImageDraw.ImageDraw) -> None:
        text = self.feeds["command"].value
        if not self._command:
            self._hint(d, "Noch kein Befehl eingetragen", "(am Rechner unter „Display“)")
            return
        if text is None:
            self._hint(d, "Befehl läuft …")
            return
        lines = text.splitlines()[:12]
        longest = max(lines, key=len, default="")
        # So groß wie möglich, damit auch eine einzelne Zahl gut zu lesen ist
        size = next((s for s in (56, 44, 34, 28, 24, 20, 17, 15)
                     if len(lines) * s * 1.25 <= H - 16 and d.textlength(longest, self._font(s)) <= W - 20), 14)  # fmt: skip
        step = size * 1.25
        top = (H - step * len(lines)) / 2 + step / 2
        for i, line in enumerate(lines):
            d.text((10, top + i * step), fit(d, line, self._font(size), W - 20), self.look.fg, self._font(size), anchor="lm")

    def _draw_image(self, img: Image.Image, d: ImageDraw.ImageDraw) -> None:
        try:
            mtime = os.stat(self.image).st_mtime
            if not self._image or self._image[:2] != (self.image, mtime):
                with Image.open(self.image) as src:
                    src = src.convert("RGB")
                    scale = max(W / src.width, H / src.height)
                    src = src.resize((max(W, round(src.width * scale)), max(H, round(src.height * scale))))
                    x, y = (src.width - W) // 2, (src.height - H) // 2
                    self._image = (self.image, mtime, src.crop((x, y, x + W, y + H)))
            img.paste(self._image[2])
        except (OSError, ValueError, Image.DecompressionBombError):
            text = "Bild nicht lesbar" if self.image else "Kein Bild gewählt"
            d.text((W / 2, H / 2), text, self.look.dim, self._font(18), anchor="mm")


def _rate(v: float) -> str:
    return f"{v / 1e6:.1f} MB/s".replace(".", ",") if v >= 1e6 else f"{v / 1e3:.0f} kB/s"


def _when(t: float) -> str:
    then, now = time.localtime(t), time.localtime()
    days = datetime.date(*now[:3]).toordinal() - datetime.date(*then[:3]).toordinal()
    day = "heute" if days == 0 else "gestern" if days == 1 else time.strftime("%d.%m.", then)
    return f"{day} {time.strftime('%H:%M', then)}"


def _duration(seconds: float) -> str:
    minutes = int(seconds) // 60
    days, hours = minutes // 1440, minutes // 60 % 24
    if days:
        return f"{days} {'Tag' if days == 1 else 'Tagen'}" + (f" {hours} h" if hours and days < 100 else "")
    return f"{hours} h {minutes % 60} min" if hours else f"{minutes} min"


def _size(v: float) -> str:
    for unit in ("MB", "GB", "TB"):
        v /= 1000**2 if unit == "MB" else 1000
        if v < 1000:
            break
    return f"{v:.1f} {unit}".replace(".", ",") if v < 10 and unit != "MB" else f"{v:.0f} {unit}"


def test_pattern() -> Image.Image:
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    colors = ["#ffffff", "#ffff00", "#00ffff", "#00ff00", "#ff00ff", "#ff0000", "#0000ff", "#000000"]
    for i, c in enumerate(colors):
        d.rectangle((i * 40, 0, i * 40 + 39, 160), fill=c)
    for x in range(W):
        v = x * 255 // (W - 1)
        d.line((x, 161, x, H), fill=(v, v, v))
    d.text((W / 2, 200), "GearTux LCD-Test", "#ff6358", font(20, True), anchor="mm")
    return img


def brightness_pattern(name: str) -> Image.Image:
    """Weiße Fläche mit Buchstabe: weiß zeigt die Hintergrundbeleuchtung am deutlichsten."""
    img = Image.new("RGB", (W, H), "#ffffff")
    d = ImageDraw.Draw(img)
    d.text((W / 2, H / 2), name, "#000000", font(80, True), anchor="mm")
    return img


def count_pattern(run: int, step: int | None) -> Image.Image:
    """Anzeige zum Zähltest. Mit step ändert sich das Bild ständig, damit laufend übertragen wird."""
    img = Image.new("RGB", (W, H), "#000000")
    d = ImageDraw.Draw(img)
    d.text((W / 2, 60), f"Durchgang {run} von 2", "#ffd600", font(20, True), anchor="mm")
    d.text((W / 2, 115), "20-mal OK drücken", "#ffffff", font(28, True), anchor="mm")
    d.text((W / 2, 155), "danach kurz warten", "#ffffff", font(18, True), anchor="mm")
    if step is not None:
        x = step * 12 % W
        d.rectangle((x, 200, x + 40, 220), fill="#ffd600")
    return img
