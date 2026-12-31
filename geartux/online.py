"""Home Assistant und Proxmox VE für das Display.

Ein Token geht nur an einen Server, dessen Zertifikat gültig ist oder dessen Fingerabdruck ausdrücklich bestätigt
wurde. Umleitungen werden nicht verfolgt, sonst könnte das Token bei einem anderen Rechner landen.
"""

from __future__ import annotations

import datetime
import hashlib
import http.client
import ipaddress
import json
import re
import socket
import ssl
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import quote, urlsplit

from . import exporter, vault
from .i18n import decimal, tr

TIMEOUT = 5
MAX_ANSWER = 16 << 20
MAX_ENTITIES = 30


class Problem(Exception):
    """Fehler mit einem Text für die Anzeige."""


class UnknownCertificate(Problem):
    def __init__(self, fingerprint: str):
        super().__init__(tr("Zertifikat noch nicht bestätigt"))
        self.fingerprint = fingerprint


def at_home(host: str) -> bool:
    """Gehört die Adresse zum eigenen Netz? Im Zweifel nicht."""
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        return "." not in host or host.lower().rstrip(".").endswith((".local", ".lan", ".home", ".internal", ".box", ".arpa", ".localdomain"))


def unencrypted(url: str, scheme: str, port: int) -> bool:
    """Ginge das Token im Klartext durchs Netzwerk?"""
    try:
        kind, host, *_ = parse_url(url, scheme, port)
    except ValueError:
        return False
    return kind == "http" and host != "localhost" and not host.startswith("127.") and host != "::1"


def parse_url(text: str, scheme: str, port: int) -> tuple[str, str, int, str]:
    """(Schema, Rechner, Port, Pfad). Ohne Angabe gelten die üblichen Werte des Programms."""
    text = text.strip()
    given = "://" in text
    try:
        u = urlsplit(text if given else f"{scheme}://{text}")
        number = u.port
    except ValueError:
        raise ValueError(tr("Adresse nicht verstanden: {}", text)) from None
    if u.scheme not in ("http", "https") or not u.hostname or u.username or not re.fullmatch(r"[\w.:%-]+", u.hostname):
        raise ValueError(tr("Adresse nicht verstanden: {}", text))
    if not given and scheme == "http" and not at_home(u.hostname):
        scheme, given = "https", True  # ins Internet nie unverschlüsselt, nur weil "https://" vergessen wurde
        u = urlsplit(f"https://{text}")
    if number is None:
        number = 443 if given and u.scheme == "https" and port == 8123 else port
    path = u.path.rstrip("/")
    return u.scheme, u.hostname, number, path if re.fullmatch(r"[\w./~-]*", path) else ""


def check_token(token: str) -> str:
    token = token.strip()
    if not re.fullmatch(r"[!-~]{8,2000}", token):
        raise ValueError(tr("Das Token ist unvollständig oder enthält Leerzeichen"))
    return token


class Api:
    """Eine Verbindung für mehrere Anfragen hintereinander."""

    def __init__(self, url: tuple[str, str, int, str], auth: str, fingerprint: str = ""):
        self._scheme, self._host, self._port, self._path = url
        self._auth, self._fingerprint = auth, fingerprint
        self._conn: http.client.HTTPConnection | None = None
        self.usable = True  # False nach einem Fehler der Verbindung selbst

    def __enter__(self) -> Api:
        return self

    def __exit__(self, *_a: object) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    def _connect(self) -> http.client.HTTPConnection:
        if self._scheme == "http":
            conn: http.client.HTTPConnection = http.client.HTTPConnection(self._host, self._port, timeout=TIMEOUT)
            conn.connect()
            return conn
        if not self._fingerprint:
            conn = http.client.HTTPSConnection(self._host, self._port, timeout=TIMEOUT)
            try:
                conn.connect()
                return conn
            except ssl.SSLCertVerificationError:
                conn.close()
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE  # stattdessen zählt der Fingerabdruck, noch vor der ersten Anfrage
        conn = http.client.HTTPSConnection(self._host, self._port, timeout=TIMEOUT, context=context)
        conn.connect()
        cert = conn.sock.getpeercert(True)
        found = hashlib.sha256(cert).hexdigest().upper()
        if found != self._fingerprint:
            conn.close()
            raise UnknownCertificate(found)
        return conn

    def request(self, path: str, data: dict | None = None) -> Any:
        """Antwort als JSON, None bei 404."""
        try:
            self._conn = self._conn or self._connect()
            body = None if data is None else json.dumps(data)
            headers = {"Authorization": self._auth, "Accept": "application/json", "Content-Type": "application/json"}
            self._conn.request("GET" if data is None else "POST", self._path + path, body, headers)
            self.usable = False
            r = self._conn.getresponse()
            raw = r.read(MAX_ANSWER)
            self.usable = True
        except Problem:
            raise
        except socket.gaierror:
            raise Problem(tr("Name nicht gefunden")) from None
        except TimeoutError:
            raise Problem(tr("Keine Antwort")) from None
        except ssl.SSLError:
            raise Problem(tr("Keine gültige HTTPS-Verbindung")) from None
        except (OSError, http.client.HTTPException):
            raise Problem(tr("Nicht erreichbar")) from None
        if r.status == 404:
            return None
        if r.status == 401:
            raise Problem(tr("Token abgelehnt"))
        if r.status == 403:
            raise Problem(tr("Rechte reichen nicht"))
        if not 200 <= r.status < 300:
            raise Problem(tr("Fehler {} vom Server", r.status))
        try:
            return json.loads(raw)
        except ValueError:
            raise Problem(tr("Unerwartete Antwort vom Server")) from None


