"""TeamSpeak 6 gegen eine nachgebaute „Remote Apps“-Schnittstelle, Mumble gegen einen nachgebauten Dienst auf einem echten D-Bus."""

import base64
import ctypes
import hashlib
import json
import os
import shutil
import socket
import socketserver
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from geartux import mumble, sim, teamspeak6
from geartux.online import Problem
from geartux.sim import wait_for


# -- TeamSpeak 6 ---------------------------------------------------------------------------------
class Socket(socketserver.StreamRequestHandler):
    def push(self, kind, payload, **extra):
        data = json.dumps({"type": kind, "payload": payload, **extra}).encode()
        size = bytes([len(data)]) if len(data) < 126 else b"\x7e" + len(data).to_bytes(2, "big")
        self.wfile.write(b"\x81" + size + data)

    def receive(self):
        head = self.rfile.read(2)
        if len(head) < 2 or head[0] & 15 == 8:
            return None
        n = head[1] & 127
        n = int.from_bytes(self.rfile.read(2), "big") if n == 126 else n
        mask = self.rfile.read(4)
        return json.loads(bytes(b ^ mask[i % 4] for i, b in enumerate(self.rfile.read(n))))

    def handle(self):
        s, key = self.server, ""
        while (line := self.rfile.readline().strip()):
            if line.lower().startswith(b"sec-websocket-key:"):
                key = line.split()[1].decode()
        accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        self.wfile.write(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n".encode())
        s.client = self
        while m := self.receive():
            s.seen.append(m)
            if m["type"] == "auth":
                assert m["payload"]["identifier"].replace(".", "").isalpha()
                if s.answer == "refuse" or m["payload"]["content"]["apiKey"] not in ("", "k1"):
                    self.push("auth", {}, status={"code": 1})
                    return
                s.allowed.wait(10)
                self.push("auth", {"apiKey": "k1", "currentConnectionId": 1, "connections": s.connections}, status={"code": 0})
            elif m["type"] == "buttonPress" and s.bound and m["payload"]["state"]:
                flag = teamspeak6.FLAGS[m["payload"]["button"].removeprefix("de.geartux.")]
                s.flags[flag] = not s.flags.get(flag, False)
                self.push("clientSelfPropertyUpdated", {"connectionId": 1, "flag": flag, "newValue": s.flags[flag]})


def person(n, name, channel="10", **more):
    return {"id": n, "channelId": channel, "properties": {"nickname": name, "inputMuted": False, "outputMuted": False, "away": False, "type": 0, **more}}


@pytest.fixture
def ts6(monkeypatch):
    s = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Socket)
    s.daemon_threads = True
    s.seen, s.flags, s.answer, s.bound, s.allowed = [], {}, "ok", True, threading.Event()
    s.allowed.set()
    s.connections = [{"id": 1, "clientId": 1, "properties": {"name": "Server"},
                      "channelInfos": {"rootChannels": [{"id": "10", "properties": {"name": "[cspacer]Lobby"}}], "subChannels": {"10": [{"id": "11", "properties": {"name": "Werkstatt"}}]}},
                      "clientInfos": [person(1, "Ich", inputHardware=True), person(2, "Anna"), person(3, "Woanders", "11")]}]  # fmt: skip
    threading.Thread(target=s.serve_forever, daemon=True).start()
    monkeypatch.setattr(teamspeak6.TeamSpeak6.__init__, "__defaults__", (s.server_address[1],))
    yield s
    s.allowed.set()
    s.shutdown()
    s.server_close()


def names(v):
    return [(p["name"], p["talking"]) for p in v["people"]]


