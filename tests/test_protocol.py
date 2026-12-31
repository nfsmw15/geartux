import struct

import pytest

from geartux import effects, g19, keys, lcd, macros, onboard, sim
from geartux.controls import Control, millivolt_to_percent
from geartux.hidpp import CenturionDevice, Channel, DeviceOffline, FeatureDevice, HidppError
from geartux.hidraw import enumerate_hidraw, vendor_report_ids


def channel(dev, index=0xFF, receiver=False):
    t = sim.SimTransport({index: dev}, receiver)
    return t, Channel(t, {0x10, 0x11})


def test_descriptor_only_counts_vendor_reports():
    keyboard = bytes.fromhex("05010906a1018510c0")  # normale Tastatur mit zufälliger Report-ID 0x10
    hidpp = bytes.fromhex("0600ff0901a10185107508950615002" + "6ff00090081 00c0".replace(" ", ""))
    assert vendor_report_ids(keyboard) == set()
    assert vendor_report_ids(hidpp) == {0x10}


def test_enumeration_skips_foreign_and_receiver_children(tmp_path):
    def node(n, path, hid):
        real = tmp_path / "devices" / path
        real.mkdir(parents=True, exist_ok=True)
        (real / "uevent").write_text(f"HID_ID={hid}\nHID_NAME=X\nHID_PHYS=p\n")
        (real / "report_descriptor").write_bytes(bytes.fromhex("0600ff0901a1018511c0"))
        entry = tmp_path / "class" / n
        entry.mkdir(parents=True)
        (entry / "device").symlink_to(real)

    node("hidraw0", "0003:046D:C547.0001", "0003:0000046D:0000C547")
    node("hidraw1", "0003:046D:C547.0001/0003:046D:4099.0002", "0003:0000046D:00004099")
    node("hidraw2", "0003:1234:0001.0003", "0003:00001234:00000001")
    found = enumerate_hidraw(tmp_path / "class")
    assert [(i.node, i.pid, i.report_ids) for i in found] == [("/dev/hidraw0", 0xC547, {0x11})]


def test_errors_offline_and_notifications():
    t, ch = channel(sim.SimMouse())
    dev = FeatureDevice(ch, 0xFF)
    got = []
    ch.on_notify = lambda *a: got.append(a)
    t.event(0xFF, 0x8100, b"\2", fn=1)
    assert dev.call(0x2201, 2, 0)[1:3] == struct.pack(">H", 800)
    assert got and got[0][:3] == (0xFF, 6, 0x10)
    with pytest.raises(HidppError):
        dev.call(0x8100, 5, struct.pack(">HH", 0, 250))
    t.slots.clear()
    with pytest.raises(DeviceOffline):
        dev.call(0x2201, 2, 0)
    ch.close()


def test_late_reply_is_not_mistaken_for_the_next_one():
    t, ch = channel(sim.SimMouse())
    dev = FeatureDevice(ch, 0xFF)
    dev.call(0x2201, 2, 0)
    stale = bytearray(t.sent[-1])  # alte Kennung, falscher Inhalt
    t.out.put(bytes([0x11, 0xFF, stale[2], stale[3], 0, 0xBA, 0xD0]).ljust(20, b"\0"))
    assert dev.call(0x2201, 2, 0)[1:3] == struct.pack(">H", 800)
    ch.close()


