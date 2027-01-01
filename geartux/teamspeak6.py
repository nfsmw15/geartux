"""TeamSpeak 6 über dessen Schnittstelle „Remote Apps“, nur auf diesem Rechner.

Sie meldet Kanal, Leute und Zustände, kann aber selbst nichts umschalten. Dafür nimmt TeamSpeak virtuelle Tasten an,
die man dort einmal einer Aktion zuordnet. Räume wechseln bietet die Schnittstelle nicht an.
"""

from __future__ import annotations

import contextlib
import json
import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import __version__
from .config import config_dir, write_atomic
from .i18n import tr
from .online import Problem
from .teamspeak import SWITCHES, room_name

log = logging.getLogger(__name__)
PORT = 5899
APP = "de.geartux"  # TeamSpeak erlaubt nur a bis z und Punkte
FLAGS = {"mikrofon": "inputMuted", "ton": "outputMuted", "abwesend": "away"}
CONNECTED = 4


def _key_file() -> Path:
    return config_dir() / "teamspeak6.json"


class State:
    """Was TeamSpeak seit der Anmeldung gemeldet hat."""

    def __init__(self, payload: dict):
        self.servers: dict[int, dict] = {}
        self.current = int(payload.get("currentConnectionId") or 0)
        for c in payload.get("connections") or []:
            s = self._server(c["id"])
            s["me"] = int(c.get("clientId") or 0)
            self._channels(s, c.get("channelInfos") or {})
            for client in c.get("clientInfos") or []:
                s["clients"][int(client["id"])] = {"channel": str(client.get("channelId")), "talking": False, **(client.get("properties") or {})}

    def _server(self, number: Any) -> dict:
        return self.servers.setdefault(int(number), {"me": 0, "channels": {}, "clients": {}, "since": time.monotonic()})

    @staticmethod
    def _channels(server: dict, info: dict) -> None:
        for rows in (info.get("rootChannels") or [], *(info.get("subChannels") or {}).values()):
            for c in rows or []:
                server["channels"][str(c["id"])] = (c.get("properties") or {}).get("name", "")

    def event(self, kind: str, p: dict) -> None:
        number = p.get("connectionId")
        if number is None:
            return
        if kind == "connectStatusChanged":
            if p.get("status") == CONNECTED:
                s = self._server(number)
                s["me"] = int((p.get("info") or {}).get("clientId") or s["me"])
                s["since"] = time.monotonic()
            elif p.get("status") == 0:
                self.servers.pop(int(number), None)
            return
        s = self._server(number)
        client = int(p.get("clientId") or 0)
        properties = p.get("properties") or {}
        if kind == "channels":
            self._channels(s, p.get("info") or {})
        elif kind in ("channelCreated", "channelPropertiesUpdated"):
            if "name" in properties:
                s["channels"][str(p.get("channelId"))] = properties["name"]
        elif kind == "clientMoved":
            to = str(p.get("newChannelId"))
            if to in ("0", "", "None") or p.get("visibility") == 2:
                s["clients"].pop(client, None)
            else:
                s["clients"].setdefault(client, {"talking": False}).update(properties, channel=to)
        elif client in s["clients"] and kind == "clientPropertiesUpdated":
            s["clients"][client].update(properties)
        elif client in s["clients"] and kind == "talkStatusChanged":
            s["clients"][client]["talking"] = p.get("status") == 1  # 2: spricht bei abgeschaltetem Mikrofon
        elif kind == "clientSelfPropertyUpdated" and s["me"] in s["clients"] and p.get("flag"):
            s["clients"][s["me"]][p["flag"]] = p.get("newValue")

    def active(self) -> dict | None:
        """Der Server, dem in TeamSpeak gerade das Mikrofon gehört."""
        for s in self.servers.values():
            if s["clients"].get(s["me"], {}).get("inputHardware"):
                return s
        return self.servers.get(self.current) or next(iter(self.servers.values()), None)


