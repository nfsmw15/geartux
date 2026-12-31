"""Mithören und Stumm-Anzeige des PRO X Wireless."""

import os
import stat
import time

from geartux import mic, sim
from geartux.sim import wait_for

PRESS, WHEEL = bytes([1, 0, 0, 0, 0]), bytes([1, 1, 0, 0, 0])


def test_tracker_counts_presses():
    t = mic.MuteTracker()
    t.report(0, PRESS)
    assert not t.tick(2) and t.muted is None  # Umschalten eines unbekannten Zustands
    t.audio(3)
    t.tick(3)
    assert t.muted is False
    assert t.report(10, PRESS) and not t.report(10.05, PRESS)  # zwei Reports, ein Druck
    assert not t.tick(10.5) and t.muted is False
    t.audio(10.2)  # noch von vor dem Druck unterwegs
    assert t.tick(11) and t.muted is True
    t.audio(12)
    t.tick(12)
    assert t.muted is False  # Ton beweist: eingeschaltet


def test_tracker_ignores_other_causes():
    t = mic.MuteTracker()
    t.audio(0)
    t.tick(0)
    t.quiet(5, mic.AFTER_WRITE)
    t.report(5.1, PRESS)
    t.report(10, WHEEL)
    t.report(10.1, PRESS)
    t.stream(20)
    t.report(20.4, PRESS)
    assert not t.tick(22)
    t.report(30, PRESS)
    t.stream(30.6)
    assert not t.tick(40) and t.muted is False
    t.report(50, PRESS)
    assert t.tick(51) and t.muted is True


def test_headset_mute_and_power(rig, monkeypatch):
    monkeypatch.setattr(mic, "APPLY", 0.1)
    monkeypatch.setattr(mic, "AFTER_POWER", 0.1)
    headset = sim.SimHeadset()
    t = sim.SimTransport({0xFF: headset})
    rig.plug(0x0ABA, t)
    rig.g19 = sim.SimG19()
    m = rig.start()
    dev = rig.wait_device("PRO X")
    rig.wait_device("G19")

    def muted():
        return m.device(dev)["mic"]["muted"]

    audio = rig.mic_audio[0]
    wait_for(lambda: audio.on and muted() is False)
    m.set_control(dev, "sidetone", 60)
    t.out.put(PRESS)  # Quittung des Schreibzugriffs
    time.sleep(0.6)
    assert muted() is False
    t.out.put(PRESS)
    wait_for(muted)
    e = [e for e in rig.events if e["event"] == "mic_state"][-1]
    assert e["show"] and e["muted"]

    t.event(0xFF, 0x1F20, bytes(3))  # Headset ausgeschaltet
    wait_for(lambda: not m.device(dev)["online"] and not audio.on)
    headset.sidetone = 0
    t.event(0xFF, 0x1F20, bytes([0x0F, 0x95, 1]))
    wait_for(lambda: m.device(dev)["online"] and audio.on, 3)
    assert headset.sidetone == 60 and muted()  # Pegel wieder gesetzt, das Headset bleibt stumm
    assert len(rig.mic_audio) == 1

    m.set_tester("t", True)
    t.out.put(bytes([1, 2, 0, 0, 0]))
    t.out.put(WHEEL)
    wait_for(lambda: [e["up"] for e in rig.events if e["event"] == "wheel"] == [False, True])

    m.set_control(dev, "mic_open", False)
    assert not audio.on


FAKE = """#!/bin/sh
cd "$(dirname "$0")"
case "$(basename "$0") $*" in
  "pactl subscribe") while [ ! -e stop ]; do [ -e event ] && rm event && echo "Event 'change' on card #1"; sleep 0.05; done;;
  "pactl list cards") printf 'Card #1\\n\\tName: alsa_card.usb-Logitech_PRO_X-00\\n\\tProperties:\\n\\t\\tdevice.vendor.id = "046d"\\n\\t\\tdevice.product.id = "0aba"\\n';;
  "pactl list sources") cat sources;;
  "pactl list sinks") cat sinks 2>/dev/null || true;;
  parec*) echo "$*" >> calls; head -c 3200 /dev/zero; while [ ! -e speak ]; do sleep 0.05; done; echo laut; exec sleep 100;;
esac
"""


def source(name, mute="no"):
    return f"Source #5\n\tState: RUNNING\n\tName: {name}\n\tMute: {mute}\n"


def test_pulseaudio(tmp_path, monkeypatch):
    monkeypatch.setattr(mic, "AFTER_POWER", 0.1)
    for name in ("pactl", "parec"):
        (tmp_path / name).write_text(FAKE)
        (tmp_path / name).chmod(stat.S_IRWXU)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    other, own = "alsa_input.pci-0000.analog", "alsa_input.usb-Logitech_PRO_X-00.mono-fallback"
    (tmp_path / "sources").write_text(source(other) + source("alsa_output.usb-Logitech_PRO_X-00.stereo.monitor"))
    m = mic.Mic(0x0ABA, lambda _p: None)
    try:
        assert m.state()["muted"] is None and m.problem == ""
        m.set_online(True)
        wait_for(lambda: "Profil mit Mikrofon" in m.problem)
        assert not (tmp_path / "calls").exists()  # nie ein fremdes Mikrofon öffnen
        (tmp_path / "sources").write_text(source(other) + source(own))
        (tmp_path / "event").touch()
        wait_for(lambda: (tmp_path / "calls").exists())
        assert f"--device={own}" in (tmp_path / "calls").read_text() and m.problem == ""
        assert (tmp_path / "calls").read_text().isascii()
        assert m.state()["muted"] is None  # Stille beweist nichts
        (tmp_path / "speak").touch()
        wait_for(lambda: m.state()["muted"] is False)
        for volume in ("50%", "55%"):  # Lautstärke am Rechner verstellt: gleicher Report wie ein Druck auf die Stummtaste
            m.report(PRESS)
            (tmp_path / "sinks.neu").write_text(source("alsa_output.usb-Logitech_PRO_X-00.stereo") + f"\tVolume: front-left: {volume}\n")
            (tmp_path / "sinks.neu").rename(tmp_path / "sinks")
            (tmp_path / "event").touch()
            time.sleep(1.3)
            assert m.state()["muted"] is False
        m.report(PRESS)
        wait_for(lambda: m.state()["muted"])
        (tmp_path / "sources").write_text(source(own, "yes"))
        (tmp_path / "event").touch()
        wait_for(lambda: m.state() == {"muted": True, "system": True})
        m.set_online(False)
        wait_for(lambda: m._audio._rec is None and m._audio._events is None)
        assert (tmp_path / "calls").read_text().count("\n") == 1
    finally:
        m.close()


def test_missing_tools(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    m = mic.Mic(0x0ABA, lambda _p: None)
    m.set_online(True)
    wait_for(lambda: "pulseaudio-utils" in m.problem)
    m.set_enabled(False)
    wait_for(lambda: m.problem == "")
    m.close()