def safe(fn: Callable[[], Any]) -> Callable[[], Any]:
    """Für Feed: ein Problem wird selbst zum Ergebnis, damit nie veraltete Werte stehen bleiben."""

    def run() -> Any:
        try:
            return fn()
        except Problem as e:
            return e
        except (KeyError, TypeError, ValueError, AttributeError):
            return Problem(tr("Unerwartete Antwort vom Server"))

    return run


# -- Home Assistant ------------------------------------------------------------------------------
SWITCH = {"light": "toggle", "switch": "toggle", "input_boolean": "toggle", "fan": "toggle", "cover": "toggle",
          "scene": "turn_on", "script": "turn_on", "button": "press", "input_button": "press"}  # fmt: skip
STATES = {
    "on": tr("an"), "off": tr("aus"), "unavailable": tr("nicht verfügbar"), "unknown": tr("unbekannt"), "open": tr("offen"), "closed": tr("zu"),
    "opening": tr("öffnet"), "closing": tr("schließt"), "home": tr("zu Hause"), "not_home": tr("unterwegs"), "idle": tr("bereit"),
    "playing": tr("spielt"), "paused": "Pause", "heat": tr("heizt"), "cool": tr("kühlt"), "auto": tr("Automatik"), "locked": tr("verriegelt"),
    "unlocked": tr("offen"), "above_horizon": tr("oben"), "below_horizon": tr("unten"), "sunny": tr("sonnig"), "cloudy": tr("bewölkt"),
    "partlycloudy": tr("teils bewölkt"), "rainy": tr("Regen"), "pouring": tr("Starkregen"), "snowy": tr("Schnee"), "fog": tr("Nebel"),
    "clear-night": tr("klar"), "lightning": tr("Gewitter"), "lightning-rainy": tr("Gewitter"), "windy": tr("windig"),
}  # fmt: skip
OPENINGS = {"door", "window", "garage_door", "opening"}


def parse_entities(text: str) -> list[tuple[str, str]]:
    """Je Zeile „Name entität“ oder nur „entität“. Ohne Namen gilt der aus Home Assistant."""
    out = []
    for line in filter(None, map(str.strip, text.splitlines())):
        *words, entity = line.split()
        if not re.fullmatch(r"[a-z_]+\.[a-z0-9_]+", entity):
            raise ValueError(tr("Entität nicht verstanden: {}", entity))
        out.append((" ".join(words), entity))
    if len(out) > MAX_ENTITIES:
        raise ValueError(tr("Höchstens {} Entitäten", MAX_ENTITIES))
    return out


def number(v: float) -> str:
    text = f"{v:.{1 if abs(v) >= 10 else 2}f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else decimal(text)


def show_state(entity: str, state: str, attributes: dict) -> str:
    domain, kind = entity.split(".")[0], attributes.get("device_class")
    if domain in ("scene", "script", "button", "input_button") and state not in ("on", "unavailable"):
        return tr("OK drücken")
    if domain == "climate" and isinstance(attributes.get("current_temperature"), (int, float)):
        return f"{number(attributes['current_temperature'])} °C"
    if domain == "binary_sensor" and kind in OPENINGS and state in ("on", "off"):
        return tr("offen") if state == "on" else tr("zu")
    if state in STATES:
        return STATES[state]
    unit = attributes.get("unit_of_measurement") or ""
    try:
        return f"{number(float(state))} {unit}".strip()
    except ValueError:
        pass
    if re.match(r"\d{4}-\d\d-\d\dT", state):
        try:
            return datetime.datetime.fromisoformat(state.replace("Z", "+00:00")).astimezone().strftime(tr("%d.%m. %H:%M"))
        except ValueError:
            pass
    return f"{state} {unit}".strip()