def test_teamspeak6_state(ts6):
    t = teamspeak6.TeamSpeak6()
    ts6.allowed.clear()
    with pytest.raises(Problem, match="erlauben"):
        t.read()
    ts6.allowed.set()
    v = wait_for(lambda: t.read())
    assert len(ts6.seen) == 1  # nur eine Anfrage, solange die Person noch nicht zugestimmt hat
    assert v["channel"] == "Lobby" and names(v) == [("Anna", False), ("Ich", False)]
    key = teamspeak6._key_file()
    assert json.loads(key.read_text()) == {"key": "k1"} and stat.S_IMODE(key.stat().st_mode) == 0o600
    push = ts6.client.push
    push("talkStatusChanged", {"connectionId": 1, "clientId": 2, "status": 1})
    push("clientPropertiesUpdated", {"connectionId": 1, "clientId": 2, "properties": {"away": True}})
    wait_for(lambda: names(t.read())[0][1] and t.read()["people"][0]["away"])
    push("unbekannt", None)
    push("clientMoved", {"connectionId": 1, "clientId": 1, "oldChannelId": "10", "newChannelId": "11", "visibility": 1})
    push("clientMoved", {"connectionId": 1, "clientId": 4, "oldChannelId": "0", "newChannelId": "11", "properties": {"nickname": "Neu"}})
    wait_for(lambda: names(t.read()) == [("Ich", False), ("Neu", False), ("Woanders", False)])
    assert t.read()["channel"] == "Werkstatt"
    push("clientMoved", {"connectionId": 1, "clientId": 4, "newChannelId": "0", "visibility": 2})
    wait_for(lambda: len(t.read()["people"]) == 2)
    push("connectStatusChanged", {"connectionId": 1, "status": 0})
    wait_for(lambda: not t.read()["connected"])
    t.close()


def test_teamspeak6_switching(ts6):
    t = teamspeak6.TeamSpeak6()
    assert t.toggle("mikrofon") == "Mikrofon stumm" and t.read()["mikrofon"]
    assert t.toggle("mikrofon") == "Mikrofon an" and t.toggle("ton") == "Ton stumm"
    assert [m["payload"]["state"] for m in ts6.seen if m["type"] == "buttonPress"] == [True, False] * 3
    ts6.bound = False
    with pytest.raises(Problem, match="noch zuordnen"):
        t.toggle("ton")
    ts6.client.connection.shutdown(2)  # TeamSpeak neu gestartet
    wait_for(lambda: t._ws is None)
    assert t.read()["connected"] and ts6.seen[-1]["payload"]["content"]["apiKey"] == "k1"
    t.close()
    teamspeak6._key_file().write_text('{"key": "alt"}')  # in TeamSpeak entfernt
    with pytest.raises(Problem, match="abgelehnt"):
        t.read()
    assert not teamspeak6._key_file().exists()
    ts6.answer = "refuse"
    t = teamspeak6.TeamSpeak6()
    for _ in range(3):
        with pytest.raises(Problem, match="abgelehnt"):
            t.read()
    assert ts6.seen[-1]["payload"]["content"]["apiKey"] == "" and ts6.seen[-2]["payload"]["content"]["apiKey"] == "alt"  # nicht dauernd nachfragen
    with pytest.raises(Problem, match="Remote Apps"):
        teamspeak6.TeamSpeak6(1).read()


def test_teamspeak6_on_the_display(ts6, rig):
    rig.g19 = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    m.lcd_config({"pages": ["clock", "teamspeak6"], "page": "teamspeak6"})
    screen = m.g19.display
    wait_for(lambda: isinstance(screen.feeds["teamspeak6"].value, dict) and screen.feeds["teamspeak6"].value["people"])
    assert screen._voice_menu() == ["mikrofon", "ton", "abwesend"] and m.lcd_preview()
    for name in ("OK", "DOWN", "OK"):
        screen.key(name)
    wait_for(lambda: screen.feeds["teamspeak6"].value.get("ton"))
    assert m.lcd_preview() and m.voice("teamspeak6", "ton") == "Ton an"
    with pytest.raises(ValueError):
        m.voice("teamspeak6", "raum", "x")


