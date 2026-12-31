"""Bausteine: Eingaben für Einstellungen, Farb- und Effektwahl, Tastenaufnahme."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QEvent, QPointF, QRectF, QSignalBlocker, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QKeyEvent, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PyQt6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .. import keys, tools
from ..i18n import tr
from ..space import FUNCTIONS


def text_label(text: str, name: str = "") -> QLabel:
    w = QLabel(text)
    w.setWordWrap(True)
    if name:
        w.setObjectName(name)
    return w


def gear_icon(color: str = "#dfe5ec") -> QIcon:
    """Selbst gezeichnet, denn nicht jedes Symbolthema hat ein Zahnrad, das auf dunklem Grund zu sehen ist."""
    shape = QPainterPath()
    shape.addEllipse(QPointF(), 34, 34)
    tooth = QPainterPath()
    tooth.addRoundedRect(QRectF(-10, -47, 20, 24), 4, 4)
    for i in range(8):
        shape = shape.united(QTransform().rotate(45 * i).map(tooth))
    hole = QPainterPath()
    hole.addEllipse(QPointF(), 15, 15)
    pix = QPixmap(96, 96)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(48, 48)
    p.fillPath(shape.subtracted(hole), QColor(color))
    p.end()
    return QIcon(pix)


def info_icon(color: str = "#dfe5ec") -> QIcon:
    pix = QPixmap(96, 96)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(color), 9))
    p.drawEllipse(QPointF(48, 48), 40, 40)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawEllipse(QPointF(48, 28), 6, 6)
    p.drawRoundedRect(QRectF(43, 41, 10, 32), 4, 4)
    p.end()
    return QIcon(pix)


def speaker_icon(color: str = "#dfe5ec") -> QIcon:
    pix = QPixmap(96, 96)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    box = QPainterPath(QPointF(10, 34))
    for x, y in ((26, 34), (48, 14), (48, 82), (26, 62), (10, 62)):
        box.lineTo(x, y)
    p.fillPath(box, QColor(color))
    p.setPen(QPen(QColor(color), 8, cap=Qt.PenCapStyle.RoundCap))
    for r in (14, 30):
        p.drawArc(QRectF(52 - r, 48 - r, 2 * r, 2 * r), -50 * 16, 100 * 16)
    p.end()
    return QIcon(pix)


def clear(layout: Any) -> None:
    while item := layout.takeAt(0):
        if w := item.widget():
            w.hide()
            w.deleteLater()
        elif sub := item.layout():
            clear(sub)


def signed(v: int) -> str:
    return f"{v:+d}" if v else "0"


class NoWheelSlider(QSlider):
    """Beim Scrollen durch die Seite soll sich nichts verstellen."""

    def wheelEvent(self, e: Any) -> None:
        e.ignore()


class NoWheelCombo(QComboBox):
    def wheelEvent(self, e: Any) -> None:
        e.ignore()


class NoWheelSpin(QSpinBox):
    def __init__(self) -> None:
        super().__init__()
        self.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)

    def wheelEvent(self, e: Any) -> None:
        e.ignore()


class RangeInput(QWidget):
    changed = pyqtSignal(int)

    def __init__(self, lo: int, hi: int, step: int, unit: str, value: int | None):
        super().__init__()
        self._lo, self._step = lo, max(step, 1)
        self.slider = NoWheelSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, (hi - lo) // self._step)
        self.slider.setPageStep(max(1, self.slider.maximum() // 20))
        self.spin = NoWheelSpin()
        self.spin.setRange(lo, hi)
        self.spin.setSingleStep(self._step)
        self.spin.setSuffix(f" {unit}" if unit else "")
        self.spin.setKeyboardTracking(False)
        self.spin.setMinimumWidth(110)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.spin)
        # Beim Ziehen nicht jeden Zwischenwert ans Gerät schicken
        self._timer = QTimer(self, singleShot=True, interval=120)
        self._timer.timeout.connect(lambda: self.changed.emit(self.spin.value()))
        self.set_value(value if value is not None else lo)
        self.slider.valueChanged.connect(self._from_slider)
        self.spin.valueChanged.connect(self._from_spin)

    def set_value(self, v: int) -> None:
        with QSignalBlocker(self.slider), QSignalBlocker(self.spin):
            self.slider.setValue(round((v - self._lo) / self._step))
            self.spin.setValue(v)

    def _from_slider(self, pos: int) -> None:
        with QSignalBlocker(self.spin):
            self.spin.setValue(self._lo + pos * self._step)
        self._timer.start()

    def _from_spin(self, v: int) -> None:
        with QSignalBlocker(self.slider):
            self.slider.setValue(round((v - self._lo) / self._step))
        self._timer.start()


class ColorButton(QPushButton):
    changed = pyqtSignal(str)

    def __init__(self, color: str | None = None):
        super().__init__()
        self.setMinimumWidth(110)
        self.setAccessibleName(tr("Farbe wählen"))
        self.set_value(color or "#ffffff")
        self.clicked.connect(self._pick)

    def set_value(self, color: str) -> None:
        self.color = color
        fg = "#000000" if QColor(color).lightness() > 130 else "#ffffff"
        self.setText(color)
        self.setStyleSheet(f"QPushButton {{ background: {color}; color: {fg}; }}")

    def _pick(self) -> None:
        c = QColorDialog.getColor(QColor(self.color), self, tr("Farbe wählen"))
        if c.isValid():
            self.set_value(c.name())
            self.changed.emit(c.name())


class EffectInput(QWidget):
    changed = pyqtSignal(dict)

    def __init__(self, choices: list[dict], value: dict | None):
        super().__init__()
        self._fields = {c["value"]: c["fields"] for c in choices}
        self.combo = NoWheelCombo()
        if value is None:
            self.combo.addItem(tr("Nicht geändert"), None)
        for c in choices:
            self.combo.addItem(c["label"], c["value"])
        v = value or {}
        self.color = ColorButton(v.get("color"))
        self.period = NoWheelSpin()
        self.period.setRange(2, 20000)
        self.period.setSingleStep(500)
        self.period.setSuffix(" ms")
        self.period.setKeyboardTracking(False)
        self.period.setValue(v.get("period", 5000))
        self.intensity = NoWheelSpin()
        self.intensity.setRange(1, 100)
        self.intensity.setSuffix(" % hell")
        self.intensity.setKeyboardTracking(False)
        self.intensity.setValue(v.get("intensity") or 100)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.combo, 1)
        for w in (self.color, self.period, self.intensity):
            lay.addWidget(w)
        if value is not None:
            self.combo.setCurrentIndex(max(self.combo.findData(value["effect"]), 0))
        self._show()
        self.combo.currentIndexChanged.connect(lambda _i: (self._show(), self._emit()))
        self.color.changed.connect(lambda _c: self._emit())
        self.period.valueChanged.connect(lambda _v: self._emit())
        self.intensity.valueChanged.connect(lambda _v: self._emit())

    def _show(self) -> None:
        f = self._fields.get(self.combo.currentData(), [])
        self.color.setVisible("color" in f)
        self.period.setVisible("period" in f)
        self.intensity.setVisible("intensity" in f)

    def value(self) -> dict | None:
        e = self.combo.currentData()
        if e is None:
            return None
        every = {"color": self.color.color, "period": self.period.value(), "intensity": self.intensity.value()}
        return {"effect": e, **{k: v for k, v in every.items() if k in self._fields[e]}}

    def _emit(self) -> None:
        if v := self.value():
            self.changed.emit(v)


class EqInput(QWidget):
    changed = pyqtSignal(list)

    def __init__(self, bands: list[int], lo: int, hi: int, value: list[int] | None):
        super().__init__()
        self._timer = QTimer(self, singleShot=True, interval=200)
        self._timer.timeout.connect(lambda: self.changed.emit(self.value()))
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.sliders: list[QSlider] = []
        for i, hz in enumerate(bands):
            col = QVBoxLayout()
            s = NoWheelSlider(Qt.Orientation.Vertical)
            s.setRange(lo, hi)
            s.setMinimumHeight(130)
            s.setValue(value[i] if value else 0)
            name = f"{hz / 1000:g}k" if hz >= 1000 else str(hz)
            s.setAccessibleName(f"{hz} Hz")
            num = QLabel(signed(s.value()))
            s.valueChanged.connect(lambda v, n=num: (n.setText(signed(v)), self._timer.start()))
            for w in (num, s, QLabel(name)):
                col.addWidget(w, alignment=Qt.AlignmentFlag.AlignHCenter)
            row.addLayout(col)
            self.sliders.append(s)
        box.addLayout(row)
        reset = QPushButton(tr("Auf 0 dB setzen"))
        reset.clicked.connect(lambda: [s.setValue(0) for s in self.sliders])
        box.addWidget(reset, alignment=Qt.AlignmentFlag.AlignRight)

    def value(self) -> list[int]:
        return [s.value() for s in self.sliders]


def make_input(c: dict, send: Callable[[Any], None]) -> QWidget:
    """Passende Eingabe zu einer Einstellung."""
    w: Any
    if c["kind"] == "range":
        w = RangeInput(c["min"], c["max"], c["step"], c["unit"], c["value"])
        w.changed.connect(send)
    elif c["kind"] == "toggle":
        w = QCheckBox(tr("Ein"))
        w.setChecked(bool(c["value"]))
        w.toggled.connect(send)
    elif c["kind"] == "choice":
        w = NoWheelCombo()
        for x in c["choices"]:
            w.addItem(x["label"], x["value"])
        w.setCurrentIndex(w.findData(c["value"]))
        w.currentIndexChanged.connect(lambda _i: send(w.currentData()))
    elif c["kind"] == "color":
        w = ColorButton(c["value"])
        w.changed.connect(send)
    elif c["kind"] == "effect":
        w = EffectInput(c["choices"], c["value"])
        w.changed.connect(send)
    else:
        w = EqInput(c["bands"], c["min"], c["max"], c["value"])
        w.changed.connect(send)
    w.setAccessibleName(c["label"])
    return w


class KeyRecorder(QPushButton):
    """Nimmt Tastenkombinationen auf und hängt sie als Folge aneinander."""

    recorded = pyqtSignal(str)
    layout_name = "de"  # vom Fenster gesetzt

    def __init__(self, single: bool = False) -> None:
        super().__init__(tr("Aufnehmen"))
        self.setCheckable(True)
        self._single = single
        self._down: list[str] = []
        self._combo: list[str] = []
        self.toggled.connect(self._toggle)

    def _toggle(self, on: bool) -> None:
        self.setText(tr("Klick beendet") if on else tr("Aufnehmen"))
        self._down, self._combo = [], []
        if on:
            self.setFocus()
            self.grabKeyboard()
        else:
            self.releaseKeyboard()

    def event(self, e: QEvent) -> bool:
        if self.isChecked() and isinstance(e, QKeyEvent):
            if e.type() == QEvent.Type.ShortcutOverride:
                e.accept()
                return True
            if e.type() in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                if not e.isAutoRepeat():
                    self._feed(e)
                return True
        return super().event(e)

    def _feed(self, e: QKeyEvent) -> None:
        # X11 und Wayland liefern evdev-Code + 8: unabhängig vom Tastaturlayout
        name = keys.BY_CODE.get(e.nativeScanCode() - 8)
        if not name:
            return
        if not self._single:  # Makros nennen die Taste nach ihrem Aufdruck, die Maus speichert die Position
            name = keys.swap(name, self.layout_name)
        if e.type() == QEvent.Type.KeyPress:
            self._down.append(name)
            self._combo = [*dict.fromkeys(sorted(self._down, key=lambda k: k not in keys.MODIFIERS))]
        else:
            if self._combo and name in self._combo:
                self.recorded.emit("+".join(self._combo))
                self._combo = []
                if self._single:
                    self.setChecked(False)
                    return
            self._down = [k for k in self._down if k != name]

    def focusOutEvent(self, e: Any) -> None:
        self.setChecked(False)
        super().focusOutEvent(e)


class ActionEditor(QWidget):
    """Was eine G-Taste auslöst."""

    changed = pyqtSignal(object)
    TYPES = (("keys", tr("Tasten / Makro")), ("text", tr("Text schreiben")), ("command", tr("Programm starten")))
    HINTS = {
        "keys": tr("z. B. strg+c oder strg+c, 100ms, strg+v"),
        "text": tr("Text, der getippt wird"),
        "command": tr("z. B. firefox oder flatpak run com.spotify.Client"),
    }

    def __init__(self, space: bool = False) -> None:
        super().__init__()
        self._space = space
        self.type = NoWheelCombo()
        self.tool = NoWheelCombo()
        self.tool.setMaxVisibleItems(20)
        self.function = NoWheelCombo()
        for fid, (_code, label) in FUNCTIONS.items():
            self.function.addItem(label, fid)
        self.value = QLineEdit()
        self.record = KeyRecorder()
        self.repeat = QCheckBox(tr("Wiederholen, solange gedrückt"))
        self.save = QPushButton(tr("Übernehmen"))
        self.save.setObjectName("primary")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.type)
        lay.addWidget(self.tool)
        lay.addWidget(self.function)
        row = QHBoxLayout()
        row.addWidget(self.value, 1)
        row.addWidget(self.record)
        lay.addLayout(row)
        lay.addWidget(self.repeat)
        lay.addWidget(self.save, alignment=Qt.AlignmentFlag.AlignLeft)
        self.type.currentIndexChanged.connect(lambda _i: self._show())
        self.record.recorded.connect(self._append)
        self.save.clicked.connect(lambda: self.changed.emit(self.action()))
        self.value.returnPressed.connect(lambda: self.changed.emit(self.action()))
        self.setup(None)

    def setup(self, program: str | None) -> None:
        """Auswahl passend zum Programm, das gerade bearbeitet wird."""
        types = [("none", tr("Wie bei allen Programmen") if program else tr("Keine Aktion")), ("tool", tr("Werkzeug")), *self.TYPES]
        if self._space:
            types.append(("space", tr("SpaceMouse-Funktion")))
        if program:
            types.append(("pass", tr("An das Programm weitergeben") if self._space else tr("Nichts auslösen")))
        self._tools = tools.for_program(program)
        with QSignalBlocker(self.type):
            self.type.clear()
            for k, v in types:
                self.type.addItem(v, k)
        self.tool.clear()
        for shown, _name, seq in self._tools:
            self.tool.addItem(f"{shown}   ({tr('Befehl') if seq.startswith('$ ') else keys.pretty(seq)})")
        self._show()

    def _append(self, combo: str) -> None:
        cur = self.value.text().strip().rstrip(",")
        self.value.setText(f"{cur}, {combo}" if cur else combo)

    def _show(self) -> None:
        t = self.type.currentData()
        self.function.setVisible(t == "space")
        self.tool.setVisible(t == "tool")
        self.value.setVisible(t in self.HINTS)
        self.value.setPlaceholderText(self.HINTS.get(t, ""))
        self.record.setVisible(t == "keys")
        self.repeat.setVisible(t in ("keys", "text"))

    def load(self, action: dict | None) -> None:
        a = action or {"type": "none", "value": ""}
        found = [i for i, (_s, name, seq) in enumerate(self._tools)
                 if {k: a.get(k) for k in ("type", "value", "label")} == tools.action_of(name, seq)]
        kind = "tool" if found else a["type"]
        self.type.setCurrentIndex(max(self.type.findData(kind), 0))
        if found:
            self.tool.setCurrentIndex(found[0])
        self.value.setText("" if a["type"] == "space" else a["value"])
        if a["type"] == "space":
            self.function.setCurrentIndex(self.function.findData(a["value"]))
        self.repeat.setChecked(bool(a.get("repeat")))
        self._show()

    def action(self) -> dict | None:
        t = self.type.currentData()
        if t == "none":
            return None
        if t == "tool":
            _shown, name, seq = self._tools[self.tool.currentIndex()]
            return tools.action_of(name, seq)
        if t == "pass":
            return {"type": t, "value": ""}
        if t == "space":
            return {"type": t, "value": self.function.currentData()}
        return {"type": t, "value": self.value.text(), "repeat": self.repeat.isChecked() and t != "command"}
