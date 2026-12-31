"""Home Assistant und Proxmox gegen nachgebaute Server."""

import http.server
import json
import ssl
import subprocess
import threading
import time

import pytest

from geartux import exporter, online, sim
from geartux.feeds import Feed
from geartux.sim import wait_for

TOKEN, SECRET = "ha-geheim-123", "00000000-1111-2222-3333-444444444444"
STATES = {
    "sensor.werkstatt": ("21.46", {"friendly_name": "Werkstatt", "unit_of_measurement": "°C"}),
    "light.lampe": ("off", {"friendly_name": "Lampe"}),
    "cover.garage": ("closed", {"friendly_name": "Garage", "device_class": "garage"}),
    "binary_sensor.fenster": ("on", {"friendly_name": "Fenster", "device_class": "window"}),
}
RESOURCES = [
    {"type": "node", "node": "pve2", "status": "offline"},
    {"type": "node", "node": "pve1", "status": "online", "cpu": 0.12, "mem": 48, "maxmem": 64},
    {"type": "qemu", "vmid": 101, "name": "homeassistant", "status": "running", "cpu": 0.03, "mem": 2.1e9, "node": "pve1"},
    {"type": "lxc", "vmid": 102, "name": "pihole", "status": "running", "cpu": 0.2, "mem": 3e8, "node": "pve1"},
    {"type": "qemu", "vmid": 103, "name": "windows", "status": "stopped", "node": "pve1"},
    {"type": "qemu", "vmid": 900, "name": "vorlage", "status": "stopped", "template": 1, "node": "pve1"},
    {"type": "storage", "storage": "nas", "shared": 1, "node": "pve1", "disk": 95, "maxdisk": 100},
    {"type": "storage", "storage": "nas", "shared": 1, "node": "pve2", "disk": 95, "maxdisk": 100},
    {"type": "storage", "storage": "local", "node": "pve1", "disk": 10, "maxdisk": 100},
]

NOW = int(time.time())
TASKS = [
    {"type": "vzdump", "id": "101", "starttime": NOW - 3600, "endtime": NOW - 3500, "status": "OK"},
    {"type": "vzdump", "id": "102", "starttime": NOW - 7200, "endtime": NOW - 7100, "status": "job errors"},
    {"type": "qmstart", "id": "101", "starttime": NOW, "endtime": NOW, "status": "OK"},
]


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_a):
        pass

    def answer(self, status, data, **headers):
        body = json.dumps(data).encode()
        self.send_response(status)
        for k, v in {"Content-Length": len(body), **headers}.items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        s, auth = self.server, self.headers["Authorization"]
        s.seen.append((self.path, auth))
        if self.path == "/api2/json/cluster/resources":
            ok = auth == f"PVEAPIToken=root@pam!geartux={SECRET}"
            return self.answer(200 if ok else 401, {"data": s.resources})
        if self.path == "/api2/json/cluster/tasks":
            return self.answer(200, {"data": TASKS})
        if self.path == "/api2/json/nodes/pve1/status":
            return self.answer(s.node_status, {"data": {"loadavg": ["0.42", "0.31", "0.25"], "rootfs": {"used": 2e10, "total": 1e11}, "pveversion": "pve-manager/8.2.2/abc", **s.sensors}})
        if self.path == "/api2/json/nodes/pve1/disks/list?skipsmart=1":
            return self.answer(200, {"data": [{"devpath": "/dev/nvme0n1", "type": "nvme"}, {"devpath": "/dev/sda", "type": "hdd"}]})
        if self.path == "/api2/json/nodes/pve1/disks/smart?disk=%2Fdev%2Fnvme0n1":
            return self.answer(200, {"data": {"type": "text", "text": "Temperature:                        38 Celsius\n"}})
        if self.path == "/api2/json/nodes/pve1/disks/smart?disk=%2Fdev%2Fsda":
            return self.answer(200, {"data": {"type": "ata", "attributes": [{"id": "194", "raw": "44 (Min/Max 20/51)"}]}})
        if auth != f"Bearer {TOKEN}":
            return self.answer(401, {})
        if self.path == "/api/states":
            return self.answer(200, [{"entity_id": k, "state": v[0], "attributes": v[1]} for k, v in s.states.items()])
        name = self.path.removeprefix("/api/states/")
        if name not in s.states:
            return self.answer(404, {})
        self.answer(200, {"entity_id": name, "state": s.states[name][0], "attributes": s.states[name][1]})

    def do_POST(self):
        s = self.server
        entity = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["entity_id"]
        s.seen.append((self.path, entity))
        s.states[entity] = ("on", s.states[entity][1])
        self.answer(200, [])


@pytest.fixture
def serve(tmp_path):
    servers = []

    def start(tls=False):
        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        s.daemon_threads = True
        s.seen, s.states, s.resources = [], dict(STATES), RESOURCES
        s.node_status, s.sensors = 200, {}
        if tls:
            subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                            "-keyout", tmp_path / "k", "-out", tmp_path / "c", "-subj", "/CN=pve", "-days", "2"],
                           check=True, capture_output=True)  # fmt: skip
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(tmp_path / "c", tmp_path / "k")
            s.socket = context.wrap_socket(s.socket, server_side=True)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        servers.append(s)
        return s, f"{'https' if tls else 'http'}://127.0.0.1:{s.server_port}"

    yield start
    for s in servers:
        s.shutdown()
        s.server_close()