def switchable(entity: str, attributes: dict) -> bool:
    """Tore und Türen lassen sich mit einem versehentlichen Tastendruck nicht öffnen, Schlösser auch nicht."""
    domain = entity.split(".")[0]
    return domain in SWITCH and not (domain == "cover" and attributes.get("device_class") in ("garage", "door", "gate"))


class HomeAssistant:
    def __init__(self, url: str, token: str, fingerprint: str = "", entities: str = ""):
        self.entities = parse_entities(entities)
        self._make = lambda: Api(parse_url(url, "http", 8123), f"Bearer {token}", fingerprint)

    def read(self) -> list[dict]:
        rows = []
        with self._make() as api:
            for name, entity in self.entities:
                s = api.request(f"/api/states/{entity}")
                a = (s or {}).get("attributes") or {}
                rows.append({
                    "entity": entity, "name": name or a.get("friendly_name") or entity,
                    "text": show_state(entity, s["state"], a) if s else tr("gibt es nicht"),
                    "on": bool(s) and s["state"] in ("on", "open", "home", "playing"),
                    "bad": not s or s["state"] == "unavailable", "switch": bool(s) and switchable(entity, a),
                })  # fmt: skip
        return rows

    def toggle(self, entity: str) -> None:
        domain = entity.split(".")[0]
        with self._make() as api:
            if api.request(f"/api/services/{domain}/{SWITCH[domain]}", {"entity_id": entity}) is None:
                raise Problem(tr("Schalten nicht möglich"))

    def list(self) -> list[dict]:
        with self._make() as api:
            states = api.request("/api/states")
        if not isinstance(states, list):
            raise Problem(tr("Das ist kein Home Assistant"))
        return sorted(({"id": s["entity_id"], "name": s["attributes"].get("friendly_name") or s["entity_id"],
                        "text": show_state(s["entity_id"], s["state"], s["attributes"]),
                        "switch": switchable(s["entity_id"], s["attributes"])} for s in states),
                      key=lambda e: e["name"].casefold())  # fmt: skip

    def check(self) -> str:
        return tr("Verbunden, {} Entitäten gefunden", len(self.list()))


