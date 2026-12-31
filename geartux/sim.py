"""Simulierte Geräte für Demo-Modus und Tests. Sie verhalten sich auf Byte-Ebene wie das Protokoll."""

from __future__ import annotations

import math
import queue
import shutil
import socket
import struct
import tempfile
import threading
import time
from collections.abc import Callable
from typing import Any

from . import config, macros, mic, sound, space, vault
from .hidraw import HidrawInfo
from .manager import Manager
from .onboard import seal

Handler = Callable[[int, bytes], bytes]


class Err(Exception):
    def __init__(self, code: int):
        self.code = code


class SimDevice:
    """HID++-2.0-Gerät: Funktionstabelle Feature-ID -> Handler(Funktion, Parameter)."""

    def __init__(self, name: str, kind: int, unit: bytes):
        self.name, self.kind, self.unit = name.encode(), kind, unit
        self.log: list[tuple[int, int, bytes]] = []
        self.features: list[tuple[int, int, Handler]] = [
            (0, 0, self._root), (0x0003, 1, lambda f, p: b"\1" + unit), (0x0005, 0, self._name)
        ]  # fmt: skip

    def add(self, fid: int, handler: Handler, version: int = 0) -> None:
        self.features.append((fid, version, handler))

    def index_of(self, fid: int) -> int:
        return next(i for i, f in enumerate(self.features) if f[0] == fid)

    def _root(self, fn: int, p: bytes) -> bytes:
        if fn == 1:
            return bytes([4, 2, p[2]])
        fid = struct.unpack(">H", p[:2])[0]
        for i, (f, version, _) in enumerate(self.features):
            if f == fid:
                return bytes([i, 0, version])
        return bytes(3)

    def _name(self, fn: int, p: bytes) -> bytes:
        return [bytes([len(self.name)]), self.name[p[0] : p[0] + 16], bytes([self.kind])][fn]

    def handle(self, feature: int, fn: int, params: bytes) -> bytes:
        if feature >= len(self.features):
            raise Err(6)
        fid, _, handler = self.features[feature]
        if fid > 5:
            self.log.append((fid, fn, params))
        return handler(fn, params)