def test_values_for_people():
    show = online.show_state
    assert show("sensor.x", "21.46", {"unit_of_measurement": "°C"}) == "21,5 °C"
    assert show("sensor.x", "0.2534", {"unit_of_measurement": "€/kWh"}) == "0,25 €/kWh"
    assert show("sensor.x", "1200", {"unit_of_measurement": "W"}) == "1200 W"
    assert show("sensor.x", "-0.001", {}) == "0"
    assert show("binary_sensor.x", "off", {"device_class": "door"}) == "zu"
    assert show("climate.x", "heat", {"current_temperature": 20.5}) == "20,5 °C"
    assert show("sensor.x", "2026-12-31T08:15:00+00:00", {}).startswith("31.12. ")
    assert online.switchable("cover.rollo", {"device_class": "shutter"}) and not online.switchable("lock.haustuer", {})
    assert online.parse_url("ha.local", "http", 8123) == ("http", "ha.local", 8123, "")
    assert online.parse_url("https://ha.example.org/", "http", 8123) == ("https", "ha.example.org", 443, "")
    assert online.parse_url("192.168.1.20", "https", 8006) == ("https", "192.168.1.20", 8006, "")
    for bad in ("ftp://x", "http://nutzer@x", "http://", "http://x:abc"):
        with pytest.raises(ValueError):
            online.parse_url(bad, "http", 8123)


def test_home_assistant_on_the_display(rig, serve):
    server, url = serve()
    rig.g19 = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    screen = m.g19.display
    c = m.lcd_config({"ha_url": url, "ha_token": f" {TOKEN}\n", "pages": ["homeassistant"], "page": "homeassistant",
                      "ha_entities": "sensor.werkstatt\nDeckenlicht light.lampe\ncover.garage\nsensor.weg"})  # fmt: skip
    assert c["ha_token"] == "" and c["saved"] == ["ha_token"]  # das Token kommt nie zurück
    assert (rig.m.config.path.stat().st_mode & 0o777) == 0o600
    assert m.online_check("homeassistant") == {"text": "Verbunden, 4 Entitäten gefunden"}
    assert [e["name"] for e in m.ha_list()] == ["Fenster", "Garage", "Lampe", "Werkstatt"]
    rows = wait_for(lambda: screen._online_rows("homeassistant"))
    assert [(r["name"], r["text"]) for r in rows] == [
        ("Werkstatt", "21,5 °C"), ("Deckenlicht", "aus"), ("Garage", "zu"), ("sensor.weg", "gibt es nicht")]  # fmt: skip
    assert m.lcd_preview()
    screen.key("DOWN")
    screen.key("OK")
    wait_for(lambda: ("/api/services/light/toggle", "light.lampe") in server.seen)
    wait_for(lambda: screen._online_rows("homeassistant")[1]["text"] == "an")
    screen.key("DOWN")
    screen.key("OK")  # Garagentor: nur Anzeige
    assert not any("cover" in path and "services" in path for path, _ in server.seen)

    m.lcd_config({"ha_url": url, "ha_token": ""})  # leeres Feld behält das Token
    assert m.online_check("homeassistant")
    server.states.clear()
    m.lcd_config({"ha_token": "falsches-token"})
    with pytest.raises(ValueError, match="abgelehnt"):
        m.online_check("homeassistant")
    wait_for(lambda: isinstance(screen.feeds["homeassistant"].value, online.Problem))
    assert m.lcd_preview()
    c = m.lcd_config({"ha_url": "http://anderer.example:8123", "ha_token": ""})  # neuer Server bekommt das alte nicht
    assert c["saved"] == []
    with pytest.raises(ValueError, match="fehlt"):
        m.online_check("homeassistant")


