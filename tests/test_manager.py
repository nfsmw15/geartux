import json
import queue
import socket
import threading
import time

import pytest

from geartux import lcd, sim
from geartux.config import list_backups
from geartux.g19 import L_KEYS
from geartux.sim import wait_for


def test_all_three_devices_found(rig):
    rig.plug(0xC08B, sim.SimTransport({0xFF: sim.SimMouse()}))
    rig.plug(0x0ABA, sim.SimTransport({0xFF: sim.SimHeadset()}))
    rig.g19 = sim.SimG19()
    m = rig.start()
    ids = [rig.wait_device(n) for n in ("G502", "PRO X", "G19")]
    controls = [{c["id"] for c in m.device(i)["controls"]} for i in ids]
    assert controls[0] == {"mode", "dpi", "report_rate", "led.0", "led.1"}
    assert controls[1] == {"sidetone", "equalizer", "auto_off", "mic_open"}
    assert controls[2] == {"color.1", "color.2", "color.3", "lcd_brightness"}
    assert next(d for d in m.status()["devices"] if d["kind"] == "headset")["battery"]["percent"] == 80


def test_mouse_speed_leds_and_restore_after_replug(rig):
    mouse = sim.SimMouse()
    key = rig.plug(0xC08B, sim.SimTransport({0xFF: mouse}))
    m = rig.start()
    dev = rig.wait_device("G502")
    m.set_control(dev, "dpi", 1650)
    assert mouse.dpi == 1650
    m.set_control(dev, "led.1", {"effect": 1, "color": "#00ff00"})
    assert mouse.leds[1][:4].hex() == "0100ff00"
    assert mouse.leds[1][11] == 0  # nicht in den Flash
    with pytest.raises(ValueError, match="Gerätespeicher"):
        m.set_control(dev, "report_rate", 500)
    m.set_control(dev, "mode", "software")
    assert m.set_control(dev, "report_rate", 500) == 500 and mouse.rate == 2

    info, old = rig.nodes.pop(key)
    old.gone = True
    wait_for(lambda: not m.status()["devices"])
    fresh = sim.SimMouse()
    rig.nodes[key] = (info, sim.SimTransport({0xFF: fresh}))
    rig.wait_device("G502")
    wait_for(lambda: fresh.leds)
    assert (fresh.dpi, fresh.rate, fresh.mode) == (1650, 2, 2)


def test_profile_edit_makes_backup_and_clears_live_overrides(rig):
    mouse = sim.SimMouse()
    rig.plug(0xC08B, sim.SimTransport({0xFF: mouse}))
    m = rig.start()
    dev = rig.wait_device("G502")
    m.set_control(dev, "dpi", 5000)
    before = dict(mouse.flash)
    r = m.onboard_write(dev, 0, {"dpi": [500, 1000, 0, 0, 0]})
    assert r["profiles"][0]["dpi"][:2] == [500, 1000]
    assert m.config.device(dev)["settings"] == {}
    m.onboard_restore(dev, list_backups(dev)[0])
    assert mouse.flash == before


def test_g_keys_on_g19(rig):
    rig.g19 = kb = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    assert kb.claimed == {0, 1}
    m.set_binding("g19", 1, "G1", {"type": "keys", "value": "strg+c"})
    m.set_binding("g19", 2, "G1", {"type": "text", "value": "Hi"})
    kb.press(1)
    wait_for(lambda: len(rig.kb.events) == 2)
    assert rig.kb.events == [(29, True), (46, True)]  # gehalten, solange G1 gedrückt ist
    kb.press()
    wait_for(lambda: len(rig.kb.events) == 4)
    assert rig.kb.events[2:] == [(46, False), (29, False)]

    kb.press(m=2)  # M2
    kb.press()
    wait_for(lambda: m.device("g19")["bank"] == 2)
    wait_for(lambda: (0x21, 9, 0x305, 1, b"\x05\x40") in kb.controls)
    rig.kb.events.clear()
    kb.press(1)
    kb.press()
    wait_for(lambda: len(rig.kb.events) == 6)
    assert [e for e in rig.kb.events if e[1]] == [(42, True), (35, True), (23, True)]


