"""HID++ 2.0 und das neuere "Centurion"-Protokoll (PRO X 2 u. ä.)."""

from __future__ import annotations

import logging
import struct
import threading
import time
from collections.abc import Callable

from .hidraw import Transport
from .i18n import tr

log = logging.getLogger(__name__)

SHORT, LONG = 0x10, 0x11
LEN = {SHORT: 7, LONG: 20}

ERRORS = {
    1: tr("unbekannter Fehler"), 2: tr("ungültiges Argument"), 3: tr("außerhalb des Bereichs"), 4: tr("Hardwarefehler"),
    5: tr("intern/nicht erlaubt"), 6: tr("ungültiger Feature-Index"), 7: tr("ungültige Funktion"), 8: tr("beschäftigt"),
    9: tr("nicht unterstützt"),
}  # fmt: skip


class HidppError(Exception):
    """Das Gerät hat die Anfrage abgelehnt."""

    def __init__(self, code: int, what: str = ""):
        self.code = code
        super().__init__(tr("Gerät meldet: {}{}", ERRORS.get(code, tr("Fehler {}", code)), f' ({what})' if what else ''))


class DeviceOffline(Exception):
    """Gerät antwortet nicht (aus, schläft, außer Reichweite, abgezogen)."""


class NotSupported(Exception):
    """Gerät besitzt die Funktion nicht."""


NotifyFn = Callable[[int, int, int, bytes], None]  # (Geräteindex, Feature-Index, Adresse, Daten)


class _Pending:
    def __init__(self, match: Callable[[bytes], object]):
        self.match = match
        self.done = threading.Event()
        self.result: object = None


class ChannelBase:
    """Ein geöffneter Knoten: Lese-Thread, genau eine Anfrage gleichzeitig."""

    def __init__(self, transport: Transport, on_notify: NotifyFn | None = None):
        self._t = transport
        self.on_notify = on_notify
        self._lock = threading.RLock()
        self._pending: _Pending | None = None
        self._sw = 0
        self.closed = threading.Event()
        self._thread = threading.Thread(target=self._reader, name="hidpp-read", daemon=True)
        self._thread.start()

    def _next_sw(self) -> int:
        # 0 = Ereignisse, 1 = Kernel. Wechselnde Kennung trennt verspätete Antworten von neuen.
        self._sw = self._sw % 7 + 1
        return self._sw + 8

    def _reader(self) -> None:
        while not self.closed.is_set():
            try:
                data = self._t.read(0.5)
            except (OSError, ValueError):
                break
            if not data:
                continue
            p = self._pending
            if p is not None and not p.done.is_set():
                result = p.match(data)
                if result is not None:
                    p.result = result
                    p.done.set()
                    continue
            try:
                self._notification(data)
            except Exception:
                log.exception("Ereignis konnte nicht verarbeitet werden")
        self.closed.set()
        if self._pending:
            self._pending.done.set()

    def _notification(self, data: bytes) -> None:
        raise NotImplementedError

    def _transact(self, frames: list[bytes], match: Callable[[bytes], object], timeout: float) -> object:
        """Sendet und wartet. Ergebnis ist bytes oder eine Exception-Instanz (wird geworfen)."""
        with self._lock:
            if self.closed.is_set():
                raise DeviceOffline(tr("Gerät getrennt"))
            p = self._pending = _Pending(match)
            try:
                for frame in frames:
                    self._t.write(frame)
                p.done.wait(timeout)
            except OSError as e:
                raise DeviceOffline(tr("Senden fehlgeschlagen: {}", e.strerror or e)) from e
            finally:
                self._pending = None
            if p.result is None:
                raise DeviceOffline(tr("Keine Antwort vom Gerät"))
            if isinstance(p.result, Exception):
                raise p.result
            return p.result

    def close(self) -> None:
        self.closed.set()
        if threading.current_thread() is not self._thread:
            self._thread.join(2)
        self._t.close()