# -- Mumble --------------------------------------------------------------------------------------
SERVICE = """
import sys
from PyQt6.QtCore import QCoreApplication, QObject, QUrl, pyqtClassInfo, pyqtSlot
from PyQt6.QtDBus import QDBusAbstractAdaptor, QDBusConnection, QDBusMessage

@pyqtClassInfo("D-Bus Interface", "IFACE")
class Adaptor(QDBusAbstractAdaptor):
    mute = deaf = False
    url = "mumble://Ich%20selbst@example.org:64738/Halle/Werkstatt%20Nord?version=1.2.0"

    @pyqtSlot(result=str)
    def getCurrentUrl(self): return self.url
    @pyqtSlot(result="QStringList")
    def getTalkingUsers(self): return ["Tom", "Ich selbst"]
    @pyqtSlot(result=bool)
    def isSelfMuted(self): return self.mute
    @pyqtSlot(result=bool)
    def isSelfDeaf(self): return self.deaf
    @pyqtSlot()
    def toggleSelfMuted(self): self.mute = not self.mute
    @pyqtSlot()
    def toggleSelfDeaf(self): self.deaf = not self.deaf
    @pyqtSlot(str)
    def openUrl(self, url):
        if "Geheim" not in url and QUrl(url).path().strip("/"): self.url = url  # leerer Weg: das echte Mumble bleibt, wo es ist

app = QCoreApplication(sys.argv)
o = QObject(); a = Adaptor(o)
bus = QDBusConnection.sessionBus()
bus.registerObject("/", o); assert bus.registerService("NAME")
print("da", flush=True)
app.exec()
"""


@pytest.fixture(params=mumble.NAMES, ids=["alt", "neu"])
def fake_mumble(request, tmp_path, monkeypatch):
    if not shutil.which("dbus-daemon") or not shutil.which("busctl"):
        pytest.skip("dbus-daemon oder busctl fehlt")
    bus = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--print-address"], stdout=subprocess.PIPE, text=True)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", bus.stdout.readline().strip())
    (tmp_path / "dienst.py").write_text(SERVICE.replace("NAME", request.param[0]).replace("IFACE", request.param[1]))
    p = subprocess.Popen([sys.executable, tmp_path / "dienst.py"], stdout=subprocess.PIPE, text=True, env=dict(os.environ))
    assert p.stdout.readline() == "da\n"
    yield p
    for x in (p, bus):
        x.kill()
        x.wait()
        x.stdout.close()


def test_mumble(fake_mumble):
    m = mumble.Mumble()
    v = m.read()
    assert v["channel"] == "Werkstatt Nord" and not v["mikrofon"]
    assert [(p["name"], p["me"]) for p in v["people"]] == [("Ich selbst", True), ("Tom", False)]
    assert m.toggle("mikrofon") == "Mikrofon stumm" and m.toggle("ton") == "Ton stumm" and m.read()["ton"]
    assert m.toggle("mikrofon") == "Mikrofon an"
    assert m.join_name("Halle/Drehbank") == "Halle/Drehbank" and m.read()["channel"] == "Drehbank"
    with pytest.raises(Problem, match="nicht erreicht"):
        m.join_name("Geheim")
    assert [(r["name"], r["depth"], r["here"]) for r in mumble.Mumble().rooms()] == [  # gemerkt, auch nach einem Neustart
        ("Halle", 0, False), ("Drehbank", 1, True), ("Werkstatt Nord", 1, False)]  # fmt: skip
    m.join(("Halle", "Werkstatt Nord"))
    assert m.read()["channel"] == "Werkstatt Nord" and m.join_name("drehbank") and m.read()["channel"] == "Drehbank"
    with pytest.raises(Problem, match="Hauptraum"):
        m.join(())
    saved = (mumble.state_dir() / mumble.FILE).read_text()
    assert "Geheim" not in saved and "selbst" not in saved  # weder Fehlversuche noch der eigene Name
    fake_mumble.kill()
    fake_mumble.wait()
    with pytest.raises(Problem, match="ist aus"):
        m.read()


