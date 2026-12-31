"""Hauptfenster."""

from __future__ import annotations

import ctypes
import json
import os
import re
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QByteArray, QProcess, QSize, Qt, QTimer
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, i18n, prefs
from ..config import adopt_old_name, socket_path
from ..i18n import tr
from .about import AboutPage
from .api import Api
from .notify import Notifier
from .overlay import OverlayProcess
from .pages import DisplayPage, KeysPage, Page, ProfilePage, SettingsPage, TestPage
from .preferences import PreferencesPage, can_hide_from_taskbar
from .sound import SoundPage
from .widgets import KeyRecorder, gear_icon, info_icon, speaker_icon, text_label

STYLE = """
* { font-size: 14px; }
QMainWindow, QWidget { background: #14181e; color: #e8ebef; }
QLabel, QCheckBox { background: transparent; }
#side { background: #0f1217; }
QListWidget { background: #0f1217; border: none; outline: none; padding: 8px; }
QListWidget::item { padding: 11px 12px; border-radius: 7px; margin-bottom: 3px; }
QListWidget::item:selected { background: #243447; color: #ffffff; }
QListWidget::item:hover:!selected { background: #191e26; }
#brand { font-size: 19px; font-weight: 600; padding: 18px 20px 6px 20px; }
#issues { color: #ffc46b; padding: 10px 18px; }
#other { color: #97a1ae; padding: 4px 18px 16px 18px; font-size: 12px; }
#title { font-size: 21px; font-weight: 600; padding: 18px 24px 2px 24px; }
#sub { color: #97a1ae; padding: 0 24px 10px 24px; }
#h2 { font-size: 15px; font-weight: 600; }
#hint { color: #97a1ae; font-size: 13px; }
#card, #card QWidget { background: #1b2129; }
#card { border-radius: 10px; }
#card QLabel { background: transparent; }
QTabWidget::pane { border: none; border-top: 1px solid #2a323d; }
QTabBar { background: transparent; border: none; qproperty-drawBase: 0; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 12px; margin: 2px; }
QScrollBar::handle { background: #3a4654; border-radius: 4px; min-height: 30px; min-width: 30px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QCheckBox::indicator { width: 18px; height: 18px; border: 1px solid #5a6675; border-radius: 4px; background: #12161b; }
QCheckBox::indicator:checked { background: #4db8ff; border-color: #4db8ff; image: url(CHECK); }
QCheckBox::indicator:focus { border: 1px solid #ffffff; }
QListWidget::indicator { width: 18px; height: 18px; border: 1px solid #8a97a6; border-radius: 4px; background: #12161b; }
QListWidget::indicator:checked { background: #4db8ff; border-color: #4db8ff; image: url(CHECK); }
#checks, #card #entries { background: #12161b; border: 1px solid #38434f; border-radius: 6px; padding: 4px; }
#checks::item, #entries::item { padding: 6px 10px; }
QDialog QLineEdit { background: #12161b; border: 1px solid #38434f; border-radius: 6px; padding: 6px 9px; }
QTabBar::tab { padding: 9px 16px; color: #97a1ae; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: #ffffff; border-bottom: 2px solid #4db8ff; }
#card QPushButton, QPushButton { background: #2a333f; border: 1px solid #38434f; border-radius: 6px; padding: 7px 14px; }
#card QPushButton:hover, QPushButton:hover { background: #344050; }
#card QPushButton:checked, QPushButton:checked { background: #1d4d70; border-color: #4db8ff; }
#card QPushButton:disabled, QPushButton:disabled { color: #67717e; background: #20262e; }
#card QPushButton#primary, QPushButton#primary { background: #4db8ff; border-color: #4db8ff; color: #08131c; font-weight: 600; }
#card QPushButton#primary:disabled, QPushButton#primary:disabled { background: #2a3a47; border-color: #2a3a47; color: #7b8896; }
#card QPushButton#gkey { text-align: left; }
QPushButton#sidebutton { background: transparent; border: none; border-top: 1px solid #2a323d; border-radius: 0; text-align: left; padding: 14px 20px; }
QPushButton#sidebutton:hover { background: #191e26; }
QPushButton#sidebutton:checked { background: #243447; }
QCheckBox:disabled { color: #67717e; }
QPushButton:focus, QComboBox:focus, QSpinBox:focus, QLineEdit:focus { border: 1px solid #4db8ff; }
#card QLineEdit, #card QPlainTextEdit, #card QSpinBox, #card QComboBox, QComboBox { background: #12161b; border: 1px solid #38434f; border-radius: 6px; padding: 6px 9px; }
QComboBox QAbstractItemView { background: #12161b; selection-background-color: #243447; }
QMenu { background: #1b2129; border: 1px solid #38434f; padding: 5px; }
QMenu::item { padding: 8px 18px; border-radius: 5px; }
QMenu::item:selected { background: #243447; }
QMenu::item:disabled { color: #97a1ae; }
QProgressBar { background: #262e39; border: none; border-radius: 4px; max-height: 12px; }
QProgressBar::chunk { background: #4db8ff; border-radius: 4px; }
QSlider { min-height: 22px; }
QSlider::groove:horizontal { height: 5px; background: #323c48; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #4db8ff; border-radius: 2px; }
QSlider::handle:horizontal { width: 16px; height: 16px; margin: -6px 0; background: #e8ebef; border-radius: 8px; }
#card QLabel#tile { background: #262e39; border-radius: 6px; padding: 4px; }
#card QLabel#tile[state="down"] { background: #4db8ff; color: #08131c; }
#card QLabel#tile[state="ok"] { background: #1f5c3b; color: #d9ffe8; }
#card QFrame#area { background: #12161b; border: 1px dashed #4a5664; border-radius: 8px; }
#card QFrame#area:focus { border: 1px solid #4db8ff; }
#toast { background: #5b2a26; color: #ffe1dd; padding: 11px 24px; }
""".replace("CHECK", (Path(__file__).parent / "check.png").as_posix())


