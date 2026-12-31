"""Seite „Über GearTux“: Fassung, Updates, Hilfe, Datenschutz, Angaben für Fehlermeldungen."""

from __future__ import annotations

import contextlib
import os
import platform
import shutil
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PyQt6.QtCore import PYQT_VERSION_STR, QProcess, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QGuiApplication, QIcon
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from .. import __version__, update
from ..config import config_dir
from ..i18n import LANGUAGE, tr
from .pages import section
from .widgets import text_label

DAY = 24 * 3600 * 1000


def system_report(devices: list[dict]) -> str:
    """Für Fehlermeldungen. Ohne Namen, Adressen und Seriennummern."""
    try:
        distro = platform.freedesktop_os_release().get("PRETTY_NAME", "?")
    except OSError:
        distro = "?"
    desktop, session = os.environ.get("XDG_CURRENT_DESKTOP", "?"), os.environ.get("XDG_SESSION_TYPE", "?")
    return "\n".join([f"GearTux {__version__}", f"System: {distro}, Linux {platform.release()}", f"Desktop: {desktop} ({session})",
                      f"Python {platform.python_version()}, PyQt {PYQT_VERSION_STR}",
                      tr("Geräte: {}", ", ".join(d["name"] for d in devices) or "–")])  # fmt: skip