def test_key_test_shows_all_keys_without_triggering(rig):
    rig.g19 = kb = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    for i in range(1, 13):
        m.set_binding("g19", 1, f"G{i}", {"type": "keys", "value": "a"})
    m.testers.add("test")
    for i in range(1, 13):
        kb.press(i)
        kb.press()
    for bit in (1, 2, 4, 8):
        kb.press(m=bit)
        kb.press()
    for bit in range(8):
        kb.reports[0x81].put(bytes([1 << bit, 0x80]))
        kb.reports[0x81].put(b"\0\x80")

    def seen():
        return {e["key"] for e in list(rig.events) if e["event"] == "key" and e["down"]}

    expected = set(m.device("g19")["keys"]) - {"LIGHT"}
    wait_for(lambda: seen() == expected)
    assert rig.kb.events == [] and m.device("g19")["bank"] == 1


def test_g19_led_test_and_display(rig):
    rig.g19 = kb = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    wait_for(lambda: kb.frame)
    m.set_control("g19", "color.1", "#112233")
    kb.controls.clear()
    m.led_test("g19", 0.05)
    wait_for(lambda: any(e["event"] == "led_test_done" for e in rig.events))
    colors = [c[4][1:].hex() for c in kb.controls if c[2] == 0x307]
    assert colors == ["ff0000", "00ff00", "0000ff", "ffffff", "000000", "112233"]
    assert [c[4][1] for c in kb.controls if c[2] == 0x305] == [0x80, 0x40, 0x20, 0x10, 0x80]
    m.lcd_config({"pages": ["system", "clock"], "accent": "#ff0000"})
    assert m.lcd_preview()
    kb.gone = True
    rig.g19 = None
    wait_for(lambda: not m.status()["devices"])


def test_receiver_devices_and_reconnect(rig):
    kb = sim.SimKeyboard()
    mouse = sim.SimMouse(unit=b"\x99\x99\x99\x99")
    t = sim.SimTransport({1: kb}, receiver=True)
    rig.plug(0xC547, t)
    m = rig.start()
    dev = rig.wait_device("G915")
    d = m.device(dev)
    assert d["wireless"] and d["battery"]["percent"] == 72 and d["keys"] == ["G1", "G2", "G3", "G4", "G5", "M1", "M2", "M3"]
    m.set_binding(dev, 1, "G5", {"type": "keys", "value": "f13"})
    assert kb.diverted == 1  # wird beim Belegen automatisch umgeleitet
    t.event(1, 0x8010, b"\x10\0\0\0")
    t.event(1, 0x8010, b"\0\0\0\0")
    wait_for(lambda: rig.kb.events == [(183, True), (183, False)])

    t.slots[2] = mouse
    t.out.put(bytes([0x10, 2, 0x41, 0x10, 0x00, 0x99, 0x40]))
    rig.wait_device("G502")
    del t.slots[2]
    t.out.put(bytes([0x10, 2, 0x41, 0x10, 0x40, 0x99, 0x40]))
    wait_for(lambda: any("G502" in x["name"] and not x["online"] for x in m.status()["devices"]))


def test_socket_api(rig, tmp_path):
    from geartux.daemon import Server

    rig.plug(0xC08B, sim.SimTransport({0xFF: sim.SimMouse()}))
    m = rig.start()
    dev = rig.wait_device("G502")
    path = tmp_path / "s.sock"
    s = Server(m, path)
    assert path.stat().st_mode & 0o777 == 0o600
    threading.Thread(target=s.serve, daemon=True).start()
    c = socket.socket(socket.AF_UNIX)
    c.connect(str(path))
    f = c.makefile("rw")

    def call(method, **params):
        f.write(json.dumps({"id": 1, "method": method, "params": params}) + "\n")
        f.flush()
        while (r := json.loads(f.readline())).get("id") != 1:
            pass
        return r

    assert call("set_control", dev_id=dev, control="dpi", value=700)["result"] == 700
    assert "erlaubt" in call("set_control", dev_id=dev, control="dpi", value=7)["error"]
    assert "Unbekannt" in call("quatsch")["error"]
    call("key_test", on=True)
    assert m.testers
    c.shutdown(socket.SHUT_RDWR)
    wait_for(lambda: not m.testers)  # Testmodus endet mit der Verbindung
    s.close()