class CenturionSim(sim.SimTransport):
    """PRO X 2: Empfänger mit Bridge (0x0003), dahinter Headset mit Mithörton und Akku."""

    def __init__(self, addr=None):
        super().__init__({})
        self.addr = addr
        self.sidetone = 40

    def _send(self, payload):
        head = [0x51] if self.addr is None else [0x50, self.addr]
        self.out.put(bytes([*head, len(payload) + 1, 0, *payload]).ljust(64, b"\0"))

    def _features(self, ids, idx, fn, p):
        if idx == 0 and fn == 0:
            return [ids.index(struct.unpack(">H", p[:2])[0]), 0, 0]
        if idx == 1:
            return [len(ids)] if fn == 0 else [0, *struct.pack(">H", ids[p[0]]), 0, 2 if ids[p[0]] == 0x0604 else 0]
        return [4, 2, 0]

    def write(self, data):
        assert len(data) == 64
        o = 1 if self.addr is None else 2
        if self.addr is not None and data[1] != self.addr:
            return
        p = data[o + 2 : o + 1 + data[o]]
        idx, fs, body = p[0], p[1], p[2:]
        if idx != 2:
            self._send([idx, fs, *self._features([0, 1, 3], idx, fs >> 4, body)])
            return
        self._send([idx, fs, 0])  # Bestätigung
        n = struct.unpack(">H", body[:2])[0]
        _, sidx, sfs, *sp = body[2 : 2 + n]
        ids = [0, 1, 0x0104, 0x0604]
        if sidx < 2:
            r = self._features(ids, sidx, sfs >> 4, bytes(sp))
        elif sidx == 2:
            r = [77, 77, 1]
        else:
            if sfs >> 4 == 1:
                assert sp[:2] == [1, 0xFF]
                self.sidetone = sp[2]
            r = [0, 0, 51] if sfs >> 4 == 2 else [1, 1, 0, self.sidetone]
        sub = [0, sidx, sfs, *r]
        self._send([idx, 0x10, *struct.pack(">H", len(sub)), *sub])


@pytest.mark.parametrize("addr", [None, 0x23])
def test_centurion_headset(addr):
    from geartux import controls

    t = CenturionSim(addr)
    d = CenturionDevice(t, {0x51 if addr is None else 0x50})
    d.discover()
    assert controls.battery(d) == {"percent": 77, "charging": True}
    (c,) = controls.build(d)
    assert (c.id, c.value) == ("sidetone", 80)
    c.set(50)
    assert t.sidetone == 25
    d.close()


# -- Mausspeicher ----------------------------------------------------------------------------
def mouse(**kw):
    dev = sim.SimMouse(**kw)
    _, ch = channel(dev)
    return dev, onboard.Onboard(FeatureDevice(ch, 0xFF))


def test_crc_reference_value():
    assert onboard.crc(b"123456789") == 0x29B1


def test_profile_read():
    _, o = mouse()
    r = o.read()
    p = r["profiles"][0]
    assert (p["dpi"], p["report_rate"], p["enabled"]) == ([400, 800, 1600, 3200, 0], 1000, True)
    assert [b["label"] for b in p["buttons"][:7]] == [
        "Linksklick", "Rechtsklick", "Mittelklick", "Zurück", "Vorwärts", "DPI-Shift (gedrückt)", "DPI niedriger",
    ]  # fmt: skip
    assert p["leds"][0] == {"effect": 3, "period": 5000, "intensity": 0}


def test_profile_change_touches_only_edited_bytes():
    dev, o = mouse()
    before = dev.flash[1]
    o.write(0, {"dpi": [400, 900, 1600, 3200, 0], "buttons": {"5": {"type": "key", "combo": "strg+c"}}})
    after = dev.flash[1]
    changed = {i for i in range(253) if before[i] != after[i]}
    assert changed <= {5, 6, *range(52, 56)}
    assert after[52:56] == bytes([0x80, 2, 1, 6])
    assert onboard.valid(after) and onboard.valid(dev.flash[0])
    assert dev.flash[2] == before


def test_blank_mouse_uses_factory_profile_and_builds_directory():
    dev, o = mouse(blank=True)
    r = o.read()
    assert r["profiles"][0]["factory"] and r["profiles"][0]["enabled"]
    o.write(0, {"name": "Büro"})
    assert dev.flash[0][:8] == bytes.fromhex("0001010000020000")
    r = o.read()
    assert r["profiles"][0]["name"] == "Büro" and not r["profiles"][0]["factory"]


