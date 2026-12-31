"""3Dconnexion SpaceMouse über den Systemdienst spacenavd.

spacenavd versorgt Blender, FreeCAD usw. mit den Achsen. GearTux verbindet sich als weiteres Programm
(Protokoll 1, ab spacenavd 1.0), hört die Tasten mit und stellt Achsen, Tasten und LED im laufenden Betrieb
um. Gespeichert wird dort nichts: beim Beenden gilt wieder /etc/spnavrc.
"""

from __future__ import annotations

import logging
import os
import socket
import struct
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .controls import Control
from .i18n import tr

log = logging.getLogger(__name__)

TAG = 0x7FAA0000
HANDSHAKE = TAG | 0x5501
SET_NAME, SET_EVMASK = 0x1000, 0x1003
DEV_NAME, DEV_NBUTTONS, DEV_USBID = 0x2000, 0x2003, 0x2004
SENS, SENS_AXIS, DEADZONE, INVERT, BNMAP, BNACTION, SWAPYZ, LED = (
    0x3000, 0x3002, 0x3004, 0x3006, 0x300A, 0x300C, 0x3010, 0x3012)  # fmt: skip
RESTORE = 0x3FFF
EV_MOTION, EV_DEV, EV_RAWBUTTON = 0, 3, 6
MASK_MOTION, MASK_DEV, MASK_RAWBUTTON = 1 << 0, 1 << 2, 1 << 5
UNUSED_BUTTON = 63  # so weit zählt kein Programm: die Taste ist dort stumm, GearTux hört sie trotzdem

PRO_KEYS = ["1", "2", "3", "4", "MENU", "FIT", "T", "R", "F", "ROLL", "LOCK", "ESC", "ALT", "SHIFT", "CTRL"]
PRO_IDS = {(0x046D, 0xC62B), (0x256F, 0xC631), (0x256F, 0xC632), (0x256F, 0xC638)}
USB_IDS = {0xC603, 0xC605, 0xC606, 0xC621, 0xC623, 0xC625, 0xC626, 0xC627, 0xC628, 0xC629, 0xC62B, 0xC640}  # unter 046d
FUNCTIONS = {
    "lock_rotation": (4, tr("Drehen sperren / freigeben")),
    "lock_translation": (5, tr("Verschieben sperren / freigeben")),
    "faster": (2, tr("Schneller")),
    "slower": (3, tr("Langsamer")),
    "reset_speed": (1, tr("Geschwindigkeit 100 %")),
}
AXES = (tr("Links / Rechts"), tr("Hoch / Runter"), tr("Vor / Zurück"), tr("Nicken"), tr("Drehen"), tr("Rollen"))
AXIS_IDS = ("tx", "ty", "tz", "rx", "ry", "rz")


class TooOld(OSError):
    pass


def socket_paths() -> list[str]:
    own = [os.environ["SPNAV_SOCKET"]] if os.environ.get("SPNAV_SOCKET") else []
    return own or ["/run/spnav.sock", f"{os.environ.get('XDG_RUNTIME_DIR', '/nonexistent')}/spnav.sock"]