class SimMouse(SimDevice):
    """G502 HERO: DPI, Abtastrate, zwei LED-Zonen und Profilspeicher."""

    SIZE = 255

    def __init__(self, unit: bytes = b"\x12\x34\x56\x78", blank: bool = False):
        super().__init__("G502 HERO Gaming Mouse", 3, unit)
        self.dpi, self.rate, self.mode, self.profile = 800, 1, 1, 1
        self.leds: dict[int, bytes] = {}
        self.rom = self._default_profile()
        self.flash: dict[int, bytes] = {i: b"\xff" * self.SIZE for i in range(16)}
        if not blank:
            directory = b"".join(struct.pack(">HBB", i + 1, i < 2, 0) for i in range(5)) + b"\xff\xff\0\0"
            self.flash[0] = seal(directory.ljust(self.SIZE, b"\xff"))
            for i in range(5):
                self.flash[i + 1] = self.rom
        self._write: tuple[int, bytearray] | None = None
        self.corrupt_next = 0
        self.add(0x2201, self._dpi)
        self.add(0x8060, self._rate)
        self.add(0x8070, self._led)
        self.add(0x8100, self._onboard)

    def _default_profile(self) -> bytes:
        d = bytearray(b"\xff" * self.SIZE)
        d[0:3] = bytes([1, 1, 0])
        d[3:13] = struct.pack("<5H", 400, 800, 1600, 3200, 0)
        d[13:32] = bytes(range(13, 32))
        buttons = [b"\x80\x01" + struct.pack(">H", 1 << i) for i in range(5)]
        buttons += [bytes([0x90, f, 0xFF, 0]) for f in (7, 4, 3, 10, 1, 2)]
        d[32 : 32 + 44] = b"".join(buttons)
        for i in range(4):
            d[208 + 11 * i : 219 + 11 * i] = bytes([3, 0, 0, 0, 0, 0, 0x13, 0x88, 0, 0, 0])
        return seal(bytes(d))

    def _dpi(self, fn: int, p: bytes) -> bytes:
        if fn == 1:
            return b"\0" + struct.pack(">HHH", 100, 0xE032, 25600) + b"\0\0"
        if fn == 3:
            self.dpi = struct.unpack(">H", p[1:3])[0]
        return b"\0" + struct.pack(">HH", self.dpi, 800)

    def _rate(self, fn: int, p: bytes) -> bytes:
        if fn == 0:
            return b"\x8b"
        if fn == 2:
            if self.mode == 1:
                return b""  # im Profilmodus nimmt die Maus den Wert still nicht an
            self.rate = p[0]
        return bytes([self.rate])

    def _led(self, fn: int, p: bytes) -> bytes:
        effects = [0, 1, 3, 0x0A]
        if fn == 0:
            return b"\2\0\0\0\0"
        if fn == 1:
            return bytes([p[0], 0, p[0] + 1, len(effects), 0])
        if fn == 2:
            return bytes([p[0], p[1]]) + struct.pack(">HHH", effects[p[1]], 0, 0)
        if fn == 3:
            self.leds[p[0]] = p[1:13]
        return b""

    def _onboard(self, fn: int, p: bytes) -> bytes:
        if fn == 0:
            return bytes([1, 2, 1, 5, 1, 11, 16]) + struct.pack(">H", self.SIZE) + b"\x0a\1"
        if fn == 1:
            self.mode = p[0]
        elif fn == 2:
            return bytes([self.mode])
        elif fn == 3:
            self.profile = p[1]
        elif fn == 4:
            return bytes([0, self.profile])
        elif fn == 5:
            sector, off = struct.unpack(">HH", p[:4])
            if off > self.SIZE - 16:
                raise Err(2)
            return (self.rom if sector >> 8 == 1 else self.flash[sector])[off : off + 16]
        elif fn == 6:
            sector, _, count = struct.unpack(">HHH", p[:6])
            assert count == self.SIZE
            self._write = (sector, bytearray())
        elif fn == 7 and self._write:
            self._write[1].extend(p[:16])
        elif fn == 8 and self._write:
            data = self._write[1][: self.SIZE]
            if self.corrupt_next:
                self.corrupt_next -= 1
                data[40] ^= 0xFF
            self.flash[self._write[0]] = bytes(data)
            self._write = None
        return b""


class SimHeadset(SimDevice):
    def __init__(self) -> None:
        super().__init__("PRO X Wireless Gaming Headset", 8, b"\xaa\xbb\xcc\xdd")
        self.sidetone, self.off, self.eq = 30, 10, bytes([2, 1, 0, 255, 0, 1, 2, 3, 2, 1])
        self.add(0x8300, self._sidetone)
        self.add(0x8310, self._equalizer)
        self.add(0x1F20, self._adc, 3)

    def _sidetone(self, fn: int, p: bytes) -> bytes:
        if fn == 1:
            self.sidetone = p[0]
        return bytes([self.sidetone])

    def _equalizer(self, fn: int, p: bytes) -> bytes:
        if fn == 0:
            return bytes([10, 12, 0, 0, 0])
        if fn == 1:
            hz = [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000][p[0] :][:7]
            return bytes([p[0]]) + struct.pack(f">{len(hz)}H", *hz)
        if fn == 3:
            self.eq = p[1:11]
        return self.eq

    def _adc(self, fn: int, p: bytes) -> bytes:
        if fn == 0:
            return struct.pack(">HB", 3989, 1)
        if fn == 2:
            self.off = p[0]
        return bytes([self.off])


class SimMicAudio:
    """Mikrofon des simulierten Headsets: hört nach dem Öffnen einmal Ton."""

    def __init__(self, _pid: int, listener: mic.Listener):
        self.on, self.listener = False, listener

    def want(self, on: bool) -> None:
        if on and not self.on:
            self.listener.heard()
        self.on = on

    def close(self) -> None:
        self.on = False


