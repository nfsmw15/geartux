"""Die Seiten eines Geräts: Einstellungen, G-Tasten, Mausprofile, Display, Test."""

from __future__ import annotations

import base64
from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QEvent, QSignalBlocker, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QKeyEvent, QMouseEvent, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import keys
from ..i18n import tr
from ..online import MAX_ENTITIES, USUAL, at_home, parse_entities, parse_url, unencrypted
from ..space import AXES
from ..tools import describe_action
from .api import Api
from .widgets import (
    ActionEditor,
    ColorButton,
    EffectInput,
    KeyRecorder,
    NoWheelCombo,
    NoWheelSlider,
    NoWheelSpin,
    clear,
    make_input,
    text_label,
)

PAGE_TIPS = {
    "teamspeak": tr("In TeamSpeak 3 muss das Addon ClientQuery eingeschaltet sein."),
    "teamspeak6": tr("In TeamSpeak 6 „Remote Apps“ einschalten und GearTux dort erlauben. Zum Umschalten in den Tastenbelegungen von "
                  "TeamSpeak eine Aktion anlegen und statt einer Taste „Mikrofon“ im Menü am Display drücken."),
    "mumble": tr("Zeigt den Raum und wer gerade spricht. Für alle Räume und Leute siehe „Einrichten“."),
}  # fmt: skip


class Page(QScrollArea):
    def __init__(self, api: Api, dev: dict):
        super().__init__()
        self.api, self.dev, self.id = api, dev, dev["id"]
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        self.lay = QVBoxLayout(body)
        self.lay.setContentsMargins(24, 20, 24, 24)
        self.lay.setSpacing(16)
        self.setWidget(body)

    def on_event(self, e: dict) -> None: ...

    def on_show(self, visible: bool) -> None: ...


def section(title: str) -> tuple[QFrame, QVBoxLayout]:
    box = QFrame()
    box.setObjectName("card")
    lay = QVBoxLayout(box)
    lay.setContentsMargins(18, 14, 18, 16)
    lay.setSpacing(10)
    if title:
        lay.addWidget(text_label(title, "h2"))
    return box, lay


class ProgramBox(QFrame):
    """Wählt, für welches Programm man gerade einstellt, und verwaltet die Programme."""

    changed = pyqtSignal()

    def __init__(self, api: Api, dev: dict, settings: bool = False):
        super().__init__()
        self.setObjectName("card")
        self.api, self.dev, self.id = api, dev, dev["id"]
        self.program: str | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 16)
        lay.setSpacing(10)
        lay.addWidget(text_label(tr("Programm"), "h2"))
        what = tr("Werte ohne eigene Einstellung") if settings else tr("Tasten ohne eigene Belegung")
        lay.addWidget(text_label(
            tr("Lege für einzelne Programme etwas Eigenes an. GearTux schaltet um, sobald das Programm vorn ist. {} bleiben dort wie sonst.", what), "hint"))  # fmt: skip
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Bearbeiten")))
        self.programs = NoWheelCombo()
        self.programs.currentIndexChanged.connect(lambda _i: self._edit())
        row.addWidget(self.programs, 1)
        self.add_button = QPushButton(tr("Programm hinzufügen …"))
        self.add_button.clicked.connect(lambda: api.call("apps", self._choose))
        row.addWidget(self.add_button)
        self.reset_button = QPushButton(tr("Wie sonst"))
        self.reset_button.setToolTip(tr("Eigene Achsenwerte dieses Programms verwerfen, die Tasten bleiben"))
        self.reset_button.setVisible(settings)
        self.reset_button.clicked.connect(
            lambda: api.call("reset_program_settings", dev_id=self.id, program=self.program)
        )
        row.addWidget(self.reset_button)
        self.remove_button = QPushButton(tr("Entfernen"))
        self.remove_button.clicked.connect(self._remove)
        row.addWidget(self.remove_button)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Es gilt")))
        self.pin = NoWheelCombo()
        self.pin.currentIndexChanged.connect(
            lambda _i: api.call("pin_program", dev_id=self.id, program=self.pin.currentData())
        )
        row.addWidget(self.pin, 1)
        lay.addLayout(row)
        self.focus_hint = text_label("", "hint")
        self.focus_hint.hide()
        lay.addWidget(self.focus_hint)
        self._fill()

    def entry(self) -> dict | None:
        return next((p for p in self.dev["programs"] if p["id"] == self.program), None)

    def _fill(self) -> None:
        """Auswahllisten neu füllen, die Auswahl bleibt erhalten."""
        items = [(p["name"], p["id"]) for p in self.dev["programs"]]
        with QSignalBlocker(self.programs), QSignalBlocker(self.pin):
            self.programs.clear()
            self.pin.clear()
            self.programs.addItem(tr("Alle Programme"), None)
            self.pin.addItem(tr("Automatisch nach Programm"), None)
            self.pin.addItem(tr("Immer: Alle Programme"), "")
            for name, pid in items:
                self.programs.addItem(name, pid)
                self.pin.addItem(tr("Immer: {}", name), pid)
            ids = [None, *(pid for _, pid in items)]
            self.programs.setCurrentIndex(ids.index(self.program) if self.program in ids else 0)
        self._show_pin()
        self._edit()

    def _show_pin(self) -> None:
        pins = [None, "", *(p["id"] for p in self.dev["programs"])]
        with QSignalBlocker(self.pin):
            self.pin.setCurrentIndex(pins.index(self.dev["pinned"]) if self.dev["pinned"] in pins else 0)

    def _edit(self) -> None:
        self.program = self.programs.currentData()
        self.remove_button.setEnabled(self.program is not None)
        self.reset_button.setEnabled(self.program is not None)
        self.changed.emit()

    def _choose(self, info: dict) -> None:
        self._show_hint(info)
        have = {p["id"] for p in self.dev["programs"]}
        self.menu = QMenu(self)
        for title, key in ((tr("Gerade gestartet"), "running"), (tr("Zuletzt benutzt"), "recent")):
            new = [a for a in info[key] if a["id"] not in have]
            have |= {a["id"] for a in new}
            if new:
                self.menu.addAction(title).setEnabled(False)
            for a in new:
                label = "    " + a["name"].replace("&", "&&")
                self.menu.addAction(label).triggered.connect(lambda _c, a=a: self.add(a["id"], a["name"]))
        if self.menu.isEmpty():
            self.menu.addAction(tr("Kein weiteres Programm gestartet")).setEnabled(False)
        self.menu.addSeparator()
        self.menu.addAction(tr("Namen eingeben …")).triggered.connect(self._ask)
        self.menu.popup(self.add_button.mapToGlobal(self.add_button.rect().bottomLeft()))

    def _ask(self) -> None:
        text, ok = QInputDialog.getText(self, tr("Programm hinzufügen"), tr("Name des Programms, z. B. firefox oder gimp:"))
        if ok and text.strip():
            self.add(text, text.strip())

    def add(self, program: str, name: str) -> None:
        self.program = program.strip().lower()
        self.api.call("add_program", lambda _r: self.api.call("apps", self._show_hint),
                      dev_id=self.id, program=program, name=name)  # fmt: skip

    def _show_hint(self, info: dict) -> None:
        self.focus_hint.setText(info["hint"])
        self.focus_hint.setVisible(bool(info["hint"]))

    def _remove(self) -> None:
        name = self.programs.currentText()
        if QMessageBox.question(self, tr("Programm entfernen?"), tr("Alle eigenen Tasten und Werte für {} werden gelöscht.", name)) \
                == QMessageBox.StandardButton.Yes:  # fmt: skip
            self.api.call("remove_program", dev_id=self.id, program=self.program)

    def _reload(self, dev: dict) -> None:
        # dasselbe Wörterbuch behalten: alle Seiten des Geräts teilen es sich
        self.dev.update({k: dev[k] for k in ("programs", "pinned", "bindings", "controls")})
        self._fill()

    def on_event(self, e: dict) -> None:
        if e["event"] == "program":
            self.dev["pinned"] = e["pinned"]
            self._show_pin()
        elif e["event"] == "programs":
            self.api.call("device", self._reload, dev_id=self.id)