class DeviceView(QWidget):
    def __init__(self, api: Api, dev: dict, layout: str):
        super().__init__()
        self.dev_id, self.dev_name = dev["id"], dev["name"]
        self.kind_of = structure(dev)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(text_label(dev["name"], "title"))
        self.sub = text_label(describe(dev), "sub")
        lay.addWidget(self.sub)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(SettingsPage(api, dev), tr("Einstellungen"))
        if dev["bindable"]:
            self.tabs.addTab(KeysPage(api, dev, layout), tr("G-Tasten") if dev["banks"] else tr("Tasten"))
        if dev["onboard"]:
            self.tabs.addTab(ProfilePage(api, dev), tr("Mausprofile"))
        if dev["lcd"]:
            self.tabs.addTab(DisplayPage(api, dev), "Display")
        if dev["keys"] or dev.get("mic") or dev["kind"] in ("mouse", "keyboard") or any(c["kind"] in ("color", "effect") for c in dev["controls"]):
            self.tabs.addTab(TestPage(api, dev), "Test")
        self.tabs.currentChanged.connect(lambda _i: self.activate(True))
        lay.addWidget(self.tabs)

    def pages(self) -> list[Page]:
        return [self.tabs.widget(i) for i in range(self.tabs.count())]  # type: ignore[misc]

    def activate(self, visible: bool) -> None:
        # erst die verdeckten abmelden: so endet der Testmodus, bevor eine andere Seite ihn braucht
        for p in sorted(self.pages(), key=lambda p: p is self.tabs.currentWidget()):
            p.on_show(visible and p is self.tabs.currentWidget())

    def event_in(self, e: dict) -> None:
        if e.get("device") == self.dev_id:
            for p in self.pages():
                p.on_event(e)


def structure(dev: dict) -> tuple:
    return tuple(c["id"] for c in dev["controls"]), dev["onboard"], tuple(dev["keys"])


def describe(d: dict) -> str:
    parts = [tr("Verbunden") if d["online"] else tr("Nicht erreichbar"), *([tr("per Funk")] if d["wireless"] else [])]
    b = d["battery"]
    if b and b["percent"] is not None:
        parts.append(tr("Akku {} %", b['percent']) + (tr(", lädt") if b["charging"] else ""))
    if m := d.get("mouse"):
        parts += [m["profile_name"]] if m["profile"] else []
        parts += [f"{m['dpi']} DPI"] if m["dpi"] else []
    if d["online"] and (m := d.get("mic")):
        parts.append(tr("Mikrofon stumm") if m["muted"] else tr("Mikrofon an") if m["muted"] is False else tr("Mikrofon: kurz sprechen"))
    return " · ".join(parts)


