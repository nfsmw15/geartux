"""Seite „Ton“: Mikrofonfilter und Raumklang."""

from __future__ import annotations

from typing import Any

from PyQt6.QtCore import QSignalBlocker, Qt, QTimer
from PyQt6.QtWidgets import QCheckBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from ..i18n import tr
from .api import Api
from .pages import section
from .widgets import NoWheelCombo, NoWheelSlider, text_label


class SoundPage(QScrollArea):
    def __init__(self, api: Api):
        super().__init__()
        self.api = api
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 24)
        lay.setSpacing(0)
        lay.addWidget(text_label(tr("Ton"), "title"))
        lay.addWidget(text_label(tr("Geht mit jedem Headset und Mikrofon, auch ohne Logitech. Der PC rechnet, das Gerät merkt davon nichts."), "sub"))
        inner = QVBoxLayout()
        inner.setContentsMargins(24, 12, 24, 0)
        inner.setSpacing(16)
        lay.addLayout(inner)
        self.checks: dict[str, QCheckBox] = {}
        self.combos: dict[str, NoWheelCombo] = {}
        self.status: dict[str, QLabel] = {}
        self.tests: dict[str, QPushButton] = {}

        card, rows = section(tr("Mikrofonfilter"))
        rows.addWidget(self._check("mic", tr("Mikrofon filtern")))
        rows.addWidget(text_label(tr("Es entsteht ein zweites Mikrofon namens „GearTux Mikrofon“. Der Filter verzögert deine Stimme um etwa 20 ms."), "hint"))
        form = QFormLayout()
        form.addRow(tr("Aufnehmen von"), self._combo("mic_source"))
        self.noise, self.noise_text = NoWheelSlider(Qt.Orientation.Horizontal), QLabel()
        self.noise.setRange(0, 100)
        self.noise_text.setMinimumWidth(48)
        self._later = QTimer(self, singleShot=True, interval=150)
        self._later.timeout.connect(lambda: self._send(noise=self.noise.value()))
        self.noise.valueChanged.connect(self._noise)
        row = QHBoxLayout()
        row.addWidget(self.noise, 1)
        row.addWidget(self.noise_text)
        form.addRow(tr("Rauschen mindern"), row)
        rows.addLayout(form)
        rows.addWidget(self._check("pauses", tr("In Sprechpausen leiser stellen, zum Beispiel gegen Tastaturklappern")))
        rows.addWidget(self._check("level", tr("Lautstärke angleichen, damit du immer gleich laut bist")))
        rows.addWidget(self._check("bass", tr("Trittschall und Brummen entfernen")))
        rows.addWidget(self._check("mic_default", tr("Beim Einschalten als Standardmikrofon festlegen")))
        rows.addWidget(text_label(tr("Hast du in TeamSpeak, Mumble oder Discord ein bestimmtes Mikrofon eingestellt, wähle dort „GearTux Mikrofon“ "
                                     "und schalte die Rauschunterdrückung des Programms aus. Zweimal filtern klingt blechern."), "hint"))  # fmt: skip
        self._test_row(rows, "mic", tr("Aufnehmen und anhören"))
        rows.addWidget(text_label(tr("Ist der Filter an, hörst du die Aufnahme zweimal: erst ohne, dann mit Filter."), "hint"))
        inner.addWidget(card)

        card, rows = section(tr("Raumklang"))
        rows.addWidget(self._check("surround", tr("Virtuellen 7.1-Raumklang einschalten")))
        rows.addWidget(text_label(tr("Für Spiele und Filme mit Raumton über Kopfhörer. Stelle im Spiel 7.1 oder 5.1 ein, nicht „Kopfhörer“ oder „HRTF“. "
                                     "Für Musik klingt es ohne meist besser."), "hint"))  # fmt: skip
        form = QFormLayout()
        form.addRow(tr("Ausgeben auf"), self._combo("surround_sink"))
        rows.addLayout(form)
        rows.addWidget(self._check("surround_default", tr("Beim Einschalten als Standardausgang festlegen")))
        self._test_row(rows, "surround", tr("Rundum testen"))
        inner.addWidget(card)
        lay.addStretch()
        self.setWidget(body)
        self.values: dict[str, Any] = {}
        self.testing = ""
        self._timer = QTimer(self, interval=4000)  # Headset ab- oder angesteckt
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        api.message.connect(self._event)

    def _check(self, key: str, label: str) -> QCheckBox:
        w = self.checks[key] = QCheckBox(label)
        w.toggled.connect(lambda on: self._send(**{key: on}))
        return w

    def _combo(self, key: str) -> NoWheelCombo:
        w = self.combos[key] = NoWheelCombo()
        w.currentIndexChanged.connect(lambda _i: self._send(**{key: w.currentData() or ""}))
        return w

    def _test_row(self, rows: QVBoxLayout, part: str, label: str) -> None:
        b, s = QPushButton(label), text_label("", "hint")
        b.clicked.connect(lambda: self._test(part))
        self.tests[part], self.status[part] = b, s
        row = QHBoxLayout()
        row.addWidget(b)
        row.addWidget(s, 1)
        rows.addLayout(row)

    def _noise(self, value: int) -> None:
        self.noise_text.setText(f"{value} %")
        self._later.start()

    def _tick(self) -> None:
        if self.isVisible() and not self.testing and not any(w.view().isVisible() for w in self.combos.values()):
            self.refresh()

    def refresh(self) -> None:
        self.api.call("sound", self._show, self._failed)

    def _send(self, **changes: Any) -> None:
        self.api.call("sound", self._show, self._failed, changes=changes)

    def _failed(self, text: str) -> None:
        self.status["mic"].setText(text)

    def _show(self, v: dict) -> None:
        self.values = v
        for key, w in self.checks.items():
            with QSignalBlocker(w):
                w.setChecked(v[key])
        if not self._later.isActive() and not self.noise.isSliderDown():
            with QSignalBlocker(self.noise):
                self.noise.setValue(v["noise"])
            self.noise_text.setText(f"{v['noise']} %")
        for key, found in (("mic_source", v["sources"]), ("surround_sink", v["sinks"])):
            w = self.combos[key]
            with QSignalBlocker(w):
                w.clear()
                w.addItem(tr("Automatisch"), "")
                for d in found:
                    w.addItem(d["label"], d["name"])
                if v[key] and w.findData(v[key]) < 0:
                    w.addItem(tr("Gerade nicht da: {}", v[key]), v[key])
                w.setCurrentIndex(w.findData(v[key]))
        for part, b in self.tests.items():
            error = v["errors"].get(part, "")
            b.setEnabled((v[part] or part == "mic" and bool(v["sources"])) and not error and not self.testing)
            if error or part == "surround" and not v[part]:
                self.status[part].setText(error)

    def _test(self, part: str) -> None:
        self.testing = part
        for b in self.tests.values():
            b.setEnabled(False)
        self.api.call("sound_test", None, lambda text: self._tested(part, text), part=part)

    def _tested(self, part: str, text: str) -> None:
        self.testing = ""
        self.status[part].setText(text)
        self.refresh()

    def _event(self, e: dict) -> None:
        if e.get("event") == "sound_test":
            if e["done"]:
                self._tested(e["part"], e["text"])
            else:
                self.status[e["part"]].setText(e["text"])
