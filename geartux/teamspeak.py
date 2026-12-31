"""TeamSpeak 3 über dessen mitgeliefertes Plugin ClientQuery, nur auf diesem Rechner.

Der Schlüssel steht in den Einstellungen von TeamSpeak und wird dort bei jeder Verbindung gelesen, GearTux speichert ihn nicht.
"""

from __future__ import annotations

import contextlib
import re
import socket
import threading
from collections import Counter
from pathlib import Path
from typing import Any

from .online import Problem

PORT = 25639
NOT_CONNECTED = 1794
REFUSED = {781: "Der Raum braucht ein Passwort", 2568: "Dafür fehlt dir das Recht", 777: "Der Raum ist voll", 768: "Den Raum gibt es nicht mehr"}
SPACER = re.compile(r"\[[lcr*]?spacer[^\]]*\]", re.IGNORECASE)  # so zentriert TeamSpeak Namen und zieht Trennlinien
SWITCHES = {
    "mikrofon": ("client_input_muted", "Mikrofon an", "Mikrofon stumm"),
    "ton": ("client_output_muted", "Ton an", "Ton stumm"),
    "abwesend": ("client_away", "Wieder da", "Abwesend"),
}
ESCAPES = {"s": " ", "p": "|", "/": "/", "\\": "\\", "n": " ", "r": " ", "t": " ", "a": "", "b": "", "f": " ", "v": " "}


class QueryError(Problem):
    def __init__(self, code: int, text: str):
        super().__init__(f"TeamSpeak: {text}")
        self.code = code


def unescape(text: str) -> str:
    out, chars = [], iter(text)
    for ch in chars:
        out.append(ESCAPES.get(c := next(chars, ""), c) if ch == "\\" else ch)
    return "".join(out)


def parse(line: str) -> list[dict[str, str]]:
    rows = []
    for part in line.split("|"):
        pairs = (word.partition("=") for word in part.split(" ") if word)
        rows.append({k: unescape(v) for k, _, v in pairs})
    return rows


def room_name(name: str) -> str:
    return SPACER.sub("", name, count=1).strip() if SPACER.match(name) else name


def find_key() -> str:
    home = Path.home()
    for path in (home / ".ts3client/clientquery.ini", *home.glob(".var/app/com.teamspeak.*/.ts3client/clientquery.ini")):
        with contextlib.suppress(OSError):
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                name, _, value = line.partition("=")
                if name.strip() == "api_key" and (key := value.strip().strip('"')) and key.isascii() and key.isprintable() and " " not in key:
                    return key
    raise Problem("Schlüssel von ClientQuery fehlt")


