"""Aktionen für G-Tasten: virtuelle Tastatur (uinput), Makros, Text und Programme."""

from __future__ import annotations

import fcntl
import logging
import os
import re
import shlex
import struct
import subprocess
import threading
import time

from . import keys
from .i18n import tr

log = logging.getLogger(__name__)

UI_DEV_CREATE, UI_DEV_DESTROY = 0x5501, 0x5502
UI_SET_EVBIT, UI_SET_KEYBIT = 0x40045564, 0x40045565
MAX_DELAY_MS = 10_000


class VirtualKeyboard:
    def __init__(self) -> None:
        self._fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            fcntl.ioctl(self._fd, UI_SET_EVBIT, 1)
            for code, _, _ in keys.KEYS.values():
                fcntl.ioctl(self._fd, UI_SET_KEYBIT, code)
            # struct uinput_user_dev: name[80], id, ff_effects_max, 4*64 Achsenwerte
            os.write(self._fd, struct.pack("80sHHHHI256i", b"GearTux Tastatur", 3, 0x1209, 1, 1, 0, *[0] * 256))
            fcntl.ioctl(self._fd, UI_DEV_CREATE)
        except OSError:
            os.close(self._fd)
            raise

    def key(self, code: int, down: bool) -> None:
        event = struct.pack("llHHi", 0, 0, 1, code, int(down)) + struct.pack("llHHi", 0, 0, 0, 0, 0)
        os.write(self._fd, event)

    def close(self) -> None:
        fcntl.ioctl(self._fd, UI_DEV_DESTROY)
        os.close(self._fd)


Step = tuple[str, object]  # ("combo", [codes]) | ("wait", ms)


def parse_sequence(text: str, layout: str = "us") -> list[Step]:
    """"strg+c, 100ms, strg+v" -> Schritte."""
    steps: list[Step] = []
    for part in filter(None, (p.strip() for p in text.split(","))):
        if m := re.fullmatch(r"(\d+)\s*ms", part):
            if int(m[1]) > MAX_DELAY_MS:
                raise ValueError(tr("Pausen sind auf {} ms begrenzt", MAX_DELAY_MS))
            steps.append(("wait", int(m[1])))
        else:
            steps.append(("combo", [keys.code(k, layout) for k in part.split("+")]))
    if not steps:
        raise ValueError(tr("Keine Tasten angegeben"))
    return steps


def validate(action: dict | None, layout: str = "de") -> dict | None:
    """Prüft eine Belegung beim Speichern, damit Fehler nicht erst beim Drücken auffallen."""
    if not action or action.get("type") == "none":
        return None
    t, value = action.get("type"), action.get("value")
    if not isinstance(value, str) or not value.strip():
        raise ValueError(tr("Die Belegung ist leer"))
    if t == "keys":
        parse_sequence(value)
    elif t == "text":
        keys.type_text(value, layout)
    elif t != "command":
        raise ValueError(tr("Unbekannte Aktion: {!r}", t))
    out = {"type": t, "value": value}
    if action.get("repeat"):
        out["repeat"] = True
    if t in ("keys", "command") and isinstance(action.get("label"), str):
        out["label"] = action["label"][:60]  # Name des Werkzeugs, nur zur Anzeige
    return out


def session_env() -> dict[str, str]:
    """Umgebung der grafischen Sitzung, auch wenn der Dienst vor ihr gestartet wurde."""
    env = dict(os.environ)
    try:
        r = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True, text=True, timeout=2)
        for line in r.stdout.splitlines():
            k, sep, v = line.partition("=")
            if sep and not v.startswith("$'"):
                env.setdefault(k, v)
    except (OSError, subprocess.SubprocessError):
        pass
    return env


class MacroEngine:
    """Führt Aktionen aus. Einzelne Kombinationen bleiben gedrückt, solange die G-Taste gehalten wird."""

    def __init__(self, keyboard: VirtualKeyboard | None = None):
        self._kb = keyboard
        self._lock = threading.Lock()
        self._held: dict[object, list[int]] = {}
        self._stop: dict[object, threading.Event] = {}
        self.error: str | None = None

    def _keyboard(self) -> VirtualKeyboard:
        if self._kb is None:
            try:
                self._kb = VirtualKeyboard()
                time.sleep(0.2)  # die Sitzung muss das neue Gerät erst übernehmen
                self.error = None
            except OSError as e:
                self.error = tr("Virtuelle Tastatur nicht verfügbar (/dev/uinput: {})", e.strerror)
                raise
        return self._kb

    def press(self, token: object, action: dict, layout: str) -> None:
        self.release(token)
        try:
            if action["type"] == "command":
                subprocess.Popen(
                    ["/bin/sh", "-c", action["value"]], env=session_env(), cwd=os.path.expanduser("~"),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )  # fmt: skip
                log.info("Programm gestartet: %s", shlex.split(action["value"])[:1])
                return
            kb = self._keyboard()
            if action["type"] == "text":
                codes = [[keys.code(k) for k in combo] for combo in keys.type_text(action["value"], layout)]
                steps: list[Step] = [("combo", c) for c in codes]
            else:
                steps = parse_sequence(action["value"], layout)
            if len(steps) == 1 and steps[0][0] == "combo" and not action.get("repeat"):
                combo = list(steps[0][1])  # type: ignore[call-overload]
                with self._lock:
                    self._held[token] = combo
                    for c in combo:
                        kb.key(c, True)
                return
            stop = self._stop[token] = threading.Event()
            repeat = bool(action.get("repeat"))
            threading.Thread(target=self._run, args=(kb, steps, stop, repeat), daemon=True).start()
        except (OSError, ValueError) as e:
            log.error("Aktion fehlgeschlagen: %s", e)

    def _run(self, kb: VirtualKeyboard, steps: list[Step], stop: threading.Event, repeat: bool) -> None:
        try:
            while True:
                for kind, arg in steps:
                    if kind == "wait":
                        stop.wait(int(arg) / 1000) if repeat else time.sleep(int(arg) / 1000)  # type: ignore[call-overload]
                    else:
                        with self._lock:
                            for c in arg:  # type: ignore[attr-defined]
                                kb.key(c, True)
                            time.sleep(0.008)
                            for c in reversed(arg):  # type: ignore[call-overload]
                                kb.key(c, False)
                        time.sleep(0.008)
                    if repeat and stop.is_set():
                        return
                if not repeat or stop.wait(0.03):
                    return
        except OSError as e:
            log.error("Makro abgebrochen: %s", e)

    def release(self, token: object) -> None:
        if ev := self._stop.pop(token, None):
            ev.set()
        with self._lock:
            combo = self._held.pop(token, None)
            if combo and self._kb:
                for c in reversed(combo):
                    self._kb.key(c, False)

    def release_all(self) -> None:
        for token in [*self._held, *self._stop]:
            self.release(token)
