"""Dauerhaft offene Leseanfragen über libusb.

pyusb kann nur einzeln lesen und muss jede Anfrage nach einer Weile abbrechen. Dabei und in der Pause danach können
Tastendrücke verloren gehen. Hier warten stattdessen immer mehrere Anfragen, wie bei g19daemon und libg19.
"""

from __future__ import annotations

import ctypes as c
import logging
import queue
import threading
import time
from typing import Any

from .i18n import tr

log = logging.getLogger(__name__)
INTERRUPT = 3
COMPLETED, CANCELLED, NO_DEVICE = 0, 3, 5


class Transfer(c.Structure):
    pass


Callback = c.CFUNCTYPE(None, c.POINTER(Transfer))
Transfer._fields_ = [
    ("dev_handle", c.c_void_p), ("flags", c.c_uint8), ("endpoint", c.c_ubyte), ("type", c.c_ubyte), ("timeout", c.c_uint),
    ("status", c.c_int), ("length", c.c_int), ("actual_length", c.c_int), ("callback", Callback), ("user_data", c.c_void_p),
    ("buffer", c.c_void_p), ("num_iso_packets", c.c_int),
]  # fmt: skip


class Timeval(c.Structure):
    _fields_ = [("sec", c.c_long), ("usec", c.c_long)]


class Reader:
    """Liefert über get() je Meldung (Zeit, Daten), bei einem Fehler (Zeit, Status als Zahl)."""

    def __init__(self, lib: str, ctx: Any, handle: Any, endpoint: int, size: int, count: int = 3):
        self._lib = lib_ = c.CDLL(lib)
        lib_.libusb_alloc_transfer.restype = c.POINTER(Transfer)
        for name in ("submit", "cancel", "free"):
            getattr(lib_, f"libusb_{name}_transfer").argtypes = [c.POINTER(Transfer)]
        lib_.libusb_free_transfer.restype = None
        lib_.libusb_handle_events_timeout_completed.argtypes = [c.c_void_p, c.POINTER(Timeval), c.c_void_p]
        self._ctx = ctx
        self._queue: queue.Queue[tuple[float, bytes | int]] = queue.Queue()
        self._lock = threading.Lock()
        self._closing = False
        self._callback = Callback(self._done)  # muss so lange leben wie die Anfragen
        self._buffers = [c.create_string_buffer(size) for _ in range(count)]
        self._transfers: list[Any] = []
        self._open: set[int] = set()
        for buffer in self._buffers:
            t = lib_.libusb_alloc_transfer(0)
            if not t:
                raise OSError(tr("Keine USB-Anfrage frei"))
            x = t.contents
            x.dev_handle, x.endpoint, x.type, x.timeout = handle, endpoint, INTERRUPT, 0
            x.callback, x.buffer, x.length = self._callback, c.addressof(buffer), size
            self._transfers.append(t)
        for t in self._transfers:
            if not self._submit(t):
                self.close()
                raise OSError(tr("USB-Anfrage abgelehnt"))
        threading.Thread(target=self._events, name=f"usb-{endpoint:02x}", daemon=True).start()

    def _submit(self, t: Any) -> bool:
        with self._lock:
            if self._closing:
                return False
            address = c.addressof(t.contents)
            self._open.add(address)
            if self._lib.libusb_submit_transfer(t):
                self._open.discard(address)
                return False
            return True

    def _done(self, t: Any) -> None:
        x = t.contents
        now, status = time.monotonic(), x.status
        data = c.string_at(x.buffer, x.actual_length)
        with self._lock:
            self._open.discard(c.addressof(x))
        if status == COMPLETED:
            self._queue.put((now, data))
            if not self._submit(t) and not self._closing:
                self._queue.put((now, NO_DEVICE))
        elif status != CANCELLED:
            self._queue.put((now, status))

    def _events(self) -> None:
        while self._open or not self._closing:
            self._lib.libusb_handle_events_timeout_completed(self._ctx, c.byref(Timeval(0, 500000)), None)

    def get(self, timeout: float) -> tuple[float, bytes | int] | None:
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def again(self) -> None:
        """Nach einem Fehler die liegengebliebenen Anfragen neu stellen."""
        for t in self._transfers:
            if c.addressof(t.contents) not in self._open:
                self._submit(t)

    def close(self) -> bool:
        """Anfragen zurückziehen. False: eine hängt noch, dann darf das Gerät nicht geschlossen werden."""
        with self._lock:
            self._closing = True
            waiting = [t for t in self._transfers if c.addressof(t.contents) in self._open]
        for t in waiting:
            self._lib.libusb_cancel_transfer(t)
        end = time.monotonic() + 2
        while self._open and time.monotonic() < end:
            self._lib.libusb_handle_events_timeout_completed(self._ctx, c.byref(Timeval(0, 20000)), None)
        if self._open:
            return False
        for t in self._transfers:
            self._lib.libusb_free_transfer(t)
        self._transfers = []
        return True


def reader(dev: Any, endpoint: int, size: int) -> Reader | None:
    """None, wenn pyusb einen anderen Unterbau benutzt, dann wird wie bisher einzeln gelesen."""
    try:
        backend, handle = dev._ctx.backend, dev._ctx.handle.handle
        return Reader(backend.lib._name, backend.ctx, handle, endpoint, size)
    except (AttributeError, OSError, TypeError) as e:
        log.info("Keine dauerhafte Leseanfrage auf %#x: %s", endpoint, e)
        return None
