"""Mikrofonfilter und virtueller Raumklang. Beides rechnet der PC, deshalb geht es mit jedem Headset.

Mit PipeWire läuft je ein eigener kleiner Prozess, mit reinem PulseAudio werden Module geladen.
"""

from __future__ import annotations

import json
import logging
import math
import os
import platform
import random
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import hrir
from .i18n import tr
from .mic import parse_list

log = logging.getLogger(__name__)
MIC, SURROUND = "geartux_mic", "geartux_surround"
DEFAULTS: dict[str, Any] = {
    "mic": False, "mic_source": "", "mic_default": True, "mic_before": "", "noise": 70, "pauses": True, "level": True, "bass": True,
    "surround": False, "surround_sink": "", "surround_default": True, "surround_before": "",
}  # fmt: skip
FILTER = ("noise", "pauses", "level", "bass")
PLUGIN = Path(__file__).parent / f"voice-{platform.machine()}.so"


class Problem(Exception):
    """Text für die Oberfläche."""


def check_changes(changes: dict) -> dict:
    out = {}
    for k, v in changes.items():
        if k not in DEFAULTS or k.endswith("_before"):
            continue
        if type(v) is not type(DEFAULTS[k]) or k == "noise" and v not in range(101) or isinstance(v, str) and not all(c.isalnum() or c in "_.-+:" for c in v):
            raise ValueError(tr("Ungültige Einstellung: {}", k))
        out[k] = v
    return out


def controls(c: dict) -> dict[str, float]:
    return {"Noise": c["noise"] / 100, "Pauses": 0.85 if c["pauses"] else 0.0, "Level": float(c["level"]), "Bass": float(c["bass"])}


def _conf(description: str, nodes: list, links: list, inputs: list, outputs: list, capture: dict, playback: dict) -> str:
    """Einstellungsdatei für `pipewire -c`. Deren Format versteht auch gewöhnliches JSON."""
    module = {"name": "libpipewire-module-filter-chain", "args": {
        "node.description": description, "media.name": description,
        "filter.graph": {"nodes": nodes, "links": links, "inputs": inputs, "outputs": outputs},
        "capture.props": capture, "playback.props": playback}}  # fmt: skip
    rt = {"name": "libpipewire-module-rt", "args": {"nice.level": -11}, "flags": ["ifexists", "nofail"]}
    return json.dumps({
        "context.properties": {"log.level": 1},
        "context.spa-libs": {"audio.convert.*": "audioconvert/libspa-audioconvert", "support.*": "support/libspa-support"},
        "context.modules": [rt, *({"name": f"libpipewire-module-{n}"} for n in ("protocol-native", "client-node", "adapter")), module],
    }, indent=1)  # fmt: skip


def mic_conf(c: dict, source: str, plugin: Path) -> str:
    node = {"type": "ladspa", "name": "voice", "plugin": str(plugin), "label": "geartux_voice", "control": controls(c)}
    return _conf("GearTux Mikrofon", [node], [], ["voice:Input"], ["voice:Output"],
                 {"node.name": f"{MIC}_in", "node.passive": True, "audio.rate": 48000, "audio.position": ["MONO"], "target.object": source},
                 {"node.name": MIC, "media.class": "Audio/Source", "audio.rate": 48000, "audio.position": ["MONO"]})  # fmt: skip


def surround_conf(sink: str, folder: Path) -> str:
    nodes: list[dict] = []
    links = []
    for i, name in enumerate(hrir.SPEAKERS):
        nodes.append({"type": "builtin", "name": name, "label": "copy"})
        for ear, side in enumerate("LR"):
            nodes.append({"type": "builtin", "name": f"{name}_{side}", "label": "convolver",
                          "config": {"filename": str(folder / "hrir.wav"), "channel": 2 * i + ear}})  # fmt: skip
            links += [{"output": f"{name}:Out", "input": f"{name}_{side}:In"}, {"output": f"{name}_{side}:Out", "input": f"mix{side}:In {i + 1}"}]
    nodes += [{"type": "builtin", "name": f"mix{side}", "label": "mixer"} for side in "LR"]
    return _conf("GearTux Raumklang", nodes, links, [f"{n}:In" for n in hrir.SPEAKERS], ["mixL:Out", "mixR:Out"],
                 {"node.name": SURROUND, "media.class": "Audio/Sink", "audio.rate": 48000, "audio.channels": 8, "audio.position": list(hrir.SPEAKERS)},
                 {"node.name": f"{SURROUND}_out", "node.passive": True, "audio.rate": 48000, "audio.channels": 2, "audio.position": ["FL", "FR"],
                  "target.object": sink})  # fmt: skip