class TeamSpeak6:
    switches = SWITCHES
    rooms = None

    def __init__(self, port: int = PORT):
        self.port = port
        self._lock = threading.RLock()  # Verbindung
        self._changed = threading.Condition()  # Zustand
        self._ws: Any = None
        self._state: State | None = None
        self._problem = ""
        self._retry_at = 0.0
        self._kinds = {"channels", "channelCreated", "channelPropertiesUpdated", "clientMoved", "clientPropertiesUpdated", "clientSelfPropertyUpdated",
                       "connectStatusChanged", "talkStatusChanged"}  # fmt: skip
        self._resynced = 0.0
        self._messages: deque[tuple[str, str, str]] = deque(maxlen=20)

    def close(self) -> None:
        with self._lock:
            ws, self._ws = self._ws, None
            self._state = None
        if ws:
            with contextlib.suppress(Exception):
                ws.close(timeout=0)

    def _connect(self) -> None:
        with self._lock:
            if self._ws:
                return
            if time.monotonic() < self._retry_at:
                raise Problem(self._problem)
            try:
                import websocket
            except ImportError:
                raise Problem(tr("Paket „python3-websocket“ fehlt")) from None
            try:
                key = json.loads(_key_file().read_text(encoding="utf-8"))["key"]
            except (OSError, ValueError, KeyError, TypeError):
                key = ""
            try:
                ws = websocket.create_connection(f"ws://127.0.0.1:{self.port}", timeout=2, suppress_origin=True)
                ws.send(json.dumps({"type": "auth", "payload": {
                    "identifier": APP, "version": __version__, "name": "GearTux", "description": tr("Display und Tasten der G19"),
                    "content": {"apiKey": key}}}))  # fmt: skip
                ws.settimeout(None)
            except (OSError, websocket.WebSocketException):
                self._fail(tr("TeamSpeak 6 ist aus oder\n„Remote Apps“ abgeschaltet"), 2)
                raise Problem(self._problem) from None
            self._ws = ws
            self._problem = tr("Bitte in TeamSpeak 6\nGearTux erlauben")
            threading.Thread(target=self._listen, args=(ws, key), name="teamspeak6", daemon=True).start()

    def _fail(self, text: str, pause: float) -> None:
        self._problem, self._retry_at = text, time.monotonic() + pause

    def _listen(self, ws: Any, key: str) -> None:
        try:
            while raw := ws.recv():
                try:
                    self._message(json.loads(raw), key)
                except (ValueError, TypeError, KeyError, AttributeError) as e:
                    log.debug("TeamSpeak 6: Meldung nicht verstanden: %s", type(e).__name__)
        except PermissionError:
            if key:  # in TeamSpeak widerrufen: beim nächsten Mal neu fragen
                _key_file().unlink(missing_ok=True)
            with self._lock:
                self._fail(tr("TeamSpeak 6 hat abgelehnt"), 2 if key else 60)
        except Exception as e:  # die Bibliothek meldet ein Ende je nach Fassung unterschiedlich
            log.debug("TeamSpeak 6: Verbindung beendet: %s", e)
        finally:
            with self._lock:
                if self._ws is ws:
                    self._ws = self._state = None
            with contextlib.suppress(Exception):
                ws.close(timeout=0)
            with self._changed:
                self._changed.notify_all()

    def _message(self, m: dict, key: str) -> None:
        payload = m.get("payload") or {}
        if m.get("type") == "auth":
            if (m.get("status") or {}).get("code", 0):
                raise PermissionError
            if (new := payload.get("apiKey")) and new != key:
                write_atomic(_key_file(), {"key": new})
            state = State(payload)
            with self._changed:
                self._state = state
                self._changed.notify_all()
        elif self._state:
            with self._changed:
                if self._state:
                    self._state.event(m.get("type", ""), payload)
                    kind = str(m.get("type"))
                    if kind == "textMessage":
                        self._keep_message(self._state, payload, "private" if payload.get("targetMode") == 1 else "")
                    elif "poke" in kind.lower():  # der genaue Name ist nirgends beschrieben
                        self._keep_message(self._state, payload, "poke")
                    elif kind not in self._kinds and len(self._kinds) < 50:
                        self._kinds.add(kind)
                        log.info("TeamSpeak 6 meldet auch: %s", kind[:40])  # nur der Name, kein Inhalt
                self._changed.notify_all()

    def _keep_message(self, state: State, p: dict, kind: str) -> None:
        sender = p.get("invoker") if isinstance(p.get("invoker"), dict) else {}
        number = int(sender.get("id") or 0)
        server = state.servers.get(int(p.get("connectionId") or 0)) or {}
        text = str(p.get("message") or "")
        if text or kind == "poke":
            if not number or number != server.get("me"):
                name = sender.get("nickname") or server.get("clients", {}).get(number, {}).get("nickname") or "?"
                self._messages.append((str(name), text, kind))

    def follow(self, active: Callable[[], bool], people: Callable[[dict], None], chat: Callable[[str, str, str], None]) -> None:
        """Meldet Änderungen im Raum und Nachrichten, bis active() falsch wird."""
        if not _key_file().exists():
            return  # noch nie erlaubt: nicht ungefragt anklopfen, das macht erst die Seite am Display
        self._ready()
        self._messages.clear()
        while active():
            with self._changed:
                self._changed.wait(0.5)
            people(self.read())
            while self._messages:
                chat(*self._messages.popleft())

    def _ready(self) -> State:
        self._connect()
        with self._changed:
            self._changed.wait_for(lambda: self._state or not self._ws, 1)
            if not self._state:
                raise Problem(self._problem)
            return self._state

    def read(self) -> dict:
        state = self._ready()
        with self._changed:
            server = state.active()
            if not server:
                return {"connected": False, "people": []}
            me = server["clients"].get(server["me"])
            waiting = time.monotonic() - server["since"]
            if me:
                people = [
                    {"id": n, "name": c.get("nickname") or "?", "me": n == server["me"], "talking": bool(c["talking"]), "mic_off": bool(c.get("inputMuted")),
                     "sound_off": bool(c.get("outputMuted")), "away": bool(c.get("away"))}
                    for n, c in server["clients"].items() if c["channel"] == me["channel"] and c.get("type", 0) != 1
                ]  # fmt: skip
                people.sort(key=lambda p: p["name"].casefold())
                return {"connected": True, "room": (id(server), me["channel"]), "channel": room_name(server["channels"].get(me["channel"], "")), "people": people,
                        **{k: bool(me.get(flag)) for k, flag in FLAGS.items()}}  # fmt: skip
        if waiting > 3 and time.monotonic() - self._resynced > 60:  # nach einem späten Beitritt fehlt manches, alles neu holen
            self._resynced = time.monotonic()
            self.close()
        return {"connected": False, "people": []}

    def toggle(self, what: str) -> str:
        """Drückt die virtuelle Taste. Ob TeamSpeak ihr etwas zugeordnet hat, zeigt erst der neue Zustand."""
        if what not in SWITCHES:
            raise ValueError(tr("Unbekannt: {}, möglich sind {}", what, ', '.join(SWITCHES)))
        self._ready()
        before = self.read()
        for down in (True, False):
            with self._lock:
                if not self._ws:
                    raise Problem(tr("TeamSpeak 6 antwortet nicht"))
                try:
                    self._ws.send(json.dumps({"type": "buttonPress", "payload": {"button": f"{APP}.{what}", "state": down}}))
                except Exception:
                    raise Problem(tr("TeamSpeak 6 antwortet nicht")) from None
            time.sleep(0.05)
        if not before["connected"]:
            raise Problem(tr("Taste an TeamSpeak 6 gesendet"))
        end = time.monotonic() + 1
        while (now := self.read()).get(what) == before[what]:
            if time.monotonic() > end:
                raise Problem(tr("In TeamSpeak 6 noch zuordnen"))
            with self._changed:
                self._changed.wait(0.1)
        if not now["connected"]:
            raise Problem(tr("TeamSpeak 6 antwortet nicht"))
        _, off, on = SWITCHES[what]
        return on if now[what] else off