class SettingsPage(Page):
    def __init__(self, api: Api, dev: dict):
        super().__init__(api, dev)
        self.inputs: dict[str, tuple[QHBoxLayout, dict]] = {}
        self.box: ProgramBox | None = None
        if dev["program_settings"]:
            self.box = ProgramBox(api, dev, settings=True)
            self.box.changed.connect(self._show_program)
            self.lay.addWidget(self.box)
        groups: dict[str, list[dict]] = {}
        for c in (dict(c) for c in dev["controls"]):
            groups.setdefault(c["group"], []).append(c)
        for name, items in groups.items():
            box, lay = section(name)
            for c in items:
                row = QHBoxLayout()
                left = QVBoxLayout()
                left.setSpacing(2)
                left.addWidget(QLabel(c["label"]))
                if c["help"]:
                    left.addWidget(text_label(c["help"], "hint"))
                if c["kind"] == "eq":
                    lay.addLayout(left)
                    row.addWidget(self._input(c), 1)
                else:
                    row.addLayout(left, 4)
                    row.addWidget(self._input(c), 5)
                self.inputs[c["id"]] = (row, c)
                lay.addLayout(row)
            self.lay.addWidget(box)
        if not groups:
            self.lay.addWidget(text_label(tr("Dieses Gerät bietet keine Einstellungen an."), "hint"))
        self.lay.addStretch()

    def _input(self, c: dict) -> QWidget:
        def send(v: Any) -> None:
            c["value"] = v

            def fail(msg: str) -> None:
                self.api.failed.emit(msg)
                self.api.call("device", self._reset, dev_id=self.id)

            extra = {"program": self.box.program} if self.box else {}
            self._remember(c["id"], v, self.box.program if self.box else None)
            self.api.call("set_control", None, fail, dev_id=self.id, control=c["id"], value=v, **extra)

        return make_input(c, send)

    def _remember(self, cid: str, value: Any, program: str | None) -> None:
        if program:
            own = next((p for p in self.dev["programs"] if p["id"] == program), None)
            if own:
                own.setdefault("settings", {})[cid] = value
        else:
            for c in self.dev["controls"]:
                if c["id"] == cid:
                    c["value"] = value

    def _show_program(self) -> None:
        """Werte des gewählten Programms zeigen, sonst die allgemeinen."""
        assert self.box
        own = (self.box.entry() or {}).get("settings", {})
        for c in self.dev["controls"]:
            self._update(c["id"], own.get(c["id"], c["value"]))

    def _reset(self, dev: dict) -> None:
        own = (self.box.entry() or {}).get("settings", {}) if self.box else {}
        for c in dev["controls"]:
            self._update(c["id"], own.get(c["id"], c["value"]), True)

    def _update(self, cid: str, value: Any, force: bool = False) -> None:
        if cid not in self.inputs:
            return
        row, c = self.inputs[cid]
        if c["value"] == value and not force:
            return
        c["value"] = value
        i = row.count() - 1
        old = row.itemAt(i).widget()
        if old is not None:
            row.replaceWidget(old, self._input(c))
            old.hide()
            old.deleteLater()

    def on_event(self, e: dict) -> None:
        if self.box:
            self.box.on_event(e)
        if e["event"] == "control":
            program = e.get("program")
            self._remember(e["control"], e["value"], program)
            if self.box is None:
                self._update(e["control"], e["value"])
            elif self.box.program == program:
                self._show_program()