class SimKeyboard(SimDevice):
    """Neuere Tastatur mit HID++-G-Tasten."""

    def __init__(self) -> None:
        super().__init__("G915 LIGHTSPEED", 0, b"\x01\x02\x03\x04")
        self.diverted, self.m_leds = 0, 0
        self.add(0x8010, self._g)
        self.add(0x8020, self._m)
        self.add(0x1004, lambda f, p: bytes([72, 8, 0, 0]))

    def _g(self, fn: int, p: bytes) -> bytes:
        if fn == 2:
            self.diverted = p[0]
        return b"\5"

    def _m(self, fn: int, p: bytes) -> bytes:
        if fn == 1:
            self.m_leds = p[0]
        return b"\3"


class SimTransport:
    """Ersetzt /dev/hidrawN. `slots` ordnet Geräteindizes zu (0xFF = direkt, 1-6 = am Empfänger)."""

    def __init__(self, slots: dict[int, SimDevice], receiver: bool = False):
        self.slots, self.receiver = slots, receiver
        self.out: queue.Queue[bytes] = queue.Queue()
        self.sent: list[bytes] = []
        self.gone = False

    def write(self, data: bytes) -> None:
        if self.gone:
            raise OSError(19, "No such device")
        self.sent.append(data)
        assert len(data) == {0x10: 7, 0x11: 20}[data[0]], "falsche Reportlänge"
        index, feature, addr, params = data[1], data[2], data[3], data[4:]
        dev = self.slots.get(index)
        if dev is None:
            code = 1 if self.receiver and index == 0xFF and feature == 0 else 9
            self.out.put(bytes([0x10, index, 0x8F, feature, addr, code, 0]))
            return
        try:
            reply = dev.handle(feature, addr >> 4, params)
            self.out.put((bytes([0x11, index, feature, addr]) + reply).ljust(20, b"\0"))
        except Err as e:
            self.out.put(bytes([0x11, index, 0xFF, feature, addr, e.code]).ljust(20, b"\0"))

    def event(self, index: int, fid: int, data: bytes, fn: int = 0) -> None:
        feature = self.slots[index].index_of(fid)
        self.out.put((bytes([0x11, index, feature, fn << 4]) + data).ljust(20, b"\0"))

    def read(self, timeout: float) -> bytes | None:
        if self.gone:
            raise OSError(19, "No such device")
        try:
            return self.out.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self) -> None:
        self.gone = True


class _Ctx:
    def __init__(self, dev: SimG19):
        self.dev = dev

    def managed_claim_interface(self, _dev: object, i: int) -> None:
        self.dev.claimed.add(i)

    def managed_release_interface(self, _dev: object, i: int) -> None:
        self.dev.claimed.discard(i)

    def dispose(self, _dev: object) -> None: ...