def test_missing_permission_is_reported(rig):
    """Wie direkt nach der Installation: erst gesperrt, dann freigegeben, ohne Neustart."""
    key = rig.plug(0xC08B, PermissionError(13, "Permission denied"), "G502 HERO")
    m = rig.start()
    wait_for(lambda: any("kein Zugriff" in i for i in m.status()["issues"]))
    rig.nodes[key] = (rig.nodes[key][0], sim.SimTransport({0xFF: sim.SimMouse()}))
    rig.wait_device("G502")
    assert not any("kein Zugriff auf /dev/sim" in i for i in m.status()["issues"])



def lights(kb):
    return [c[4][1:].hex() for c in kb.controls if c[2] == 0x307]


def lcd_keys(kb, *names):
    for n in names:
        kb.reports[0x81].put(bytes([1 << L_KEYS.index(n), 0x80]))
        kb.reports[0x81].put(b"\0\x80")


def test_each_m_key_has_its_own_color(rig, tmp_path):
    # Einstellung aus 0.1.0 wird für M1 übernommen
    (tmp_path / "config.json").write_text(json.dumps({"devices": {"g19": {"settings": {"backlight": "#112233"}}}}))
    rig.g19 = kb = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    wait_for(lambda: lights(kb)[-1:] == ["112233"])
    kb.controls.clear()
    m.set_control("g19", "color.2", "#00ff00")
    assert lights(kb) == []  # M2 ist nicht aktiv, also bleibt die Tastatur, wie sie ist
    for bit, color in ((2, "00ff00"), (4, "0040ff"), (1, "112233")):
        kb.press(m=bit)
        kb.press()
        wait_for(lambda color=color: lights(kb)[-1:] == [color])


def test_display_menu(rig):
    rig.g19 = kb = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    wait_for(lambda: kb.frame)
    screen = m.g19.display

    def color(n):
        return next(c["value"] for c in m.device("g19")["controls"] if c["id"] == f"color.{n}")

    lcd_keys(kb, "SETTINGS")  # Zahnrad ändert nichts, es öffnet die Einstellungen
    wait_for(lambda: screen._views == ["settings"])
    assert color(1) == "#ffffff"
    lcd_keys(kb, "OK", "RIGHT")
    wait_for(lambda: color(1) == "#ff0000" and lights(kb)[-1] == "ff0000")
    lcd_keys(kb, "BACK")  # verwerfen
    wait_for(lambda: color(1) == "#ffffff")
    lcd_keys(kb, "OK", "DOWN", "OK")
    wait_for(lambda: color(1) == "#00ff00" and screen._views == ["settings"])
    lcd_keys(kb, "OK")
    wait_for(lambda: screen._views[-1] == "color")
    kb.press(m=2)  # bei offener Farbwahl auf M2 wechseln
    kb.press()
    wait_for(lambda: screen.bank == 2)
    lcd_keys(kb, "RIGHT", "OK", "BACK")
    wait_for(lambda: color(2) == "#ff7a00" and not screen.in_menu)
    assert color(1) == "#00ff00"

    lcd_keys(kb, "MENU", "UP", "OK", "DOWN", "LEFT")  # Menü, Einstellungen, Helligkeit
    wait_for(lambda: screen._views == ["menu", "settings"] and screen.brightness == 90)
    lcd_keys(kb, "BACK", "BACK", "MENU", "DOWN", "OK")
    wait_for(lambda: screen.page == "system" and not screen.in_menu)


def test_bindings_per_program(rig):
    rig.g19 = kb = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    m.set_binding("g19", 1, "G1", {"type": "keys", "value": "a"})
    m.set_binding("g19", 1, "G2", {"type": "keys", "value": "b"})
    m.set_focus("Gimp-2.10", "gimp")
    assert m.apps()["recent"][0]["id"] == "gimp-2.10"
    m.add_program("g19", "gimp-2.10", "GIMP")
    m.set_binding("g19", 1, "G1", {"type": "keys", "value": "c"}, "gimp-2.10")

    def pressed(g):
        rig.kb.events.clear()
        kb.press(g)
        kb.press()
        wait_for(lambda: len(rig.kb.events) == 2)
        return rig.kb.events[0][0]

    a, b, c = 30, 48, 46
    assert (pressed(1), pressed(2)) == (c, b)  # G2 hat in GIMP nichts Eigenes
    m.set_focus("firefox")
    assert pressed(1) == a
    m.pin_program("g19", "gimp-2.10")
    assert pressed(1) == c
    lcd_keys(kb, "SETTINGS", "UP", "UP", "RIGHT")  # am Display weiter auf Automatisch
    wait_for(lambda: m.device("g19")["pinned"] is None)
    assert pressed(1) == a
    m.set_focus("GearTux")
    assert "geartux" not in m.recent
    m.pin_program("g19", "gimp-2.10")
    m.remove_program("g19", "gimp-2.10")
    assert m.device("g19")["pinned"] is None and pressed(1) == a
    with pytest.raises(ValueError):
        m.set_binding("g19", 1, "G1", None, "gimp-2.10")