def write_responses(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    t = hrir.table()
    hrir.write(folder / "hrir.wav", [ear for pair in t.values() for ear in pair])
    hrir.write(folder / "hrir-left.wav", [pair[0] for pair in t.values()], 0x63F)  # PulseAudio spiegelt das andere Ohr


def pactl(*args: str) -> str:
    try:
        r = subprocess.run(["pactl", *args], capture_output=True, timeout=8, env={**os.environ, "LC_ALL": "C"}, check=False)
    except FileNotFoundError:
        raise Problem(tr("Es fehlt das Paket „pulseaudio-utils“")) from None
    except subprocess.TimeoutExpired:
        raise Problem(tr("Das Tonsystem antwortet nicht")) from None
    if r.returncode:
        raise Problem(r.stderr.decode(errors="replace").strip() or tr("Das Tonsystem antwortet nicht"))
    return r.stdout.decode(errors="replace")


def info() -> dict[str, str]:
    return {k.strip(): v.strip() for k, _, v in (line.partition(":") for line in pactl("info").splitlines())}


def devices(what: str) -> list[dict[str, str]]:
    """Echte Mikrofone oder Ausgänge, ohne Mithörkanäle und ohne die eigenen."""
    return [{"name": e["Name"], "label": e.get("Description") or e["Name"]} for e in parse_list(pactl("list", what))
            if "Name" in e and not e["Name"].endswith(".monitor") and not e["Name"].startswith("geartux_")]  # fmt: skip


class Sound:
    """Hält beides am Laufen. `store` speichert Änderungen, die von hier kommen."""

    def __init__(self, values: dict, store: Callable[[dict], None], folder: Path, plugin: Path = PLUGIN):
        self.c = {**DEFAULTS, **{k: v for k, v in values.items() if k in DEFAULTS}}
        self._store, self.folder, self.plugin = store, folder, plugin
        self.errors: dict[str, str] = {}
        self._running: dict[str, tuple[Any, tuple]] = {}  # Teil -> Prozess oder Modulnummern, womit gestartet
        self._lock, self._wake, self._stop = threading.Lock(), threading.Event(), False
        self._cleaned = False
        self._thread = threading.Thread(target=self._run, name="sound", daemon=True)

    def start(self) -> None:
        self._clean()
        self._thread.start()

    def close(self) -> None:
        self._stop = True
        self._wake.set()
        if self._thread.is_alive():
            self._thread.join(10)

    def change(self, changes: dict) -> None:
        self.c.update(check_changes(changes))
        self._store(self.c)
        self.apply()

    def apply(self) -> None:
        """Sofort anwenden, Fehler stehen danach in `errors`."""
        with self._lock:
            for part in ("mic", "surround"):
                try:
                    self._apply(part)
                    self.errors.pop(part, None)
                except Problem as e:
                    if self.errors.get(part) != str(e):
                        log.info("%s: %s", part, e)
                    self.errors[part] = str(e)

    def _clean(self, proc: Path = Path("/proc")) -> None:
        """Prozesse beenden, die ein abgestürzter Dienst zurückgelassen hat."""
        own = {f"pipewire\0-c\0{self.folder / part}.conf\0".encode() for part in ("mic", "surround")}
        for p in proc.glob("[0-9]*/cmdline"):
            try:
                if p.read_bytes() in own:
                    os.kill(int(p.parent.name), signal.SIGTERM)
            except OSError:
                continue

    def _run(self) -> None:
        while not self._stop:
            if self.c["mic"] or self.c["surround"]:
                self.apply()  # auch: Tonsystem neu gestartet, Headset wieder da
            self._wake.wait(4)
            self._wake.clear()
        with self._lock:
            for part in list(self._running):
                self._end(part)

    # -- Ein Teil ----------------------------------------------------------------------------
    def _apply(self, part: str) -> None:
        what, name = ("sources", MIC) if part == "mic" else ("sinks", SURROUND)
        kind = "source" if part == "mic" else "sink"
        if not self.c[part]:
            if part in self._running:
                if info().get(f"Default {kind.capitalize()}") == name and self.c[f"{part}_before"]:
                    pactl(f"set-default-{kind}", self.c[f"{part}_before"])
                self._end(part)
            return
        i = info()
        target, now = self._target(part, i), i.get(f"Default {kind.capitalize()}", "")
        pipewire = "PipeWire" in i.get("Server Name", "") and bool(shutil.which("pipewire"))
        settings = tuple(self.c[k] for k in FILTER) if part == "mic" else ()
        handle, used = self._running.get(part, (None, ()))
        if used == (pipewire, i.get("Cookie"), target, settings) and self._alive(handle):
            return
        if used[:3] == (pipewire, i.get("Cookie"), target) and pipewire and self._alive(handle) and self._tune():
            self._running[part] = (handle, (*used[:3], settings))
            return
        first = part not in self._running
        self._end(part)
        if part == "mic" and not self.plugin.exists():
            raise Problem(tr("Den Mikrofonfilter gibt es für diesen Prozessor nicht im Paket"))
        self.folder.mkdir(parents=True, exist_ok=True)
        if part == "surround":
            write_responses(self.folder)
        handle = self._pipewire(part, target) if pipewire else self._pulse(part, target)
        self._running[part] = (handle, (pipewire, i.get("Cookie"), target, settings))
        self._wait_for(part, what, name)
        if self.c[f"{part}_default"] and (first or now == name):
            if now and now != name and now != self.c[f"{part}_before"]:
                self.c[f"{part}_before"] = now
                self._store(self.c)
            pactl(f"set-default-{kind}", name)

    def _target(self, part: str, i: dict[str, str]) -> str:
        """Das echte Gerät: das gewählte, sonst der Standard, sonst das vorige oder irgendeines."""
        what, setting, default = ("sources", "mic_source", "Default Source") if part == "mic" else ("sinks", "surround_sink", "Default Sink")
        real = [d["name"] for d in devices(what)]
        target = next((n for n in (self.c[setting], i.get(default), self.c[f"{part}_before"]) if n in real), real[0] if real else "")
        if not target:
            raise Problem(tr("Kein Mikrofon gefunden") if part == "mic" else tr("Kein Ausgang gefunden"))
        return target

    def _wait_for(self, part: str, what: str, name: str) -> None:
        end = time.monotonic() + 5
        while time.monotonic() < end:
            if any(line.split("\t")[1:2] == [name] for line in pactl("list", "short", what).splitlines()):
                return
            if not self._alive(self._running[part][0]):
                break
            time.sleep(0.1)
        self._end(part)
        raise Problem(tr("Das Tonsystem hat den Filter nicht angenommen"))

    @staticmethod
    def _alive(handle: Any) -> bool:
        if isinstance(handle, subprocess.Popen):
            return handle.poll() is None
        if not handle:
            return False
        loaded = {line.split("\t")[0] for line in pactl("list", "short", "modules").splitlines()}
        return set(handle) <= loaded

    def _end(self, part: str) -> None:
        handle, _ = self._running.pop(part, (None, ()))
        if isinstance(handle, subprocess.Popen):
            handle.terminate()
            try:
                handle.wait(3)
            except subprocess.TimeoutExpired:
                handle.kill()
                handle.wait()
        for number in reversed(handle if isinstance(handle, list) else []):
            try:
                pactl("unload-module", number)
            except Problem as e:
                log.debug("Modul %s: %s", number, e)

    # -- PipeWire ----------------------------------------------------------------------------
    def _pipewire(self, part: str, target: str) -> subprocess.Popen[bytes]:
        path = self.folder / f"{part}.conf"
        path.write_text(mic_conf(self.c, target, self.plugin) if part == "mic" else surround_conf(target, self.folder), encoding="utf-8")
        return subprocess.Popen(["pipewire", "-c", str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _tune(self) -> bool:
        """Regler im laufenden Betrieb verstellen, ohne dass die Aufnahme abreißt."""
        params = " ".join(f'"voice:{k}" {v}' for k, v in controls(self.c).items())
        try:
            nodes = json.loads(subprocess.run(["pw-dump"], capture_output=True, timeout=5, check=True).stdout)
            number = next(n["id"] for n in nodes if ((n.get("info") or {}).get("props") or {}).get("node.name") == f"{MIC}_in")
            r = subprocess.run(["pw-cli", "set-param", str(number), "Props", f"{{ params = [ {params} ] }}"], capture_output=True, timeout=5, check=False)
        except (OSError, subprocess.SubprocessError, ValueError, StopIteration, AttributeError):
            return False
        return r.returncode == 0 and b"rror" not in r.stderr

    # -- PulseAudio --------------------------------------------------------------------------
    def _pulse(self, part: str, target: str) -> list[str]:
        if not self._cleaned:  # Reste eines abgestürzten Dienstes
            self._cleaned = True
            for line in reversed(pactl("list", "short", "modules").splitlines()):
                if "geartux_" in line:
                    pactl("unload-module", line.split("\t")[0])
        if part == "mic":
            values = ",".join(str(v) for v in controls(self.c).values())
            steps = [
                ("module-null-sink", f"sink_name={MIC}_raw", "rate=48000", "channels=1", "sink_properties=device.description=GearTux-Zwischenschritt"),
                ("module-ladspa-sink", f"sink_name={MIC}_in", f"sink_master={MIC}_raw", f"plugin={self.plugin}", "label=geartux_voice", f"control={values}",
                 "rate=48000", "channels=1", "sink_properties=device.description=GearTux-Filter"),
                ("module-loopback", f"source={target}", f"sink={MIC}_in", "channels=1", "latency_msec=20", "source_dont_move=true", "sink_dont_move=true"),
                ("module-remap-source", f"source_name={MIC}", f"master={MIC}_raw.monitor", "source_properties=device.description=GearTux-Mikrofon"),
            ]  # fmt: skip
        else:
            steps = [("module-virtual-surround-sink", f"sink_name={SURROUND}", f"sink_master={target}", f"hrir={self.folder / 'hrir-left.wav'}",
                      "sink_properties=device.description=GearTux-Raumklang")]  # fmt: skip
        loaded: list[str] = []
        try:
            for step in steps:
                loaded.append(pactl("load-module", *step).strip())
        except Problem:
            for number in reversed(loaded):
                pactl("unload-module", number)
            raise
        return loaded

    # -- Oberfläche --------------------------------------------------------------------------
    def state(self) -> dict:
        try:
            sources, sinks = devices("sources"), devices("sinks")
        except Problem as e:
            return {**self.c, "sources": [], "sinks": [], "errors": {"mic": str(e), "surround": str(e)}}
        return {**self.c, "sources": sources, "sinks": sinks, "errors": dict(self.errors)}

    def test(self, part: str, say: Callable[[str, bool], None]) -> None:
        """mic: fünf Sekunden aufnehmen und abspielen, ist der Filter an, erst ohne und dann mit ihm. surround: ein Rauschen reihum aus jeder Richtung."""
        if part == "surround" and part not in self._running:
            raise ValueError(tr("Erst einschalten, dann testen"))

        def run() -> None:
            try:
                self._test_mic(say) if part == "mic" else self._test_surround(say)
                say(tr("Fertig."), True)
            except (Problem, OSError, subprocess.SubprocessError) as e:
                log.info("Test: %s", e)
                say(tr("Der Test hat nicht geklappt."), True)

        threading.Thread(target=run, daemon=True).start()

    def _test_mic(self, say: Callable[[str, bool], None]) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        takes = [(self._target("mic", info()), self.folder / "test-ohne.wav", tr("Ohne Filter"))]
        if "mic" in self._running:
            takes.append((MIC, self.folder / "test-mit.wav", tr("Mit Filter, so hören dich die anderen")))
        recorders: list[subprocess.Popen[bytes]] = []
        try:
            for source, path, _ in takes:
                recorders.append(subprocess.Popen(["parecord", "-d", source, "--file-format=wav", "--channels=1", "--latency-msec=30", str(path)]))
            for left in range(5, 0, -1):
                say(tr("Sprich jetzt … noch {} s", left), False)
                time.sleep(1)
            for p in recorders:
                p.terminate()
                p.wait(5)
            for _, path, text in takes:
                say(text, False)
                subprocess.run(["paplay", str(path)], timeout=15, check=True)
                time.sleep(0.5)
        finally:
            for p in recorders:
                if p.poll() is None:
                    p.kill()
                    p.wait()
            for _, path, _text in takes:
                path.unlink(missing_ok=True)  # Aufnahmen bleiben nicht liegen

    def _test_surround(self, say: Callable[[str, bool], None]) -> None:
        path, names = self.folder / "rundum.wav", list(hrir.SPEAKERS)
        rng, step = random.Random(1), hrir.RATE * 7 // 10
        burst, y = [], 0.0
        for i in range(step):
            y += 0.35 * (rng.uniform(-1, 1) - y)
            burst.append(0.5 * y * math.sin(math.pi * i / step) * (1 if i // 4800 % 2 == 0 else 0.15))
        order = {"FC": tr("vorn"), "FR": tr("vorn rechts"), "SR": tr("rechts"), "RR": tr("hinten rechts"), "RL": tr("hinten links"), "SL": tr("links"),
                 "FL": tr("vorn links")}  # fmt: skip
        try:
            for name, text in order.items():
                hrir.write(path, [burst if n == name else [0.0] * step for n in names], 0x63F)
                say(text, False)
                subprocess.run(["paplay", "-d", SURROUND, str(path)], timeout=10, check=True)
        finally:
            path.unlink(missing_ok=True)


class Demo(Sound):
    """Für Demo und Tests der Oberfläche: rührt den Ton des Rechners nicht an."""

    def apply(self) -> None:
        self._running = {p: (True, ()) for p in ("mic", "surround") if self.c[p]}

    def close(self) -> None: ...

    def start(self) -> None: ...

    def state(self) -> dict:
        return {**self.c, "sources": [{"name": "sim.mic", "label": "PRO X Wireless Gaming Headset Mono"}],
                "sinks": [{"name": "sim.out", "label": "PRO X Wireless Gaming Headset Analog Stereo"}], "errors": {}}  # fmt: skip

    def _test_mic(self, say: Callable[[str, bool], None]) -> None: ...

    def _test_surround(self, say: Callable[[str, bool], None]) -> None: ...
