"""Einblendung für DPI-Stufe, Mausprofil und stummes Mikrofon.

Läuft als eigener Prozess über X11: unter Wayland darf ein Fenster weder seinen Platz wählen noch oben bleiben,
über XWayland geht beides.
"""

from __future__ import annotations

import ctypes
import os
import signal
import sys
from typing import Any

from PyQt6.QtCore import QProcess, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPaintEvent
from PyQt6.QtWidgets import QApplication, QWidget

from .. import prefs
from ..i18n import tr
from .api import Api

SHOW_MS = 1800
MARGIN = 48
BG, FG, DIM, ACCENT, BAR = QColor(18, 22, 27, 235), QColor("#ffffff"), QColor("#a9b3bf"), QColor("#4db8ff"), QColor("#3a4654")
EXAMPLE = {"name": tr("Vorschau"), "dpi": 1600, "steps": [400, 800, 1600, 3200], "step": 2, "profile": 1, "profile_name": tr("Profil 1")}


class Overlay(QWidget):
    def __init__(self, mode: str, corner: str):
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.X11BypassWindowManagerHint)  # fmt: skip
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle(tr("GearTux Einblendung"))
        self.mode, self.corner = mode, corner
        self.state: dict | None = None
        self.muted = False
        self.text = ""
        self.large = False
        self._timer = QTimer(self, singleShot=True, interval=SHOW_MS)
        self._timer.timeout.connect(self._shrink)

    # -- Daten -------------------------------------------------------------------------------
    def set_devices(self, status: dict) -> None:
        mice = [d for d in status["devices"] if d["online"] and d.get("mouse")]
        name = (self.state or {}).get("name")
        d = next((x for x in mice if x["name"] == name), mice[0] if mice else None)
        self.state = {**d["mouse"], "name": d["name"]} if d else None
        self.muted = any(x["online"] and (x.get("mic") or {}).get("muted") for x in status["devices"])
        if not self.large:
            self._shrink()

    def event_in(self, e: dict) -> None:
        if e["event"] == "mouse_state":
            self.state = e
            if e["show"]:
                self.pop()
            else:
                self._place()
        elif e["event"] == "mic_state":
            self.muted = bool(e["muted"])
            if e["show"]:
                self.pop(tr("Mikrofon stumm") if self.muted else tr("Mikrofon an"), SHOW_MS)
            else:
                self._place()
        elif e["event"] == "notice":
            self.pop(e["text"])

    def pop(self, text: str = "", ms: int = 0) -> None:
        self.text, self.large = text, True
        self._timer.start(ms or (SHOW_MS * 3 if text else SHOW_MS))
        self._place()

    def _shrink(self) -> None:
        self.text, self.large = "", False
        self._place()

    # -- Anzeige -----------------------------------------------------------------------------
    @staticmethod
    def _font(px: int, bold: bool = False) -> QFont:
        f = QFont()
        f.setPixelSize(px)
        f.setBold(bold)
        return f

    def _small_text(self) -> str:
        s = self.state or {}
        parts = [f"{s['dpi']} DPI"] if s.get("dpi") else []
        return " · ".join(parts + ([s["profile_name"]] if s.get("profile") else [])
                          + ([tr("Mikrofon stumm")] if self.muted else []))  # fmt: skip

    def _place(self) -> None:
        if not (self.large or self.mode == "always" and self._small_text()):
            self.hide()
            return
        if self.text:
            w, h = QFontMetricsF(self._font(26, True)).horizontalAdvance(self.text) + 60, 76
        elif self.large:
            name = QFontMetricsF(self._font(18, True)).horizontalAdvance((self.state or EXAMPLE)["profile_name"])
            w, h = max(300, name + 48), 164
        else:
            w, h = QFontMetricsF(self._font(14)).horizontalAdvance(self._small_text()) + 28, 32
        screen = QGuiApplication.primaryScreen()
        if not screen:
            return
        area = screen.availableGeometry()
        w = min(int(w), area.width())
        gap = MARGIN if self.large else 12
        x = area.left() + gap if "left" in self.corner else area.right() - w - gap if "right" in self.corner else area.center().x() - w // 2
        y = area.top() + gap if "top" in self.corner else area.bottom() - h - gap
        self.setGeometry(x, y, w, h)
        self.show()
        self.raise_()
        self.update()

    def paintEvent(self, _e: QPaintEvent | None) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(BG)
        r = QRectF(self.rect())
        p.drawRoundedRect(r, 14 if self.large else 8, 14 if self.large else 8)

        def line(y: float, h: float, text: str, font: QFont, color: QColor) -> None:
            p.setFont(font)
            p.setPen(color)
            p.drawText(QRectF(10, y, r.width() - 20, h), Qt.AlignmentFlag.AlignCenter, text)

        s = self.state or EXAMPLE
        if self.text:
            line(0, r.height(), self.text, self._font(26, True), FG)
        elif not self.large:
            line(0, r.height(), self._small_text(), self._font(14), FG)
        else:
            line(12, 18, s["name"], self._font(13), DIM)
            line(32, 52, f"{s['dpi'] or '–'} DPI", self._font(40, True), FG)
            p.setPen(Qt.PenStyle.NoPen)
            n = len(s["steps"])
            for i in range(n):
                p.setBrush(ACCENT if i == s["step"] else BAR)
                p.drawRoundedRect(QRectF(r.width() / 2 + (i - n / 2) * 38 + 3, 94, 32, 8), 4, 4)
            line(114, 34, s["profile_name"] if s["profile"] else tr("Profile abgeschaltet"), self._font(18, True), ACCENT if s["profile"] else DIM)
        p.end()


class OverlayProcess:
    """Startet und beendet die Einblendung aus der Oberfläche heraus."""

    def __init__(self) -> None:
        self._proc: QProcess | None = None

    def running(self) -> bool:
        return self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning

    def restart(self, values: dict[str, Any], preview: bool = False) -> None:
        self.stop()
        if values["overlay"] == "off" or not (os.environ.get("DISPLAY") or os.environ.get("QT_QPA_PLATFORM")):
            return
        self._proc = QProcess()
        self._proc.setProcessChannelMode(QProcess.ProcessChannelMode.ForwardedChannels)
        self._proc.start(sys.executable, ["-m", "geartux", "overlay", *(["--preview"] if preview else [])])

    def stop(self) -> None:
        if self._proc and self.running():
            self._proc.terminate()
            if not self._proc.waitForFinished(2000):
                self._proc.kill()
                self._proc.waitForFinished(1000)
        self._proc = None


def run(preview: bool = False) -> int:
    ctypes.CDLL(None).prctl(1, signal.SIGTERM)  # endet mit der Oberfläche, auch wenn die abstürzt
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    if os.environ.get("DISPLAY"):
        os.environ["QT_QPA_PLATFORM"] = "xcb"
    values = prefs.load()
    app = QApplication(sys.argv[:1])
    app.setApplicationName(tr("GearTux Einblendung"))
    app.setQuitOnLastWindowClosed(False)
    api = Api(autostart=False)
    w = Overlay(values["overlay"], values["overlay_corner"])

    def connected(on: bool) -> None:
        if on:
            api.call("status", w.set_devices)
        else:
            w.set_devices({"devices": []})

    def incoming(e: dict) -> None:
        w.event_in(e)
        if e["event"] == "devices":
            api.call("status", w.set_devices)

    api.connected.connect(connected)
    api.message.connect(incoming)
    api.connect_service()
    if preview:
        QTimer.singleShot(400, w.pop)
    return app.exec()