class AboutPage(QScrollArea):
    found = pyqtSignal(object)  # update.Release, sobald es eine neuere Fassung gibt
    installed = pyqtSignal()
    _checked = pyqtSignal(object, str, bool)
    _progress = pyqtSignal(int)
    _loaded = pyqtSignal(str, str)

    def __init__(self, icon: QIcon, wanted: Callable[[], bool]):
        super().__init__()
        self._wanted, self.devices = wanted, []
        self.release: update.Release | None = None
        self.busy = False  # lädt oder installiert, das Fenster darf dann nicht neu starten
        self._folder = ""
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 24)
        lay.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(24, 18, 0, 0)
        head.setSpacing(0)
        picture = QLabel()
        picture.setPixmap(icon.pixmap(56, 56))
        head.addWidget(picture)
        names = QVBoxLayout()
        names.addWidget(text_label("GearTux", "title"))
        names.addWidget(text_label(f"Version {__version__}", "sub"))
        head.addLayout(names, 1)
        lay.addLayout(head)
        inner = QVBoxLayout()
        inner.setContentsMargins(24, 12, 24, 0)
        inner.setSpacing(16)
        lay.addLayout(inner)

        card, rows = section("Updates")
        self.status = text_label("", "")
        self.notes = text_label("", "hint")
        self.notes.setTextFormat(Qt.TextFormat.PlainText)
        self.notes.hide()
        self.check_button = QPushButton(tr("Jetzt suchen"))
        self.check_button.clicked.connect(lambda: self.check(by_hand=True))
        self.install_button = QPushButton("")
        self.install_button.setObjectName("primary")
        self.install_button.clicked.connect(self.install)
        self.install_button.hide()
        buttons = QHBoxLayout()
        buttons.addWidget(self.install_button)
        buttons.addWidget(self.check_button)
        buttons.addStretch()
        for w in (self.status, self.notes):
            rows.addWidget(w)
        rows.addLayout(buttons)
        inner.addWidget(card)

        card, rows = section(tr("Hilfe"))
        rows.addWidget(text_label(tr("Einstellungen für Mäuse, Tastaturen und Headsets von Logitech und die SpaceMouse Pro von 3Dconnexion.")))
        readme = "README.md" if LANGUAGE == "de" else "README.en.md"
        rows.addWidget(self._links((tr("Anleitung"), f"{update.PROJECT}/blob/main/{readme}"), (tr("Änderungen"), f"{update.PROJECT}/releases"),
                                   (tr("Fehler melden"), f"{update.PROJECT}/issues"), (tr("Quelltext"), update.PROJECT)))  # fmt: skip
        inner.addWidget(card)

        card, rows = section(tr("Angaben für Fehlermeldungen"))
        self.report = text_label("")
        self.report.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rows.addWidget(self.report)
        copy = self.copy_button = QPushButton(tr("Kopieren"))
        copy.clicked.connect(self._copy)
        folder = QPushButton(tr("Ordner mit den Einstellungen öffnen"))
        folder.clicked.connect(self._open_folder)
        buttons = QHBoxLayout()
        buttons.addWidget(copy)
        buttons.addWidget(folder)
        buttons.addStretch()
        rows.addLayout(buttons)
        rows.addWidget(text_label(tr("Der Ordner kann Zugangsdaten und deine Textmakros enthalten. Schicke ihn niemandem."), "hint"))
        inner.addWidget(card)

        card, rows = section(tr("Datenschutz"))
        rows.addWidget(text_label(tr(
            "GearTux sammelt nichts und braucht kein Konto. Ins Internet geht es nur für Updates zu GitHub, abschaltbar unter "
            "Einstellungen. Weitere Verbindungen gibt es nur zu dem, was du selbst auf dem Display einrichtest.")))  # fmt: skip
        inner.addWidget(card)

        card, rows = section(tr("Lizenz"))
        rows.addWidget(text_label(tr("© {} nfsmw15. Freie Software unter der GNU General Public License, Version 3 oder neuer, ohne Gewähr.", "2026")))
        rows.addWidget(text_label(tr("Nutzt {}.", "Python, Qt, PyQt6, Pillow, PyUSB, websocket-client, libusb, spacenavd"), "hint"))
        rows.addWidget(text_label(tr("Ein unabhängiges Projekt, nicht von Logitech oder 3Dconnexion. Die Namen gehören ihren Inhabern."), "hint"))
        rows.addWidget(self._links((tr("Lizenztext"), f"{update.PROJECT}/blob/main/LICENSE")))
        inner.addWidget(card)
        lay.addStretch()
        self.setWidget(body)

        self._checked.connect(self._show_result)
        self._progress.connect(lambda p: self.status.setText(tr("Wird geladen … {} %", p)))
        self._loaded.connect(self._run_installer)
        self._say_idle()
        self.set_devices([])

    @staticmethod
    def _links(*items: tuple[str, str]) -> QLabel:
        w = text_label(" &nbsp;·&nbsp; ".join(f'<a style="color:#4db8ff" href="{url}">{text}</a>' for text, url in items))
        w.setOpenExternalLinks(True)
        return w

    def _say_idle(self) -> None:
        self.status.setText(tr("GearTux sucht nach dem Start und danach täglich nach neuen Fassungen.") if self._wanted()
                            else tr("Die Suche nach Updates ist unter Einstellungen ausgeschaltet."))  # fmt: skip

    def set_devices(self, devices: list[dict]) -> None:
        self.devices = devices
        self.report.setText(system_report(devices))

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.report.text())  # type: ignore[union-attr]
        self.copy_button.setText(tr("Kopiert"))
        QTimer.singleShot(2000, self._copied)

    def _copied(self) -> None:
        self.copy_button.setText(tr("Kopieren"))

    @staticmethod
    def _open_folder() -> None:
        config_dir().mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(config_dir())))

    # -- Updates -----------------------------------------------------------------------------
    def start(self) -> None:
        """Eine Minute nach dem Start, dann ist nach der Anmeldung auch das WLAN da."""
        QTimer.singleShot(60_000, self._daily)
        timer = QTimer(self, interval=DAY)
        timer.timeout.connect(self._daily)
        timer.start()

    def _daily(self) -> None:
        if self._wanted():
            self.check()

    def refresh(self) -> None:
        if not self.release and not self.busy and self.check_button.isEnabled():
            self._say_idle()

    def _background(self, work: Callable[[], None]) -> None:
        def run() -> None:
            with contextlib.suppress(RuntimeError):  # Fenster inzwischen zu
                work()

        threading.Thread(target=run, daemon=True).start()

    def check(self, by_hand: bool = False) -> None:
        if self.busy or not self.check_button.isEnabled():
            return
        self.check_button.setEnabled(False)
        self.status.setText(tr("Suche nach Updates …"))

        def work() -> None:
            try:
                self._checked.emit(update.find(), "", by_hand)
            except update.Problem as e:
                self._checked.emit(None, str(e), by_hand)

        self._background(work)

    def _show_result(self, release: Any, error: str, by_hand: bool) -> None:
        self.check_button.setEnabled(True)
        if error:
            if by_hand:
                self.status.setText(error)
            elif not self.release:
                self._say_idle()
            return
        self.release = release
        self.notes.setVisible(bool(release and release.notes))
        self.install_button.setVisible(bool(release))
        if not release:
            self.status.setText(tr("GearTux ist aktuell."))
            return
        self.status.setText(tr("Version {} ist da.", release.version))
        self.notes.setText(release.notes)
        self.install_button.setText(tr("Aktualisieren") if update.can_install() else tr("Zum Download"))
        self.found.emit(release)

    def install(self) -> None:
        release = self.release
        if not release or self.busy:
            return
        if not update.can_install():
            QDesktopServices.openUrl(QUrl(f"{update.PROJECT}/releases/tag/v{release.version}"))
            return
        self._set_busy(True)
        self.status.setText(tr("Wird geladen … {} %", 0))
        self._folder = folder = tempfile.mkdtemp(prefix="geartux-")

        def work() -> None:
            try:
                self._loaded.emit(str(update.download(release, Path(folder), self._progress.emit)), "")
            except update.Problem as e:
                self._loaded.emit("", str(e))
            except OSError as e:
                self._loaded.emit("", tr("Speichern nicht möglich: {}", e.strerror))

        self._background(work)

    def _set_busy(self, on: bool) -> None:
        self.busy = on
        self.install_button.setEnabled(not on)
        self.check_button.setEnabled(not on)

    def _run_installer(self, path: str, error: str) -> None:
        if error or not self.release:
            self._finish(error)
            return
        self.status.setText(tr("Wird installiert. Das System fragt nach deinem Passwort …"))
        p = self._process = QProcess(self)
        p.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        p.finished.connect(lambda code, _s: self._installed(code, bytes(p.readAll()).decode("utf-8", "replace").strip()))
        p.errorOccurred.connect(lambda e: self._installed(127, "") if e == QProcess.ProcessError.FailedToStart else None)
        p.start("pkexec", [str(update.HELPER), path, self.release.sha256])

    def _installed(self, code: int, output: str) -> None:
        if code == 0:
            self._finish(tr("Installiert. GearTux startet neu …"))
            self.install_button.hide()
            self.installed.emit()
        elif code == 126:
            self._finish(tr("Abgebrochen. Es wurde nichts geändert."))
        else:
            self._finish(tr("Die Installation hat nicht geklappt.") + (f"\n{output}" if output else ""))

    def _finish(self, text: str) -> None:
        shutil.rmtree(self._folder, ignore_errors=True)
        self._set_busy(False)
        self.status.setText(text)