def test_write_is_verified_and_retried():
    dev, o = mouse()
    dev.corrupt_next = 1
    o.write(0, {"name": "A"})
    assert o.read()["profiles"][0]["name"] == "A"
    dev.corrupt_next = 2
    with pytest.raises(onboard.FlashError):
        o.write(0, {"name": "B"})


def test_backup_roundtrip_restores_identical_flash():
    dev, o = mouse()
    before = dict(dev.flash)
    b = o.backup()
    o.write(1, {"dpi": [1000, 0, 0, 0, 0], "leds": {"1": {"effect": 1, "color": "#ff0000"}}})
    assert dev.flash != before
    o.restore(b)
    assert dev.flash == before


@pytest.mark.parametrize(
    "bad",
    [
        {"dpi": [0] * 5}, {"dpi": [400]}, {"default_dpi": 4}, {"buttons": {"0": {"type": "disabled"}}},
        {"buttons": {"5": {"type": "key", "combo": "a+b"}}}, {"buttons": {"99": {"type": "disabled"}}},
        {"report_rate": 333}, {"quatsch": 1}, {"leds": {"0": {"effect": 1, "color": "rot"}}},
    ],
)  # fmt: skip
def test_invalid_profile_changes_never_reach_the_mouse(bad):
    dev, o = mouse()
    before = dict(dev.flash)
    with pytest.raises(ValueError):
        o.write(0, bad)
    assert dev.flash == before


def test_buttons_roundtrip():
    for raw in ("80010001", "80010400", "80020306", "800300e9", "9005ff00", "ffffffff", "00020010", "80020500"):
        b = bytes.fromhex(raw)
        assert onboard.encode_button(onboard.decode_button(b)) == b


# -- G19 --------------------------------------------------------------------------------------
def test_every_g19_key_decodes():
    for i, name in enumerate(g19.GM_KEYS):
        d = g19.KeyDecoder()
        d.gm(bytes([2, *struct.pack("<H", 1 << i), 0x40]))
        assert d.pressed() == {name}
        d.gm(bytes([2, 0, 0, 0x40]))
        assert d.pressed() == set()
    for i, name in enumerate(g19.L_KEYS):
        d = g19.KeyDecoder()
        d.lcd(bytes([1 << i, 0x80]))
        assert d.pressed() == {name}
    d = g19.KeyDecoder()
    d.gm(bytes([2, 0, 0, 0x48]))
    assert d.pressed() == {"LIGHT"}


def test_g19_double_reports_do_not_stick():
    d = g19.KeyDecoder()
    d.gm(bytes([3, 0x3A, 0x3B, 0]))  # nur F-Tasten-Report: G1+G2
    assert d.pressed() == {"G1", "G2"}
    d.gm(bytes([2, 1, 0, 0x40]))  # ab jetzt zählt die Bitmaske
    assert d.pressed() == {"G1"}
    d.gm(bytes([2, 0, 0, 0x40]))
    assert d.pressed() == set()  # auch wenn der F-Report noch aussteht


def test_lcd_format_is_column_major_rgb565_le():
    from PIL import Image

    im = Image.new("RGB", (320, 240))
    im.putpixel((0, 0), (255, 0, 0))
    im.putpixel((0, 1), (0, 255, 0))
    im.putpixel((1, 0), (0, 0, 255))
    data = lcd.to_rgb565(im)
    assert len(data) == 153600 and data[:4].hex() == "00f8e007" and data[480:482].hex() == "1f00"


# -- Kleinteile -------------------------------------------------------------------------------
def test_effects_and_control_validation():
    e = {"effect": 0x0A, "color": "#102030", "period": 3000, "intensity": 50}
    assert effects.encode(e).hex() == "1020300bb80032000000"
    assert effects.decode(0x0A, effects.encode(e)) == e
    c = Control("x", "X", "", "range", lambda v: None, min=100, max=25600, step=50)
    assert c.set(1234) == 1250
    for bad in (99, "5", True, 99999):
        with pytest.raises(ValueError):
            c.set(bad)


