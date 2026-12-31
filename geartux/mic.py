"""Mikrofon des PRO X Wireless: Mithören und Anzeige der Stummschaltung.

Das Headset mischt die eigene Stimme nur ein, solange der Rechner sein Mikrofon abhört, deshalb wird es hier offen
gehalten. Ob es stumm ist, meldet es nicht. Beobachten lässt sich nur:

- Jeder Druck auf die Stummtaste schickt ein oder zwei leere Reports `01 00 00 00 00`, ohne den neuen Zustand.
- Ein stummes Mikrofon liefert reine Nullen. Ein eingeschaltetes in ruhiger Umgebung aber auch, also beweist Ton
  "eingeschaltet", Stille beweist nichts.

Der gleiche leere Report kommt auch nach Schreibzugriffen, wenn der Rechner die Lautstärke ändert, am Rad, beim Ein-/Ausschalten und wenn ein
Audiostrom beginnt oder endet. Diese Fälle werden ausgefiltert. Die Beobachtungen stammen aus dem Projekt
Glinux-Hub-GProX (GPL-3.0).
"""

from __future__ import annotations

import logging
import os
import re
import select
import subprocess
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

from .i18n import tr

log = logging.getLogger(__name__)

PIDS = {0x0ABA}  # nur hier ist das Verhalten belegt
BURST = 0.12  # Reports in diesem Abstand sind ein Tastendruck
APPLY = 1.0  # so lange warten, ob der Report doch zu einem Audiostrom gehört
NEAR_STREAM = 1.0
AFTER_WRITE = 0.5
AFTER_POWER = 2.0
AFTER_WHEEL = 1.0  # danach stellt der Desktop noch die Lautstärke um
AUDIO_MARGIN = 0.5  # Ton kurz nach dem Tastendruck kann noch von davor stammen


class MuteTracker:
    """Leitet aus Reports und Ton ab, ob das Mikrofon stumm ist. Alle Zeiten kommen von außen."""

    def __init__(self) -> None:
        self.muted: bool | None = None
        self._pending: list[float] = []
        self._last_report = self._ignore_until = self._stream = self._audio = self._changed = float("-inf")

    def quiet(self, now: float, seconds: float) -> None:
        self._ignore_until = max(self._ignore_until, now + seconds)

    def report(self, now: float, data: bytes) -> bool:
        """True, wenn das ein Tastendruck sein könnte. Dann ist nach APPLY Sekunden tick() fällig."""
        if len(data) < 5 or data[0] != 1:
            return False
        if any(data[1:5]):  # Lautstärkerad
            self.quiet(now, AFTER_WHEEL)
            return False
        if now < self._ignore_until:
            return False
        burst = now - self._last_report <= BURST
        self._last_report = now
        if not burst:
            self._pending.append(now)
        return not burst

    def stream(self, now: float) -> None:
        """Ein Audiostrom des Headsets hat begonnen oder geendet, oder seine Lautstärke wurde verstellt."""
        self._stream = now
        self._pending = [t for t in self._pending if now - t > NEAR_STREAM]

    def audio(self, now: float) -> None:
        self._audio = now

    def tick(self, now: float) -> bool:
        """Fällige Tastendrücke anwenden. True, wenn einer den Zustand umgeschaltet hat."""
        pressed = False
        while self._pending and now >= self._pending[0] + APPLY:
            t = self._pending.pop(0)
            if abs(self._stream - t) <= NEAR_STREAM:
                continue
            self._changed = t
            if self.muted is not None:
                self.muted = not self.muted
                pressed = not pressed
        if not self._pending and self._audio > self._changed + AUDIO_MARGIN:
            self.muted = False
        return pressed


class Audio(Protocol):
    def want(self, on: bool) -> None: ...
    def close(self) -> None: ...


class Listener(Protocol):
    def heard(self) -> None: ...
    def stream_changed(self) -> None: ...
    def system(self, muted: bool, problem: str) -> None: ...


