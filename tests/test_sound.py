"""Mikrofonfilter, Raumklang und ihre Steuerung."""

import array
import ctypes as c
import json
import math
import os
import random
import shutil
import subprocess
from pathlib import Path

import pytest
from PyQt6.QtTest import QTest
from test_gui import until, win  # noqa: F401

from geartux import hrir, sound

RATE = 48000


@pytest.fixture(scope="session")
def plugin(tmp_path_factory):
    if not shutil.which("cc"):
        pytest.skip("kein C-Compiler")
    out = tmp_path_factory.mktemp("plugin")
    subprocess.run(["sh", str(Path(__file__).parent.parent / "sound-plugin/build.sh"), str(out)], check=True)
    return next(out.glob("*.so"))


class Descriptor(c.Structure):
    _fields_ = [("id", c.c_ulong), ("label", c.c_char_p), ("properties", c.c_int), ("name", c.c_char_p), ("maker", c.c_char_p),
                ("copyright", c.c_char_p), ("ports", c.c_ulong), ("kinds", c.c_void_p), ("names", c.c_void_p), ("hints", c.c_void_p), ("data", c.c_void_p),
                ("instantiate", c.CFUNCTYPE(c.c_void_p, c.c_void_p, c.c_ulong)), ("connect", c.CFUNCTYPE(None, c.c_void_p, c.c_ulong, c.c_void_p)),
                ("activate", c.CFUNCTYPE(None, c.c_void_p)), ("run", c.CFUNCTYPE(None, c.c_void_p, c.c_ulong)), ("run_adding", c.c_void_p),
                ("gain", c.c_void_p), ("deactivate", c.c_void_p), ("cleanup", c.CFUNCTYPE(None, c.c_void_p))]  # fmt: skip


def process(path, samples, noise=0.0, pauses=0.0, level=0.0, bass=0.0, block=480):
    lib = c.CDLL(str(path))
    lib.ladspa_descriptor.restype = c.POINTER(Descriptor)
    d = lib.ladspa_descriptor(0).contents
    assert d.label == b"geartux_voice" and not lib.ladspa_descriptor(1)
    h = d.instantiate(c.addressof(d), RATE)
    data, out = array.array("f", samples), array.array("f", bytes(4 * len(samples)))
    values = [c.c_float(v) for v in (noise, pauses, level, bass, 0)]
    for i, v in enumerate(values):
        d.connect(h, 2 + i, c.addressof(v))
    d.activate(h)
    for i in range(0, len(data) - block + 1, block):
        d.connect(h, 0, data.buffer_info()[0] + 4 * i)
        d.connect(h, 1, out.buffer_info()[0] + 4 * i)
        d.run(h, block)
    d.cleanup(h)
    return out, int(values[4].value)


def db(x):
    return 10 * math.log10(sum(v * v for v in x) / len(x) + 1e-12)


