"""Seite „Einstellungen“."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import QCheckBox, QFormLayout, QFrame, QScrollArea, QSystemTrayIcon, QVBoxLayout, QWidget

from .. import __version__, prefs
from .pages import section
from .widgets import NoWheelCombo, text_label

GROUPS = (
    ("Start", (
        ("autostart", "Beim Anmelden starten",
         "Ohne Autostart wirken Belegungen, Farben und SpaceMouse-Werte erst, wenn du GearTux öffnest."),
        ("window_at_login", "Dabei das Fenster öffnen", "Sonst startet GearTux unauffällig im Hintergrund."),
    )),
    ("Leiste", (
        ("tray", "Symbol im Infobereich anzeigen",
         "Das kleine Symbol zum schnellen Öffnen. Wo es sitzt, bestimmt deine Arbeitsoberfläche."),
        ("close_to_tray", "Beim Schließen im Infobereich weiterlaufen", "Beenden geht dann über das Symbol."),
        ("taskbar", "Fenster in der Leiste neben anderen Programmen zeigen", ""),
    )),
    ("Hinweise", (("battery_warning", "Bei schwachem Akku melden", "Ab 15 %, über das Symbol im Infobereich."),)),
)  # fmt: skip


def can_hide_from_taskbar() -> bool:
    return QGuiApplication.platformName() == "xcb"


class PreferencesPage(QScrollArea):
    def __init__(self, values: dict[str, Any], changed: Callable[[str], None]):
        super().__init__()
        self.values, self._changed = values, changed
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 24)
        lay.setSpacing(0)
        lay.addWidget(text_label("Einstellungen", "title"))
        lay.addWidget(text_label(f"Version {__version__}", "sub"))
        inner = QVBoxLayout()
        inner.setContentsMargins(24, 12, 24, 0)
        inner.setSpacing(16)
        lay.addLayout(inner)
        self.boxes: dict[str, QCheckBox] = {}
        for title, items in GROUPS:
            card, rows = section(title)
            for key, label, help_text in items:
                box = QCheckBox(label)
                box.setChecked(values[key])
                box.toggled.connect(lambda on, key=key: self._set(key, on))
                self.boxes[key] = box
                rows.addWidget(box)
                if help_text:
                    rows.addWidget(text_label(help_text, "hint"))
                if key == "taskbar" and not can_hide_from_taskbar():
                    rows.addWidget(text_label("Unter Wayland lässt sich ein Fenster nicht aus der Leiste nehmen.", "hint"))
            inner.addWidget(card)
        card, rows = section("Einblendung")
        rows.addWidget(text_label("Zeigt auf dem Bildschirm, welche DPI-Stufe und welches Mausprofil gerade gelten und ob das Headset stumm ist.", "hint"))
        form = QFormLayout()
        self.combos: dict[str, NoWheelCombo] = {}
        for key, label in (("overlay", "Anzeigen"), ("overlay_corner", "Wo")):
            combo = self.combos[key] = NoWheelCombo()
            for value, text in prefs.CHOICES[key].items():
                combo.addItem(text, value)
            combo.setCurrentIndex(combo.findData(values[key]))
            combo.currentIndexChanged.connect(lambda _i, key=key, combo=combo: self._set(key, combo.currentData()))
            form.addRow(label, combo)
        rows.addLayout(form)
        inner.addWidget(card)
        self.tray_hint = text_label(
            "Deine Arbeitsoberfläche zeigt gerade keine Symbole im Infobereich. Unter GNOME braucht es dafür die "
            "Erweiterung „AppIndicator“, bei Ubuntu ist sie schon dabei.", "hint")  # fmt: skip
        inner.addWidget(self.tray_hint)
        lay.addStretch()
        self.setWidget(body)
        self.refresh()

    def _set(self, key: str, on: Any) -> None:
        self.values[key] = on
        if key == "tray" and not on:  # sonst wäre das Fenster nicht mehr zu finden
            self.boxes["taskbar"].setChecked(True)
        prefs.save(self.values)
        self.refresh()
        self._changed(key)

    def refresh(self) -> None:
        v = self.values
        self.combos["overlay_corner"].setEnabled(v["overlay"] != "off")
        self.boxes["window_at_login"].setEnabled(v["autostart"])
        self.boxes["close_to_tray"].setEnabled(v["tray"])
        self.boxes["battery_warning"].setEnabled(v["tray"])
        self.boxes["taskbar"].setEnabled(v["tray"] and can_hide_from_taskbar())
        self.tray_hint.setVisible(v["tray"] and not QSystemTrayIcon.isSystemTrayAvailable())