def test_space_mouse(rig):
    rig.space = sp = sim.SimSpacenavd()
    m = rig.start()
    dev = rig.wait_device("SpaceMouse Pro")
    d = m.device(dev)
    assert d["keys"][:5] == ["1", "2", "3", "4", "MENU"] and not d["banks"]
    m.set_control(dev, "speed", 150)
    m.set_control(dev, "rx.invert", True)
    wait_for(lambda: sp.sens == 1.5 and sp.invert == [0, 0, 0, 1, 0, 0])
    m.set_binding(dev, 1, "MENU", {"type": "keys", "value": "a"})
    wait_for(lambda: sp.map[4] == 63)  # für andere Programme stumm
    sp.press(4)
    wait_for(lambda: rig.kb.events == [(30, True), (30, False)])

    m.add_program(dev, "blender", "Blender")
    m.set_control(dev, "speed", 80, "blender")
    m.set_control(dev, "tx.speed", 0, "blender")
    m.set_binding(dev, 1, "MENU", {"type": "space", "value": "lock_rotation"}, "blender")
    m.set_binding(dev, 1, "ESC", {"type": "keys", "value": "b"}, "blender")
    assert sp.sens == 1.5  # Blender ist nicht vorn
    m.set_focus("Blender")
    wait_for(lambda: sp.act[4] == 4 and sp.map[11] == 63)
    assert round(sp.sens, 3) == 0.8 and sp.axis == [0, 1, 1, 1, 1, 1] and sp.invert[3] == 1
    rig.kb.events.clear()
    sp.press(4)  # erledigt spacenavd selbst
    sp.press(11)
    wait_for(lambda: len(rig.kb.events) == 2)
    assert rig.kb.events[0] == (48, True)
    m.set_binding(dev, 1, "MENU", {"type": "pass"}, "blender")
    wait_for(lambda: sp.map[4] == 4 and sp.act[4] == 0)  # nur in Blender kommt die Taste wieder durch
    with pytest.raises(ValueError):
        m.set_binding(dev, 1, "MENU", {"type": "pass"})
    m.set_focus("firefox")
    wait_for(lambda: sp.act[4] == 0 and sp.map[11] == 11 and sp.map[4] == 63 and sp.sens == 1.5)
    assert next(c["value"] for c in m.device(dev)["controls"] if c["id"] == "speed") == 150
    with pytest.raises(ValueError):
        m.set_control(dev, "speed", 5000)

    sp.move(1, 2, 3, 4, 5, 6)
    m.set_tester("t", True)
    wait_for(lambda: sp.mask & 1)
    sp.move(10, 0, -20, 0, 0, 5)
    wait_for(lambda: [e["axes"] for e in rig.events if e["event"] == "motion"] == [[10, 0, -20, 0, 0, 5]])

    sp.unplug()
    wait_for(lambda: not m.status()["devices"])
    sp.reset()
    sp.plugged = True
    rig.wait_device("SpaceMouse Pro")  # wieder angesteckt: alles ist wieder da
    wait_for(lambda: sp.sens == 1.5 and sp.map[4] == 63)
    m.stop()
    assert sp.sens == 1.0 and sp.map[4] == 4  # beim Beenden gilt wieder spnavrc


