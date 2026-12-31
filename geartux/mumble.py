"""Mumble über D-Bus und, wenn sie dort eingeschaltet ist, über die Erweiterung aus mumble-plugin/.

D-Bus nennt den Raum, wer gerade spricht und die eigenen Schalter, aber nicht alle Leute und Räume. Die kennt nur die
Erweiterung (ab Mumble 1.4). Ohne sie merkt sich GearTux die Räume, in denen man schon war.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import SplitResult, quote, unquote, urlsplit, urlunsplit

from .config import state_dir, write_atomic
from .i18n import tr
from .online import Problem

log = logging.getLogger(__name__)
FILE = "mumble-rooms.json"
MAX_ROOMS = 200
ROOT = tr("Hauptraum")
PLUGIN = "libgeartux-mumble.so"
FLATPAK = "info.mumble.Mumble"

# Der alte Name gilt in allen Fassungen, neuere melden sich zusätzlich unter dem neuen
NAMES = (("net.sourceforge.mumble.mumble", "net.sourceforge.mumble.Mumble"), ("info.mumble.mumble", "info.mumble.Mumble"))
SWITCHES = {
    "mikrofon": ("SelfMuted", tr("Mikrofon an"), tr("Mikrofon stumm")),
    "ton": ("SelfDeaf", tr("Ton an"), tr("Ton stumm")),
}


class NotConnected(Problem):
    pass


class Mumble:
    switches = SWITCHES

    def __init__(self) -> None:
        self._name = NAMES[0]
        self._offered = False
        self.plugin = False  # hat die Erweiterung zuletzt geantwortet?
        self._seen: tuple[str, tuple[str, ...]] | None = None

    def close(self) -> None:
        pass

    def _call(self, method: str, *args: str) -> Any:
        for name in (self._name, *(n for n in NAMES if n != self._name)):
            command = ["busctl", "--user", "--json=short", "--auto-start=no", "--timeout=2", "call", name[0], "/", name[1], method, *args]
            try:
                r = subprocess.run(command, capture_output=True, text=True, timeout=4)
            except (OSError, subprocess.SubprocessError):
                raise Problem(tr("Mumble antwortet nicht")) from None
            if r.returncode == 0:
                self._name = name
                data = json.loads(r.stdout)["data"] if r.stdout.strip() else []
                return data[0] if data else None
            if "Not connected" in r.stderr:
                self._name = name
                raise NotConnected(tr("Mumble: mit keinem Server verbunden"))
        raise Problem(tr("Mumble ist aus"))

    def _ask(self, line: str) -> dict | None:
        """Die Erweiterung fragen. None: nicht eingeschaltet."""
        folder = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        data = b""
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(3)
            for place in (folder, f"{folder}/app/{FLATPAK}"):
                try:
                    s.connect(f"{place}/geartux-mumble.sock")
                    break
                except OSError:
                    pass
            else:
                self.plugin = False
                return None
            self.plugin = True
            try:
                s.sendall(line.encode() + b"\n")
                while more := s.recv(65536):
                    data += more
                answer = json.loads(data)
            except (OSError, ValueError):
                raise Problem(tr("Mumble antwortet nicht")) from None
        if "error" in answer:
            log.warning("Mumble-Erweiterung: %s", answer["error"])
            raise Problem(tr("Mumble hat abgelehnt"))
        return answer

    def _offer(self) -> None:
        self._offered = True
        offer_plugin()

    def check(self) -> str:
        """Für die Oberfläche: Woran hängt es, wenn nicht alle Räume zu sehen sind?"""
        st = self._ask("state")
        if st and st["connected"]:
            return tr("Alles bereit. Mumble meldet {} Räume.", len(self.rooms()))
        if st:
            return tr("Die Erweiterung läuft. Verbinde Mumble noch mit einem Server.")
        placed = offer_plugin()
        try:
            self._call("isSelfMuted")
        except Problem as e:
            return tr("{}. Bitte starten und noch einmal prüfen.", e)
        if not placed:
            return tr("Der Ordner von Mumble wurde nicht gefunden. Raum und Sprechende sind trotzdem zu sehen.")
        return (tr("Die Erweiterung liegt bereit, ist aber nicht eingeschaltet. In Mumble: Konfiguration, Einstellungen, Plugins, "
                "„GearTux“ aktivieren. Fehlt der Eintrag, Mumble ganz beenden und neu starten."))  # fmt: skip

    def read(self) -> dict:
        if st := self._ask("state"):
            self._offered or self._offer()
            if not st["connected"]:
                return {"connected": False, "people": []}
            own = {"mic_off": st["muted"], "sound_off": st["deaf"]}
            people = [{"mic_off": False, "sound_off": False, "away": False, **p, **(own if p["me"] else {})}
                      for p in sorted(st["people"], key=lambda p: p["name"].casefold())]  # fmt: skip
            return {"connected": True, "channel": _room_name(st["room"], st["name"]), "people": people,
                    "mikrofon": st["muted"], "ton": st["deaf"]}  # fmt: skip
        try:
            url = self._visit(self._call("getCurrentUrl"))
            talking = self._call("getTalkingUsers")
        except NotConnected:
            self._offered or self._offer()
            return {"connected": False, "people": []}
        self._offered or self._offer()
        me = unquote(url.username or "")
        people = [{"name": n, "me": n == me, "talking": True, "mic_off": False, "sound_off": False, "away": False} for n in sorted(talking, key=str.casefold)]
        return {"connected": True, "channel": _path(url)[-1] if _path(url) else ROOT, "people": people,
                "only_talking": True, **{k: bool(self._call(f"is{s}")) for k, (s, _, _) in SWITCHES.items()}}  # fmt: skip

    def toggle(self, what: str) -> str:
        if what not in SWITCHES:
            raise ValueError(tr("Unbekannt: {}, möglich sind {}", what, ', '.join(SWITCHES)))
        switch, off, on = SWITCHES[what]
        before = self._call(f"is{switch}")
        self._call(f"toggle{switch}")
        end = time.monotonic() + 1
        while (now := self._call(f"is{switch}")) == before and time.monotonic() < end:
            time.sleep(0.05)
        return on if now else off

    def rooms(self) -> list[dict]:
        """Mit Erweiterung alle, wie Mumble sie zeigt. Konnte sie den Raumbaum nicht lesen, flach und nach Namen.

        Sonst die Räume, in denen man auf diesem Server schon war, samt den Räumen darüber.

        Den Hauptraum nur, wenn man darin ist: Mumble wechselt bei leerem Weg nicht.
        """
        if full := self._ask("rooms"):
            if not full["connected"]:
                raise NotConnected(tr("Mumble: mit keinem Server verbunden"))
            found = full["rooms"]
            tree = all("depth" in r for r in found)
            if not tree:
                found = sorted(found, key=lambda r: (r["id"] != 0, r["name"].casefold(), r["id"]))
            out: list[dict] = []
            above: list[str] = []
            for r in found:
                depth = r["depth"] if tree else 0
                above[max(0, depth - 1) :] = [r["name"]] if depth else []
                out.append({"cid": r["id"], "name": _room_name(r["id"], r["name"]), "depth": max(0, depth - 1), "people": r["people"],
                            "here": r["id"] == full["room"], "path": tuple(above) if tree else None})  # fmt: skip
            return out
        url = self._visit(self._call("getCurrentUrl"))
        here = _path(url)
        known = {here, *map(tuple, self._known().get(_server(url), []))}
        return [{"cid": p, "name": p[-1] if p else ROOT, "depth": max(0, len(p) - 1), "people": 0, "here": p == here}
                for p in sorted(known, key=lambda p: [x.casefold() for x in p])]  # fmt: skip

    def join(self, path: tuple[str, ...] | int) -> None:
        """Mumble meldet nicht, ob es geklappt hat, deshalb nachsehen."""
        if isinstance(path, int):
            self._ask(f"join {path}")
            end = time.monotonic() + 1.5
            while time.monotonic() < end:
                if (st := self._ask("state")) and st.get("room") == path:
                    return
                time.sleep(0.05)
            raise Problem(tr("Kein Zutritt zu diesem Raum"))
        url = urlsplit(self._call("getCurrentUrl"))
        if _path(url) == path:
            return
        if not path:
            raise Problem(tr("In den Hauptraum kann nur Mumble selbst wechseln"))
        target = "/" + "/".join(quote(p, safe="") for p in path)
        self._call("openUrl", "s", urlunsplit((url.scheme, url.netloc, target, url.query, "")))
        want, end = [p.casefold() for p in path], time.monotonic() + 1.5
        while time.monotonic() < end:
            now = self._call("getCurrentUrl")
            if [p.casefold() for p in _path(urlsplit(now))] == want:
                self._visit(now)
                return
            time.sleep(0.1)
        raise Problem(tr("Raum „{}“ nicht erreicht", path[-1]))

    def join_name(self, name: str) -> str:
        """Weg zum Raum, z. B. Halle/Werkstatt. Der Name genügt bei schon besuchten Räumen, mit Erweiterung bei allen."""
        path = tuple(p.strip() for p in name.split("/") if p.strip())
        listed = self.rooms()
        tree = self.plugin and all(r.get("path") is not None for r in listed)
        if self.plugin and (tree or len(path) == 1):
            want = [p.casefold() for p in path]
            found = [r["cid"] for r in listed if r["name"].casefold() == want[0]] if len(want) == 1 else [
                r["cid"] for r in listed if [p.casefold() for p in r["path"]] == want]  # fmt: skip
            top = [r["cid"] for r in listed if tree and [p.casefold() for p in r["path"]] == want]
            found = top if len(found) != 1 and len(top) == 1 else found
            if len(found) != 1:
                raise Problem(tr("„{}“ gibt es mehrfach, bitte mit Weg", name) if found else tr("Raum „{}“ gibt es nicht", name))
            self.join(found[0])
            return name
        rooms = [r["cid"] for r in listed if isinstance(r["cid"], tuple)]
        same = [p for p in rooms if [x.casefold() for x in p] == [x.casefold() for x in path]]
        ends = [p for p in rooms if len(path) == 1 and p and p[-1].casefold() == path[0].casefold()]
        self.join(same[0] if same else ends[0] if len(ends) == 1 else path)
        return name

    @staticmethod
    def _known() -> dict[str, list[list[str]]]:
        try:
            data = json.loads((state_dir() / FILE).read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _visit(self, text: str) -> SplitResult:
        """Den gezeigten Raum merken. Geschrieben wird nur, wenn er neu ist."""
        url = urlsplit(text)
        place = _server(url), _path(url)
        if place != self._seen:
            self._seen = place
            known = self._known()
            rooms = known.setdefault(place[0], [])
            new = [p for n in range(1, len(place[1]) + 1) if (p := list(place[1][:n])) not in rooms]
            if new:
                known[place[0]] = (rooms + new)[-MAX_ROOMS:]
                try:
                    write_atomic(state_dir() / FILE, known)
                except OSError as e:
                    log.warning("Mumble-Räume nicht gespeichert: %s", e)
        return url


def offer_plugin() -> list[Path]:
    """In die persönlichen Ordner von Mumble legen, eingeschaltet wird sie dort. Der Systemordner scheidet aus: Mumble aus
    Ubuntu 24.04 sucht dort durch einen Baufehler unter x86_64-1-gnu, und ein Flatpak sieht ihn nicht."""
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    placed = []
    for folder in (data / "Mumble/Mumble", Path.home() / f".var/app/{FLATPAK}/data/Mumble/Mumble"):
        # qt5.so liest den Raumbaum. Im Unterordner, damit Mumble sie nicht selbst für eine Erweiterung hält
        for name, target in (("mumble-qt5", folder / "Plugins/geartux/qt5.so"), ("mumble", folder / "Plugins" / PLUGIN)):
            source = Path(__file__).with_name(f"{name}-{platform.machine()}.so")
            try:
                if not source.exists() or not folder.is_dir():
                    continue
                if not target.exists() or target.read_bytes() != source.read_bytes():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    fresh = target.with_suffix(".neu")
                    shutil.copyfile(source, fresh)
                    fresh.replace(target)  # nie überschreiben, ein laufendes Mumble hat die alte noch geladen
                if target.name == PLUGIN:
                    placed.append(target)
            except OSError as e:
                log.warning("Mumble-Erweiterung nicht abgelegt: %s", e)
    return placed


def _room_name(room: int, name: str) -> str:
    return ROOT if room == 0 and name == "Root" else name


def _server(url: SplitResult) -> str:
    return url.netloc.rpartition("@")[2]


def _path(url: SplitResult) -> tuple[str, ...]:
    return tuple(unquote(p) for p in url.path.split("/") if p)