def battery_lines(devices: list[dict]) -> list[str]:
    """Je Gerät mit Akku eine Zeile. Der letzte Stand eines ausgeschalteten Geräts wäre irreführend."""
    out = []
    for d in devices:
        b = d["battery"]
        if b and not d["online"]:
            out.append(tr("{}: aus", d['name']))
        elif b and b["percent"] is not None:
            out.append(f"{d['name']}: {b['percent']} %" + (tr(", lädt") if b["charging"] else ""))
    return out


class Window(QMainWindow):
    def __init__(self, api: Api, demo: bool = False, values: dict[str, Any] | None = None):
        super().__init__()
        self.api = api
        self.prefs = values or dict(prefs.DEFAULTS, tray=False)
        self._warned: set[str] = set()
        self.overlay = OverlayProcess()
        self.notifier = Notifier(self)
        self._quitting = False
        self.restart = False  # nach dem Schließen mit der neuen Fassung weitermachen
        self._new_seen = self._announced = ""
        self._may_restart_service = not demo
        self._last = ("", "")  # zuletzt gezeigtes Gerät und dessen Reiter
        if not demo:
            self._update_timer = QTimer(self, interval=15000)
            self._update_timer.timeout.connect(self._check_update)
            self._update_timer.start()
        self.tray = QSystemTrayIcon(self.app_icon(), self)
        self.tray.setToolTip("GearTux")
        self.tray_menu = QMenu()
        self.tray_batteries: list[QAction] = []
        self.tray_menu.addAction(tr("GearTux öffnen")).triggered.connect(self.bring_up)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction(tr("Beenden")).triggered.connect(self.quit)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self._tray_clicked)
        self.tray.setVisible(self.prefs["tray"])
        self.setWindowTitle("GearTux" + (tr(" – Demo mit simulierten Geräten") if demo else ""))
        self.resize(1080, 800)
        self.views: dict[str, DeviceView] = {}
        self.layout_name = "de"

        side = QWidget()
        side.setObjectName("side")
        side.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        side.setFixedWidth(270)
        s = QVBoxLayout(side)
        s.setContentsMargins(0, 0, 0, 0)
        s.addWidget(text_label("GearTux", "brand"))
        self.list = QListWidget()
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.currentItemChanged.connect(lambda cur, _old: self._select(cur))
        s.addWidget(self.list, 1)
        self.issues = text_label("", "issues")
        self.other = text_label("", "other")
        s.addWidget(self.issues)
        s.addWidget(self.other)
        self.sound_button = QPushButton(speaker_icon(), tr(" Ton"))
        self.sound_button.setObjectName("sidebutton")
        self.sound_button.setIconSize(QSize(20, 20))
        self.sound_button.setCheckable(True)
        self.sound_button.clicked.connect(self._show_sound)
        s.addWidget(self.sound_button)
        self.prefs_button = QPushButton(gear_icon(), tr(" Einstellungen"))
        self.prefs_button.setObjectName("sidebutton")
        self.prefs_button.setIconSize(QSize(20, 20))
        self.prefs_button.setCheckable(True)
        self.prefs_button.clicked.connect(self._show_prefs)
        s.addWidget(self.prefs_button)
        self.about_button = QPushButton(info_icon(), tr(" Über GearTux"))
        self.about_button.setObjectName("sidebutton")
        self.about_button.setIconSize(QSize(20, 20))
        self.about_button.setCheckable(True)
        self.about_button.clicked.connect(self._show_about)
        s.addWidget(self.about_button)

        self.stack = QStackedWidget()
        self.empty = QLabel()
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty.setMargin(60)
        self.stack.addWidget(self.empty)
        self.prefs_page = PreferencesPage(self.prefs, self._prefs_changed)
        self.stack.addWidget(self.prefs_page)
        self.about_page = AboutPage(self.app_icon(), lambda: self.prefs["updates"])
        self.about_page.found.connect(self._update_found)
        self.about_page.installed.connect(lambda: self._check_update(installed=True))
        self.stack.addWidget(self.about_page)
        self.sound_page = SoundPage(api)
        self.stack.addWidget(self.sound_page)
        if not demo:
            self.about_page.start()
        self.toast = text_label("", "toast")
        self.toast.hide()
        self._toast_timer = QTimer(self, singleShot=True, interval=8000)
        self._toast_timer.timeout.connect(self.toast.hide)

        root = QWidget()
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        h.addWidget(side)
        right = QVBoxLayout()
        right.setSpacing(0)
        right.addWidget(self.stack, 1)
        right.addWidget(self.toast)
        h.addLayout(right, 1)
        self.setCentralWidget(root)

        api.connected.connect(self._connected)
        api.failed.connect(self._fail)
        api.message.connect(self._event)
        self._connected(False)
        self.list.itemClicked.connect(self._select)


    # -- Fenster und Leiste ------------------------------------------------------------------
    @staticmethod
    def app_icon() -> QIcon:
        return QIcon.fromTheme("geartux", QIcon(str(Path(__file__).parent / "icon.png")))

    def _tray_clicked(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.isVisible() and not self.isMinimized() and self.isActiveWindow():
                self.hide()
            else:
                self.bring_up()

    def bring_up(self) -> None:
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def _check_update(self, installed: bool = False) -> None:
        """Nach einem Update läuft hier noch die alte Fassung. installed: die neue ist sicher vollständig auf der Platte."""
        new = installed_version()
        seen, self._new_seen = self._new_seen, new
        if new == __version__ or not (installed or seen == new) or self.about_page.busy:
            return
        typing = QApplication.focusWidget()
        busy = typing.isModified() if isinstance(typing, QLineEdit) else typing.document().isModified() if isinstance(typing, QPlainTextEdit) else False
        if busy and self.isActiveWindow() or QApplication.activeModalWidget() or QApplication.activePopupWidget():
            return  # der Zeitgeber versucht es wieder
        self._start_again()

    def place(self) -> dict[str, Any]:
        """Damit das Fenster nach dem Neustart aussieht wie vorher."""
        self._remember()
        return {"visible": self.isVisible(), "minimized": self.isMinimized(), "geometry": bytes(self.saveGeometry().toHex()).decode(), "last": self._last}

    def _remember(self) -> None:
        if isinstance(v := self.stack.currentWidget(), DeviceView) and (dev := next((k for k, x in self.views.items() if x is v), "")):
            self._last = (dev, v.tabs.tabText(v.tabs.currentIndex()))

    def take_place(self, place: dict[str, Any]) -> None:
        self.restoreGeometry(QByteArray.fromHex(place["geometry"].encode()))
        self._last = (place["last"][0], place["last"][1])

    def quit(self) -> None:
        self._quitting = True
        self.close()

    def _start_again(self) -> None:
        self.last_place = self.place()
        self.restart = True
        self.quit()

    def _prefs_changed(self, key: str) -> None:
        if key == "language":  # der Dienst folgt, sobald das neue Fenster den Unterschied bemerkt
            if i18n.choose() != i18n.LANGUAGE:
                QTimer.singleShot(0, self._start_again)
            return
        if key.startswith("overlay"):
            self.overlay.restart(self.prefs, preview=True)
        self.tray.setVisible(self.prefs["tray"])
        self._apply_taskbar()

    def _apply_taskbar(self) -> None:
        """Nur X11 kennt „nicht in der Leiste zeigen“. Der Wunsch geht an den Fenstermanager."""
        if can_hide_from_taskbar() and self.isVisible():
            skip_taskbar(int(self.winId()), not self.prefs["taskbar"])

    def _update_found(self, release: Any) -> None:
        self.about_button.setText(tr(" Update auf {}", release.version))
        self.about_button.setStyleSheet("color: #4db8ff;")
        looking = self.isActiveWindow() and self.stack.currentWidget() is self.about_page
        if release.version != self._announced and not looking:
            self._announced = release.version
            self._notify(tr("Neue Version von GearTux"), tr("Version {} ist da.", release.version), self._open_about)

    def _open_about(self) -> None:
        self.bring_up()
        self._show_about()

    def _notify(self, title: str, text: str, clicked: Callable[[], None]) -> None:
        if not self.notifier.show(title, text, clicked) and self.tray.isVisible():
            self.tray.showMessage(title, text, self.app_icon())

    def _show_about(self) -> None:
        self.about_page.refresh()
        self._show_side(self.about_page)

    def _show_sound(self) -> None:
        self.sound_page.refresh()
        self._show_side(self.sound_page)

    def _show_prefs(self) -> None:
        self.prefs_page.refresh()
        self._show_side(self.prefs_page)

    def _show_side(self, page: QWidget) -> None:
        old = self.stack.currentWidget()
        if isinstance(old, DeviceView):
            old.activate(False)
        self.list.blockSignals(True)
        self.list.setCurrentRow(-1)
        self.list.blockSignals(False)
        self.prefs_button.setChecked(page is self.prefs_page)
        self.about_button.setChecked(page is self.about_page)
        self.sound_button.setChecked(page is self.sound_page)
        self.stack.setCurrentWidget(page)

    def showEvent(self, e: Any) -> None:
        super().showEvent(e)
        if isinstance(v := self.stack.currentWidget(), DeviceView):
            v.activate(True)
        QTimer.singleShot(100, self._apply_taskbar)

    def hideEvent(self, e: Any) -> None:
        # Unsichtbar darf kein Tastentest weiterlaufen, sonst blieben die G-Tasten stumm
        if isinstance(v := self.stack.currentWidget(), DeviceView):
            v.activate(False)
        super().hideEvent(e)

    def _warn_battery(self, devices: list[dict]) -> None:
        for d in devices:
            b = d["battery"]
            if not d["online"] or not b or b["percent"] is None:
                continue
            if b["charging"] or b["percent"] > 20:
                self._warned.discard(d["id"])
            elif b["percent"] <= 15 and d["id"] not in self._warned and self.prefs["battery_warning"]:
                self._warned.add(d["id"])
                self._notify(tr("Akku fast leer"), tr("{}: noch {} %", d['name'], b['percent']), self.bring_up)

    def _show_batteries(self, devices: list[dict]) -> None:
        """Akkustände am Leistensymbol: als Hinweis beim Darüberfahren und im Menü, denn GNOME zeigt keine Hinweise."""
        lines = battery_lines(devices)
        if lines == [a.text() for a in self.tray_batteries]:
            return
        self.tray.setToolTip("\n".join(["GearTux", *lines]))
        for a in self.tray_batteries:
            self.tray_menu.removeAction(a)
            a.deleteLater()
        self.tray_batteries = []
        first = self.tray_menu.actions()[0]
        for text in lines:
            a = QAction(text, self.tray_menu)
            a.setEnabled(False)
            self.tray_menu.insertAction(first, a)
            self.tray_batteries.append(a)

    def _fail(self, text: str) -> None:
        self.toast.setText(text)
        self.toast.show()
        self._toast_timer.start()

    def _connected(self, on: bool) -> None:
        if on:
            self.empty.setText(tr("Geräte werden gesucht …"))
            self._reload()
        else:
            self._sync({"devices": [], "issues": [], "unsupported": [], "layout": "de"})
            self.empty.setText(tr("Der GearTux-Dienst wird gestartet …"))

    def _reload(self) -> None:
        self.api.call("status", self._sync)

    def _event(self, e: dict) -> None:
        if e["event"] in ("devices", "mouse_state", "mic_state"):
            self._reload()
        for v in self.views.values():
            v.event_in(e)

    def _sync(self, st: dict) -> None:
        if st.get("version", __version__) != __version__:
            QTimer.singleShot(0, lambda: self._check_update(installed=True))
        elif st.get("language", i18n.LANGUAGE) != i18n.LANGUAGE and self._may_restart_service:
            self._may_restart_service = False  # hilft es nicht, bleibt es dabei
            QProcess.startDetached("systemctl", ["--user", "restart", "geartux.service"])
        self._remember()
        self.layout_name = KeyRecorder.layout_name = st["layout"]
        self._warn_battery(st["devices"])
        self._show_batteries(st["devices"])
        ids = [d["id"] for d in st["devices"]]
        for gone in [i for i in self.views if i not in ids]:
            v = self.views.pop(gone)
            self.stack.removeWidget(v)
            v.deleteLater()
        current = self.list.currentItem().data(Qt.ItemDataRole.UserRole) if self.list.currentItem() else self._last[0]
        self.list.blockSignals(True)
        self.list.clear()
        for d in st["devices"]:
            item = QListWidgetItem(self._list_text(d))
            item.setData(Qt.ItemDataRole.UserRole, d["id"])
            self.list.addItem(item)
            if d["id"] in self.views:
                self.views[d["id"]].sub.setText(describe(d))
        self.list.blockSignals(False)
        self.issues.setText("\n".join(st["issues"]))
        self.issues.setVisible(bool(st["issues"]))
        self.other.setText(tr("Erkannt, aber nicht steuerbar:\n") + "\n".join(st["unsupported"]))
        self.other.setVisible(bool(st["unsupported"]))
        self.about_page.set_devices(st["devices"])
        if self.stack.currentWidget() in (self.prefs_page, self.about_page, self.sound_page):
            pass  # die Seite bleibt offen, auch wenn sich Geräte ändern
        elif ids:
            self.list.setCurrentRow(ids.index(current) if current in ids else 0)
        else:
            self.empty.setText(tr("Keine Logitech-Geräte gefunden.\n\nGerät anstecken oder einschalten, es erscheint dann von selbst."))
            self.stack.setCurrentWidget(self.empty)

    def _list_text(self, d: dict) -> str:
        """Umbruch nur zwischen Wörtern des Namens und ganzen Angaben. Qt kürzt sonst mit "…"."""
        fm = self.list.fontMetrics()
        width = 270 - 2 * 8 - 2 * 12 - 12  # Leiste ohne Ränder und senkrechten Rollbalken
        lines: list[str] = []
        for sep, text in ((" ", d["name"]), (" · ", describe(d))):
            line = ""
            for part in text.split(sep):
                if line and fm.horizontalAdvance(line + sep + part) > width:
                    lines.append(line)
                    line = part
                else:
                    line = line + sep + part if line else part
            lines.append(line)
        return "\n".join(lines)

    def _select(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        dev_id = item.data(Qt.ItemDataRole.UserRole)
        self.api.call("device", self._open, lambda _m: None, dev_id=dev_id)

    def _open(self, dev: dict) -> None:
        item = self.list.currentItem()
        if not item or item.data(Qt.ItemDataRole.UserRole) != dev["id"]:
            return
        v = self.views.get(dev["id"])
        if v and v.kind_of != structure(dev):  # z. B. erst nach dem Aufwachen vollständig gelesen
            self.stack.removeWidget(v)
            v.deleteLater()
            v = None
        if not v:
            v = self.views[dev["id"]] = DeviceView(self.api, dev, self.layout_name)
            self.stack.addWidget(v)
            if self._last[0] == dev["id"]:
                v.tabs.setCurrentIndex(max(0, next((i for i in range(v.tabs.count()) if v.tabs.tabText(i) == self._last[1]), 0)))
        old = self.stack.currentWidget()
        self.prefs_button.setChecked(False)
        self.about_button.setChecked(False)
        self.sound_button.setChecked(False)
        if old is v:
            return
        if isinstance(old, DeviceView):
            old.activate(False)
        self.stack.setCurrentWidget(v)
        v.activate(self.isVisible())

    def closeEvent(self, e: Any) -> None:
        if self.prefs["tray"] and QSystemTrayIcon.isSystemTrayAvailable():
            stay = self.prefs["close_to_tray"]
        else:
            stay = self.overlay.running()  # ohne Symbol weiter für die Einblendung da, erneutes Öffnen holt das Fenster
        if stay and not self._quitting:
            e.ignore()
            self.hide()
            return
        self.tray.hide()
        self.overlay.stop()
        self.api.blockSignals(True)
        super().closeEvent(e)
        QApplication.quit()


def skip_taskbar(window: int, skip: bool) -> None:
    """_NET_WM_STATE nach der EWMH-Regel: eine Nachricht an das Wurzelfenster."""
    try:
        x = ctypes.CDLL("libX11.so.6")
    except OSError:
        return
    x.XOpenDisplay.restype = ctypes.c_void_p
    x.XDefaultRootWindow.restype = x.XInternAtom.restype = ctypes.c_ulong
    x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x.XDefaultRootWindow.argtypes = x.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.c_void_p]
    display = x.XOpenDisplay(None)
    if not display:
        return

    class ClientMessage(ctypes.Structure):
        _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                    ("display", ctypes.c_void_p), ("window", ctypes.c_ulong), ("message_type", ctypes.c_ulong),
                    ("format", ctypes.c_int), ("data", ctypes.c_long * 5), ("pad", ctypes.c_long * 24)]  # fmt: skip

    def atom(name: bytes) -> int:
        return x.XInternAtom(display, name, 0)

    data = (ctypes.c_long * 5)(int(skip), atom(b"_NET_WM_STATE_SKIP_TASKBAR"), atom(b"_NET_WM_STATE_SKIP_PAGER"), 1, 0)
    msg = ClientMessage(33, 0, 1, display, window, atom(b"_NET_WM_STATE"), 32, data)
    x.XSendEvent(display, x.XDefaultRootWindow(display), 0, (1 << 19) | (1 << 20), ctypes.byref(msg))
    x.XCloseDisplay(display)