class Channel(ChannelBase):
    """Klassisches HID++ (Report 0x10/0x11)."""

    def __init__(self, transport: Transport, report_ids: set[int], on_notify: NotifyFn | None = None):
        self._ids = report_ids
        self.on_other: Callable[[bytes], None] | None = None  # Reports, die kein HID++ sind
        super().__init__(transport, on_notify)

    def _notification(self, data: bytes) -> None:
        if data[0] not in LEN and self.on_other:
            self.on_other(data)
        if data[0] in LEN and len(data) >= 7 and self.on_notify and data[2] not in (0x8F, 0xFF):
            if data[2] < 0x80 and data[3] & 0x0F and data[2] != 0x41:
                return  # Antwort auf eine fremde/verspätete Anfrage
            self.on_notify(data[1], data[2], data[3], data[4:])

    def raw(self, index: int, sub: int, addr: int, params: bytes = b"", timeout: float = 2.0) -> bytes:
        need_long = len(params) > 3
        report = LONG if need_long or SHORT not in self._ids else SHORT
        if report not in self._ids:
            raise NotSupported(tr("Gerät unterstützt keine langen HID++-Nachrichten"))
        frame = bytes([report, index, sub, addr]) + params
        if len(frame) > LEN[report]:
            raise ValueError(tr("HID++-Nachricht zu lang"))
        frame = frame.ljust(LEN[report], b"\0")

        def match(d: bytes) -> object:
            if len(d) < 6 or d[0] not in LEN or d[1] not in (index, index ^ 0xFF):
                return None
            if d[2] == sub and d[3] == addr:
                return bytes(d[4:])
            if d[3] == sub and d[4] == addr:
                if d[2] == 0xFF:
                    return HidppError(d[5])
                if d[2] == 0x8F:
                    # HID++-1.0-Fehler: 1 = unbekannter Befehl, sonst Gerät nicht erreichbar
                    return HidppError(d[5], "HID++ 1.0") if d[5] == 1 else DeviceOffline(tr("Gerät nicht verbunden"))
            return None

        result = self._transact([frame], match, timeout)
        assert isinstance(result, bytes)
        return result

    def request(self, index: int, feature_index: int, fn: int, params: bytes = b"", timeout: float = 2.0) -> bytes:
        for attempt in range(4):
            with self._lock:
                try:
                    return self.raw(index, feature_index, fn << 4 | self._next_sw(), params, timeout)
                except HidppError as e:
                    if e.code != 8 or attempt == 3:
                        raise
            time.sleep(0.05 * (attempt + 1))
        raise AssertionError

    def ping(self, index: int, timeout: float = 1.0) -> float | None:
        """Protokollversion; 1.0 für reine HID++-1.0-Geräte/Empfänger, None wenn nicht erreichbar."""
        try:
            r = self.request(index, 0, 1, bytes([0, 0, 0x5A]), timeout)
            return r[0] + r[1] / 10
        except HidppError as e:
            return 1.0 if e.code == 1 else None
        except DeviceOffline:
            return None


class FeatureDevice:
    """Ein HID++-2.0-Gerät auf einem Kanal, Funktionen werden über ihre Feature-ID aufgerufen."""

    centurion = False

    def __init__(self, channel: Channel, index: int):
        self.channel = channel
        self.index = index
        self._features: dict[int, tuple[int, int]] = {}
        self.timeout = 2.0

    def feature(self, fid: int) -> tuple[int, int]:
        """(Index, Version); Index 0 = nicht vorhanden."""
        if fid not in self._features:
            r = self.channel.request(self.index, 0, 0, struct.pack(">H", fid), self.timeout)
            self._features[fid] = (r[0], r[2])
        return self._features[fid]

    def has(self, fid: int) -> bool:
        try:
            return self.feature(fid)[0] != 0
        except HidppError:
            return False

    def by_index(self, feature_index: int) -> int | None:
        return next((f for f, (i, _) in self._features.items() if i == feature_index and i), None)

    def call(self, fid: int, fn: int, *params: int | bytes) -> bytes:
        idx = self.feature(fid)[0]
        if not idx:
            raise NotSupported(tr("Funktion 0x{:04X} nicht vorhanden", fid))
        return self.channel.request(self.index, idx, fn, _join(params), self.timeout)


def _join(params: tuple[int | bytes, ...]) -> bytes:
    return b"".join(bytes([p]) if isinstance(p, int) else p for p in params)