def test_filter(plugin):
    rng = random.Random(3)
    tone = [0.2 * math.sin(2 * math.pi * 440 * i / RATE) for i in range(RATE)]
    out, late = process(plugin, tone)
    assert late == 1024
    assert db([a - b for a, b in zip(out[RATE // 2 + late :], tone[RATE // 2 :], strict=False)]) < -80  # alles aus: unverändert
    hiss = [rng.gauss(0, 0.02) for _ in range(4 * RATE)]
    out, _ = process(plugin, hiss, noise=0.7, pauses=0.85, level=1, bass=1)
    assert db(out[-RATE // 2 :]) < db(hiss) - 15
    # Stimme mit Obertönen kommt trotz aller Regler durch, zu laute wird begrenzt
    voice = [sum(math.sin(2 * math.pi * 130 * k * i / RATE) / k for k in range(1, 12)) for i in range(2 * RATE)]
    out, _ = process(plugin, voice, noise=0.7, pauses=0.85, level=1, bass=1)
    assert max(map(abs, out)) <= 0.9 and db(out[-RATE // 2 :]) > -26
    out, _ = process(plugin, [math.nan, math.inf, *tone[:9598]], 1, 1, 1, 1)
    assert all(map(math.isfinite, out))


def test_directions(tmp_path):
    t = hrir.table()

    def energy(x):
        return sum(v * v for v in x)

    for near, far in (("SL", "SR"), ("FL", "FR"), ("RL", "RR")):
        assert energy(t[near][0]) > 1.5 * energy(t[near][1])
        assert t[near][0] == pytest.approx(t[far][1])  # links und rechts gespiegelt
    first = [next(i for i, v in enumerate(ear) if abs(v) > 0.3 * max(map(abs, ear))) for ear in t["SL"]]
    assert 20 < first[1] - first[0] < 40  # gut eine halbe Millisekunde um den Kopf
    sound.write_responses(tmp_path)
    assert (tmp_path / "hrir.wav").stat().st_size == 68 + 16 * 2048 * 4


@pytest.fixture
def system(tmp_path, monkeypatch):
    """Nachgebautes Tonsystem: pactl und pipewire als Skripte, der Zustand liegt in Dateien."""
    root = tmp_path / "system"
    (root / "bin").mkdir(parents=True)
    pactl = f'''#!/bin/sh
cd {root}; echo "$*" >> log
def() {{ cat default-$1; }}
case "$*" in
info) echo "Server Name: $(cat server)"; echo "Cookie: 1"; echo "Default Source: $(def source)"; echo "Default Sink: $(def sink)";;
"list short modules") cat modules 2>/dev/null; exit 0;;
"list short sources") cat sources extra 2>/dev/null | sed 's/^/1\\t/;s/$/\\tx/';;
"list short sinks") cat sinks extra 2>/dev/null | sed 's/^/1\\t/;s/$/\\tx/';;
"list sources") while read n; do printf 'Source #1\\n\\tName: %s\\n\\tDescription: Mein %s\\n\\n' $n $n; done < sources;;
"list sinks") while read n; do printf 'Sink #1\\n\\tName: %s\\n\\tDescription: Mein %s\\n\\n' $n $n; done < sinks;;
set-default-*) echo $2 > default-${{1#set-default-}};;
load-module*) [ -e refuse ] && [ "$2" = "$(cat refuse)" ] && {{ echo "Failure: Module initialization failed" >&2; exit 1; }}
  n=$(($(cat number 2>/dev/null || echo 10)+1)); echo $n > number; printf '%s\\t%s\\n' $n "$*" >> modules; echo $n
  case "$*" in *source_name=geartux_mic*) echo geartux_mic >> extra;; *sink_name=geartux_surround*) echo geartux_surround >> extra;; esac;;
unload-module*) grep -v "^$2	" modules > m2; mv m2 modules;;
esac
'''
    pipewire = f'''#!/bin/sh
grep -o '"node.name": "geartux_[a-z]*"' $2 | sed 's/.*: "//;s/"//' >> {root}/extra; echo $$ >> {root}/started; exec sleep 60
'''
    for name, text in (("pactl", pactl), ("pipewire", pipewire), ("pw-dump", "#!/bin/sh\necho '[]'\n")):
        (root / "bin" / name).write_text(text)
        (root / "bin" / name).chmod(0o755)
    for name, text in (("server", "PulseAudio (on PipeWire 1.0.5)"), ("sources", "headset\nkamera"), ("sinks", "headset"), ("default-source", "kamera"),
                       ("default-sink", "headset")):  # fmt: skip
        (root / name).write_text(text + "\n")
    monkeypatch.setenv("PATH", f"{root / 'bin'}:{os.environ['PATH']}")
    return root


@pytest.fixture
def audio(system, tmp_path):
    so = tmp_path / "voice.so"
    so.touch()
    saved = {}
    s = sound.Sound({}, saved.update, tmp_path / "out", so)
    s.saved = saved
    s.start()
    yield s
    s.close()


def test_pipewire_way(system, audio):
    audio.change({"mic": True, "mic_source": "headset"})
    assert audio.errors == {}
    conf = json.loads((audio.folder / "mic.conf").read_text())
    args = conf["context.modules"][-1]["args"]
    assert args["capture.props"]["target.object"] == "headset"
    assert args["filter.graph"]["nodes"][0]["control"]["Noise"] == 0.7
    assert (system / "default-source").read_text() == "geartux_mic\n" and audio.saved["mic_before"] == "kamera"
    process = audio._running["mic"][0]
    audio.apply()
    assert audio._running["mic"][0] is process  # läuft weiter
    audio.change({"surround": True})
    assert "geartux_surround" in (system / "default-sink").read_text()
    audio.change({"mic": False})
    assert (system / "default-source").read_text() == "kamera\n" and process.poll() is not None
    for bad in ({"noise": 101}, {"mic": 1}, {"mic_source": "x\ny"}, {"mic_source": 'x" }'}):
        with pytest.raises(ValueError):
            audio.change(bad)


def test_microphone_missing_and_back(system, audio):
    (system / "sources").write_text("")
    audio.change({"mic": True})
    assert audio.errors == {"mic": "Kein Mikrofon gefunden"}
    (system / "sources").write_text("headset\n")
    until(lambda: "mic" in audio._running, 9000)
    until(lambda: not audio.errors)


def test_crashed_service_left_a_process(tmp_path, monkeypatch):
    s, killed = sound.Sound({}, print, tmp_path / "out"), []
    for number, conf in (("41", s.folder / "mic.conf"), ("42", "/usr/share/pipewire/pipewire.conf"), ("43", tmp_path / "mic.conf")):
        (tmp_path / "proc" / number).mkdir(parents=True)
        (tmp_path / "proc" / number / "cmdline").write_text(f"pipewire\0-c\0{conf}\0")
    monkeypatch.setattr(sound.os, "kill", lambda pid, _s: killed.append(pid))
    s._clean(tmp_path / "proc")
    assert killed == [41]  # nur der eigene


def test_pulseaudio_way(system, audio):
    (system / "server").write_text("pulseaudio\n")
    (system / "modules").write_text("3\tmodule-null-sink\tsink_name=geartux_mic_raw\n4\tmodule-x\tfremd\n")
    audio.change({"mic": True, "surround": True})
    assert audio.errors == {}
    modules = (system / "modules").read_text()
    assert "4\tmodule-x" in modules and "\n3\t" not in "\n" + modules  # Reste weg, Fremdes bleibt
    assert [m for m in ("null-sink", "ladspa-sink", "loopback", "remap-source", "virtual-surround-sink") if f"module-{m}" not in modules] == []
    audio.change({"mic": False, "surround": False})
    assert (system / "modules").read_text() == "4\tmodule-x\tfremd\n"
    (system / "refuse").write_text("module-loopback\n")
    audio.change({"mic": True})
    assert "Failure" in audio.errors["mic"]
    assert (system / "modules").read_text() == "4\tmodule-x\tfremd\n"  # nichts Halbes zurücklassen


def test_sound_page(win):  # noqa: F811
    win.sound_button.click()
    page = win.sound_page
    until(lambda: page.values)
    assert win.stack.currentWidget() is page and page.tests["mic"].isEnabled() and not page.tests["surround"].isEnabled()
    page.checks["mic"].click()
    until(lambda: page.tests["mic"].isEnabled())
    page.noise.setValue(35)
    until(lambda: page.values["noise"] == 35)
    combo = page.combos["mic_source"]
    combo.setCurrentIndex(1)
    until(lambda: page.values["mic_source"] == "sim.mic")
    page.tests["mic"].click()
    until(lambda: page.status["mic"].text() == "Fertig.")
    until(lambda: page.tests["mic"].isEnabled())
    if out := os.environ.get("GEARTUX_SHOT"):
        win.resize(1080, 960)
        QTest.qWait(300)
        win.grab().save(out)