def installed_version() -> str:
    try:
        text = (Path(__file__).parent.parent / "__init__.py").read_text(encoding="utf-8")
    except OSError:  # gerade wird ausgetauscht oder entfernt
        return __version__
    m = re.search(r'^__version__ = "([^"]+)"', text, re.MULTILINE)
    return m[1] if m else __version__


def _instance_socket() -> str:
    return str(socket_path().with_name("geartux-gui.sock"))


def already_running(show: bool) -> bool:
    """Läuft das Fenster schon (z. B. nur als Symbol)? Dann holt der zweite Start es nach vorn."""
    s = QLocalSocket()
    s.connectToServer(_instance_socket())
    if not s.waitForConnected(500):
        return False
    s.write(b"show" if show else b"-")
    s.waitForBytesWritten(500)
    s.disconnectFromServer()
    return True


def listen(w: Window) -> QLocalServer:
    server = QLocalServer(w)
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    QLocalServer.removeServer(_instance_socket())
    server.listen(_instance_socket())

    def incoming() -> None:
        while c := server.nextPendingConnection():
            c.readyRead.connect(lambda c=c: w.bring_up() if bytes(c.readAll()) == b"show" else None)
            c.disconnected.connect(c.deleteLater)

    server.newConnection.connect(incoming)
    return server