class SimG19:
    """Stellt das pyusb-Gerät der G19 nach."""

    def __init__(self) -> None:
        self._ctx = _Ctx(self)
        self.claimed: set[int] = set()
        self.kernel = {0: False, 1: True}
        self.controls: list[tuple[int, int, int, int, bytes]] = []
        self.frame = b""
        self.reports: dict[int, queue.Queue[bytes]] = {0x81: queue.Queue(), 0x83: queue.Queue()}
        self.gone = False
        self.resets = 0

    def get_active_configuration(self) -> None: ...

    def is_kernel_driver_active(self, i: int) -> bool:
        return self.kernel[i]

    def detach_kernel_driver(self, i: int) -> None:
        self.kernel[i] = False

    def reset(self) -> None:
        self.resets += 1
        self.frame = b""

    def attach_kernel_driver(self, i: int) -> None:
        self.kernel[i] = True

    def ctrl_transfer(self, rt: int, req: int, value: int, index: int, data: bytes, timeout: int = 0) -> int:
        self._check()
        self.controls.append((rt, req, value, index, bytes(data)))
        return len(data)

    def write(self, endpoint: int, data: bytes, timeout: int = 0) -> int:
        self._check()
        assert endpoint == 2 and len(data) == 512 + 320 * 240 * 2
        self.frame = data
        return len(data)

    def read(self, endpoint: int, size: int, timeout: int = 0) -> bytes:
        import usb.core

        self._check()
        # Wie bei echtem USB endet eine Anfrage erst, wenn sie voll ist oder ein Paket kürzer als das Höchstmaß war
        end, data = time.monotonic() + timeout / 1000, b""
        while len(data) < size:
            try:
                data += (packet := self.reports[endpoint].get(timeout=max(0, end - time.monotonic())))
            except queue.Empty:
                if data:
                    break
                raise usb.core.USBTimeoutError("timeout", errno=110) from None
            if len(packet) < {0x81: 2, 0x83: 8}[endpoint]:
                break
        return data[:size]

    def _check(self) -> None:
        import usb.core

        if self.gone:
            raise usb.core.USBError("weg", errno=19)

    def press(self, *g: int, m: int = 0) -> None:
        """Wie die echte Tastatur: Bitmaske in Report 2, zusätzlich F-Tasten-Codes in Report 3."""
        mask = sum(1 << i - 1 for i in g) | m << 12
        self.reports[0x83].put(bytes([2, mask & 0xFF, mask >> 8, 0x40]))
        self.reports[0x83].put(bytes([3, *(0x39 + i for i in g)]).ljust(4, b"\0"))


class LogKeyboard:
    """Nimmt Tastendrücke entgegen, statt sie ans System zu geben."""

    def __init__(self) -> None:
        self.events: list[tuple[int, bool]] = []

    def key(self, code: int, down: bool) -> None:
        self.events.append((code, down))

    def close(self) -> None: ...