def test_mouse_buttons_show_dpi_and_profile(rig):
    mouse = sim.SimMouse()
    t = sim.SimTransport({0xFF: mouse})
    rig.plug(0xC08B, t)
    rig.g19 = sim.SimG19()
    m = rig.start()
    dev = rig.wait_device("G502")
    rig.wait_device("G19")
    m.onboard_write(dev, 1, {"name": "CAD", "dpi": [200, 600, 0, 0, 0], "default_dpi": 1})
    m.onboard_activate(dev, 0)

    def state():
        return next(d for d in m.status()["devices"] if d["id"] == dev)["mouse"]

    wait_for(lambda: state()["profile"] == 1)
    rig.events.clear()
    t.event(0xFF, 0x8100, b"\x02", 1)  # DPI-Taste: dritte Stufe
    e = wait_for(lambda: next((e for e in rig.events if e["event"] == "mouse_state" and e["show"]), None))
    assert (e["show"], e["dpi"], e["step"], e["steps"]) == ("dpi_step", 1600, 2, [400, 800, 1600, 3200])
    assert m.g19.display._toast[0] == "1600 DPI"
    mouse.profile, mouse.dpi = 2, 600  # Profiltaste
    t.event(0xFF, 0x8100, b"\x00\x02", 0)
    e = wait_for(lambda: next((e for e in rig.events if e["event"] == "mouse_state" and e["show"] == "profile"), None))
    assert (e["profile"], e["profile_name"], e["dpi"], e["step"]) == (2, "CAD", 600, 1)
    m.set_control(dev, "mode", "software")
    wait_for(lambda: state()["profile"] is None and state()["dpi"] == 600)


def test_display_tools(rig, monkeypatch):
    import socket

    from fakeclock import Clock

    clock = Clock(monkeypatch)
    rig.g19 = sim.SimG19()
    m = rig.start()
    dev = rig.wait_device("G19")
    screen = m.g19.display
    m.set_binding(dev, 1, "G1", {"type": "keys", "value": "d", "label": "Bemaßung"})
    assert m._lcd_bindings() == {"G1": "Bemaßung"}
    for page in m.lcd_config()["available"]:  # jede Seite lässt sich auch ohne Daten zeichnen
        m.lcd_config({"pages": [page["value"]], "page": page["value"]})
        assert m.lcd_preview()

    m.lcd_config({"pages": ["clock", "timer", "stopwatch"], "page": "timer"})
    screen.key("UP")
    assert screen._timer_left == 360
    screen.key("OK")
    screen.key("LEFT")
    assert screen.page == "clock"
    clock.add(361)
    screen.collect()
    assert screen.page == "timer" and screen._timer_rang
    assert {"event": "notice", "text": "Timer abgelaufen"} in rig.events
    screen.key("OK")
    assert screen._timer_left == 360 and not screen._timer_rang
    screen.key("RIGHT")
    screen.key("OK")
    clock.add(5)
    screen.key("OK")
    assert 5 <= screen._watch[0] < 6 and screen._watch[1] is None

    with socket.create_server(("127.0.0.1", 0)) as s, pytest.raises(ValueError):
        port = s.getsockname()[1]
        m.lcd_config({"servers": f"Mein NAS 127.0.0.1:{port}\nWeg 127.0.0.1:1", "pages": ["servers"], "page": "servers"})
        screen.collect()
        rows = wait_for(lambda: screen.feeds["servers"].value)
        assert rows[0][0] == "Mein NAS" and rows[0][1] is not None and rows[1] == ("Weg", None)
        m.lcd_config({"servers": "x -oProxy"})
    m.lcd_config({"pages": ["clock", "servers"], "page": "clock"})
    before = screen.brightness
    screen.key("UP")
    screen.key("DOWN")
    assert screen.brightness == before and screen.page == "clock"  # Helligkeit nur noch in den Einstellungen
    m.lcd_config({"servers": "\n".join(f"S{i} 127.0.0.1:1" for i in range(8)), "page": "servers"})
    screen.feeds["servers"].value = [(f"S{i}", None) for i in range(8)]
    for _ in range(5):
        screen.key("DOWN")
    assert screen._first("servers", 8) == 2 and m.lcd_preview()
    screen.key("UP")
    assert screen._first("servers", 8) == 1
    m.lcd_config({"command": "echo 21,5 °C", "pages": ["command"], "page": "command"})
    screen.collect()
    assert wait_for(lambda: screen.feeds["command"].value) == "21,5 °C"
    assert m.lcd_preview()