def run(demo: bool = False, login: bool = False) -> int:
    if not demo:
        adopt_old_name()
        if i18n.adopt_desktop():
            os.execv(sys.executable, [sys.executable, "-m", "geartux", "gui", *(["--login"] if login else [])])
    place = json.loads(os.environ.pop("GEARTUX_PLACE", "null"))  # Neustart nach einem Update
    values = prefs.load()
    if login and not (values["autostart"] and (values["tray"] or values["window_at_login"] or values["overlay"] != "off")):
        return 0
    app = QApplication(sys.argv[:1])
    app.setApplicationName("GearTux")
    app.setDesktopFileName("geartux")
    app.setWindowIcon(Window.app_icon())
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    proc = None
    if demo:
        os.environ["GEARTUX_SOCKET"] = os.path.join(tempfile.mkdtemp(prefix="geartux-"), "demo.sock")
        proc = QProcess()
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.ForwardedChannels)
        proc.start(sys.executable, ["-m", "geartux", "daemon", "--demo"])
    elif already_running(show=not login or values["window_at_login"]):
        return 0
    api = Api(autostart=not demo)
    w = Window(api, demo, dict(prefs.DEFAULTS, tray=False) if demo else values)
    if not demo:
        listen(w)
        w.overlay.restart(values)
    if place:
        w.take_place(place)
    if place["visible"] if place else not login or values["window_at_login"]:
        w.showMinimized() if place and place["minimized"] else w.show()
    api.connect_service()
    code = app.exec()
    if proc:
        proc.terminate()
        proc.waitForFinished(5000)
    if w.restart:
        os.environ["GEARTUX_PLACE"] = json.dumps(w.last_place)
        os.execv(sys.executable, [sys.executable, "-m", "geartux", "gui"])
    return code
