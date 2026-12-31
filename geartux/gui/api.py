"""Verbindung der Oberfläche zum Dienst, ohne die Oberfläche zu blockieren."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QObject, QProcess, QTimer, pyqtSignal
from PyQt6.QtNetwork import QLocalSocket

from .. import prefs
from ..config import socket_path
from ..i18n import tr


class Api(QObject):
    message = pyqtSignal(dict)
    connected = pyqtSignal(bool)
    failed = pyqtSignal(str)

    def __init__(self, autostart: bool = True) -> None:
        super().__init__()
        self._autostart = autostart
        self._id = 0
        self._waiting: dict[int, tuple[Callable[[Any], None] | None, Callable[[str], None] | None]] = {}
        self._buf = b""
        self._sock = QLocalSocket(self)
        self._sock.connected.connect(self._on_connected)
        self._sock.disconnected.connect(self._on_lost)
        self._sock.readyRead.connect(self._read)
        self._sock.errorOccurred.connect(lambda _e: self._on_lost())
        self._retry = QTimer(self, interval=1000, singleShot=True)
        self._retry.timeout.connect(self.connect_service)

    @property
    def online(self) -> bool:
        return self._sock.state() == QLocalSocket.LocalSocketState.ConnectedState

    def connect_service(self) -> None:
        if self._sock.state() == QLocalSocket.LocalSocketState.UnconnectedState:
            self._sock.connectToServer(str(socket_path()))

    def _on_connected(self) -> None:
        self.call("subscribe")
        self.connected.emit(True)

    def _on_lost(self) -> None:
        self._buf = b""
        self._waiting.clear()
        self.connected.emit(False)
        if self._autostart:  # nur einmal versuchen, danach still auf den Dienst warten
            self._autostart = False
            prefs.want_service()
            QProcess.startDetached("systemctl", ["--user", "start", "geartux.service"])
        self._retry.start()

    def call(self, method: str, done: Callable[[Any], None] | None = None,
             fail: Callable[[str], None] | None = None, **params: Any) -> None:  # fmt: skip
        if not self.online:
            (fail or self.failed.emit)(tr("Keine Verbindung zum Dienst"))
            return
        self._id += 1
        self._waiting[self._id] = (done, fail)
        self._sock.write(json.dumps({"id": self._id, "method": method, "params": params}).encode() + b"\n")

    def _read(self) -> None:
        self._buf += bytes(self._sock.readAll())
        *lines, self._buf = self._buf.split(b"\n")
        for line in lines:
            msg = json.loads(line)
            if "event" in msg:
                self.message.emit(msg)
                continue
            done, fail = self._waiting.pop(msg.get("id"), (None, None))
            if "error" in msg:
                (fail or self.failed.emit)(msg["error"])
            elif done:
                done(msg["result"])