def test_text_and_sequences():
    assert keys.type_text("Zü@", "de") == [("shift", "y"), ("leftbrace",), ("altgr", "q")]
    assert keys.type_text("^", "de") == [("grave",), ("space",)]
    with pytest.raises(ValueError):
        keys.type_text("☃", "de")
    with pytest.raises(ValueError):
        macros.validate({"type": "keys", "value": "strg+quark"})
    assert len({v[0] for v in keys.KEYS.values()}) == len(keys.KEYS)
    hid = [v[1] for v in keys.KEYS.values() if v[1]]
    assert len(set(hid)) == len(hid)


def test_key_table_matches_kernel_header():
    import re

    try:
        header = open("/usr/include/linux/input-event-codes.h").read()
    except OSError:
        pytest.skip("Kernel-Header fehlen")
    codes = {m[1].lower(): int(m[2]) for m in re.finditer(r"#define KEY_(\w+)\s+(\d+)\b", header)}
    renamed = {"ctrl": "leftctrl", "shift": "leftshift", "alt": "leftalt", "super": "leftmeta",
               "altgr": "rightalt", "rightsuper": "rightmeta", "menu": "compose"}  # fmt: skip
    for name, (code, _, _) in keys.KEYS.items():
        assert codes[renamed.get(name, name)] == code, name


def test_battery_curve():
    assert [millivolt_to_percent(v) for v in (4300, 3989, 3500, 3000)] == [100, 80, 0, 0]


def test_printed_letters_on_german_keyboards():
    assert macros.parse_sequence("strg+z", "de") == [("combo", [29, 21])]  # Z liegt, wo US ein Y hat
    assert macros.parse_sequence("strg+z", "us") == [("combo", [29, 44])]


def test_every_tool_can_be_sent():
    from geartux import tools

    for _shown, name, seq in tools.for_program(None):
        action = macros.validate(tools.action_of(name, seq))
        assert action["label"] == name and tools.describe_action(action) == name
        assert action["type"] == "command" or macros.parse_sequence(seq, "de")
    assert {seq for _s, _n, seq in tools.for_program("org.keepassxc.keepassxc")} >= {"$ keepassxc --lock", "ctrl+t"}
    assert not any("keepass2" in seq for _s, _n, seq in tools.for_program("org.keepassxc.keepassxc"))
    assert any("keepass2" in seq for _s, _n, seq in tools.for_program("keepass2"))
    assert tools.for_program("io.tangencylabs.solidcraft")[0] == ("Skizze: Linie", "Linie", "l")


def test_running_programs(tmp_path, monkeypatch):
    from geartux import focus

    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path))
    (tmp_path / "applications").mkdir()
    entry = "[Desktop Entry]\nName=SolidCraft\nName[ru]=X\nExec=solidcraft %f\nStartupWMClass=io.tangencylabs.solidcraft\n"
    (tmp_path / "applications/io.tangencylabs.solidcraft.desktop").write_text("# Kommentar\n" + entry)
    found = focus.running("gnome", [("io.tangencylabs.solidcraft", "", 0), ("Unbekannt", "", 0)])
    assert [(ids[0], name) for ids, name in found] == [
        ("io.tangencylabs.solidcraft", "SolidCraft"), ("unbekannt", "Unbekannt")]  # fmt: skip
    # ohne Fensterliste: über die Prozesse
    import subprocess

    exe = tmp_path / "solidcraft"
    exe.symlink_to("/bin/sleep")
    p = subprocess.Popen([str(exe), "20"])
    try:
        assert ("io.tangencylabs.solidcraft", "SolidCraft") in [(i[0], n) for i, n in focus.running("manual", [])]
    finally:
        p.kill()
        p.wait()


def test_service_respects_autostart(tmp_path, monkeypatch):
    from geartux import prefs

    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert prefs.service_may_start()
    prefs.save(dict(prefs.DEFAULTS, autostart=False))
    assert not prefs.service_may_start()
    prefs.want_service()
    assert prefs.service_may_start()