class TeamSpeak:
    switches = SWITCHES

    def __init__(self, port: int = PORT):
        self.port = port
        self._lock = threading.RLock()
        self._sock: socket.socket | None = None
        self._file: Any = None

    def close(self) -> None:
        with self._lock:
            for x in (self._file, self._sock):
                if x:
                    with contextlib.suppress(OSError):
                        x.close()
            self._file = self._sock = None

    def _connect(self) -> None:
        try:
            self._sock = socket.create_connection(("127.0.0.1", self.port), 2)
        except OSError:
            raise Problem("TeamSpeak oder ClientQuery ist aus") from None
        self._file = self._sock.makefile("rb")
        try:
            if self._line() != "TS3 Client":
                raise Problem("Auf dem Port antwortet nicht TeamSpeak")
            self._ask(f"auth apikey={find_key()}")
        except QueryError:
            self.close()
            raise Problem("TeamSpeak lehnt den Schlüssel ab") from None
        except (OSError, Problem):
            self.close()
            raise

    def _line(self) -> str:
        while True:
            raw = self._file.readline(1 << 20)
            if not raw.endswith(b"\n"):
                raise ConnectionError("Verbindung beendet")
            if line := raw.decode("utf-8", "replace").strip("\r\n"):
                return line

    def _ask(self, command: str) -> list[dict[str, str]]:
        assert self._sock
        self._sock.sendall(command.encode() + b"\n")
        rows: list[dict[str, str]] = []
        while True:
            line = self._line()
            if line.startswith("error "):
                status = parse(line)[0]
                if status.get("id") != "0":
                    raise QueryError(int(status.get("id", -1)), status.get("msg", "Fehler"))
                return rows
            if not line.startswith("notify"):
                rows += parse(line)  # lange Listen könnten auf mehrere Zeilen verteilt sein

    def ask(self, command: str) -> list[dict[str, str]]:
        with self._lock:
            fresh = self._sock is None
            try:
                if fresh:
                    self._connect()
                return self._ask(command)
            except OSError:
                self.close()
                if fresh:
                    raise Problem("TeamSpeak antwortet nicht") from None
            return self.ask(command)  # TeamSpeak wurde inzwischen neu gestartet

    def _me(self) -> dict[str, str] | None:
        """Eigene Kennung auf dem Server, der in TeamSpeak gerade vorn ist. None: nicht verbunden."""
        try:
            self.ask("use")
            me = self.ask("whoami")[0]
        except QueryError as e:
            if e.code == NOT_CONNECTED:
                return None
            raise
        return me if me.get("clid", "0") != "0" else None

    def _flags(self, clid: str) -> dict[str, bool]:
        names = [field for field, _, _ in SWITCHES.values()]
        row = self.ask(f"clientvariable clid={int(clid)} {' '.join(names)}")[0]
        return {name: row.get(field) == "1" for name, (field, _, _) in SWITCHES.items()}

    def read(self) -> dict:
        with self._lock:
            if not (me := self._me()):
                return {"connected": False, "people": []}
            channel = ""
            with contextlib.suppress(QueryError, IndexError):  # nur die Überschrift
                channel = self.ask(f"channelvariable cid={int(me['cid'])} channel_name")[0].get("channel_name", "")
                channel = room_name(channel)
            people = [
                {"name": c.get("client_nickname", "?"), "me": c.get("clid") == me["clid"], "talking": c.get("client_flag_talking") == "1",
                 "mic_off": c.get("client_input_muted") == "1", "sound_off": c.get("client_output_muted") == "1", "away": c.get("client_away") == "1"}
                for c in self.ask("clientlist -away -voice") if c.get("cid") == me["cid"] and c.get("client_type", "0") == "0"
            ]  # fmt: skip
            people.sort(key=lambda p: p["name"].casefold())
            return {"connected": True, "channel": channel, "people": people, **self._flags(me["clid"])}

    def rooms(self) -> list[dict]:
        """Alle Räume in der Reihenfolge von TeamSpeak, Unterräume mit ihrer Tiefe."""
        with self._lock:
            if not (me := self._me()):
                raise Problem("TeamSpeak: mit keinem Server verbunden")
            channels = self.ask("channellist")
            clients = self.ask("clientlist")
        count = Counter(c.get("cid") for c in clients if c.get("client_type", "0") == "0")
        after = {(c.get("pid", "0"), c.get("channel_order", "0")): c for c in channels}  # channel_order: Raum direkt darüber
        parents = {c.get("pid") for c in channels}
        out: list[dict] = []
        seen: set[str] = set()

        def add(c: dict[str, str], depth: int) -> None:
            seen.add(c["cid"])
            raw = c.get("channel_name", "?")
            name = room_name(raw)
            used = count[c["cid"]] or c["cid"] == me["cid"] or c["cid"] in parents
            if name == raw or used or any(ch.isalnum() for ch in name):  # reine Trennlinien weglassen
                out.append({"cid": int(c["cid"]), "name": name or "Ohne Namen", "depth": depth, "people": count[c["cid"]], "here": c["cid"] == me["cid"]})

        def walk(parent: str, depth: int) -> None:
            above = "0"
            while (c := after.get((parent, above))) and c["cid"] not in seen:
                add(c, depth)
                walk(c["cid"], depth + 1)
                above = c["cid"]

        walk("0", 0)
        for c in channels:  # falls die Reihenfolge einmal nicht aufgeht, fehlt trotzdem keiner
            if c["cid"] not in seen:
                add(c, 0)
        return out

    def join(self, cid: int) -> None:
        with self._lock:
            if not (me := self._me()):
                raise Problem("TeamSpeak: mit keinem Server verbunden")
            if me["cid"] == str(cid):
                return
            try:
                self.ask(f"clientmove cid={int(cid)} clid={int(me['clid'])}")
            except QueryError as e:
                raise Problem(REFUSED.get(e.code, str(e))) from None

    def join_name(self, name: str) -> str:
        rooms, want = self.rooms(), name.strip().casefold()
        hits = [r for r in rooms if r["name"].casefold() == want] or [r for r in rooms if want and want in r["name"].casefold()]
        if len(hits) != 1:
            raise Problem(f"{len(hits)} Räume passen zu „{name}“" if hits else f"Kein Raum „{name}“")
        self.join(hits[0]["cid"])
        return hits[0]["name"]

    def toggle(self, what: str) -> str:
        if what not in SWITCHES:
            raise ValueError(f"Unbekannt: {what}, möglich sind {', '.join(SWITCHES)}")
        field, off, on = SWITCHES[what]
        with self._lock:
            if not (me := self._me()):
                raise Problem("TeamSpeak: mit keinem Server verbunden")
            new = not self._flags(me["clid"])[what]
            self.ask(f"clientupdate {field}={int(new)}")
        return on if new else off