def test_mumble_not_connected(tmp_path, monkeypatch):
    fake = Path(tmp_path / "busctl")
    fake.write_text('#!/bin/sh\necho "Call failed: Not connected" >&2; exit 1\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    start = time.monotonic()
    assert mumble.Mumble().read() == {"connected": False, "people": []} and time.monotonic() - start < 1


def test_mumble_rooms_on_the_display(fake_mumble, rig):
    rig.g19 = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    m.lcd_config({"pages": ["clock", "mumble"], "page": "clock"})
    screen = m.g19.display
    wait_for(lambda: isinstance(screen.feeds["mumble"].value, dict))  # merkt sich Räume auch auf anderen Seiten
    m.lcd_config({"page": "mumble"})
    for name in ("OK", "UP", "OK"):
        screen.key(name)
    wait_for(lambda: isinstance(screen._rooms, list))
    assert m.lcd_preview() and [r["name"] for r in screen._rooms] == ["Halle", "Werkstatt Nord"]
    screen.key("UP")
    screen.key("OK")
    wait_for(lambda: screen.feeds["mumble"].value["channel"] == "Halle")


# -- Erweiterung für Mumble ----------------------------------------------------------------------
class FakePlugin(threading.Thread):
    """Antwortet wie mumble-plugin/geartux.c."""

    def __init__(self, folder):
        super().__init__(daemon=True)
        folder.mkdir(parents=True, exist_ok=True)
        self.room, self.connected, self.closed = 1, True, {3}
        self.rooms = {0: "Root", 1: "Halle", 2: "AFK", 3: "Chef", 4: "AFK"}
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.bind(str(folder / "geartux-mumble.sock"))
        self.sock.listen()

    def run(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            with c:
                ask = c.recv(100).decode().strip()
                if ask.startswith("join"):
                    if (room := int(ask[5:])) not in self.closed:
                        self.room = room
                    out = {"connected": True}
                elif ask == "rooms":
                    out = {"room": self.room, "rooms": [{"id": i, "people": int(i == self.room), "name": n} for i, n in self.rooms.items()]}
                else:
                    out = {"room": self.room, "name": self.rooms[self.room], "muted": True, "deaf": False,
                           "people": [{"me": False, "talking": True, "name": "Tom"}, {"me": True, "talking": False, "name": "Anna"}]}  # fmt: skip
                c.sendall(json.dumps({"connected": True, **out} if self.connected else {"connected": False}).encode() + b"\n")


@pytest.fixture(params=["", "app/info.mumble.Mumble"], ids=["paket", "flatpak"])
def plugin(request, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    p = FakePlugin(tmp_path / request.param)
    p.start()
    yield p
    p.sock.shutdown(socket.SHUT_RDWR)
    p.sock.close()


def test_mumble_plugin(plugin):
    m = mumble.Mumble()
    v = m.read()
    assert v["channel"] == "Halle" and v["mikrofon"] and not v["ton"] and m.plugin
    assert [(p["name"], p["talking"], p["mic_off"]) for p in v["people"]] == [("Anna", False, True), ("Tom", True, False)]
    assert [(r["cid"], r["name"], r["people"], r["here"]) for r in m.rooms()] == [
        (0, "Hauptraum", 0, False), (2, "AFK", 0, False), (4, "AFK", 0, False), (3, "Chef", 0, False), (1, "Halle", 1, True)]  # fmt: skip
    m.join(4)
    assert m.read()["channel"] == "AFK" and m.join_name("halle") == "halle" and plugin.room == 1
    for name, text in (("AFK", "mehrfach"), ("Nix", "gibt es nicht"), ("Chef", "Kein Zutritt")):
        with pytest.raises(Problem, match=text):
            m.join_name(name)
    assert "5 Räume" in m.check()
    plugin.connected = False
    assert "mit einem Server" in m.check()
    assert m.read() == {"connected": False, "people": []}
    with pytest.raises(Problem, match="keinem Server"):
        m.rooms()


@pytest.mark.parametrize("folder", ["daten/Mumble/Mumble", "heim/.var/app/info.mumble.Mumble/data/Mumble/Mumble"])
def test_mumble_plugin_is_put_in_place(plugin, tmp_path, monkeypatch, folder):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "daten"))
    monkeypatch.setenv("HOME", str(tmp_path / "heim"))
    monkeypatch.setattr(mumble, "__file__", str(tmp_path / "mumble.py"))
    monkeypatch.setattr(mumble.platform, "machine", lambda: "kiste")
    (tmp_path / "mumble-kiste.so").write_bytes(b"neu")
    (tmp_path / "mumble-qt5-kiste.so").write_bytes(b"baum")
    mumble.Mumble().read()
    assert not (tmp_path / "daten").exists() and not (tmp_path / "heim").exists()  # ohne Mumble-Ordner nichts anlegen
    target = tmp_path / folder / "Plugins" / mumble.PLUGIN
    target.parent.mkdir(parents=True)
    target.write_bytes(b"alt")
    with target.open("rb") as loaded:  # von einem laufenden Mumble geladen
        mumble.Mumble().read()
        assert loaded.read() == b"alt"
    assert target.read_bytes() == b"neu" and sorted(p.name for p in target.parent.iterdir()) == ["geartux", mumble.PLUGIN]
    assert (target.parent / "geartux/qt5.so").read_bytes() == b"baum"


def test_mumble_plugin_starts_and_stops(tmp_path, monkeypatch):
    if not shutil.which("cc"):
        pytest.skip("kein C-Compiler")
    lib = tmp_path / "p.so"
    source = Path(__file__).parent.parent / "mumble-plugin/geartux.c"
    subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-fPIC", "-shared", "-pthread", "-o", lib, source, "-ldl"], check=True)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("FLATPAK_ID", raising=False)
    p, path = ctypes.CDLL(str(lib)), tmp_path / "geartux-mumble.sock"
    for _ in range(2):  # in Mumble aus- und wieder einschalten
        assert p.mumble_init(1) == 0 and path.stat().st_mode & 0o777 == 0o600
        with socket.socket(socket.AF_UNIX) as silent:
            silent.connect(str(path))  # sagt nichts und darf das Beenden nicht aufhalten
            start = time.monotonic()
            p.mumble_shutdown()
            assert time.monotonic() - start < 2 and not path.exists()
    assert p.mumble_init(1) == 0
    path.unlink()
    path.write_text("eines anderen Mumble")
    p.mumble_shutdown()
    assert path.exists()
    boxed = tmp_path / "app/info.mumble.Mumble"
    boxed.mkdir(parents=True)
    monkeypatch.setenv("FLATPAK_ID", "info.mumble.Mumble")
    assert p.mumble_init(1) == 0 and (boxed / "geartux-mumble.sock").exists()
    p.mumble_shutdown()


def test_mumble_plugin_shows_the_tree(plugin, monkeypatch):
    depth = {0: 0, 3: 1, 4: 2, 1: 1, 2: 2}  # Mumbles Reihenfolge: Chef mit AFK, Halle mit AFK
    real = mumble.Mumble._ask

    def ask(self, line):
        out = real(self, line)
        if line == "rooms":
            by_id = {r["id"]: r for r in out["rooms"]}
            out["rooms"] = [{**by_id[i], "depth": n} for i, n in depth.items()]
        return out

    monkeypatch.setattr(mumble.Mumble, "_ask", ask)
    m = mumble.Mumble()
    assert [(r["depth"], r["name"], r["cid"]) for r in m.rooms()] == [
        (0, "Hauptraum", 0), (0, "Chef", 3), (1, "AFK", 4), (0, "Halle", 1), (1, "AFK", 2)]  # fmt: skip
    for name, room in (("chef/afk", 4), ("Halle/AFK", 2), ("Halle", 1), ("Hauptraum", 0)):
        m.join_name(name)
        assert plugin.room == room
    with pytest.raises(Problem, match="mehrfach"):
        m.join_name("AFK")
    with pytest.raises(Problem, match="gibt es nicht"):
        m.join_name("Chef/Nix")
