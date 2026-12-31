"""Logitech G19/G19s: Display, Beleuchtung, M-LEDs sowie G-, M- und Displaytasten über USB.

Die Tastatur besteht aus zwei USB-Geräten. Das normale Tastaturteil (046d:c228) bleibt beim Kernel,
nur das Zusatzgerät (046d:c229) wird hier übernommen:
  Schnittstelle 0: EP 0x81 Displaytasten, EP 0x02 Bilddaten
  Schnittstelle 1: EP 0x83 G-/M-Tasten, Feature-Reports 0x305 (M-LEDs) und 0x307 (Farbe)
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from . import lcd, usbread
from .controls import Control
from .effects import rgb
from .i18n import tr

log = logging.getLogger(__name__)

VID, PID = 0x046D, 0xC229
FRAME_HEADER = bytes(
    [0x10, 0x0F, 0, 0x58, 2, 0, 0, 0, 0, 0, 0, 0x3F, 1, 0xEF, 0, 0x0F, *range(16, 256), *range(256)]
)
GM_KEYS = [f"G{i}" for i in range(1, 13)] + ["M1", "M2", "M3", "MR"]
L_KEYS = ["SETTINGS", "BACK", "MENU", "OK", "RIGHT", "LEFT", "DOWN", "UP"]
ALL_KEYS = [*GM_KEYS, "LIGHT", *L_KEYS]
M_LED = {"M1": 0x80, "M2": 0x40, "M3": 0x20, "MR": 0x10}
BANK_COLORS = {1: "#ffffff", 2: "#ff0000", 3: "#0040ff"}  # Vorgabe, solange nichts gewählt ist


class KeyDecoder:
    """Setzt USB-Reports in Tastenzustände um.

    Die G19 meldet G-Tasten doppelt: Report 2 als Bitmaske (G und M) und Report 3 als F1-F12-Codes.
    Maßgeblich ist Report 2; Report 3 zählt nur, solange noch keine G-Taste über Report 2 kam.
    """

    def __init__(self) -> None:
        self._mask = self._fkeys = self._lcd = 0
        self._light = False
        self._bitmask_seen = False

    def gm(self, data: bytes) -> None:
        if len(data) >= 3 and data[0] == 2:
            self._mask = data[1] | data[2] << 8
            self._light = len(data) > 3 and bool(data[3] & 0x08)
            if self._mask & 0x0FFF:
                self._bitmask_seen = True
                self._fkeys = 0
        elif len(data) >= 2 and data[0] == 3 and not self._bitmask_seen:
            # F1..F12 = HID 0x3A..0x45
            self._fkeys = sum(1 << c - 0x3A for c in set(data[1:]) if 0x3A <= c <= 0x45)

    def lcd(self, data: bytes) -> None:
        if data:
            self._lcd = data[0]

    def pressed(self) -> set[str]:
        mask = self._mask | self._fkeys
        out = {k for i, k in enumerate(GM_KEYS) if mask >> i & 1}
        out |= {k for i, k in enumerate(L_KEYS) if self._lcd >> i & 1}
        return out | ({"LIGHT"} if self._light else set())


class G19:
    id = "g19"
    name = "Logitech G19"
    kind = "keyboard"
    battery = None
    onboard = None
    online = True
    keys = ALL_KEYS
    bindable = [*GM_KEYS[:12], "MR"]

    def __init__(self, dev: Any, display: lcd.Display, on_key: Callable[[str, bool], None], on_lost: Callable[[], None]):
        self._usb = dev
        self.display = display
        self._on_key = on_key
        self._on_lost = on_lost
        self._ctl = threading.Lock()
        self._decoder = KeyDecoder()
        self._down: set[str] = set()
        self._key_lock = threading.Lock()
        self._stop = threading.Event()
        # Lesen und Ausführen getrennt: solange niemand liest, verwirft die Tastatur weitere Tastendrücke
        self._pressed: dict[int, queue.Queue[tuple[str, bool] | None]] = {0x81: queue.Queue(), 0x83: queue.Queue()}
        self.pattern: Any = None
        self.frame_times: deque[float] = deque(maxlen=200)
        self.lcd_reports: deque[tuple[float, int]] = deque(maxlen=400)  # Rohmeldungen für den Zähltest
        self._readers: dict[int, usbread.Reader] = {}
        self.bank = 1
        self._claim()
        self.controls = {
            c.id: c
            for c in (
                *(
                    Control(f"color.{n}", tr("Tastenfarbe M{}", n), tr("Beleuchtung"), "color",
                            lambda v, n=n: self._set_color(n, v), value=color,
                            help=tr("Jede M-Taste hat ihre eigene Farbe.") if n == 1 else "")
                    for n, color in BANK_COLORS.items()
                ),
                Control("lcd_brightness", tr("Displayhelligkeit"), "Display", "range", self._set_brightness,
                        min=0, max=100, step=5, unit="%", value=100),
            )
        }  # fmt: skip
        self._threads = [
            threading.Thread(target=f, name=f"g19-{f.__name__}", daemon=True)
            for f in (self._read_gm, self._read_lcd_keys, self._act_gm, self._act_lcd_keys, self._draw, self._collect)
        ]

    def _report_size(self, endpoint: int) -> int:
        """Genau ein USB-Paket. Bei mehr sammelt USB volle Pakete an und liefert mehrere Tastendrücke auf einmal."""
        try:
            for interface in self._usb.get_active_configuration():
                for e in interface:
                    if e.bEndpointAddress == endpoint:
                        return e.wMaxPacketSize & 0x7FF
        except (OSError, TypeError, AttributeError):
            pass
        return 2 if endpoint == 0x81 else 8

    @property
    def reading_always(self) -> bool:
        return 0x81 in self._readers

    def start(self) -> None:
        for endpoint in (0x81, 0x83):
            if r := usbread.reader(self._usb, endpoint, self._report_size(endpoint)):
                self._readers[endpoint] = r
        for t in self._threads:
            t.start()
        self.display.start()

    def _claim(self) -> None:
        import usb.core
        import usb.util

        try:
            self._usb.get_active_configuration()
        except usb.core.USBError:
            self._usb.set_configuration()
        for i in (0, 1):
            if self._usb.is_kernel_driver_active(i):
                self._usb.detach_kernel_driver(i)
            usb.util.claim_interface(self._usb, i)

    # -- Ausgabe -----------------------------------------------------------------------------
    def _feature(self, report: int, *data: int) -> None:
        with self._ctl:
            self._usb.ctrl_transfer(0x21, 0x09, 0x0300 | report, 1, bytes([report, *data]), timeout=500)

    def _set_color(self, bank: int, color: str) -> None:
        """Sichtbar ist immer nur die Farbe der aktiven Ebene."""
        if bank == self.bank:
            self._feature(7, *rgb(color))
            self.display.set_color(bank, color)

    def select_bank(self, bank: int) -> None:
        self.bank = bank
        self.set_bank_leds([f"M{bank}"])
        self._set_color(bank, self.controls[f"color.{bank}"].value)

    def _set_brightness(self, v: int) -> None:
        self.raw_brightness(v)
        self.display.set_brightness(v)

    def raw_brightness(self, v: int) -> None:
        """Üblich ist 0 bis 100. g19daemon sendet bis 255, ob das heller wird, zeigt der Helligkeitstest."""
        with self._ctl:
            self._usb.ctrl_transfer(0x41, 0x0A, 0, 0, bytes([v]), timeout=500)

    def set_bank_leds(self, names: list[str]) -> None:
        self._feature(5, sum(M_LED[n] for n in names))

    def _draw(self) -> None:
        import usb.core

        last = b""
        sent = 0.0
        while not self._stop.is_set():
            self.display.wake.clear()
            try:
                if image := self.pattern:  # Testbilder zeigen das Display, wie es ist
                    data = lcd.to_rgb565(image)
                else:
                    data = lcd.to_rgb565(self.display.render(), self.display.blue)
                # Unveränderte Bilder nicht dauernd senden, aber gelegentlich auffrischen
                if data != last or time.monotonic() - sent > 10:
                    start = time.monotonic()
                    self._usb.write(0x02, FRAME_HEADER + data, timeout=2000)
                    last, sent = data, time.monotonic()
                    self.frame_times.append(sent - start)
                    if sent - start > 0.3:
                        log.info("Das Display hat %.1f s für ein Bild gebraucht", sent - start)
            except usb.core.USBTimeoutError:
                log.info("Das Display hat ein Bild nicht angenommen, neuer Versuch")
                last = b""
                self.display.wake.set()
            except usb.core.USBError as e:
                self._lost(e)
                return
            except Exception:
                log.exception("Displayseite konnte nicht gezeichnet werden")
            self.display.wake.wait(0.5)

    def _collect(self) -> None:
        while not self._stop.is_set():
            self.display.refresh.wait(self.display.pace)
            self.display.refresh.clear()
            if self._stop.is_set():
                return
            try:
                self.display.collect()
            except Exception:
                log.exception("Systemwerte nicht lesbar")

    # -- Eingabe -----------------------------------------------------------------------------
    def _read_gm(self) -> None:
        self._read_loop(0x83, self._decoder.gm)

    def _read_lcd_keys(self) -> None:
        self._read_loop(0x81, self._decoder.lcd)

    def _act_gm(self) -> None:
        self._act_loop(0x83)

    def _act_lcd_keys(self) -> None:
        self._act_loop(0x81)

    def _act_loop(self, endpoint: int) -> None:
        while (item := self._pressed[endpoint].get()) is not None:
            try:
                self._on_key(*item)
            except Exception:
                log.exception("Tastendruck konnte nicht verarbeitet werden")

    def _read_loop(self, endpoint: int, feed: Callable[[bytes], None]) -> None:
        import usb.core

        failures, size = 0, self._report_size(endpoint)
        while not self._stop.is_set():
            source = self._readers.get(endpoint)
            now = time.monotonic()
            try:
                if source:
                    if not (item := source.get(0.4)):
                        continue
                    now, data = item
                    if isinstance(data, int):
                        raise usb.core.USBError(tr("USB-Status {}", data), errno=19 if data == usbread.NO_DEVICE else 5)
                else:
                    data = bytes(self._usb.read(endpoint, size, timeout=400))
                    now = time.monotonic()
                failures = 0
            except usb.core.USBTimeoutError:
                continue
            except usb.core.USBError as e:
                failures += 1
                if e.errno == 19 or failures >= 5:
                    self._lost(e)
                    return
                time.sleep(0.05)
                if source:
                    source.again()
                continue
            # Eine Displaytaste meldet sich mit 2 Byte, stünden doch einmal mehrere hintereinander, zählt jede
            for report in [data[i : i + 2] for i in range(0, len(data), 2)] if endpoint == 0x81 else [data]:
                if endpoint == 0x81:
                    self.lcd_reports.append((now, report[0]))
                with self._key_lock:
                    feed(report)
                    down = self._decoder.pressed()
                    changes = [(k, False) for k in self._down - down] + [(k, True) for k in down - self._down]
                    self._down = down
                    for change in changes:
                        self._pressed[0x81 if change[0] in L_KEYS else 0x83].put(change)

    def _lost(self, reason: Exception) -> None:
        if not self._stop.is_set():
            self._halt()
            log.warning("G19 getrennt: %s", reason)
            self._on_lost()

    def _halt(self) -> None:
        self._stop.set()
        self.display.wake.set()
        self.display.refresh.set()
        for q in self._pressed.values():
            q.put(None)

    def close(self, reset: bool = False) -> None:
        """reset: danach wie frisch eingesteckt, die Tastatur meldet sich dann neu an."""
        import usb.core
        import usb.util

        self._halt()
        self.display.close()
        for t in self._threads:
            if t.is_alive() and t is not threading.current_thread():
                t.join(3)
        if not all([r.close() for r in self._readers.values()]):
            log.warning("G19: eine USB-Anfrage ließ sich nicht zurückziehen")
            return  # Schließen bei offener Anfrage kann abstürzen, der Kernel räumt beim Beenden auf
        for i in (0, 1):
            try:
                usb.util.release_interface(self._usb, i)
                self._usb.attach_kernel_driver(i)
            except usb.core.USBError:
                pass
        if reset:
            try:
                self._usb.reset()
            except usb.core.USBError as e:
                log.info("G19: Neustart nicht möglich: %s", e)
        usb.util.dispose_resources(self._usb)


def find() -> Any | None:
    import usb.core

    try:
        return usb.core.find(idVendor=VID, idProduct=PID)
    except usb.core.NoBackendError:
        log.error("libusb-1.0 fehlt - die G19 kann nicht angesprochen werden")
        return None
