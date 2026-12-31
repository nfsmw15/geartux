"""Oberfläche gegen einen echten Dienstprozess mit simulierten Geräten."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6.QtWidgets")
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QCheckBox, QLabel, QLineEdit, QPushButton
from test_online import SECRET, TOKEN, serve  # noqa: F401

from geartux import cli
from geartux.gui import app as gui
from geartux.gui import pages
from geartux.gui.api import Api
from geartux.gui.overlay import Overlay


def until(check, ms=8000):
    for _ in range(ms // 25):
        if check():
            return
        QTest.qWait(25)
    raise AssertionError("Zeit abgelaufen")


@pytest.fixture
def win(tmp_path, monkeypatch):
    monkeypatch.setenv("GEARTUX_SOCKET", str(tmp_path / "s"))
    qt = QApplication.instance() or QApplication([])
    qt.setStyleSheet(gui.STYLE)
    proc = subprocess.Popen([sys.executable, "-m", "geartux", "daemon", "--demo"])
    api = Api(autostart=False)
    errors = []
    api.failed.connect(errors.append)
    w = gui.Window(api)
    w.show()
    api.connect_service()
    try:
        until(lambda: w.list.count() == 4 and isinstance(w.stack.currentWidget(), gui.DeviceView))
        yield w
        assert errors == []
    finally:
        w.close()
        proc.terminate()
        assert proc.wait(10) == 0


def open_tab(w, device, tab):
    row = next(i for i in range(w.list.count()) if device in w.list.item(i).text())
    w.list.setCurrentRow(row)
    until(lambda: isinstance(w.stack.currentWidget(), gui.DeviceView) and device in w.stack.currentWidget().dev_name)
    tabs = w.stack.currentWidget().tabs
    tabs.setCurrentIndex([tabs.tabText(i) for i in range(tabs.count())].index(tab))
    return tabs.currentWidget()


def test_g_keys_and_leds(win):
    page = open_tab(win, "G19", "Test")
    until(lambda: {f"G{i}" for i in range(1, 13)} <= page.done, 20000)
    page.led_button.click()
    assert not page.led_button.isEnabled()
    until(page.led_button.isEnabled, 15000)


def test_binding_is_stored(win):
    page = open_tab(win, "G19", "G-Tasten")
    page.select("G5")
    page.editor.load({"type": "keys", "value": "strg+c, 100ms, strg+v"})
    page.editor.save.click()
    until(lambda: "strg+c" in page.buttons["G5"].text())
    dev = cli.call("device", dev_id=page.id)
    assert dev["bindings"]["1"]["G5"]["value"] == "strg+c, 100ms, strg+v"


def test_dpi_from_window_and_shell(win, capsys, monkeypatch):
    page = open_tab(win, "G502", "Einstellungen")

    def field():
        row = page.inputs["dpi"][0]
        return row.itemAt(row.count() - 1).widget()

    def shown():
        capsys.readouterr()
        cli.main()
        return next(x for x in capsys.readouterr().out.splitlines() if x.startswith("dpi "))

    field().spin.setValue(1600)
    monkeypatch.setattr(sys, "argv", ["geartux", "show", "g502"])
    until(lambda: " 1600 " in shown())
    monkeypatch.setattr(sys, "argv", ["geartux", "set", "g502", "dpi", "2400"])
    cli.main()
    until(lambda: field().spin.value() == 2400)


def test_mouse_profile_and_buttons(win):
    page = open_tab(win, "G502", "Mausprofile")
    until(lambda: page.info)
    page._change("dpi", [400, 1200, 1600, 3200, 0])
    page.save.click()
    until(lambda: page.info["profiles"][0]["dpi"][1] == 1200)
    assert page.info["backups"]
    page = open_tab(win, "G502", "Test")
    until(lambda: len(page.expected) == 11)
    for b in (Qt.MouseButton.LeftButton, Qt.MouseButton.BackButton):
        QTest.mouseClick(page.area, b, pos=QPoint(20, 20))
    assert [i + 1 for i, (w, *_) in enumerate(page.expected) if w.property("state") == "ok"] == [1, 4]


def test_program_binding_in_window(win):
    page = open_tab(win, "G19", "G-Tasten")
    cli.call("set_binding", dev_id=page.id, bank=1, key="G1", action={"type": "keys", "value": "strg+c"})
    cli.call("focus", app="Blender", instance="blender")
    page.box.add("Blender", "Blender")
    until(lambda: page.box.program == "blender" and page.box.programs.currentText() == "Blender")
    assert "wie sonst: strg+c" in page.buttons["G1"].text()
    page.select("G1")
    page.editor.load({"type": "text", "value": "Hallo"})
    page.editor.save.click()
    until(lambda: "Hallo" in page.buttons["G1"].text())
    dev = cli.call("device", dev_id=page.id)
    assert dev["bindings"]["1"]["G1"]["value"] == "strg+c"
    assert dev["programs"][0]["bindings"]["1"]["G1"]["value"] == "Hallo"
    assert dev["active_program"] == "blender"
    page.box.pin.setCurrentIndex(1)
    until(lambda: cli.call("device", dev_id=page.id)["pinned"] == "")
    page.box.programs.setCurrentIndex(0)
    assert "strg+c" in page.buttons["G1"].text()


def test_space_mouse_in_window(win):
    page = open_tab(win, "SpaceMouse", "Einstellungen")

    def field(cid):
        row = page.inputs[cid][0]
        return row.itemAt(row.count() - 1).widget()

    def device():
        return cli.call("device", dev_id=page.id)

    page.box.add("Blender", "Blender")
    until(lambda: page.box.entry())
    field("tx.speed").spin.setValue(50)
    field("ry.invert").setChecked(True)
    until(lambda: device()["programs"][0]["settings"] == {"tx.speed": 50, "ry.invert": True})
    page.box.programs.setCurrentIndex(0)
    assert field("tx.speed").spin.value() == 100 and not field("ry.invert").isChecked()
    page.box.programs.setCurrentIndex(1)
    assert field("tx.speed").spin.value() == 50 and field("ry.invert").isChecked()
    page.box.reset_button.click()
    until(lambda: field("tx.speed").spin.value() == 100)

    page = open_tab(win, "SpaceMouse", "Tasten")
    assert page.box.programs.count() == 2  # auch hier bekannt
    page.select("LOCK")
    page.editor.load({"type": "space", "value": "lock_rotation"})
    page.editor.save.click()
    until(lambda: "Drehen sperren" in page.buttons["LOCK"].text())
    page = open_tab(win, "SpaceMouse", "Test")
    until(lambda: len(page.done) >= 2 and any(b.value() for b, _ in page.axes))


def test_tools_and_preferences(win, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    page = open_tab(win, "G19", "G-Tasten")
    page.box.add("io.tangencylabs.solidcraft", "SolidCraft")
    until(lambda: page.box.entry())
    page.select("G3")
    page.editor.type.setCurrentIndex(page.editor.type.findData("tool"))
    names = [page.editor.tool.itemText(i) for i in range(page.editor.tool.count())]
    assert names[0] == "Skizze: Linie   (L)" and any("Bemaßung" in n for n in names)
    page.editor.tool.setCurrentIndex(next(i for i, n in enumerate(names) if "Bemaßung" in n))
    page.editor.save.click()
    until(lambda: page.buttons["G3"].text() == "G3\nBemaßung")
    page.select("G1")
    page.select("G3")
    assert page.editor.type.currentData() == "tool" and "Bemaßung" in page.editor.tool.currentText()

    win.prefs_button.click()
    assert win.stack.currentWidget() is win.prefs_page
    win.prefs_page.boxes["autostart"].click()
    from geartux import prefs

    assert prefs.load()["autostart"] is False
    open_tab(win, "G502", "Test")
    assert not win.prefs_button.isChecked()


def test_key_test_ends_when_window_is_hidden(win):
    page = open_tab(win, "G19", "Test")
    until(lambda: page.done)
    win.hide()
    QTest.qWait(700)
    page._reset()
    QTest.qWait(1200)
    assert not page.done
    win.show()
    until(lambda: page.done)


def test_overlay(win):
    from geartux.gui.overlay import EXAMPLE, Overlay

    o = Overlay("change", "top-right")
    o.event_in({"event": "mouse_state", "show": "", **EXAMPLE})
    assert not o.isVisible()
    o.event_in({"event": "mouse_state", "show": "dpi_step", **EXAMPLE})
    assert o.isVisible()
    until(lambda: not o.isVisible())
    o.mode = "always"
    o.set_devices({"devices": [{"name": "G502", "online": True, "mouse": EXAMPLE}]})
    assert o.isVisible() and o._small_text() == "1600 DPI · Profil 1"
    o.set_devices({"devices": []})
    assert not o.isVisible()
    assert any("Profil 1 · 800 DPI" in win.list.item(i).text() for i in range(win.list.count()))


def test_own_display_pages(win):
    from PyQt6.QtWidgets import QLineEdit, QPushButton

    page = open_tab(win, "G19", "Display")
    until(lambda: page.findChildren(QLineEdit) and page.verticalScrollBar().maximum() > 0)
    assert page.verticalScrollBar().value() == 0
    next(b for b in page.findChildren(QPushButton) if b.text() == "Einrichten …").click()
    assert page.verticalScrollBar().value() > 0 and win.focusWidget() is page.setup["servers"][1]
    next(e for e in page.findChildren(QLineEdit) if "uptime" in e.placeholderText()).setText("echo hallo")
    [b for b in page.findChildren(QPushButton) if b.text() == "Speichern und anzeigen"][1].click()
    got = []
    QTest.qWait(300)
    win.api.call("lcd_config", got.append)
    until(lambda: got)
    assert got[0]["command"] == "echo hallo" and got[0]["page"] == "command" and "command" in got[0]["pages"]


def test_headset_microphone(win):
    until(lambda: any("Mikrofon an" in win.list.item(i).text() for i in range(win.list.count())))
    page = open_tab(win, "PRO X", "Einstellungen")
    box = next(b for b in page.findChildren(QCheckBox) if b.accessibleName() == "Mikrofon offen halten")
    assert box.isChecked()
    box.click()
    test = open_tab(win, "PRO X", "Test")
    for _ in range(30):
        test.on_event({"event": "wheel", "up": True})
    assert "sauber" in test.wheel_result.text()
    test.on_event({"event": "wheel", "up": False})
    assert test.wheel_count.text() == "Lauter: 30    Leiser: 1" and "1 von 31" in test.wheel_result.text()
    o = Overlay("always", "bottom")
    o.set_devices({"devices": [{"online": True, "name": "PRO X", "mic": {"muted": True}}]})
    assert o._small_text() == "Mikrofon stumm" and o.isVisible()
    o.event_in({"event": "mic_state", "muted": False, "show": True})
    assert o.text == "Mikrofon an"
    o.close()


def test_device_list_wraps(win):
    st = {"issues": [], "unsupported": [], "layout": "de", "devices": [
        {"id": str(i), "name": name, "kind": "mouse", "online": True, "wireless": i > 0,
         "battery": {"percent": 100, "charging": True} if i else None, "mouse": mouse, "mic": mic}
        for i, (name, mouse, mic) in enumerate([
            ("Kurz", None, None),
            ("M720 Triathlon Multi-Device Mouse", {"dpi": 1600, "profile": 1, "profile_name": "Profil 1"}, None),
            ("PRO X Wireless Gaming Headset", None, {"muted": None}),
        ])]}  # fmt: skip
    win.api.message.disconnect()
    win._sync(st)
    QTest.qWait(50)
    if out := os.environ.get("GEARTUX_SHOT"):
        win.grab().save(out)
    bar = win.list.horizontalScrollBar()
    assert not bar.isVisible() and bar.maximum() == 0
    texts = [win.list.item(i).text().split("\n") for i in range(3)]
    assert texts[0] == ["Kurz", "Verbunden"] and "Akku 100 %, lädt" in "\n".join(texts[1])
    width = win.list.viewport().width() - 24
    assert all(win.list.fontMetrics().horizontalAdvance(line) <= width for t in texts for line in t)
    heights = [win.list.visualItemRect(win.list.item(i)).height() for i in range(3)]
    assert heights[1] > heights[0] and heights[2] > heights[0]


def test_batteries_at_tray_icon(win):
    until(lambda: "PRO X Wireless Gaming Headset: 80 %" in win.tray.toolTip())
    win.api.message.disconnect()

    def dev(name, percent=None, charging=False, online=True):
        b = None if percent is None else {"percent": percent, "charging": charging}
        return {"id": name, "name": name, "online": online, "battery": b}

    win._show_batteries([dev("G19"), dev("M720", 55), dev("K850", 90, True), dev("PRO X", 70, online=False)])
    lines = ["M720: 55 %", "K850: 90 %, lädt", "PRO X: aus"]
    assert win.tray.toolTip().split("\n") == ["GearTux", *lines]
    menu = [a.text() for a in win.tray_menu.actions()]
    assert menu[:4] == [*lines, "GearTux öffnen"] and menu[-1] == "Beenden"
    win._show_batteries([])
    assert win.tray.toolTip() == "GearTux" and win.tray_menu.actions()[0].text() == "GearTux öffnen"


def test_home_assistant_and_proxmox_setup(win, serve, monkeypatch):  # noqa: F811
    server, url = serve()
    for i in range(1200):
        server.states[f"sensor.viel_{i}"] = ("1", {"friendly_name": f"Viel {i}", "text": "x" * 300})
    page = open_tab(win, "G19", "Display")
    until(lambda: hasattr(page, "setup"))

    def fields(name):
        box = page.setup[name][0]
        status = [w for w in box.findChildren(QLabel) if w.text() == ""][-1]
        return box.findChildren(QLineEdit), status, {b.text(): b for b in box.findChildren(QPushButton)}

    def click(items, item, x):
        items.scrollToItem(item)
        QTest.mouseClick(items.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(x, items.visualItemRect(item).center().y()))

    (address, token), status, buttons = fields("homeassistant")
    address.setText(url)
    token.setText(TOKEN)
    entities = page.setup["homeassistant"][0].findChild(pages.EntityList)
    seen = []

    def choose(dialog):
        dialog.show()
        dialog.search.setText("lam")
        visible = [i for i in dialog.items if not i.isHidden()]
        assert [i.text() for i in visible] == ["Lampe   aus\nlight.lampe   schaltbar"]
        click(dialog.list, visible[0], 200)  # auf den Namen, nicht auf das Kästchen
        dialog.search.clear()
        dialog.kind.setCurrentText("Rollläden und Tore")
        click(dialog.list, next(i for i in dialog.items if not i.isHidden()), 22)  # genau auf das Kästchen
        seen.append(dialog.chosen())
        dialog.kind.setCurrentText("Ausgewählte")
        assert sum(not i.isHidden() for i in dialog.items) == 2 and dialog.count.text() == "2 ausgewählt"
        dialog.kind.setCurrentText("Alles")
        QTest.qWait(100)
        if out := os.environ.get("GEARTUX_SHOT"):
            dialog.list.scrollToTop()
            dialog.grab().save(out.replace(".png", "_dialog.png"))
        dialog.hide()
        return True

    def stored():
        return cli.call("lcd_config")["ha_entities"]

    monkeypatch.setattr(pages.EntityDialog, "exec", choose)
    buttons["Hinzufügen …"].click()
    until(lambda: stored() == "cover.garage\nlight.lampe")
    assert seen == [["cover.garage", "light.lampe"]]
    assert status.text() == "Verbunden, 1204 Entitäten gefunden"
    assert token.text() == "" and "gespeichert" in token.placeholderText()
    assert entities.list.item(1).text() == "Lampe   aus\nlight.lampe"
    buttons["Nach oben"].click()
    monkeypatch.setattr(pages.QInputDialog, "getText", lambda *_a, **_k: ("Licht  Werkbank", True))
    buttons["Umbenennen …"].click()
    until(lambda: stored() == "Licht Werkbank light.lampe\ncover.garage")
    entities.list.setCurrentRow(1)
    buttons["Entfernen"].click()
    until(lambda: stored() == "Licht Werkbank light.lampe")
    entities.names([{"id": "light.lampe", "name": "Lampe", "text": "an", "switch": True}])
    if out := os.environ.get("GEARTUX_SHOT"):
        win.resize(1080, 1000)
        page._go_to("homeassistant")
        QTest.qWait(1200)
        win.grab().save(out.replace(".png", "_ha.png"))

    _server, url = serve(tls=True)
    (address, ident, secret), status, buttons = fields("proxmox")
    address.setText(url)
    ident.setText("root@pam!geartux")
    secret.setText(SECRET)
    answers = [False, True]
    monkeypatch.setattr(page, "_trust", lambda _c: answers.pop(0))
    buttons["Verbinden"].click()
    until(lambda: "nicht bestätigt" in status.text())
    buttons["Verbinden"].click()
    until(lambda: status.text() == "Verbunden, 2 Knoten und 3 Gäste gefunden")
    if out := os.environ.get("GEARTUX_SHOT"):
        win.resize(1080, 1250)
        page._go_to("proxmox")
        QTest.qWait(1500)
        win.grab().save(out)


def test_brightness_test_button(win):
    page = open_tab(win, "G19", "Test")
    page.lcd_button.click()
    until(lambda: page.lcd_text.text() == "A (Wert 100)")
    assert not page.lcd_button.isEnabled()
    if out := os.environ.get("GEARTUX_SHOT"):
        win.resize(1080, 900)
        QTest.qWait(300)
        win.grab().save(out)
    until(page.lcd_button.isEnabled, 25000)
    assert "beides gleich" in page.lcd_text.text()


def test_blue_share(win):
    page = open_tab(win, "G19", "Display")
    until(lambda: hasattr(page, "blue"))
    page.blue.setValue(60)
    until(lambda: cli.call("lcd_config")["blue"] == 60)
    if out := os.environ.get("GEARTUX_SHOT"):
        win.resize(1080, 1250)
        page._go_to("servers")
        QTest.qWait(600)
        win.grab().save(out)


def test_key_count_button(win):
    page = open_tab(win, "G19", "Test")
    page.count_button.click()
    until(lambda: "Durchgang 1 von 2" in page.count_text.text())
    assert not page.count_button.isEnabled()
    if out := os.environ.get("GEARTUX_SHOT"):
        win.resize(1080, 900)
        QTest.qWait(300)
        win.grab().save(out)


def test_window_follows_an_update(tmp_path):
    """Echter Ablauf: Dateien werden ausgetauscht, der Dienst startet neu, das offene Fenster zieht nach."""
    app, seen = tmp_path / "app", tmp_path / "seen"
    shutil.copytree(Path(gui.__file__).parent.parent, app / "geartux", ignore=shutil.ignore_patterns("__pycache__"))
    init = app / "geartux/__init__.py"
    original = init.read_text()
    env = {**os.environ, "PYTHONPATH": str(app), "GEARTUX_SOCKET": str(tmp_path / "s"), "QT_QPA_PLATFORM": "offscreen", "HOME": str(tmp_path),
           "XDG_CONFIG_HOME": str(tmp_path / "c"), "XDG_STATE_HOME": str(tmp_path / "st"), "PYTHONDONTWRITEBYTECODE": "1"}  # fmt: skip

    def version(v):
        log = f"\nimport os, sys\nif 'daemon' not in sys.orig_argv and 'overlay' not in sys.orig_argv:\n    open({str(seen)!r}, 'a').write('{v} ' + os.environ.get('GEARTUX_PLACE', '-') + '\\n')\n"
        init.write_text(re.sub(r'__version__ = ".*"', f'__version__ = "{v}"', original) + log)

    def daemon():
        return subprocess.Popen([sys.executable, "-m", "geartux", "daemon", "--demo"], env=env, cwd=tmp_path)

    version("1")
    service = daemon()
    window = subprocess.Popen([sys.executable, "-m", "geartux", "gui"], env=env, cwd=tmp_path)
    try:
        until(lambda: seen.exists() and (tmp_path / "geartux-gui.sock").exists())
        QTest.qWait(1500)
        version("2")
        service.terminate()
        service.wait(10)
        service = daemon()
        until(lambda: len(seen.read_text().splitlines()) == 2, 12000)
        new, place = seen.read_text().splitlines()[1].split(" ", 1)
        assert new == "2" and json.loads(place)["visible"] and json.loads(place)["last"][0]
        QTest.qWait(3000)
        assert window.poll() is None and len(seen.read_text().splitlines()) == 2  # gleiche PID, kein weiterer Neustart
    finally:
        for p in (window, service):
            p.terminate()
            p.wait(10)


def test_update_waits_for_open_edits(win, monkeypatch):
    monkeypatch.setattr(gui, "installed_version", lambda: "99")
    box = pages.QDialog(win)
    box.setModal(True)
    box.show()
    win._check_update(installed=True)
    assert not win.restart
    box.close()
    win._check_update()
    assert win.restart


def test_mumble_check_says_what_is_missing(win):
    page = open_tab(win, "G19", "Display")
    until(lambda: "mumble" in getattr(page, "setup", {}))
    box = page.setup["mumble"][0]
    next(b for b in box.findChildren(QPushButton) if b.text() == "Prüfen").click()
    until(lambda: any("Mumble ist aus" in x.text() for x in box.findChildren(QLabel)))
    box.window().resize(1080, 800)
    if out := os.environ.get("GEARTUX_SHOT"):
        box.grab().save(out)


def test_unencrypted_address_needs_a_tick(win):
    page = open_tab(win, "G19", "Display")
    until(lambda: hasattr(page, "setup"))
    box, address = page.setup["homeassistant"]
    tick = next(b for b in box.findChildren(QCheckBox) if "bewusst" in b.text())
    connect = next(b for b in box.findChildren(QPushButton) if b.text() == "Verbinden")
    assert tick.isHidden() and connect.isEnabled()
    address.setText("http://192.168.1.5:8123")
    assert not tick.isHidden() and not connect.isEnabled()
    tick.click()
    assert connect.isEnabled()
    address.setText("http://ha.example.org")  # andere Adresse, neue Entscheidung
    assert not tick.isChecked() and not connect.isEnabled()
    assert any("im Internet" in w.text() for w in box.findChildren(QLabel))
    if out := os.environ.get("GEARTUX_SHOT"):
        win.resize(1080, 900)
        page._go_to("homeassistant")
        QTest.qWait(1200)
        win.grab().save(out.replace(".png", "_http.png"))
    address.setText("https://ha.example.org")
    assert tick.isHidden() and connect.isEnabled()