def test_proxmox_and_its_certificate(rig, serve):
    server, url = serve(tls=True)
    rig.g19 = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    screen = m.g19.display
    m.lcd_config({"pve_url": url, "pve_token_id": "root@pam!geartux", "pve_token": SECRET, "pages": ["proxmox"], "page": "proxmox"})
    cert = m.online_check("proxmox")["certificate"]
    assert server.seen == []  # vor der Bestätigung wurde nichts geschickt
    m.lcd_config({"pve_cert": cert})
    assert m.online_check("proxmox") == {"text": "Verbunden, 2 Knoten und 3 Gäste gefunden"}
    rows = wait_for(lambda: screen._online_rows("proxmox"))
    assert [(k, r["name"]) for k, r in rows] == [
        ("node", "pve2"), ("node", "pve1"), ("store", "nas"), ("backup", "Sicherung"), ("guest", "pihole"), ("guest", "homeassistant"),
        ("guest", "windows"), ("store", "local (pve1)")]  # fmt: skip
    assert rows[1][1]["mem"] == 75 and m.lcd_preview()
    for name in ("DOWN", "OK"):  # zweite Zeile: der Knoten pve1
        screen.key(name)
    wait_for(lambda: dict(screen._online_rows("proxmox"))["node"]["more"])
    lines = {k: v for k, v, _ in screen._proxmox_lines(*screen._online_rows("proxmox")[1])}
    assert lines["Last 1/5/15 min"] == "0,42  0,31  0,25" and lines["Version"] == "8.2.2" and lines["Systemplatte"] == "20 GB von 100 GB"
    for _ in rows:  # einmal durch alle Einzelheiten
        screen.key("DOWN")
        assert m.lcd_preview()
    server.node_status = 403  # fehlt nur ein Zusatz, bleibt der Rest stehen
    screen.feeds["proxmox"].again()
    screen.refresh.set()
    wait_for(lambda: not dict(screen._online_rows("proxmox"))["node"]["more"])
    screen.key("BACK")
    assert not screen.in_menu
    seen = len(server.seen)
    m.lcd_config({"pve_cert": "0" * 64})
    assert m.online_check("proxmox") == {"certificate": cert}  # anderes Zertifikat als bestätigt
    assert len(server.seen) == seen
    m.lcd_config({"pve_cert": cert})
    server.resources = []
    with pytest.raises(ValueError, match="nichts sehen"):
        m.online_check("proxmox")
    for bad in ({"pve_token_id": "root"}, {"pve_cert": "x"}, {"ha_entities": "quatsch"}, {"ha_url": 5}, {"ha_token": "a b c d e f"}):
        with pytest.raises(ValueError):
            m.lcd_config(bad)


def test_late_answers_do_not_replace_new_settings():
    gates, answers = [threading.Event(), threading.Event()], iter(["alt", "neu"])

    def fetch():
        value = next(answers)
        gates[value == "neu"].wait(5)
        return value

    feed = Feed(fetch, 60)
    feed.poll()
    feed.reset()
    done = threading.Event()
    feed.poll(done.set)
    gates[1].set()
    assert done.wait(5) and feed.value == "neu"
    gates[0].set()
    time.sleep(0.1)
    assert feed.value == "neu"


def test_proxmox_backups_and_network(monkeypatch):
    ok, bad = {"starttime": 90000, "endtime": 90100, "status": "OK"}, {"starttime": 80000, "endtime": 80100, "status": "job errors"}
    assert online.backup_state([ok, bad]) == ("bad", 80000)
    assert online.backup_state([{**ok, "starttime": 200000}, bad]) == ("ok", 200000)
    assert online.backup_state([{"starttime": 200000}, ok]) == ("run", 200000)
    now = [100.0]
    monkeypatch.setattr(online.time, "monotonic", lambda: now[0])
    p = online.Proxmox("pve", "a@pam!b", "x")
    r = {"vmid": 1, "netin": 1000, "netout": 0}
    assert p._rate(r) is None
    now[0] = 110
    assert p._rate({**r, "netin": 21000, "netout": 500}) == (2000, 50)
    now[0] = 115
    assert p._rate({**r, "netin": 21000, "netout": 500}) == (2000, 50)  # Zähler noch nicht erneuert


def test_proxmox_temperatures(serve):
    server, url = serve()
    p = online.Proxmox(url, "root@pam!geartux", SECRET)
    p._temperatures.port = 9  # kein node_exporter

    def temp():
        return next(n["temp"] for n in p.read()["nodes"] if n["name"] == "pve1")

    assert temp() == {"disk": 38.0}
    assert not any("sda" in path for path, *_ in server.seen)  # drehende Platten schlafen lassen
    p.detail = "pve1"
    assert temp() == {"disk": 44.0}
    p.detail = ""
    server.sensors = {"sensorsOutput": json.dumps({"coretemp-isa-0000": {"Adapter": "ISA", "Package id 0": {"temp1_input": 51.0, "temp1_max": 90.0}},
                                                   "nvme-pci-0100": {"Composite": {"temp1_input": 39.85}}})}  # fmt: skip
    p._status_at.clear()
    assert temp() == {"cpu": 51.0, "disk": 39.85}


def test_sensors_as_text():
    text = "coretemp-isa-0000\nAdapter: ISA adapter\nPackage id 0:  +47.0°C  (high = +80.0°C)\nCore 0:        +45.0°C\n\nacpitz-acpi-0\ntemp1:  +27.8°C\n"
    assert exporter.parse_sensors(text) == {"cpu": 47.0}
    assert exporter.parse_sensors("sensors: command not found") == exporter.parse_sensors([1]) == exporter.from_status(None) == {}
    assert exporter.from_smart({"text": "Current Drive Temperature:     31 C"}) == 31.0
    assert exporter.from_smart({"attributes": [{"id": " 190", "raw": "30"}, {"id": "194", "raw": "33"}]}) == 33.0
    assert exporter.from_smart({"health": "UNKNOWN"}) is None