class Mic:
    """Zustand eines Headset-Mikrofons. Überlebt das Aus- und Einschalten des Headsets."""

    def __init__(self, pid: int, changed: Callable[[bool], None], audio: Callable[[int, Any], Audio] | None = None):
        self.enabled, self.online = True, False
        self.system_muted, self.problem = False, ""
        self._changed = changed
        self._lock = threading.Lock()
        self._tracker = MuteTracker()
        self._closed = False
        self._audio = (audio or PulseAudio)(pid, self)

    def state(self) -> dict:
        with self._lock:
            hw = self._tracker.muted
            return {"muted": True if self.system_muted else hw, "system": self.system_muted}

    def set_enabled(self, on: bool) -> None:
        self.enabled = on
        self._audio.want(self.enabled and self.online)

    def set_online(self, on: bool) -> None:
        self.quiet(AFTER_POWER)
        self.online = on
        self._audio.want(self.enabled and self.online)

    def quiet(self, seconds: float = AFTER_WRITE) -> None:
        with self._lock:
            self._tracker.quiet(time.monotonic(), seconds)

    def report(self, data: bytes) -> None:
        with self._lock:
            due = self._tracker.report(time.monotonic(), data)
        if due:
            t = threading.Timer(APPLY + 0.05, self._tick)
            t.daemon = True
            t.start()

    def _tick(self) -> None:
        self._update(lambda now: self._tracker.tick(now))

    def _update(self, step: Callable[[float], object]) -> None:
        if self._closed:
            return
        with self._lock:
            before = self._tracker.muted, self.system_muted, self.problem
            pressed = bool(step(time.monotonic()))
            same = before == (self._tracker.muted, self.system_muted, self.problem)
        if not same:
            self._changed(pressed)

    # -- vom Audiosystem ---------------------------------------------------------------------
    def heard(self) -> None:
        def step(now: float) -> bool:
            self._tracker.audio(now)
            return self._tracker.tick(now)

        self._update(step)

    def stream_changed(self) -> None:
        with self._lock:
            self._tracker.stream(time.monotonic())

    def system(self, muted: bool, problem: str) -> None:
        def step(_now: float) -> bool:
            pressed = muted != self.system_muted and not problem and not self.problem
            self.system_muted, self.problem = muted, problem
            return pressed

        self._update(step)

    def close(self) -> None:
        self._closed = True
        self._audio.close()


def parse_list(text: str) -> list[dict[str, str]]:
    """Ausgabe von `pactl list sinks|sources|cards` (LC_ALL=C): je Eintrag Felder und Eigenschaften."""
    out: list[dict[str, str]] = []
    for line in text.splitlines():
        if line and not line[0].isspace():
            out.append({})
        elif out and (m := re.match(r"\t(\w[\w ]*): (.*)$", line) or re.match(r'\t\t([\w.-]+) = "(.*)"$', line)):
            out[-1].setdefault(m[1], m[2])
    return out


def belongs(entry: dict[str, str], pid: int) -> bool:
    def number(key: str) -> int:
        try:
            return int(entry.get(key, ""), 16)
        except ValueError:
            return -1

    return number("device.vendor.id") == 0x046D and number("device.product.id") == pid