def test_settings_survive_the_new_name(tmp_path):
    from geartux import config

    old = tmp_path / "config" / "logipilot"
    old.mkdir(parents=True)
    (old / "config.json").write_text('{"layout": "us"}')
    config.adopt_old_name()
    assert config.Config().data["layout"] == "us" and old.is_dir()
    assert config.OLD_NAMES[0] == "pultwerk"
    (old / "config.json").write_text('{"layout": "de"}')
    old.rename(old.with_name("pultwerk"))
    config.adopt_old_name()  # nur beim ersten Mal
    assert config.Config().data["layout"] == "us"
    assert [p.name for p in (tmp_path / "config").iterdir() if p.name.startswith(".")] == []


def test_quick_display_keys_are_not_lost(rig, monkeypatch):
    """Die Tastatur hält nur ihren letzten Zustand bereit: Wer beim Lesen trödelt, verpasst Tastendrücke."""
    from geartux import config

    class OneReport(queue.Queue):
        def put(self, item, *a, **k):
            while not self.empty():
                try:
                    self.get_nowait()
                except queue.Empty:
                    break
            super().put(item, *a, **k)

    rig.g19 = kb = sim.SimG19()
    kb.reports[0x81] = OneReport()
    m = rig.start()
    rig.wait_device("G19")
    m.lcd_config({"pages": ["clock", "system", "gkeys", "timer", "disks"], "page": "clock"})
    changes = []
    screen, original = m.g19.display, m.g19.display._changed
    monkeypatch.setattr(screen, "_changed", lambda name, v: (changes.append(v), original(name, v)))
    write = config.write_atomic
    monkeypatch.setattr(config, "write_atomic", lambda *a: (time.sleep(0.15), write(*a)))  # träge Festplatte
    for _ in range(12):
        lcd = 1 << L_KEYS.index("RIGHT")
        kb.reports[0x81].put(bytes([lcd, 0x80]))
        time.sleep(0.04)
        kb.reports[0x81].put(b"\0\x80")
        time.sleep(0.04)
    wait_for(lambda: len(changes) == 12)
    assert screen.page == "gkeys"
    wait_for(lambda: m.config.data["lcd"]["page"] == "gkeys")


def test_new_page_loads_its_data_at_once(rig, monkeypatch):
    rig.g19 = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    screen = m.g19.display
    m.lcd_config({"pages": ["clock", "disks"], "page": "clock"})
    time.sleep(0.3)
    start = time.monotonic()
    screen.key("RIGHT")
    wait_for(lambda: screen.feeds["disks"].value is not None)
    assert time.monotonic() - start < 0.4


def test_display_theme_and_brightness_at_start(rig):
    rig.g19 = kb = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    assert [c[4][0] for c in kb.controls if c[1] == 0x0A] == [100]  # auch ohne gespeicherten Wert gesendet
    screen = m.g19.display
    assert max(screen.render().getpixel((2, 2))) < 40
    lcd_keys(kb, "SETTINGS", "UP", "RIGHT")
    wait_for(lambda: screen.theme == "light")
    assert min(screen.render().getpixel((2, 2))) > 220
    assert m.config.data["lcd"]["theme"] == "light" and screen._views == ["settings"]
    for bad in ({"theme": "bunt"}, {"blue": 101}, {"blue": "viel"}):
        with pytest.raises(ValueError):
            m.lcd_config(bad)
    lcd_keys(kb, "RIGHT")
    wait_for(lambda: screen.theme == "contrast")
    assert screen.accent == (255, 214, 0) and screen.render().getpixel((2, 2)) == (0, 0, 0)
    white = lcd.to_rgb565(lcd.Image.new("RGB", (320, 240), "#ffffff"), 50)
    assert white[:2] == bytes([0xEF, 0xFF])  # Rot und Grün voll, Blau halb
    m.lcd_config({"blue": 0})
    wait_for(lambda: len(kb.frame) > 512 and not any(v & 0x1F for v in kb.frame[512::2]))
    for theme in lcd.THEMES.values():
        for accent in ((255, 255, 0), (0, 0, 255), (77, 184, 255), (0, 0, 0)):
            a, b = sorted((lcd._luminance(lcd.readable(accent, theme.bg)), lcd._luminance(theme.bg)))
            assert (b + 0.05) / (a + 0.05) >= 4.5