class SimSpacenavd:
    """spacenavd-Ersatz auf einem Socketpaar, mit den Regeln der echten Fassung 1.2."""

    def __init__(self, name: str = "3Dconnexion SpaceMouse Pro", usb: tuple[int, int] = (0x046D, 0xC62B), buttons: int = 15):
        self.name, self.usb, self.buttons = name, usb, buttons
        self.plugged = True
        self.requests: list[int] = []
        self.peer: socket.socket | None = None
        self.mask = 0
        self.reset()

    def reset(self) -> None:
        self.sens, self.axis = 1.0, [1.0] * 6
        self.dead, self.invert, self.swapyz, self.led = [2] * 6, [0] * 6, 0, 1
        self.map, self.act = list(range(64)), [0] * 64

    def connect(self) -> space.Client:
        folder = tempfile.mkdtemp(prefix="geartux-sim-")
        path = f"{folder}/spnav.sock"
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(path)
        server.listen(1)
        threading.Thread(target=self._serve, args=(server,), daemon=True).start()
        try:
            return space.Client(path)
        finally:
            shutil.rmtree(folder)

    def _serve(self, server: socket.socket) -> None:
        conn, _ = server.accept()
        server.close()
        self.peer = conn
        conn.sendall(conn.recv(4))
        try:
            while len(msg := conn.recv(32, socket.MSG_WAITALL)) == 32:
                code = struct.unpack_from("I", msg)[0] & 0xFFFF
                self.requests.append(code)
                for part in self._answer(code, msg[4:]):
                    conn.sendall(msg[:4] + part)
        except OSError:
            pass
        conn.close()

    def _answer(self, code: int, raw: bytes) -> list[bytes]:
        q = list(struct.unpack("7i", raw))
        if code >> 12 == 2 and not self.plugged:
            return [struct.pack("7i", *[0] * 6, -1)]
        if code == space.DEV_NAME:
            text = self.name.encode()
            return [text[i : i + 24].ljust(24, b"\0") + struct.pack("i", len(text) - i | (0x10000 if i else 0))
                    for i in range(0, len(text), 24)]  # fmt: skip
        if code == space.SENS:
            self.sens = struct.unpack_from("f", raw)[0]
        elif code == space.SENS_AXIS:
            self.axis = list(struct.unpack_from("6f", raw))
        elif code == space.DEADZONE:
            self.dead[q[0]] = q[1]
        elif code == space.INVERT:
            self.invert = q[:6]
        elif code == space.SWAPYZ:
            self.swapyz = q[0]
        elif code == space.LED:
            self.led = q[0]
        elif code in (space.BNMAP, space.BNACTION):
            if not (0 <= q[0] < 64 and 0 <= q[1] < (64 if code == space.BNMAP else 6)):
                return [struct.pack("7i", *q[:6], -1)]
            (self.map if code == space.BNMAP else self.act)[q[0]] = q[1]
        elif code == space.SET_EVMASK:
            self.mask = q[0]
        elif code == space.RESTORE:
            self.reset()
        r: list[int] | None = {
            space.DEV_NBUTTONS: [self.buttons], space.DEV_USBID: list(self.usb),
            space.DEADZONE + 1: [q[0], self.dead[q[0] % 6]], space.INVERT + 1: self.invert,
            space.BNMAP + 1: [q[0], self.map[q[0] % 64]], space.BNACTION + 1: [q[0], self.act[q[0] % 64]],
            space.SWAPYZ + 1: [self.swapyz], space.LED + 1: [self.led],
        }.get(code)  # fmt: skip
        if code == space.SENS + 1:
            return [struct.pack("f", self.sens).ljust(28, b"\0")]
        if code == space.SENS_AXIS + 1:
            return [struct.pack("6f", *self.axis).ljust(28, b"\0")]
        return [struct.pack("7i", *((r or q[:6]) + [0] * 7)[:6], 0)]

    def _event(self, kind: int, bit: int, *data: int) -> None:
        if self.peer and self.mask & bit:
            self.peer.sendall(struct.pack("8i", *([kind, *data] + [0] * 8)[:8]))

    def press(self, index: int) -> None:
        self._event(space.EV_RAWBUTTON, space.MASK_RAWBUTTON, index, 1)
        self._event(space.EV_RAWBUTTON, space.MASK_RAWBUTTON, index, 0)

    def move(self, *axes: int) -> None:
        self._event(space.EV_MOTION, space.MASK_MOTION, *axes)

    def unplug(self) -> None:
        self.plugged = False
        self._event(space.EV_DEV, space.MASK_DEV, 1)


def info(node: str, pid: int, name: str) -> HidrawInfo:
    return HidrawInfo(node, pid, name, "", node, {0x10, 0x11})


def demo_manager(conf: config.Config) -> Manager:
    keyboard = SimG19()
    puck = SimSpacenavd()
    nodes: dict[str, tuple[HidrawInfo, SimTransport]] = {
        "a": (info("/dev/sim0", 0xC08B, "G502 HERO"), SimTransport({0xFF: SimMouse()})),
        "b": (info("/dev/sim1", 0x0ABA, "PRO X"), SimTransport({0xFF: SimHeadset()})),
    }

    def demo_keys() -> None:
        """Drückt in der Demo reihum die G-Tasten, sobald der Tastentest läuft."""
        i = 0
        while True:
            time.sleep(0.6)
            if m.testers:
                i = i % 12 + 1
                keyboard.press(i)
                time.sleep(0.25)
                keyboard.press()
                puck.press(i)
                puck.move(*(round(300 * math.sin(i + n)) for n in range(6)))

    m = Manager(
        conf,
        lambda: [i for i, _ in nodes.values()],
        lambda i: next(t for x, t in nodes.values() if x is i),
        lambda: keyboard,
        macros.MacroEngine(LogKeyboard()),  # type: ignore[arg-type]
        find_space=puck.connect,
        mic_audio=SimMicAudio,
        secrets=vault.Memory(),
        audio=sound.Demo,
    )
    threading.Thread(target=demo_keys, daemon=True).start()
    return m


def wait_for(cond: Callable[[], Any], timeout: float = 5) -> Any:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if r := cond():
            return r
        time.sleep(0.02)
    raise TimeoutError