class KeysPage(Page):
    def __init__(self, api: Api, dev: dict, layout: str):
        super().__init__(api, dev)
        self.bank, self.key = dev["bank"], dev["bindable"][0]
        self.box = ProgramBox(api, dev)
        self.box.changed.connect(self._program_changed)
        self.lay.addWidget(self.box)
        box, lay = section(tr("Ebene") if dev["banks"] else "")
        if dev["banks"]:
            lay.addWidget(text_label(tr("Jede G-Taste hat drei Belegungen. Umgeschaltet wird hier oder mit M1 bis M3 an der Tastatur."), "hint"))
        row = QHBoxLayout()
        self.banks = QButtonGroup(self)
        for i in (1, 2, 3):
            b = QPushButton(f"M{i}")
            b.setCheckable(True)
            b.setChecked(i == self.bank)
            self.banks.addButton(b, i)
            b.setVisible(dev["banks"])
            row.addWidget(b)
        self.banks.idClicked.connect(lambda i: api.call("set_bank", dev_id=self.id, bank=i))
        row.addStretch()
        row.addWidget(QLabel(tr("Tastaturlayout für Text")))
        combo = NoWheelCombo()
        combo.addItem(tr("Deutsch"), "de")
        combo.addItem(tr("US-Englisch"), "us")
        combo.setCurrentIndex(combo.findData(layout))
        combo.currentIndexChanged.connect(lambda _i: self._layout(combo.currentData()))
        row.addWidget(combo)
        lay.addLayout(row)
        self.lay.addWidget(box)

        box, lay = section(tr("Tasten"))
        grid = QGridLayout()
        grid.setSpacing(8)
        self.buttons: dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        for i, k in enumerate(dev["bindable"]):
            b = QPushButton()
            b.setCheckable(True)
            b.setObjectName("gkey")
            b.setMinimumHeight(54)
            b.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            b.clicked.connect(lambda _c, k=k: self.select(k))
            group.addButton(b)
            grid.addWidget(b, i // 3, i % 3)
            self.buttons[k] = b
        lay.addLayout(grid)
        self.lay.addWidget(box)

        box, lay = section("")
        self.title = text_label("", "h2")
        self.editor = ActionEditor(dev["kind"] == "spacemouse")
        self.editor.changed.connect(self._save)
        lay.addWidget(self.title)
        lay.addWidget(self.editor)
        self.lay.addWidget(box)
        self.lay.addStretch()
        self._program_changed()

    def _layout(self, name: str) -> None:
        KeyRecorder.layout_name = name
        self.api.call("set_layout", layout=name)

    def _program_changed(self) -> None:
        self.editor.setup(self.box.program)
        self._labels()
        self.select(self.key)

    def _bindings(self) -> dict:
        return (self.box.entry() or self.dev)["bindings"]

    def _binding(self, key: str) -> dict | None:
        return self._bindings().get(str(self.bank), {}).get(key)

    def _labels(self) -> None:
        for k, b in self.buttons.items():
            action = self._binding(k)
            shared = self.dev["bindings"].get(str(self.bank), {}).get(k) if self.box.program and not action else None
            text = describe_action(action or shared).replace("&", "&&")
            if shared:
                text = tr("wie sonst: {}", text)
            b.setText(f"{KEY_NAMES.get(k, k)}\n{text if len(text) < 27 else text[:25] + '…'}")

    def select(self, key: str) -> None:
        self.key = key
        self.buttons[key].setChecked(True)
        level = tr(" auf Ebene M{}", self.bank) if self.dev["banks"] else ""
        where = f" in {self.box.programs.currentText()}" if self.box.program else ""
        self.title.setText(f"{tr('Taste ') if not self.dev['banks'] else ''}{KEY_NAMES.get(key, key)}{level}{where}")
        self.editor.load(self._binding(key))

    def _save(self, action: dict | None) -> None:
        bank, key, target = self.bank, self.key, self._bindings()

        def done(_r: Any) -> None:
            target.setdefault(str(bank), {})[key] = action
            self._labels()

        self.api.call("set_binding", done, dev_id=self.id, bank=bank, key=key, action=action,
                      program=self.box.program)  # fmt: skip

    def on_event(self, e: dict) -> None:
        if e["event"] == "bank":
            self.bank = e["bank"]
            self.banks.button(self.bank).setChecked(True)
            self._labels()
            self.select(self.key)
        self.box.on_event(e)


class ButtonCombo(NoWheelCombo):
    """Belegung einer Maustaste im Gerätespeicher."""

    def __init__(self, action: dict, info: dict):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        for n, label in ((1, tr("Linksklick")), (2, tr("Rechtsklick")), (3, tr("Mittelklick")), (4, tr("Zurück")), (5, tr("Vorwärts"))):
            self.addItem(label, {"type": "mouse", "button": n})
        for f in info["functions"]:
            self.addItem(f["label"], {"type": "function", "code": f["value"]})
        for f in info["consumer"]:
            self.addItem(f["label"], {"type": "consumer", "code": f["value"]})
        self.addItem(tr("Ohne Funktion"), {"type": "disabled"})
        self.set_action(action)

    def set_action(self, action: dict) -> None:
        core = {k: v for k, v in action.items() if k != "label"}
        for i in range(self.count()):
            if self.itemData(i) == core:
                self.setCurrentIndex(i)
                return
        if action["type"] == "key":  # die Maus kennt nur Positionen, gezeigt wird der Aufdruck
            label = " + ".join(keys.KEYS[keys.swap(k, KeyRecorder.layout_name)][2] for k in action["combo"].split("+"))
        else:
            label = action["label"]
        self.insertItem(0, label, core)
        self.setCurrentIndex(0)


class ProfilePage(Page):
    """Profile, die in der Maus selbst liegen und auch ohne GearTux gelten."""

    def __init__(self, api: Api, dev: dict):
        super().__init__(api, dev)
        self.info: dict = {}
        self.index = 0
        self.changes: dict = {}
        self._loaded = False
        self.lay.addWidget(text_label(tr("Profile werden aus der Maus gelesen …"), "hint"))

    def on_show(self, visible: bool) -> None:
        if visible and not self._loaded:
            self._loaded = True
            self.api.call("onboard_read", self._load, dev_id=self.id)

    def _load(self, info: dict, keep: bool = False) -> None:
        self.info = info
        if not keep:
            self.index = min(info["active"], len(info["profiles"]) - 1)
        self._build()

    def on_event(self, e: dict) -> None:
        if e["event"] == "mouse_state" and self.info and e["profile"] and e["profile"] - 1 != self.info["active"]:
            self.info["active"] = e["profile"] - 1
            for q, b in zip(self.info["profiles"], self.profile_buttons):
                b.setText(self._profile_label(q))

    def _profile_label(self, q: dict) -> str:
        i = q["index"]
        return f"{i + 1}" + (tr(" ● aktiv") if i == self.info["active"] else "" if q["enabled"] else tr(" (aus)"))

    def _change(self, key: str, value: Any) -> None:
        self.changes[key] = value
        self.save.setEnabled(True)

    def _change_in(self, key: str, sub: str, value: Any) -> None:
        self.changes.setdefault(key, {})[sub] = value
        self.save.setEnabled(True)

    def _build(self) -> None:
        clear(self.lay)
        self.changes = {}
        info, p = self.info, self.info["profiles"][self.index]
        self.lay.addWidget(text_label(
            tr("Diese Einstellungen liegen in der Maus und gelten an jedem Rechner. Vor der ersten Änderung "
            "wird der Speicher automatisch gesichert."), "hint"))  # fmt: skip
        box, lay = section(tr("Profil"))
        row = QHBoxLayout()
        self.profile_buttons: list[QPushButton] = []
        for q in info["profiles"]:
            i = q["index"]
            b = QPushButton(self._profile_label(q))
            self.profile_buttons.append(b)
            b.setCheckable(True)
            b.setChecked(i == self.index)
            b.clicked.connect(lambda _c, i=i: self._select(i))
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        form = QFormLayout()
        name = QLineEdit(p["name"])
        name.setMaxLength(23)
        name.setPlaceholderText(tr("Profil {}", self.index + 1))
        name.textEdited.connect(lambda t: self._change("name", t))
        form.addRow("Name", name)
        on = QCheckBox(tr("Per Profiltaste erreichbar"))
        on.setChecked(p["enabled"])
        on.toggled.connect(lambda v: self._change("enabled", v))
        form.addRow(tr("Aktiviert"), on)
        if info["rate_editable"]:
            rate = NoWheelCombo()
            for hz in (125, 250, 500, 1000):
                rate.addItem(f"{hz} Hz", hz)
            rate.setCurrentIndex(rate.findData(p["report_rate"]))
            rate.currentIndexChanged.connect(lambda _i: self._change("report_rate", rate.currentData()))
            form.addRow(tr("Abtastrate"), rate)
        lay.addLayout(form)
        self.lay.addWidget(box)

        box, lay = section(tr("DPI-Stufen"))
        lay.addWidget(text_label(tr("Zwischen diesen Stufen schalten die DPI-Tasten um. 0 = Stufe unbenutzt."), "hint"))
        row = QHBoxLayout()
        dpis = list(p["dpi"])
        limits = next((c for c in self.dev["controls"] if c["id"] == "dpi"), {"max": 25600, "step": 50})
        for i in range(5):
            spin = NoWheelSpin()
            spin.setRange(0, limits["max"])
            spin.setSingleStep(max(limits["step"], 50))
            spin.setValue(dpis[i])
            spin.setAccessibleName(tr("DPI-Stufe {}", i + 1))

            def set_dpi(v: int, i: int = i) -> None:
                dpis[i] = v
                self._change("dpi", list(dpis))

            spin.valueChanged.connect(set_dpi)
            row.addWidget(spin)
        lay.addLayout(row)
        form = QFormLayout()
        for key, label in (("default_dpi", tr("Startstufe")), ("shift_dpi", tr("DPI-Shift-Stufe"))):
            combo = NoWheelCombo()
            combo.addItems([tr("Stufe {}", i + 1) for i in range(5)])
            combo.setCurrentIndex(p[key] if p[key] < 5 else 0)
            combo.currentIndexChanged.connect(lambda i, k=key: self._change(k, i))
            form.addRow(label, combo)
        lay.addLayout(form)
        self.lay.addWidget(box)

        for key, title in (("buttons", tr("Tastenbelegung")), ("gbuttons", tr("Belegung bei gehaltener G-Shift-Taste"))):
            if not p[key]:
                continue
            box, lay = section(title)
            grid = QGridLayout()
            grid.setColumnStretch(1, 1)
            for i, action in enumerate(p[key]):
                combo = ButtonCombo(action, info)
                combo.setAccessibleName(tr("Taste {}", i + 1))
                combo.currentIndexChanged.connect(
                    lambda _i, c=combo, k=key, n=i: self._change_in(k, str(n), c.currentData())
                )
                rec = KeyRecorder(single=True)
                rec.recorded.connect(lambda t, c=combo: c.set_action({"type": "key", "combo": t}))
                grid.addWidget(QLabel(tr("Taste {}", i + 1)), i, 0)
                grid.addWidget(combo, i, 1)
                grid.addWidget(rec, i, 2)
            lay.addLayout(grid)
            self.lay.addWidget(box)

        if p.get("leds"):
            box, lay = section(tr("Beleuchtung"))
            form = QFormLayout()
            for i, eff in enumerate(p["leds"]):
                known = any(x["value"] == eff["effect"] for x in info["effects"])
                led = EffectInput(info["effects"], eff if known else None)
                led.changed.connect(lambda v, i=i: self._change_in("leds", str(i), v))
                form.addRow(f"LED {i + 1}", led)
            lay.addLayout(form)
            self.lay.addWidget(box)

        row = QHBoxLayout()
        self.save = QPushButton(tr("In der Maus speichern"))
        self.save.setObjectName("primary")
        self.save.setEnabled(False)
        self.save.clicked.connect(self._save)
        row.addWidget(self.save)
        use = QPushButton(tr("Dieses Profil benutzen"))
        use.setEnabled(p["enabled"] and self.index != info["active"])
        use.clicked.connect(
            lambda: self.api.call("onboard_activate", lambda r: self._load(r, True), dev_id=self.id, index=self.index)
        )
        row.addWidget(use)
        row.addStretch()
        backup = QPushButton(tr("Jetzt sichern"))
        backup.clicked.connect(lambda: self.api.call("onboard_backup", self._backed_up, dev_id=self.id))
        row.addWidget(backup)
        self.backups = NoWheelCombo()
        self.backups.addItems(info["backups"] or [tr("Keine Sicherung")])
        self.restore = QPushButton(tr("Zurückspielen"))
        self.restore.setEnabled(bool(info["backups"]))
        self.restore.clicked.connect(self._restore)
        self.lay.addLayout(row)
        row2 = QHBoxLayout()
        row2.addStretch()
        row2.addWidget(QLabel(tr("Sicherung")))
        row2.addWidget(self.backups)
        row2.addWidget(self.restore)
        self.lay.addLayout(row2)
        self.lay.addStretch()

    def _select(self, i: int) -> None:
        if self.changes and QMessageBox.question(
            self, tr("Änderungen verwerfen?"), tr("Die Änderungen an diesem Profil sind noch nicht in der Maus gespeichert. Verwerfen?")
        ) != QMessageBox.StandardButton.Yes:  # fmt: skip
            self._build_buttons_only()
            return
        self.index = i
        self._build()

    def _build_buttons_only(self) -> None:
        card = self.lay.itemAt(1).widget()
        for i, b in enumerate(x for x in card.findChildren(QPushButton) if x.isCheckable()):
            b.setChecked(i == self.index)

    def _save(self) -> None:
        self.save.setEnabled(False)
        self.save.setText(tr("Wird gespeichert …"))

        def fail(msg: str) -> None:
            self.save.setEnabled(True)
            self.save.setText(tr("In der Maus speichern"))
            self.api.failed.emit(msg)

        self.api.call("onboard_write", lambda r: self._load(r, True), fail,
                      dev_id=self.id, index=self.index, changes=self.changes)  # fmt: skip

    def _backed_up(self, name: str) -> None:
        if not self.restore.isEnabled():
            self.backups.clear()
        self.backups.insertItem(0, name)
        self.backups.setCurrentIndex(0)
        self.restore.setEnabled(True)

    def _restore(self) -> None:
        name = self.backups.currentText()
        if QMessageBox.question(self, tr("Sicherung zurückspielen?"),
                                tr("Alle Profile in der Maus werden durch die Sicherung {} ersetzt.", name)) == QMessageBox.StandardButton.Yes:  # fmt: skip
            self.api.call("onboard_restore", self._load, dev_id=self.id, name=name)


class DisplayPage(Page):
    def __init__(self, api: Api, dev: dict):
        super().__init__(api, dev)
        box, lay = section(tr("Vorschau"))
        self.preview = QLabel()
        self.preview.setFixedSize(320, 240)
        lay.addWidget(self.preview, alignment=Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(text_label(
            tr("Menü-Taste: Seiten und Einstellungen · Zahnrad: Tastenfarbe und Helligkeit · Links/Rechts: Seite wechseln · "
            "Hoch/Runter und OK: bedienen die gezeigte Seite (Listen rollen, Titel wechseln, Zeit stellen, schalten) · "
            "Die Displayhelligkeit steht unter dem Zahnrad."), "hint"))  # fmt: skip
        self.lay.addWidget(box)
        self.form_box, self.form = section(tr("Seiten"))
        self.lay.addWidget(self.form_box)
        self.lay.addStretch()
        self.timer = QTimer(self, interval=1000)
        self.timer.timeout.connect(self._refresh)
        api.call("lcd_config", self._load)

    def on_show(self, visible: bool) -> None:
        self.timer.start() if visible else self.timer.stop()
        if visible:
            self._refresh()

    def _refresh(self) -> None:
        if self.api.online:
            self.api.call("lcd_preview", self._show, lambda _m: None)

    def _show(self, data: str) -> None:
        pix = QPixmap()
        pix.loadFromData(base64.b64decode(data))
        self.preview.setPixmap(pix)

    def _send(self, **changes: Any) -> None:
        self.api.call("lcd_config", lambda _r: self._refresh(), changes=changes)

    def _load(self, c: dict) -> None:
        boxes: dict[str, QCheckBox] = {}
        for p in c["available"]:
            row = QHBoxLayout()
            boxes[p["value"]] = b = QCheckBox(p["label"])
            b.setChecked(p["value"] in c["pages"])
            b.setToolTip(PAGE_TIPS.get(p["value"], ""))
            show = QPushButton(tr("Anzeigen"))
            show.setEnabled(b.isChecked())
            show.clicked.connect(lambda _c, v=p["value"]: self._send(page=v))

            def toggled(on: bool, b: QCheckBox = b, show: QPushButton = show) -> None:
                pages = [k for k, x in boxes.items() if x.isChecked()]
                if not pages:
                    b.setChecked(True)
                    return
                show.setEnabled(on)
                self._send(pages=pages)

            b.toggled.connect(toggled)
            row.addWidget(b, 1)
            if p["value"] in ("servers", "command", "homeassistant", "proxmox", "teamspeak", "teamspeak6", "mumble"):
                setup = QPushButton(tr("Einrichten …"))
                setup.clicked.connect(lambda _c, v=p["value"]: self._go_to(v))
                row.addWidget(setup)
            row.addWidget(show)
            self.form.addLayout(row)
        form = QFormLayout()
        accent = ColorButton(c["accent"])
        accent.changed.connect(lambda v: self._send(accent=v))
        theme = NoWheelCombo()
        for t in c["themes"]:
            theme.addItem(t["label"], t["value"])
        theme.setCurrentIndex(theme.findData(c["theme"]))
        theme.currentIndexChanged.connect(lambda _i: self._send(theme=theme.currentData()))
        form.addRow(tr("Design"), theme)
        blue, shown = NoWheelSlider(Qt.Orientation.Horizontal), QLabel(f"{c['blue']} %")
        blue.setRange(0, 100)
        blue.setValue(c["blue"])
        shown.setMinimumWidth(48)
        later = QTimer(self, interval=120, singleShot=True)  # beim Ziehen nicht jede Zwischenstufe speichern
        later.timeout.connect(lambda: self._send(blue=blue.value()))
        blue.valueChanged.connect(lambda v: (shown.setText(f"{v} %"), later.start()))
        self.blue = blue
        row = QHBoxLayout()
        row.addWidget(blue, 1)
        row.addWidget(shown)
        form.addRow(tr("Blauanteil"), row)
        form.addRow("", text_label(tr("Alte Displays bekommen oft einen Blaustich. Zieh nach links, bis Weiß wieder weiß aussieht. "
                                   "Die Vorschau oben zeigt die Korrektur nicht."), "hint"))  # fmt: skip
        form.addRow(tr("Akzentfarbe"), accent)
        pick = QPushButton(c["image"].rsplit("/", 1)[-1] or tr("Bild wählen …"))

        def choose() -> None:
            path, _ = QFileDialog.getOpenFileName(self, tr("Bild wählen"), "", tr("Bilder (*.png *.jpg *.jpeg *.bmp *.webp *.gif)"))
            if path:
                pick.setText(path.rsplit("/", 1)[-1])
                self._send(image=path)

        pick.clicked.connect(choose)
        form.addRow(tr("Bild"), pick)
        self.form.addLayout(form)

        box, lay = section(tr("Server"))
        lay.addWidget(text_label(tr("Je Zeile ein Name und eine Adresse. Mit Port wird die Verbindung geprüft, ohne Port gepingt. "
                                 "Geprüft wird alle 10 Sekunden, solange die Seite zu sehen ist."), "hint"))  # fmt: skip
        servers = QPlainTextEdit(c["servers"])
        servers.setPlaceholderText(tr("NAS 192.168.1.10\nWebserver server.local:443"))
        servers.setFixedHeight(96)
        lay.addWidget(servers)
        self._save_button(lay, lambda: self._send(servers=servers.toPlainText(), **self._with_page(boxes, "servers")))
        self.lay.insertWidget(self.lay.count() - 1, box)
        self.setup: dict[str, tuple[QWidget, QWidget]] = {"servers": (box, servers)}

        box, lay = section(tr("Eigene Anzeige"))
        lay.addWidget(text_label(tr("Zeigt die Ausgabe eines Befehls oder Skripts. Je kürzer der Text, desto größer die Schrift."), "hint"))
        command = QLineEdit(c["command"])
        command.setPlaceholderText(tr("z. B. uptime -p"))
        every = NoWheelSpin()
        every.setRange(1, 3600)
        every.setSuffix(" s")
        every.setValue(c["command_every"])
        rows = QFormLayout()
        rows.addRow(tr("Befehl"), command)
        rows.addRow(tr("Neu laden alle"), every)
        lay.addLayout(rows)
        self._save_button(lay, lambda: self._send(command=command.text().strip(), command_every=every.value(),
                                                  **self._with_page(boxes, "command")))  # fmt: skip
        self.lay.insertWidget(self.lay.count() - 1, box)
        self.setup["command"] = (box, command)
        self.vault_texts: list[QLabel] = []
        self._home_assistant(c, boxes)
        self._proxmox(c, boxes)
        self._say_vault(c)
        self._teamspeak(c)
        self._mumble()

    @staticmethod
    def _plain_choice(url: QLineEdit, prefix: str, c: dict) -> QCheckBox:
        """Kästchen für „unverschlüsselt trotzdem“. Es gilt nur für die Adresse, bei der es gesetzt wurde."""
        w = QCheckBox(tr("Mir ist das bewusst: Token trotzdem unverschlüsselt senden"))
        w.setStyleSheet("color: #ffc46b;")
        w.setChecked(c[f"{prefix}_plain"])
        url.textChanged.connect(lambda _t: w.setChecked(False))
        return w

    def _add_plain_choice(self, lay: QVBoxLayout, url: QLineEdit, prefix: str, c: dict, connect: QPushButton) -> QCheckBox:
        warning = text_label("", "")
        warning.setStyleSheet("color: #ffc46b;")
        box = self._plain_choice(url, prefix, c)

        def show() -> None:
            text = url.text()
            risky = unencrypted(text, *USUAL[prefix])
            if risky:
                far = not at_home(parse_url(text, *USUAL[prefix])[1])
                warning.setText((tr("Achtung: Diese Adresse ist unverschlüsselt und liegt im Internet. Unterwegs kann jeder dein Token mitlesen.") if far
                                 else tr("Achtung: Diese Adresse ist unverschlüsselt. Wer in deinem Netzwerk mithört, kann dein Token mitlesen."))
                                + " " + tr("Damit lässt sich alles steuern, was das Token darf. Sicher ist https://."))  # fmt: skip
            warning.setVisible(risky)
            box.setVisible(risky)
            connect.setEnabled(not risky or box.isChecked())

        url.textChanged.connect(lambda _t: show())
        box.toggled.connect(lambda _on: show())
        lay.addWidget(warning)
        lay.addWidget(box)
        show()
        return box

    def _home_assistant(self, c: dict, boxes: dict[str, QCheckBox]) -> None:
        box, lay = section("Home Assistant")
        lay.addWidget(text_label(
            tr("1. Verbinden. Das Token gibt es in Home Assistant in deinem Profil unter Sicherheit, „Langlebige Zugriffstoken“."), "hint"))  # fmt: skip
        url, token = QLineEdit(c["ha_url"]), self._secret("ha_token" in c["saved"])
        url.setPlaceholderText("https://homeassistant.example.org")
        rows = QFormLayout()
        rows.addRow(tr("Adresse"), url)
        rows.addRow("Token", token)
        lay.addLayout(rows)
        connect = QPushButton(tr("Verbinden"))
        plain = self._add_plain_choice(lay, url, "ha", c, connect)
        self.vault_texts.append(text_label("", "hint"))
        lay.addWidget(self.vault_texts[-1])
        status = text_label("", "hint")
        entities = EntityList(c["ha_entities"])

        def save(then: Callable[[], None]) -> None:
            self._save_online("homeassistant", "ha", boxes, status, token, then, ha_url=url.text(), ha_token=token.text(),
                              ha_entities=entities.text(), ha_plain=plain.isChecked() and not plain.isHidden())  # fmt: skip

        def names() -> None:
            self.api.call("ha_list", entities.names, status.setText)

        def choose(found: list[dict]) -> None:
            entities.names(found)
            dialog = EntityDialog(self, found, {e for _n, e in entities.entries})
            if dialog.exec():
                # Was es in Home Assistant gerade nicht gibt, stand nicht zur Wahl und bleibt deshalb
                gone = [e for _n, e in entities.entries if e not in entities.known]
                entities.choose([*dialog.chosen(), *gone])

        self._online_buttons(lay, lambda: save(names), status, connect)
        lay.addWidget(text_label(
            tr("2. Auswählen, was auf dem Display steht. Dort wählst du mit Hoch/Runter und schaltest mit OK. Änderungen gelten sofort."),
            "hint"))  # fmt: skip
        lay.addWidget(entities)
        entities.add.clicked.connect(lambda _c: save(lambda: self.api.call("ha_list", choose, status.setText)))
        entities.changed.connect(lambda: self.api.call(
            "lcd_config", lambda _r: self._refresh(), status.setText, changes={"ha_entities": entities.text()}))  # fmt: skip
        self.lay.insertWidget(self.lay.count() - 1, box)
        self.setup["homeassistant"] = (box, url)
        if c["ha_url"] and "ha_token" in c["saved"]:
            names()

    def _proxmox(self, c: dict, boxes: dict[str, QCheckBox]) -> None:
        box, lay = section("Proxmox")
        lay.addWidget(text_label(
            tr("Zeigt Knoten, volle Speicher, VMs und Container. GearTux liest nur, die Rolle PVEAuditor genügt: in Proxmox unter "
            "Rechenzentrum, Rechte, API-Token ein Token anlegen und ihm unter Rechte auf dem Pfad / die Rolle geben."), "hint"))  # fmt: skip
        url, ident, token = QLineEdit(c["pve_url"]), QLineEdit(c["pve_token_id"]), self._secret("pve_token" in c["saved"])
        url.setPlaceholderText("https://192.168.1.20:8006")
        ident.setPlaceholderText("root@pam!geartux")
        rows = QFormLayout()
        rows.addRow(tr("Adresse"), url)
        rows.addRow("Token-ID", ident)
        rows.addRow("Secret", token)
        lay.addLayout(rows)
        connect = QPushButton(tr("Verbinden"))
        plain = self._add_plain_choice(lay, url, "pve", c, connect)
        self.vault_texts.append(text_label("", "hint"))
        lay.addWidget(self.vault_texts[-1])
        status = text_label("", "hint")

        def save(then: Callable[[], None] | None = None) -> None:
            self._save_online("proxmox", "pve", boxes, status, token, then, pve_url=url.text(), pve_token_id=ident.text(),
                              pve_token=token.text(), pve_plain=plain.isChecked() and not plain.isHidden())  # fmt: skip

        self._online_buttons(lay, save, status, connect)
        self.lay.insertWidget(self.lay.count() - 1, box)
        self.setup["proxmox"] = (box, url)

    def _teamspeak(self, c: dict) -> None:
        box, lay = section("TeamSpeak")
        lay.addWidget(text_label(tr("Meldungen oben auf dem Display, egal welche Seite gerade zu sehen ist. Sie kommen, solange die Seite "
                                    "TeamSpeak 3 oder 6 oben eingeschaltet ist."), "hint"))  # fmt: skip
        for key, label in (("ts_moves", tr("Wenn jemand deinen Raum betritt oder verlässt")), ("ts_chat", tr("Bei Chatnachrichten"))):
            b = QCheckBox(label)
            b.setChecked(c[key])
            b.toggled.connect(lambda on, key=key: self._send(**{key: on}))
            lay.addWidget(b)
        lay.addWidget(text_label(tr("Auch private Nachrichten erscheinen für alle lesbar auf dem Display."), "hint"))
        for page in ("teamspeak", "teamspeak6"):
            lay.addWidget(text_label(PAGE_TIPS[page], "hint"))
        self.lay.insertWidget(self.lay.count() - 1, box)
        self.setup["teamspeak"] = self.setup["teamspeak6"] = (box, box)

    def _mumble(self) -> None:
        box, lay = section("Mumble")
        lay.addWidget(text_label(
            tr("Für alle Räume und Leute braucht Mumble (ab 1.4) die Erweiterung „GearTux“. Sie liegt nach dem Start von GearTux bereit. "
            "In Mumble unter Konfiguration, Einstellungen, Plugins einmal aktivieren."), "hint"))  # fmt: skip
        status = text_label("", "hint")

        def check() -> None:
            status.setText(tr("Wird geprüft …"))
            self.api.call("online_check", lambda r: status.setText(r["text"]), status.setText, page="mumble")

        self._online_buttons(lay, check, status, tr("Prüfen"))
        self.lay.insertWidget(self.lay.count() - 1, box)
        self.setup["mumble"] = (box, box)

    @staticmethod
    def _secret(saved: bool) -> QLineEdit:
        w = QLineEdit()
        w.setEchoMode(QLineEdit.EchoMode.Password)
        w.setPlaceholderText(tr("gespeichert, leer lassen zum Behalten") if saved else "")
        return w

    @staticmethod
    def _online_buttons(lay: QVBoxLayout, save: Callable[[], None], status: QWidget, label: str | QPushButton) -> None:
        row = QHBoxLayout()
        b = QPushButton(label) if isinstance(label, str) else label
        b.clicked.connect(lambda _c: save())
        row.addWidget(b)
        row.addWidget(status, 1)
        lay.addLayout(row)

    def _save_online(self, page: str, prefix: str, boxes: dict[str, QCheckBox], status: Any, token: QLineEdit,
                     then: Callable[[], None] | None, **changes: str | bool) -> None:  # fmt: skip
        """Speichern, Verbindung prüfen und ein unbekanntes Zertifikat bestätigen lassen."""

        def checked(r: dict) -> None:
            if cert := r.get("certificate"):
                if self._trust(cert):
                    self.api.call("lcd_config", lambda _r: check(), status.setText, changes={f"{prefix}_cert": cert})
                else:
                    status.setText(tr("Zertifikat nicht bestätigt, es wurde nichts übertragen."))
                return
            status.setText(r["text"])
            if then:
                then()

        def check() -> None:
            status.setText(tr("Verbindung wird geprüft …"))
            self.api.call("online_check", checked, status.setText, page=page)

        def saved(c: dict) -> None:
            token.clear()
            token.setPlaceholderText(tr("gespeichert, leer lassen zum Behalten") if f"{prefix}_token" in c["saved"] else "")
            self._refresh()
            self._say_vault(c)
            check()

        self.api.call("lcd_config", saved, status.setText, changes={**changes, **self._with_page(boxes, page)})

    def _say_vault(self, c: dict) -> None:
        text = "" if not c["saved"] else tr("✓ Dein Token liegt verschlüsselt im Schlüsselbund des Systems.") if c["vault"] else tr(
            "Der Schlüsselbund des Systems ist gerade nicht erreichbar. Dein Token steht deshalb in den Einstellungen, lesbar nur für dein Benutzerkonto.")
        for w in self.vault_texts:
            w.setText(text)
            w.setStyleSheet(f"color: {'#7ee2a8' if c['vault'] else '#ffc46b'};")
            w.setVisible(bool(text))

    def _trust(self, cert: str) -> bool:
        shown = ":".join(cert[i : i + 2] for i in range(0, 64, 2))
        text = (tr("Der Server hat ein selbst ausgestelltes Zertifikat. Das ist bei Proxmox üblich.\n\nStimmt dieser SHA-256-Fingerabdruck mit dem auf dem Server überein? In Proxmox steht er beim Knoten unter System, Zertifikate.\n\n{}", shown))  # fmt: skip
        yes = QMessageBox.StandardButton.Yes
        return QMessageBox.question(self, tr("Zertifikat bestätigen"), text, yes | QMessageBox.StandardButton.No) == yes

    def _go_to(self, page: str) -> None:
        box, field = self.setup[page]
        self.ensureWidgetVisible(box)
        field.setFocus()

    @staticmethod
    def _save_button(lay: QVBoxLayout, save: Callable[[], None]) -> None:
        b = QPushButton(tr("Speichern und anzeigen"))
        b.clicked.connect(lambda _c: save())
        lay.addWidget(b, alignment=Qt.AlignmentFlag.AlignLeft)

    @staticmethod
    def _with_page(boxes: dict[str, QCheckBox], page: str) -> dict:
        """Wer etwas einträgt, will die Seite auch sehen."""
        with QSignalBlocker(boxes[page]):
            boxes[page].setChecked(True)
        return {"pages": [k for k, b in boxes.items() if b.isChecked()], "page": page}


DOMAINS = {
    tr("Lichter"): ("light",),
    tr("Schalter und Steckdosen"): ("switch", "input_boolean"),
    tr("Sensoren"): ("sensor", "binary_sensor"),
    tr("Rollläden und Tore"): ("cover",),
    tr("Heizung und Klima"): ("climate", "fan", "humidifier", "water_heater"),
    tr("Szenen, Skripte, Taster"): ("scene", "script", "button", "input_button", "automation"),
}


class CheckList(QListWidget):
    """Ein Klick irgendwo in die Zeile oder die Leertaste setzt den Haken."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("checks")
        self.itemClicked.connect(self._flip)

    def _flip(self, item: QListWidgetItem | None) -> None:
        if item:
            on = item.checkState() == Qt.CheckState.Checked
            item.setCheckState(Qt.CheckState.Unchecked if on else Qt.CheckState.Checked)

    def keyPressEvent(self, e: Any) -> None:
        if e.key() == Qt.Key.Key_Space:
            self._flip(self.currentItem())
        else:
            super().keyPressEvent(e)


class EntityDialog(QDialog):
    """Auswahl aus allen Entitäten mit Suchfeld und Filter nach Art."""

    def __init__(self, parent: QWidget, found: list[dict], chosen: set[str]):
        super().__init__(parent)
        self.setWindowTitle(tr("Entitäten auswählen"))
        self.resize(640, 620)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Suchen nach Name oder Entität"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.kind = QComboBox()
        self.kind.addItems([tr("Alles"), tr("Ausgewählte"), *DOMAINS, tr("Sonstiges")])
        self.kind.currentTextChanged.connect(self._filter)
        row.addWidget(self.search, 1)
        row.addWidget(self.kind)
        lay.addLayout(row)
        self.list = CheckList()
        self.items: list[QListWidgetItem] = []
        for e in sorted(found, key=lambda e: e["id"] not in chosen):
            item = QListWidgetItem(f"{e['name']}   {e['text']}\n{e['id']}{'   schaltbar' if e['switch'] else ''}")
            item.setData(Qt.ItemDataRole.UserRole, e["id"])
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            item.setCheckState(Qt.CheckState.Checked if e["id"] in chosen else Qt.CheckState.Unchecked)
            self.list.addItem(item)
            self.items.append(item)
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.count = text_label("", "hint")
        row.addWidget(self.count, 1)
        cancel = QPushButton(tr("Abbrechen"))
        cancel.clicked.connect(self.reject)
        self.ok = QPushButton(tr("Übernehmen"))
        self.ok.setObjectName("primary")
        self.ok.clicked.connect(self.accept)
        for b in (cancel, self.ok):
            b.setAutoDefault(False)  # Enter im Suchfeld soll nicht schließen
            row.addWidget(b)
        lay.addLayout(row)
        self.list.itemChanged.connect(self._counted)
        self._counted()

    def _counted(self, *_a: object) -> None:
        n = len(self.chosen())
        self.ok.setEnabled(n <= MAX_ENTITIES)
        self.count.setText(tr("{} ausgewählt", n) if n <= MAX_ENTITIES else tr("{} ausgewählt, höchstens {} sind möglich", n, MAX_ENTITIES))

    def _filter(self, *_a: object) -> None:
        words, kind = self.search.text().casefold().split(), self.kind.currentText()
        for item in self.items:
            domain = item.data(Qt.ItemDataRole.UserRole).split(".")[0]
            if kind == tr("Ausgewählte"):
                fits = item.checkState() == Qt.CheckState.Checked
            elif kind == tr("Sonstiges"):
                fits = not any(domain in d for d in DOMAINS.values())
            else:
                fits = kind == tr("Alles") or domain in DOMAINS[kind]
            item.setHidden(not fits or not all(w in item.text().casefold() for w in words))

    def chosen(self) -> list[str]:
        return [i.data(Qt.ItemDataRole.UserRole) for i in self.items if i.checkState() == Qt.CheckState.Checked]


class EntityList(QWidget):
    """Was auf dem Display steht, in dieser Reihenfolge. Einträge sind (eigener Name oder "", Entität)."""

    changed = pyqtSignal()

    def __init__(self, text: str):
        super().__init__()
        self.entries = parse_entities(text)
        self.known: dict[str, dict] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.setObjectName("entries")
        self.list.setFixedHeight(230)
        self.list.currentRowChanged.connect(self._enable)
        self.list.itemDoubleClicked.connect(lambda _i: self._rename())
        lay.addWidget(self.list)
        row = QHBoxLayout()
        self.add = QPushButton(tr("Hinzufügen …"))
        self.add.setObjectName("primary")
        row.addWidget(self.add)
        self.buttons: dict[str, QPushButton] = {}
        for label, run in ((tr("Umbenennen …"), self._rename), (tr("Nach oben"), lambda: self._move(-1)),
                           (tr("Nach unten"), lambda: self._move(1)), (tr("Entfernen"), self._remove)):  # fmt: skip
            self.buttons[label] = b = QPushButton(label)
            b.clicked.connect(lambda _c, run=run: run())
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        self._fill()

    def text(self) -> str:
        return "\n".join(f"{name} {entity}".strip() for name, entity in self.entries)

    def names(self, found: list[dict]) -> None:
        """Namen und Werte aus Home Assistant dazuschreiben."""
        self.known = {e["id"]: e for e in found}
        self._fill(self.list.currentRow())

    def choose(self, chosen: list[str]) -> None:
        """Bisherige behalten Platz und Namen, neue kommen ans Ende."""
        keep = [e for e in self.entries if e[1] in chosen]
        old = {e[1] for e in keep}
        self.entries = [*keep, *(("", e) for e in chosen if e not in old)]
        self._done(len(self.entries) - 1)

    def _done(self, row: int) -> None:
        self._fill(row)
        self.changed.emit()

    def _fill(self, row: int = -1) -> None:
        self.list.clear()
        for name, entity in self.entries:
            e = self.known.get(entity, {})
            missing = tr("gibt es nicht") if self.known else ""
            self.list.addItem(f"{name or e.get('name') or entity}   {e.get('text', missing)}".rstrip() + f"\n{entity}")
        if not self.entries:
            item = QListWidgetItem(tr("Noch nichts ausgewählt"))
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(item)
        self.list.setCurrentRow(min(row, len(self.entries) - 1))
        self._enable()

    def _enable(self, *_a: object) -> None:
        row, n = self.list.currentRow(), len(self.entries)
        for label, b in self.buttons.items():
            b.setEnabled({tr("Nach oben"): 0 < row < n, tr("Nach unten"): 0 <= row < n - 1}.get(label, 0 <= row < n))

    def _move(self, step: int) -> None:
        row = self.list.currentRow()
        self.entries.insert(row + step, self.entries.pop(row))
        self._done(row + step)

    def _remove(self) -> None:
        row = self.list.currentRow()
        del self.entries[row]
        self._done(row)

    def _rename(self) -> None:
        row = self.list.currentRow()
        if not 0 <= row < len(self.entries):
            return
        name, entity = self.entries[row]
        text, ok = QInputDialog.getText(self, tr("Umbenennen"), tr("Name auf dem Display (leer: Name aus Home Assistant)"), text=name)
        if ok:
            self.entries[row] = (" ".join(text.split()), entity)
            self._done(row)


G19_LAYOUT = {
    **{f"G{i + 1}": (i // 3, i % 3) for i in range(12)},
    "M1": (0, 4), "M2": (0, 5), "M3": (0, 6), "MR": (0, 7), "LIGHT": (0, 8),
    "SETTINGS": (1, 4), "BACK": (2, 4), "MENU": (3, 4), "UP": (1, 6), "LEFT": (2, 5), "OK": (2, 6),
    "RIGHT": (2, 7), "DOWN": (3, 6),
}  # fmt: skip
KEY_NAMES = {**{f"B{i}": tr("Taste {}", i) for i in range(1, 64)}, "LOCK": tr("Sperre"), "ROLL": tr("Rollen"), "SETTINGS": tr("Zahnrad"), "BACK": tr("Zurück"), "MENU": tr("Menü"), "UP": "▲", "DOWN": "▼", "LEFT": "◀",
             "RIGHT": "▶", "LIGHT": tr("Licht")}  # fmt: skip


class InputArea(QFrame):
    """Fängt alle Maus- und Tastatureingaben ab und protokolliert sie."""

    def __init__(self, seen: Any):
        super().__init__()
        self.setObjectName("area")
        self.setMinimumHeight(110)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._seen = seen
        lay = QVBoxLayout(self)
        self.label = text_label(tr("Hier klicken, dann Tasten, Maustasten oder das Rad betätigen."))
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay.addWidget(self.label)

    def event(self, e: QEvent) -> bool:
        t = e.type()
        if t == QEvent.Type.ShortcutOverride:
            e.accept()
            return True
        if t in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick) and isinstance(e, QMouseEvent):
            self.setFocus()
            number = {1: 1, 2: 2, 4: 3}.get(e.button().value) or e.button().value.bit_length()
            # Qt zählt Links, Rechts, Mitte, Zurück, Vorwärts, dann fortlaufend
            self.show_input("mouse", number, {1: tr("Linksklick"), 2: tr("Rechtsklick"), 3: tr("Mittelklick"), 4: tr("Zurück"), 5: tr("Vorwärts")}.get(number, tr("Maustaste {}", number)))
            return True
        if t == QEvent.Type.KeyPress and isinstance(e, QKeyEvent):
            name = keys.BY_CODE.get(e.nativeScanCode() - 8)
            if name and not e.isAutoRepeat():
                shown = keys.KEYS[keys.swap(name, KeyRecorder.layout_name)][2]
                self.show_input("key", name, tr("Taste: {}", shown))
            return True
        if t == QEvent.Type.Wheel:
            d = e.angleDelta()  # type: ignore[attr-defined]
            if d.x():
                self.show_input("tilt", 1 if d.x() > 0 else 2, tr("Rad gekippt"))
            else:
                self.show_input("wheel", 0, tr("Mausrad {}", tr('hoch') if d.y() > 0 else tr('runter')))
            return True
        return super().event(e)

    def show_input(self, kind: str, value: Any, text: str) -> None:
        self.label.setText(text)
        self._seen(kind, value)


class TestPage(Page):
    def __init__(self, api: Api, dev: dict):
        super().__init__(api, dev)
        self.tiles: dict[str, QLabel] = {}
        self.expected: list[tuple[QLabel, str, Any]] = []
        self.done: set[Any] = set()
        if any(c["kind"] in ("color", "effect") for c in dev["controls"]):
            box, lay = section(tr("LED-Test"))
            row = QHBoxLayout()
            self.led_button = QPushButton(tr("LEDs durchschalten"))
            self.led_button.setObjectName("primary")
            self.led_button.clicked.connect(self._led)
            self.swatch = QLabel()
            self.swatch.setFixedSize(28, 28)
            self.led_text = QLabel(tr("Rot, Grün, Blau, Weiß, Aus. Danach gilt wieder deine Einstellung."))
            row.addWidget(self.led_button)
            row.addWidget(self.swatch)
            row.addWidget(self.led_text, 1)
            lay.addLayout(row)
            self.lay.addWidget(box)
        if dev["lcd"]:
            box, lay = section(tr("Displayhelligkeit"))
            row = QHBoxLayout()
            self.lcd_button = QPushButton(tr("Helligkeit testen"))
            self.lcd_button.clicked.connect(self._lcd)
            self.lcd_text = text_label(tr("Wechselt 18 Sekunden lang zwischen A (100) und B (255). Achte darauf, ob es beim Wechsel heller oder dunkler wird."), "hint")
            row.addWidget(self.lcd_button)
            row.addWidget(self.lcd_text, 1)
            lay.addLayout(row)
            self.lay.addWidget(box)
            box, lay = section(tr("Logitech-Logo"))
            row = QHBoxLayout()
            self.logo_button = QPushButton(tr("Display neu starten"))
            self.logo_button.clicked.connect(self._logo)
            self.logo_text = text_label(tr("GearTux lässt das Display 12 Sekunden los. Achte darauf, ob das Logitech-Logo erscheint oder das letzte Bild stehen bleibt."), "hint")
            row.addWidget(self.logo_button)
            row.addWidget(self.logo_text, 1)
            lay.addLayout(row)
            self.lay.addWidget(box)
            box, lay = section(tr("Displaytasten zählen"))
            row = QHBoxLayout()
            self.count_button = QPushButton(tr("Zähltest starten"))
            self.count_button.clicked.connect(self._count_keys)
            self.count_text = text_label(tr("Gehen Tastendrücke verloren? Drücke zweimal je 20-mal OK neben dem Display, mit einer kurzen Pause dazwischen."), "hint")
            row.addWidget(self.count_button)
            row.addWidget(self.count_text, 1)
            lay.addLayout(row)
            self.lay.addWidget(box)
        if dev["keys"]:
            box, lay = section(tr("Tastentest"))
            self.count = text_label("", "hint")
            lay.addWidget(self.count)
            grid = QGridLayout()
            grid.setSpacing(8)
            for i, k in enumerate(dev["keys"]):
                w = QLabel(KEY_NAMES.get(k, k))
                w.setAccessibleName(k)
                w.setAlignment(Qt.AlignmentFlag.AlignCenter)
                w.setObjectName("tile")
                w.setMinimumSize(58, 40)
                grid.addWidget(w, *(G19_LAYOUT[k] if dev["lcd"] else (i // 5, i % 5)))
                self.tiles[k] = w
            if dev["lcd"]:
                grid.setColumnMinimumWidth(3, 24)
            lay.addLayout(grid)
            reset = QPushButton(tr("Von vorn"))
            reset.clicked.connect(self._reset)
            lay.addWidget(reset, alignment=Qt.AlignmentFlag.AlignLeft)
            self.lay.addWidget(box)
            self._reset()
        if dev["kind"] == "spacemouse":
            self._axes()
            self.lay.addStretch()
            return
        if dev.get("mic"):
            self._wheel()
            self.lay.addStretch()
            return
        box, lay = section(tr("Maustasten") if dev["kind"] == "mouse" else tr("Übrige Tasten"))
        if dev["onboard"]:
            lay.addWidget(text_label(tr("Jede Taste wird grün, sobald ihre Belegung ankommt. Nicht prüfbar sind DPI-Shift und G-Shift."), "hint"))
            self.mouse_grid = QGridLayout()
            self.mouse_grid.setSpacing(8)
            lay.addLayout(self.mouse_grid)
        self.area = InputArea(self._seen)
        lay.addWidget(self.area)
        self.lay.addWidget(box)
        self.lay.addStretch()

    def on_show(self, visible: bool) -> None:
        if self.api.online:
            self.api.call("key_test", on=visible)
            if visible and self.dev["onboard"]:
                self.api.call("onboard_read", self._mouse_buttons, dev_id=self.id)

    def _wheel(self) -> None:
        box, lay = section(tr("Lautstärkerad"))
        lay.addWidget(text_label(tr("Drehe das Rad am Headset langsam nur in eine Richtung, etwa 30 Rasten. Zu sehen ist, was das "
                                 "Headset selbst meldet, noch bevor das System die Lautstärke ändert."), "hint"))  # fmt: skip
        self.wheel_steps: list[bool] = []
        self.wheel_count, self.wheel_trace, self.wheel_result = QLabel(), QLabel(), text_label("", "hint")
        for w in (self.wheel_count, self.wheel_trace, self.wheel_result):
            lay.addWidget(w)
        reset = QPushButton(tr("Von vorn"))
        reset.clicked.connect(lambda: self._wheel_step(None))
        lay.addWidget(reset, alignment=Qt.AlignmentFlag.AlignLeft)
        self.lay.addWidget(box)
        self._wheel_step(None)

    def _wheel_step(self, up: bool | None) -> None:
        self.wheel_steps = [] if up is None else [*self.wheel_steps, up]
        s = self.wheel_steps
        ups = sum(s)
        wrong = min(ups, len(s) - ups)
        self.wheel_count.setText(tr("Lauter: {}    Leiser: {}", ups, len(s) - ups))
        self.wheel_trace.setText(" ".join("▲" if x else "▼" for x in s[-30:]) or "–")
        if wrong:
            text = tr("{} von {} Schritten gehen in die Gegenrichtung. Hast du nur in eine Richtung gedreht, liegt es am Rad im Headset.", wrong, len(s))
        elif len(s) >= 30:
            text = tr("Das Rad meldet sauber nur eine Richtung. Springt die Lautstärke trotzdem, liegt es am Rechner.")
        else:
            text = tr("Noch zu wenig Schritte für ein Ergebnis.")
        self.wheel_result.setText(text)

    def _axes(self) -> None:
        box, lay = section(tr("Achsen"))
        lay.addWidget(text_label(tr("Bewege die Kappe in alle Richtungen. Zu sehen ist, was bei den Programmen ankommt."), "hint"))
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        self.axes = []
        for i, name in enumerate(AXES):
            bar = QProgressBar()
            bar.setRange(-500, 500)
            bar.setValue(0)
            bar.setTextVisible(False)
            bar.setAccessibleName(name)
            num = QLabel("0")
            num.setMinimumWidth(48)
            num.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(QLabel(name), i, 0)
            grid.addWidget(bar, i, 1)
            grid.addWidget(num, i, 2)
            self.axes.append((bar, num))
        lay.addLayout(grid)
        self.lay.addWidget(box)

    def _mouse_buttons(self, info: dict) -> None:
        clear(self.mouse_grid)
        self.expected = []
        for i, a in enumerate(info["profiles"][info["active"]]["buttons"]):
            w = QLabel(tr("Taste {}\n{}", i + 1, a['label']))
            w.setAlignment(Qt.AlignmentFlag.AlignCenter)
            w.setObjectName("tile")
            w.setMinimumHeight(48)
            self.mouse_grid.addWidget(w, i // 4, i % 4)
            kind: str = a["type"]
            value: Any = a.get("button")
            if kind == "key":
                value = a["combo"].split("+")[-1]
            elif kind == "function":
                kind, value = {1: ("tilt", 1), 2: ("tilt", 2), 3: ("dpi_step", None), 4: ("dpi_step", None),
                               5: ("dpi_step", None), 6: ("dpi_step", None), 8: ("profile", None),
                               9: ("profile", None), 10: ("profile", None)}.get(a["code"], ("", None))  # fmt: skip
            self.expected.append((w, kind, value))

    def _seen(self, kind: str, value: Any) -> None:
        for w, k, v in self.expected:
            if k == kind and v in (None, value):
                mark(w, "ok")

    def _logo(self) -> None:
        self.logo_button.setEnabled(False)
        QTimer.singleShot(15000, self._logo_done)
        self.api.call("lcd_logo_test", None, self.logo_text.setText)

    def _logo_done(self) -> None:
        self.logo_button.setEnabled(True)

    def _count_keys(self) -> None:
        self.count_button.setEnabled(False)

        def fail(text: str) -> None:
            self.count_text.setText(text)
            self.count_button.setEnabled(True)

        self.api.call("lcd_key_count", None, fail)

    def _lcd(self) -> None:
        self.lcd_button.setEnabled(False)

        def fail(text: str) -> None:
            self.lcd_text.setText(text)
            self.lcd_button.setEnabled(True)

        self.api.call("lcd_brightness_test", None, fail)

    def _led(self) -> None:
        self.led_button.setEnabled(False)

        def fail(msg: str) -> None:
            self.led_button.setEnabled(True)
            self.api.failed.emit(msg)

        self.api.call("led_test", None, fail, dev_id=self.id)

    def _reset(self) -> None:
        self.done = set()
        for w in self.tiles.values():
            mark(w, "")
        self._count()

    def _count(self) -> None:
        n, total = len(self.done), len(self.tiles)
        rest = [KEY_NAMES.get(k, k) for k in self.tiles if k not in self.done]
        text = tr("{} von {} Tasten erkannt.", n, total)
        if not rest:
            text += tr(" Alles in Ordnung.")
        elif len(rest) <= 6:
            text += tr(" Fehlt noch: {}.", ', '.join(rest))
        else:
            text += tr(" Drücke jede Taste einmal. Belegungen werden dabei nicht ausgelöst.")
        self.count.setText(text)

    def on_event(self, e: dict) -> None:
        if e["event"] == "key" and e["key"] in self.tiles:
            if e["down"]:
                self.done.add(e["key"])
                self._count()
            mark(self.tiles[e["key"]], "down" if e["down"] else "ok")
        elif e["event"] == "motion":
            for (bar, num), v in zip(self.axes, e["axes"]):
                bar.setValue(max(-500, min(500, v)))
                num.setText(str(v))
        elif e["event"] == "wheel":
            self._wheel_step(e["up"])
        elif e["event"] == "mouse":
            self._seen(e["what"], e["value"])
        elif e["event"] == "key_count" and hasattr(self, "count_text"):
            self.count_text.setText(e["text"])
            self.count_button.setEnabled(e["done"])
        elif e["event"] == "lcd_test" and hasattr(self, "lcd_text"):
            self.lcd_text.setText(e["text"])
            self.lcd_button.setEnabled(e["done"])
        elif e["event"] == "led_test" and hasattr(self, "led_text"):
            self.led_text.setText(e["text"])
            self.swatch.setStyleSheet(f"background: {e['color']}; border-radius: 6px;" if e["color"] else "")
        elif e["event"] == "led_test_done" and hasattr(self, "led_text"):
            self.led_button.setEnabled(True)
            self.led_text.setText(e["text"])


def mark(w: QLabel, state: str) -> None:
    w.setProperty("state", state)
    w.style().unpolish(w)
    w.style().polish(w)