def test_brightness_steps_return_to_the_setting(rig):
    rig.g19 = kb = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    m.set_control("g19", "lcd_brightness", 80)
    kb.controls.clear()
    m.lcd_brightness_test(0.05)
    with pytest.raises(ValueError, match="bereits"):
        m.lcd_brightness_test(0.05)
    wait_for(lambda: any(e["event"] == "lcd_test" and e["done"] for e in rig.events))
    assert [c[4][0] for c in kb.controls if c[1] == 0x0A] == [100, 255] * 6 + [80]
    assert m.g19.pattern is None and m.g19.controls["lcd_brightness"].value == 80
    m.lcd_brightness_test(0.01)  # läuft danach wieder


def test_slow_disk_does_not_delay_the_picture(rig, monkeypatch):
    from geartux import config

    rig.g19 = kb = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    m.lcd_config({"pages": ["clock", "gkeys", "devices"], "page": "clock"})
    time.sleep(0.3)
    write = config.write_atomic
    monkeypatch.setattr(config, "write_atomic", lambda *a: (time.sleep(0.6), write(*a)))
    for page in ("gkeys", "devices"):
        frame, start = kb.frame, time.monotonic()
        lcd_keys(kb, "RIGHT")
        wait_for(lambda frame=frame: kb.frame != frame)
        assert time.monotonic() - start < 0.3, page
    wait_for(lambda: json.loads(m.config.path.read_text())["lcd"]["page"] == "devices")


def test_older_state_never_replaces_a_newer_one(tmp_path):
    from geartux.config import Config

    c = Config(tmp_path / "c.json")
    c.data["x"] = 1
    old = c.snapshot()
    c.data["x"] = 2
    c.save()
    c.write(old)
    assert json.loads(c.path.read_text())["x"] == 2


def test_counting_display_keys(rig):
    rig.g19 = kb = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    page = m.g19.display.page
    m.lcd_key_count(quiet=0.4)
    for n, run in ((20, "Durchgang 1 von 2"), (17, "Durchgang 2")):
        wait_for(lambda run=run: any(run in e.get("text", "") for e in rig.events if e["event"] == "key_count"))
        time.sleep(0.15)
        for _ in range(n):
            lcd_keys(kb, "OK")
            time.sleep(0.01)
    wait_for(lambda: any(e["event"] == "key_count" and e["done"] for e in rig.events))
    text = [e["text"] for e in rig.events if e["event"] == "key_count"][-1]
    assert "in Ruhe: 20 von 20" in text and "in Betrieb: 17 von 20" in text
    assert "Meldungen: 74, ohne Drücken: 0, ohne Loslassen: 0, Leseart: einzeln" in text
    assert m.g19.display.page == page and m.g19.pattern is None
    lcd_keys(kb, "RIGHT")  # danach wieder normal
    wait_for(lambda: m.g19.display.page != page)


def test_every_display_key_report_counts(rig):
    rig.g19 = kb = sim.SimG19()
    m = rig.start()
    rig.wait_device("G19")
    m.lcd_config({"pages": ["clock", "system", "timer"], "page": "clock"})
    start = time.monotonic()
    lcd_keys(kb, "RIGHT")
    wait_for(lambda: m.g19.display.page == "system")
    assert time.monotonic() - start < 0.15  # nicht erst, wenn die Leseanfrage voll oder abgelaufen ist
    lcd_keys(kb, "RIGHT", "RIGHT")
    wait_for(lambda: m.g19.display.page == "clock")


def test_headset_auto_off(rig):
    """Ungesetzt meldet das Headset 0 und geht trotzdem nach 30 Minuten aus."""
    headset = sim.SimHeadset()
    headset.off = 0
    rig.plug(0x0ABA, sim.SimTransport({0xFF: headset}))
    m = rig.start()
    d = rig.wait_device("PRO X")

    def shown():
        return next(c for c in m.device(d)["controls"] if c["id"] == "auto_off")["value"]

    assert shown() == 30
    m.set_control(d, "auto_off", 0)
    assert shown() == 0 and headset.off == 0
    m.set_control(d, "auto_off", 100)  # frühere Werte aus dem Schieberegler
    assert shown() == headset.off == 90
    with pytest.raises(ValueError):
        m.set_control(d, "auto_off", "x")
