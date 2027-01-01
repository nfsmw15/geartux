"""Meldungen auf dem Display, Temperaturen und das Loslassen beim Beenden."""

import http.server
import threading
import time

from geartux import exporter, lcd, notices, sim, teamspeak6
from geartux.sim import wait_for


def state(room, *people, connected=True):
    return {"connected": connected, "room": room, "channel": "Werkstatt", "people": [{"id": i, "name": n, "me": n == "Ich"} for i, n in people]}


def test_presence():
    p = notices.Presence()
    assert p.update(state(1, (5, "Ich"), (7, "Anna"))) == []
    assert p.update(state(1, (5, "Ich"), (7, "Anna"), (8, "Tom"))) == ["Tom ist gekommen"]
    assert p.update(state(1, (5, "Ich"), (7, "Annika"), (8, "Tom"))) == []  # nur umbenannt
    assert p.update(state(1, (5, "Ich"), (8, "Tom"))) == ["Annika ist gegangen"]
    assert p.update(state(2, (5, "Ich"), (9, "Eva"))) == []  # selbst gewechselt
    assert p.update({"connected": False, "people": []}) == []
    assert p.update(state(2, (5, "Ich"), (10, "Kai"))) == []


def test_plain():
    assert notices.plain("[b]Schau[/b] mal:\n[URL=http://x.de]hier[/URL] [1]\x1b") == "Schau mal: hier [1]"


def test_notice_on_display(monkeypatch):
    clock = [1000.0]
    d = lcd.Display({"pages": ["clock", "teamspeak"]}, list, lambda *_a: None)
    monkeypatch.setattr(lcd.time, "monotonic", lambda: clock[0])
    assert d._wanted == {"teamspeak": {"moves", "chat"}}
    d.notice("Werkstatt", "Tom ist gekommen")
    d.notice("Anna", "Hallo " * 60)
    assert d._current_notice() == ("Werkstatt", "Tom ist gekommen")
    small = d.render()
    clock[0] += 4  # die nächste wartet schon
    assert d._current_notice()[0] == "Anna"
    assert d.render().tobytes() != small.tobytes()
    clock[0] += 8
    assert d._current_notice() is None
    d.configure({"pages": ["clock"]})
    assert d._wanted == {}
    d.configure({"pages": ["teamspeak6"], "ts_chat": False})
    assert d._wanted == {"teamspeak6": {"moves"}}


METRICS = """# HELP
node_hwmon_chip_names{chip="platform_coretemp_0",chip_name="coretemp"} 1
node_hwmon_chip_names{chip="nvme_nvme0",chip_name="nvme"} 1
node_hwmon_temp_celsius{chip="platform_coretemp_0",sensor="temp1"} 48
node_hwmon_temp_celsius{chip="platform_coretemp_0",sensor="temp2"} 51.5
node_hwmon_temp_celsius{chip="nvme_nvme0",sensor="temp1"} 38.85
node_hwmon_temp_celsius{chip="platform_nct6775_656",sensor="temp9"} -62
node_thermal_zone_temp{type="acpitz",zone="0"} 27.8
"""


def test_temperatures():
    assert exporter.parse(METRICS) == {"cpu": 51.5, "disk": 38.85}
    assert exporter.parse('node_thermal_zone_temp{type="x86_pkg_temp",zone="1"} 4.4e+01\n') == {"cpu": 44.0}
    assert exporter.parse("<html>") == {}
    asked = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(METRICS.encode())

        def log_message(self, *_a): ...

    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    t = exporter.Temperatures(s.server_address[1])
    assert t.read({"pve1": "127.0.0.1", "pve2": "127.0.0.9"})["pve1"]["cpu"] == 51.5
    assert asked[0] is None  # das Token von Proxmox geht nur an Proxmox
    s.shutdown()
    s.server_close()
    assert t.read({"pve1": "127.0.0.1"}) == {"pve1": {}}
    start = time.monotonic()
    t.read({"pve1": "127.0.0.1"})
    assert time.monotonic() - start < 0.2


def test_exit_releases_keyboard(rig):
    rig.g19 = usb = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    assert wait_for(lambda: usb.frame)
    m.stop()
    usb.frame = b""
    time.sleep(0.3)
    assert usb.frame == b"" and usb.kernel[0]  # niemand malt mehr, die Tasten gehören wieder dem System


def test_poke():
    wanted, shown = {"chat"}, []
    w = notices.Watcher(None, lambda: wanted, lambda *a: shown.append(a))
    w._chat("Anna", "Komm mal", "poke")
    w._chat("Anna", "", "poke")
    w._chat("Anna", "", "")
    w._chat("Anna", "Hallo", "private")
    assert shown == [("Anna stupst dich an", "Komm mal"), ("Anna stupst dich an", "Ohne Nachricht"), ("Anna (privat)", "Hallo")]
    wanted.clear()
    w._chat("Anna", "Komm mal", "poke")
    assert len(shown) == 3
    client = teamspeak6.TeamSpeak6()
    client._state = teamspeak6.State({})
    for kind, message in (("textMessage", "Hallo"), ("clientPoked", ""), ("somethingElse", "nichts")):
        client._message({"type": kind, "payload": {"connectionId": 1, "message": message, "targetMode": 1, "invoker": {"id": 7, "nickname": "Anna"}}}, "")
    assert list(client._messages) == [("Anna", "Hallo", "private"), ("Anna", "", "poke")]