class PulseAudio:
    """Hält die Aufnahme offen, über PulseAudio oder PipeWire. Der Ton wird nur auf "nicht null" geprüft."""

    RETRY = 5.0

    def __init__(self, pid: int, listener: Listener):
        self._pid, self._to = pid, listener
        self._want = False
        self._stop = False
        self._wake_r, self._wake_w = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        self._events: subprocess.Popen[bytes] | None = None
        self._rec: subprocess.Popen[bytes] | None = None
        self._source = ""
        self._states: dict[str, tuple[str, str, str]] | None = None
        self._tried = float("-inf")
        self._thread = threading.Thread(target=self._run, name="mikrofon", daemon=True)
        self._thread.start()

    def want(self, on: bool) -> None:
        self._want = on
        self._wake()

    def close(self) -> None:
        self._stop = True
        self._wake()
        self._thread.join(5)

    def _wake(self) -> None:
        try:
            os.write(self._wake_w, b"x")
        except OSError:
            pass

    @staticmethod
    def _start(*args: str) -> subprocess.Popen[bytes]:
        return subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                env={**os.environ, "LC_ALL": "C"})  # fmt: skip

    @staticmethod
    def _end(p: subprocess.Popen[bytes] | None) -> None:
        if p:
            p.terminate()
            try:
                p.wait(2)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            assert p.stdout
            p.stdout.close()

    def _list(self, what: str) -> list[dict[str, str]]:
        r = subprocess.run(["pactl", "list", what], capture_output=True, timeout=5, env={**os.environ, "LC_ALL": "C"})
        if r.returncode:
            raise OSError(r.stderr.decode(errors="replace").strip() or "pactl")
        return parse_list(r.stdout.decode(errors="replace"))

    def _run(self) -> None:
        retry = 0.0
        while not self._stop:
            now = time.monotonic()
            if self._want and not self._events and now >= retry:
                retry = now + self.RETRY
                self._connect()
            elif not self._want and (self._events or retry):
                retry = 0.0
                self._disconnect()
                self._to.system(False, "")
            streams = {p.stdout: p for p in (self._events, self._rec) if p and p.stdout}
            wait = max(0.1, retry - now) if self._want and not (self._events and self._rec) else None
            ready, _, _ = select.select([self._wake_r, *streams], [], [], wait)
            if self._wake_r in ready:
                os.read(self._wake_r, 100)
            if self._events and self._events.stdout in ready:
                time.sleep(0.05)  # zusammengehörende Meldungen auf einmal abholen
                data = os.read(self._events.stdout.fileno(), 65536)
                if not data:
                    self._disconnect()
                    continue
                if re.search(rb" on (sink|source|card|server)(?![-\w])", data):
                    self._refresh()
            elif self._events and not self._rec and time.monotonic() >= retry:
                retry = time.monotonic() + self.RETRY
                self._refresh()
            if self._rec and self._rec.stdout in ready:
                data = os.read(self._rec.stdout.fileno(), 65536)
                if not data:
                    self._stop_recording()
                elif any(data):
                    self._to.heard()
        self._disconnect()
        os.close(self._wake_r)
        os.close(self._wake_w)

    def _connect(self) -> None:
        try:
            self._events = self._start("pactl", "subscribe")
        except OSError:
            self._to.system(False, tr("Für Mithören und Stumm-Anzeige fehlt das Paket „pulseaudio-utils“"))
            return
        self._refresh()

    def _disconnect(self) -> None:
        self._stop_recording()
        self._end(self._events)
        self._events = None
        self._states = None

    def _refresh(self) -> None:
        try:
            tags = [c["Name"].removeprefix("alsa_card.") for c in self._list("cards") if "Name" in c and belongs(c, self._pid)]
            sinks, sources = self._list("sinks"), self._list("sources")
        except (OSError, subprocess.TimeoutExpired) as e:
            log.info("Audiosystem nicht erreichbar: %s", e)
            self._stop_recording()
            return

        def mine(entries: list[dict[str, str]]) -> dict[str, dict[str, str]]:
            return {e["Name"]: e for e in entries if "Name" in e and not e["Name"].endswith(".monitor")
                    and (belongs(e, self._pid) or any(f".{t}." in e["Name"] + "." for t in tags))}  # fmt: skip

        own = mine(sources)
        # Auch die Lautstärke: Stellt der Rechner sie um, antwortet das Headset mit dem gleichen leeren Report
        states = {n: (e.get("State", ""), e.get("Volume", ""), e.get("Mute", "")) for n, e in {**mine(sinks), **own}.items()}
        if states != self._states:
            self._states = states
            self._to.stream_changed()
        name = next(iter(own), "")
        if self._rec and (self._source != name or self._rec.poll() is not None):
            self._stop_recording()
        if name:
            if not self._rec and (name != self._source or time.monotonic() >= self._tried + self.RETRY):
                self._record(name)
            self._to.system(own[name].get("Mute") == "yes", "")
        elif tags:
            self._to.system(False, tr("Das Mikrofon ist in den Klangeinstellungen abgeschaltet. Bitte ein Profil mit Mikrofon wählen"))
        else:
            self._to.system(False, tr("Das Audiosystem kennt das Mikrofon nicht"))

    def _record(self, name: str) -> None:
        self._to.stream_changed()
        self._tried = time.monotonic()
        try:
            self._rec = self._start("parec", f"--device={name}", "--format=s16le", "--rate=16000", "--channels=1",
                                    "--latency-msec=100", "--client-name=GearTux", "--stream-name=Headset")  # fmt: skip
            # nur ASCII: mit LC_ALL=C lehnt parec Umlaute im Namen ab
            self._source = name
            log.info("Mikrofon offen: %s", name)
        except OSError as e:
            log.warning("parec: %s", e)

    def _stop_recording(self) -> None:
        if self._rec:
            self._end(self._rec)
            self._rec = None
            self._to.stream_changed()