class Client:
    """Verbindung zu spacenavd. Jede Nachricht hat 32 Byte: Typ und sieben Zahlen."""

    def __init__(self, path: str):
        self.on_event: Callable[[int, tuple[int, ...]], None] = lambda _t, _d: None
        self.closed = threading.Event()
        self._lock = threading.Lock()
        self._answer: list[bytes] = []
        self._ready = threading.Condition()
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self._sock.settimeout(1.5)
            self._sock.connect(path)
            self._sock.sendall(struct.pack("I", HANDSHAKE))
            try:
                reply = self._read(4)
                while reply != struct.pack("I", HANDSHAKE):  # davor können noch Ereignisse nach altem Protokoll liegen
                    reply = reply[1:] + self._read(1)
            except TimeoutError:
                raise TooOld(tr("spacenavd antwortet nicht nach Protokoll 1")) from None
            self._sock.settimeout(None)
        except OSError:
            self._sock.close()
            raise
        threading.Thread(target=self._reader, name="spacenavd", daemon=True).start()

    def _read(self, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            part = self._sock.recv(n - len(buf))
            if not part:
                raise OSError(tr("spacenavd hat die Verbindung beendet"))
            buf += part
        return buf

    def _reader(self) -> None:
        try:
            while True:
                msg = self._read(32)
                kind = struct.unpack_from("I", msg)[0]
                if kind & 0xFFFF0000 == TAG:
                    with self._ready:
                        self._answer.append(msg)
                        self._ready.notify()
                else:
                    self.on_event(kind, struct.unpack_from("7i", msg, 4))
        except OSError:
            pass
        except Exception:
            log.exception("SpaceMouse-Ereignis")
        self.closed.set()
        with self._ready:
            self._ready.notify()

    def _wait(self, code: int) -> bytes:
        end = time.monotonic() + 2
        with self._ready:
            while True:
                while self._answer:
                    msg = self._answer.pop(0)
                    if struct.unpack_from("I", msg)[0] == TAG | code:
                        return msg
                left = end - time.monotonic()
                if self.closed.is_set() or left <= 0:
                    raise OSError(tr("spacenavd antwortet nicht"))
                self._ready.wait(left)

    def _send(self, code: int, data: bytes) -> None:
        with self._ready:
            self._answer.clear()
        self._sock.sendall((struct.pack("I", TAG | code) + data).ljust(32, b"\0"))

    def request(self, code: int, *ints: int, floats: list[float] | None = None) -> bytes:
        data = struct.pack(f"{len(floats)}f", *floats) if floats else struct.pack(f"{len(ints)}i", *ints)
        with self._lock:
            self._send(code, data)
            msg = self._wait(code)
        if struct.unpack_from("i", msg, 28)[0] < 0:
            raise ValueError(tr("spacenavd lehnt Befehl {:#x} ab", code))
        return msg[4:28]

    def ints(self, code: int, *args: int) -> tuple[int, ...]:
        return struct.unpack("6i", self.request(code, *args))

    def floats(self, code: int) -> list[float]:
        return list(struct.unpack("6f", self.request(code)))

    def text(self, code: int) -> str:
        out = b""
        with self._lock:
            self._send(code, b"")
            while True:
                msg = self._wait(code)
                left = struct.unpack_from("i", msg, 28)[0]
                if left < 0:
                    raise ValueError(tr("kein Gerät"))
                left &= 0xFFFF
                out += msg[4 : 4 + min(left, 24)]
                if left <= 24:
                    return out.decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._sock.close()


def connect() -> Client | None:
    """None, wenn spacenavd nicht läuft."""
    for path in socket_paths():
        try:
            return Client(path)
        except (FileNotFoundError, ConnectionRefusedError):
            continue
    return None


def plugged_in() -> str | None:
    """Name einer angesteckten SpaceMouse, auch wenn spacenavd fehlt."""
    for p in Path("/sys/bus/usb/devices").glob("*/idVendor"):
        try:
            vid, pid = int(p.read_text(), 16), int((p.parent / "idProduct").read_text(), 16)
            name = (p.parent / "product").read_text().strip()
        except (OSError, ValueError):
            continue
        if vid == 0x046D and pid in USB_IDS or vid == 0x256F and "space" in name.lower():
            return name
    return None


class SpaceMouse:
    kind = "spacemouse"
    battery = None
    onboard = None
    wireless = False

    def __init__(self, client: Client, on_key: Callable[[str, bool], None], on_motion: Callable[[list[int]], None]):
        self.c = client
        self.online = True
        self._on_key, self._on_motion = on_key, on_motion
        self._sent = 0.0
        self.name = client.text(DEV_NAME) or "SpaceMouse"
        count = client.ints(DEV_NBUTTONS)[0]
        try:
            usb = client.ints(DEV_USBID)[:2]
        except ValueError:
            usb = (0, 0)
        self.id = f"space-{usb[0]:04x}-{usb[1]:04x}"
        pro = usb in PRO_IDS and count == len(PRO_KEYS)
        self.keys = list(PRO_KEYS) if pro else [f"B{i + 1}" for i in range(min(count, UNUSED_BUTTON))]
        self.bindable = self.keys
        client.request(RESTORE)  # Reste einer früheren Sitzung verwerfen, Ausgangslage ist /etc/spnavrc
        self._speed = client.floats(SENS_AXIS + 1)
        self._invert = list(client.ints(INVERT + 1))
        self._map = {i: client.ints(BNMAP + 1, i)[1] for i in range(count)}
        self._act = {i: client.ints(BNACTION + 1, i)[1] for i in range(count)}
        self._base = dict(self._map), dict(self._act)
        self.controls = {c.id: c for c in self._controls()}
        self.defaults = {k: c.value for k, c in self.controls.items()}
        client.on_event = self._event
        self.set_test(False)

    def _controls(self) -> list[Control]:
        c = self.c
        out = [
            Control("speed", tr("Gesamtgeschwindigkeit"), tr("Allgemein"), "range",
                    lambda v: self._ask(SENS, floats=[v / 100]), min=10, max=500, step=5, unit="%",
                    value=round(c.floats(SENS + 1)[0] * 100), help=tr("Gilt für alle Achsen zusammen.")),
            Control("deadzone", tr("Totzone"), tr("Allgemein"), "range", self._set_deadzone, min=0, max=100, step=1,
                    value=c.ints(DEADZONE + 1, 0)[1], help=tr("Kleinere Bewegungen werden ignoriert. Höher = ruhiger.")),
            Control("swapyz", tr("Hoch und Vor tauschen"), tr("Allgemein"), "toggle", lambda v: self._ask(SWAPYZ, int(v)),
                    value=bool(c.ints(SWAPYZ + 1)[0]), help=tr("Für Programme, in denen Z nach oben zeigt.")),
            Control("led", tr("Beleuchtung"), tr("Allgemein"), "choice", lambda v: self._ask(LED, v), value=c.ints(LED + 1)[0],
                    choices=[{"value": 1, "label": tr("An")}, {"value": 0, "label": tr("Aus")}]),
        ]  # fmt: skip
        if out[-1].value not in (0, 1):
            out[-1].value = 1
        for i, (aid, label) in enumerate(zip(AXIS_IDS, AXES)):
            group = tr("Verschieben") if i < 3 else tr("Drehen")
            out.append(Control(f"{aid}.speed", label, group, "range", lambda v, i=i: self._set_speed(i, v),
                               min=0, max=300, step=5, unit="%", value=round(self._speed[i] * 100),
                               help=tr("0 % sperrt die Achse.") if i in (0, 3) else ""))  # fmt: skip
            out.append(Control(f"{aid}.invert", tr("{} umkehren", label), group, "toggle",
                               lambda v, i=i: self._set_invert(i, v), value=bool(self._invert[i])))  # fmt: skip
        return out

    def _ask(self, code: int, *ints: int, floats: list[float] | None = None) -> None:
        self.c.request(code, *ints, floats=floats)

    def _set_speed(self, axis: int, percent: int) -> None:
        self._speed[axis] = percent / 100
        self.c.request(SENS_AXIS, floats=self._speed)

    def _set_invert(self, axis: int, on: bool) -> None:
        self._invert[axis] = int(on)
        self.c.request(INVERT, *self._invert)

    def _set_deadzone(self, v: int) -> None:
        for axis in range(6):
            self.c.request(DEADZONE, axis, v)

    def apply(self, settings: dict[str, Any], actions: dict[str, dict]) -> None:
        """Stellt spacenavd auf die gewünschten Werte um, gesendet wird nur, was sich ändert."""
        for cid, control in self.controls.items():
            if control.value != settings[cid]:
                control.set(settings[cid])
        for i, key in enumerate(self.keys):
            action = actions.get(key)
            target, act = self._base[0][i], self._base[1][i]
            if action:
                target = UNUSED_BUTTON
                act = FUNCTIONS[action["value"]][0] if action["type"] == "space" else 0
            if self._map[i] != target:
                self.c.request(BNMAP, i, target)
                self._map[i] = target
            if self._act[i] != act:
                self.c.request(BNACTION, i, act)
                self._act[i] = act

    def set_test(self, on: bool) -> None:
        self.c.request(SET_EVMASK, MASK_DEV | MASK_RAWBUTTON | (MASK_MOTION if on else 0))

    def set_bank_leds(self, names: list[str]) -> None: ...

    def _event(self, kind: int, data: tuple[int, ...]) -> None:
        if kind == EV_RAWBUTTON and data[0] < len(self.keys):
            self._on_key(self.keys[data[0]], bool(data[1]))
        elif kind == EV_MOTION:
            axes = list(data[:6])
            if not any(axes) or time.monotonic() - self._sent > 0.04:
                self._sent = time.monotonic()
                self._on_motion(axes)
        elif kind == EV_DEV and data[0] == 1:  # abgezogen
            self.c.close()

    def close(self) -> None:
        self.online = False
        if not self.c.closed.is_set():
            try:
                self.c.request(RESTORE)
            except (OSError, ValueError):
                pass
        self.c.close()