# -- Proxmox VE ----------------------------------------------------------------------------------
class Proxmox:
    """Liest nur. Dafür genügt ein Token mit der Rolle PVEAuditor."""

    def __init__(self, url: str, token_id: str, secret: str, fingerprint: str = ""):
        if not re.fullmatch(r"[^\s@!=]+@[^\s@!=]+![^\s@!=]+", token_id):
            raise ValueError(tr("Die Token-ID hat die Form name@pam!geartux"))
        self._make = lambda: Api(parse_url(url, "https", 8006), f"PVEAPIToken={token_id}={secret}", fingerprint)

        self._temperatures = exporter.Temperatures()
        self._status_at: dict[str, float] = {}
        self._smart: dict[str, tuple[float, bool, float | None]] = {}  # Knoten: gelesen um, mit Festplatten, wärmste
        self.detail = ""  # Knoten, dessen Einzelheiten gerade zu sehen sind
        self._tasks: tuple[float, list[dict]] = (0.0, [])
        self._net: dict[int, tuple[float, int, int, tuple[float, float] | None]] = {}

    def read(self) -> dict:
        more: dict = {}
        with self._make() as api:
            answer = api.request("/api2/json/cluster/resources")
            if not isinstance(answer, dict) or not isinstance(answer.get("data"), list):
                raise Problem(tr("Das ist kein Proxmox VE"))
            up = [r["node"] for r in answer["data"] if r.get("type") == "node" and r.get("status") == "online"]
            warm: dict[str, dict[str, float]] = {}
            for node in up:
                # Ohne Temperaturen im Status braucht ihn nur die Einzelansicht, nachgesehen wird dann alle zehn Minuten
                if node == self.detail or time.monotonic() >= self._status_at.get(node, 0):
                    status = self._extra(api, f"/api2/json/nodes/{quote(node, safe='')}/status") or {}
                    warm[node] = exporter.from_status(status)
                    self._status_at[node] = 0 if warm[node] else time.monotonic() + 600
                    if node == self.detail:
                        more = {node: status}
                if "disk" not in warm.get(node, {}) and (disk := self._disk_temperature(api, node)):
                    warm.setdefault(node, {})["disk"] = disk
            if time.monotonic() - self._tasks[0] > 60 or not self._tasks[0]:
                self._tasks = (time.monotonic(), self._extra(api, "/api2/json/cluster/tasks") or [])
            addresses = {n.get("name"): str(n["ip"]) for n in self._extra(api, "/api2/json/cluster/status") or [] if isinstance(n, dict) and n.get("type") == "node" and n.get("ip")}
        for node, found in self._temperatures.read({n: addresses[n] for n in up if n in addresses and "cpu" not in warm.get(n, {})}).items():
            warm[node] = {**found, **warm.get(node, {})}
        backups = sorted((t for t in self._tasks[1] if t.get("type") == "vzdump"), key=lambda t: -t["starttime"])
        nodes, guests, stores = [], [], {}
        for r in answer["data"]:
            kind = r.get("type")
            base = {"cpu": 100 * (r.get("cpu") or 0), "cores": r.get("maxcpu") or 0, "used": r.get("mem") or 0, "total": r.get("maxmem") or 0,
                    "disk": r.get("disk") or 0, "disk_total": r.get("maxdisk") or 0, "uptime": r.get("uptime") or 0, "node": r.get("node", "")}  # fmt: skip
            if kind == "node":
                nodes.append({**base, "name": r["node"], "on": r.get("status") == "online", "mem": _share(r.get("mem"), r.get("maxmem")),
                              "more": more.get(r["node"], {}), "temp": warm.get(r["node"], {})})  # fmt: skip
            elif kind in ("qemu", "lxc") and not r.get("template"):
                on = r.get("status") == "running"
                guests.append({**base, "id": r["vmid"], "name": r.get("name") or str(r["vmid"]), "on": on, "mem": r.get("mem") or 0,
                               "kind": "VM" if kind == "qemu" else "Container", "net": self._rate(r) if on else None,
                               "backup": next((t for t in backups if str(t.get("id")) == str(r["vmid"])), None)})  # fmt: skip
            elif kind == "storage" and r.get("maxdisk"):
                name = r["storage"] if r.get("shared") else f"{r['storage']} ({r['node']})"
                stores[name] = {**base, "name": name, "share": _share(r.get("disk"), r["maxdisk"])}
        if not nodes:
            raise Problem(tr("Token darf nichts sehen"))
        nodes.sort(key=lambda n: (n["on"], n["name"]))
        guests.sort(key=lambda g: (not g["on"], -round(g["cpu"]), g["id"]))
        rows = sorted(stores.values(), key=lambda s: (-s["share"], s["name"]))
        return {"nodes": nodes, "guests": guests, "full": [s for s in rows if s["share"] >= 80], "stores": [s for s in rows if s["share"] < 80],
                "backup": [{"name": tr("Sicherung"), "tasks": backups}] if backups else []}  # fmt: skip

    def _disk_temperature(self, api: Api, node: str) -> float | None:
        """Aus den SMART-Werten, alle fünf Minuten. Drehende Platten nur in der Einzelansicht, sonst kämen sie nie zur Ruhe."""
        spinning = node == self.detail
        at, had, value = self._smart.get(node, (0.0, False, None))
        if at and time.monotonic() - at < 300 and (had or not spinning):
            return value
        path = f"/api2/json/nodes/{quote(node, safe='')}/disks"
        disks = self._extra(api, f"{path}/list?skipsmart=1") or []
        names = [d["devpath"] for d in disks if isinstance(d, dict) and d.get("devpath") and (spinning or d.get("type") in ("ssd", "nvme"))]
        found = [exporter.from_smart(self._extra(api, f"{path}/smart?disk={quote(n, safe='')}")) for n in names[:12]]
        value = max((t for t in found if t), default=None)
        self._smart[node] = (time.monotonic(), spinning, value)
        return value

    @staticmethod
    def _extra(api: Api, path: str) -> Any:
        """Zusätzliches, ohne das die Seite auch auskommt, etwa wenn das Token es nicht sehen darf."""
        try:
            answer = api.request(path)
        except Problem as e:
            if api.usable:
                return None
            raise e
        return answer.get("data") if isinstance(answer, dict) else None

    def _rate(self, r: dict) -> tuple[float, float] | None:
        """Empfangen und Senden je Sekunde. Proxmox liefert Zählerstände und erneuert sie nur alle paar Sekunden."""
        now, new = time.monotonic(), (r.get("netin") or 0, r.get("netout") or 0)
        at, down, up, rate = self._net.get(r["vmid"], (now, *new, None))
        if new != (down, up) or r["vmid"] not in self._net or now - at > 30:
            if now > at:
                rate = (max(0, new[0] - down) / (now - at), max(0, new[1] - up) / (now - at))
            self._net[r["vmid"]] = (now, *new, rate)
        return rate

    def check(self) -> str:
        r = self.read()
        return tr("Verbunden, {} Knoten und {} Gäste gefunden", len(r['nodes']), len(r['guests']))


