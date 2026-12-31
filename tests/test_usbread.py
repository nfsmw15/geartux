"""Dauerhafte Leseanfragen gegen eine nachgebaute libusb, übersetzt mit deren echten Headern."""

import ctypes
import shutil
import subprocess
import types
from pathlib import Path

import pytest

from geartux import sim, usbread
from geartux.sim import wait_for


@pytest.fixture
def fake(tmp_path):
    if not shutil.which("gcc") or not Path("/usr/include/libusb-1.0/libusb.h").exists():
        pytest.skip("gcc oder libusb-Header fehlen")
    lib = tmp_path / "fakeusb.so"
    subprocess.run(["gcc", "-Wall", "-Werror", "-shared", "-fPIC", Path(__file__).with_name("fakeusb.c"), "-o", lib, "-lpthread"], check=True)
    return ctypes.CDLL(str(lib))


def test_quick_reports_arrive_complete_and_in_order(fake):
    r = usbread.Reader(fake._name, None, 1, 0x81, 2)
    assert fake.fake_waiting() == 3
    sent = [bytes([i & 0xFF, 0x80]) for i in range(500)]
    for data in sent:
        wait_for(lambda data=data: fake.fake_answer(0x81, data, 2, 0))
    assert [r.get(2)[1] for _ in sent] == sent
    assert fake.fake_waiting() == 3 and r.get(0.01) is None
    assert r.close() and fake.fake_waiting() == 0


def test_errors_and_unplugging(fake):
    r = usbread.Reader(fake._name, None, 1, 0x81, 2)
    fake.fake_answer(0x81, b"", 0, 1)
    assert r.get(2)[1] == 1 and fake.fake_waiting() == 2
    r.again()
    assert fake.fake_waiting() == 3
    fake.fake_refuse(1)
    fake.fake_answer(0x81, b"\1\x80", 2, 0)
    assert r.get(2)[1] == b"\1\x80" and r.get(2)[1] == usbread.NO_DEVICE
    assert r.close()
    with pytest.raises(OSError):
        usbread.Reader(fake._name, None, 1, 0x81, 2)


def test_keyboard_uses_it(rig, fake):
    rig.g19 = kb = sim.SimG19()
    kb._ctx.backend = types.SimpleNamespace(lib=types.SimpleNamespace(_name=fake._name), ctx=None)
    kb._ctx.handle = types.SimpleNamespace(handle=1)
    m = rig.start()
    rig.wait_device("G19")
    assert wait_for(lambda: m.g19.reading_always and fake.fake_waiting() == 6)  # gelistet wird sie schon kurz vor dem Start
    m.lcd_config({"pages": ["clock", "system", "timer"], "page": "clock"})
    for page in ("system", "timer", "clock"):
        for data in (b"\x10\x80", b"\0\x80"):
            wait_for(lambda data=data: fake.fake_answer(0x81, data, 2, 0))
        wait_for(lambda page=page: m.g19.display.page == page)
    fake.fake_answer(0x81, b"", 0, usbread.NO_DEVICE)
    rig.g19 = None
    wait_for(lambda: m.g19 is None)
    wait_for(lambda: fake.fake_waiting() == 0 and not kb.claimed)