class CenturionDevice(ChannelBase):
    """64-Byte-Rahmen 0x51/0x50; das Headset hängt hinter einer "Bridge" im USB-Empfänger."""

    centurion = True
    index = 0xFF

    def __init__(self, transport: Transport, report_ids: set[int], on_notify: NotifyFn | None = None):
        self._rid = 0x51 if 0x51 in report_ids else 0x50
        self._addr: int | None = None
        self._bridge: int | None = None
        self._features: dict[int, tuple[int, int, bool]] = {}
        self.timeout = 2.0
        super().__init__(transport, on_notify)

    @property
    def channel(self) -> CenturionDevice:
        return self

    def _frame(self, payload: bytes, addr: int | None = None) -> bytes:
        head = [self._rid] if self._rid == 0x51 else [self._rid, (self._addr if addr is None else addr) or 0]
        frame = bytes([*head, len(payload) + 1, 0]) + payload
        if len(frame) > 64:
            raise ValueError(tr("Centurion-Nachricht zu lang"))
        return frame.ljust(64, b"\0")

    def _payload(self, data: bytes) -> bytes | None:
        o = 1 if self._rid == 0x51 else 2
        if len(data) < o + 4 or data[0] != self._rid:
            return None
        return bytes(data[o + 2 : o + 1 + data[o]])

    def _notification(self, data: bytes) -> None:
        p = self._payload(data)
        if p and len(p) >= 2 and self.on_notify and not p[1] & 0x0F:
            self.on_notify(0xFF, p[0], p[1], p[2:])

    def _direct(self, idx: int, fn: int, params: bytes = b"") -> bytes:
        with self._lock:
            fs = fn << 4 | self._next_sw()

            def match(d: bytes) -> object:
                p = self._payload(d)
                if p and len(p) >= 4 and p[0] == 0xFF and p[1:3] == bytes([idx, fs]):
                    return HidppError(p[3])
                return p[2:] if p and p[:2] == bytes([idx, fs]) else None

            r = self._transact([self._frame(bytes([idx, fs]) + params)], match, self.timeout)
        assert isinstance(r, bytes)
        return r

    def _bridged(self, idx: int, fn: int, params: bytes = b"") -> bytes:
        assert self._bridge is not None
        with self._lock:
            sw = self._next_sw()
            fs = fn << 4 | sw
            sub = bytes([0, idx, fs]) + params
            msg = bytes([self._bridge, 0x10 | sw]) + struct.pack(">H", len(sub)) + sub

            def match(d: bytes) -> object:
                p = self._payload(d)
                # Bestätigung (gleiche Kennung) ignorieren, das Ergebnis kommt als Ereignis (Kennung 0)
                if not p or len(p) < 7 or p[0] != self._bridge or p[1] != 0x10:
                    return None
                if p[5] == 0xFF and len(p) >= 9 and p[6:8] == bytes([idx, fs]):
                    return HidppError(p[8])
                return p[7:] if p[5:7] == bytes([idx, fs]) else None

            r = self._transact([self._frame(msg)], match, self.timeout)
        assert isinstance(r, bytes)
        return r

    def _find_address(self) -> None:
        if self._rid != 0x50 or self._addr is not None:
            return
        for addr in range(256):

            def match(d: bytes) -> object:
                return bytes([d[1]]) if d and d[0] == 0x50 else None

            try:
                r = self._transact([self._frame(bytes([0, 0x19, 0, 0, 0]), addr)], match, 0.01)
            except DeviceOffline:
                if self.closed.is_set():
                    raise
                continue
            assert isinstance(r, bytes)
            self._addr = r[0]
            return
        raise DeviceOffline(tr("Headset-Empfänger antwortet nicht"))

    def discover(self) -> None:
        self._find_address()
        self._features.clear()
        self._bridge = None
        self._read_features(self._direct, False)
        bridge = self._features.pop(0x0003, None)
        if bridge:
            self._bridge = bridge[0]
            self._read_features(self._bridged, True)

    def _read_features(self, call: Callable[..., bytes], sub: bool) -> None:
        fs = call(0, 0, struct.pack(">H", 0x0001))[0]
        if not fs:
            raise DeviceOffline(tr("Headset nicht verbunden"))
        for i in range(call(fs, 0)[0]):
            r = call(fs, 1, bytes([i]))
            fid = struct.unpack(">H", r[1:3])[0]
            self._features.setdefault(fid, (i, r[4] if len(r) > 4 else 0, sub))

    def feature(self, fid: int) -> tuple[int, int]:
        idx, version, _ = self._features.get(fid, (0, 0, False))
        return idx, version

    def has(self, fid: int) -> bool:
        return fid in self._features

    def by_index(self, feature_index: int) -> int | None:
        return None

    def call(self, fid: int, fn: int, *params: int | bytes) -> bytes:
        if fid not in self._features:
            raise NotSupported(tr("Funktion 0x{:04X} nicht vorhanden", fid))
        idx, _, sub = self._features[fid]
        return (self._bridged if sub else self._direct)(idx, fn, _join(params))