def backup_state(tasks: list[dict]) -> tuple[str, float]:
    """("ok", "bad" oder "run", Zeitpunkt) der letzten Sicherungen. Ein Fehler zählt einen Tag lang, auch wenn danach andere gelangen."""
    newest = tasks[0]["starttime"]
    recent = [t for t in tasks if t["starttime"] > newest - 86400]
    if any(not t.get("endtime") for t in recent):
        return "run", newest
    bad = next((t for t in recent if not task_ok(t)), None)
    return ("bad", bad["starttime"]) if bad else ("ok", newest)


def task_ok(task: dict) -> bool:
    return str(task.get("status", "")).startswith(("OK", "WARNINGS"))


def _share(part: float | None, whole: float | None) -> float:
    return 100 * (part or 0) / whole if whole else 0.0


PREFIX = {"homeassistant": "ha", "proxmox": "pve"}


USUAL = {"ha": ("http", 8123), "pve": ("https", 8006)}  # wenn in der Adresse nichts steht


class Waiting:
    """Steht für einen Dienst, dessen Token gerade nicht gesendet werden kann oder darf."""

    detail = ""

    def __init__(self, reason: str):
        self.reason = reason

    def read(self) -> Any:
        raise Problem(self.reason)

    toggle = list = check = lambda self, *_a: self.read()


def build(page: str, c: dict) -> HomeAssistant | Proxmox | Waiting | None:
    """Aus den Einstellungen, None solange etwas fehlt."""
    p = PREFIX[page]
    if not c.get(f"{p}_url") or not c.get(f"{p}_token"):
        return None
    if c[f"{p}_token"] == vault.MARK:
        return Waiting(tr("Schlüsselbund gesperrt"))
    if unencrypted(c[f"{p}_url"], *USUAL[p]) and not c.get(f"{p}_plain"):
        return Waiting(tr("http:// ist nicht erlaubt"))
    if page == "homeassistant":
        return HomeAssistant(c["ha_url"], c["ha_token"], c.get("ha_cert", ""), c.get("ha_entities", ""))
    return Proxmox(c["pve_url"], c.get("pve_token_id", ""), c["pve_token"], c.get("pve_cert", ""))


def check_changes(changes: dict, old: dict) -> dict:
    """Prüft und ergänzt Änderungen an den Einstellungen beider Dienste."""
    out = dict(changes)
    for k, v in changes.items():
        if k in ("ha_plain", "pve_plain"):
            if not isinstance(v, bool):
                raise ValueError(tr("{}: an/aus erwartet", k))
        elif k.startswith(("ha_", "pve_")) and not isinstance(v, str):
            raise ValueError(tr("Text erwartet"))
    for p, (scheme, port) in USUAL.items():
        url, token = out.get(f"{p}_url"), out.get(f"{p}_token")
        if url is not None:
            out[f"{p}_url"] = url = url.strip()
            if url:
                parse_url(url, scheme, port)
            if url != old.get(f"{p}_url", ""):  # anderer Server: altes Vertrauen und Token gelten nicht weiter
                out.setdefault(f"{p}_cert", "")
                out.setdefault(f"{p}_plain", False)  # die Erlaubnis galt nur dem alten
                if not token:
                    out[f"{p}_token"] = ""
        if token:
            out[f"{p}_token"] = check_token(token)
        elif token == "" and url == old.get(f"{p}_url", ""):
            del out[f"{p}_token"]  # leeres Feld: gespeichertes Token behalten
        cert = out.get(f"{p}_cert")
        if cert and not re.fullmatch(r"[0-9A-F]{64}", cert):
            raise ValueError(tr("Fingerabdruck ungültig"))
    if out.get("pve_token_id"):
        out["pve_token_id"] = out["pve_token_id"].strip()
        Proxmox("x", out["pve_token_id"], "")
    if "ha_entities" in out:
        parse_entities(out["ha_entities"])
    return out
