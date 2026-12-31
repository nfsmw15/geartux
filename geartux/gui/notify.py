"""Meldungen auf dem Desktop, unabhängig vom Symbol im Infobereich."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QMetaType, QObject, pyqtSlot
from PyQt6.QtDBus import QDBus, QDBusArgument, QDBusConnection, QDBusMessage

NAME, PATH = "org.freedesktop.Notifications", "/org/freedesktop/Notifications"


def _typed(value: object, kind: QMetaType.Type) -> QDBusArgument:
    a = QDBusArgument()
    a.add(value, kind.value)
    return a


class Notifier(QObject):
    def __init__(self, parent: QObject):
        super().__init__(parent)
        self._bus = QDBusConnection.sessionBus()
        self._clicks: dict[int, Callable[[], None]] = {}
        self._bus.connect(NAME, PATH, NAME, "ActionInvoked", self._clicked)

    def show(self, title: str, text: str, clicked: Callable[[], None]) -> bool:
        """False, wenn der Desktop keine Meldungen annimmt."""
        m = QDBusMessage.createMethodCall(NAME, PATH, NAME, "Notify")
        m.setArguments(["GearTux", _typed(0, QMetaType.Type.UInt), "geartux", title, text,
                        _typed(["default", "GearTux"], QMetaType.Type.QStringList), {"desktop-entry": "geartux"}, _typed(-1, QMetaType.Type.Int)])  # fmt: skip
        answer = self._bus.call(m, QDBus.CallMode.Block, 2000)
        if answer.type() != QDBusMessage.MessageType.ReplyMessage:
            return False
        self._clicks[answer.arguments()[0]] = clicked
        return True

    @pyqtSlot(QDBusMessage)
    def _clicked(self, m: QDBusMessage) -> None:
        if m.arguments() and (do := self._clicks.pop(m.arguments()[0], None)):
            do()
