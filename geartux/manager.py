"""Findet Geräte, hält sie aktuell und verbindet Tasten mit Aktionen."""

from __future__ import annotations

import base64
import contextlib
import io
import logging
import os
import queue
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import config as cfg
from . import controls, g19, lcd, macros, mic, mumble, online, sound, space, teamspeak, teamspeak6, tools, vault
from .focus import Watcher, app_name, candidates, enable_gnome_extension, running
from .hidpp import CenturionDevice, Channel, DeviceOffline, FeatureDevice, HidppError, NotSupported
from .hidraw import HidrawInfo, HidrawTransport, Transport, enumerate_hidraw
from .i18n import tr
from .onboard import Onboard

log = logging.getLogger(__name__)

KINDS = {0: "keyboard", 1: "remote", 2: "numpad", 3: "mouse", 4: "touchpad", 5: "trackball", 6: "presenter",
         7: "receiver", 8: "headset", 10: "wheel", 11: "joystick", 12: "gamepad"}  # fmt: skip
WATCHED = (0x1D4B, 0x8010, 0x8020, 0x8030, 0x8100, 0x1000, 0x1001, 0x1004, 0x1F20)


class HidppDevice:
    """Ein über HID++ angesprochenes Gerät samt seiner Einstellungen."""

    def __init__(self, dev: FeatureDevice | CenturionDevice, info: HidrawInfo, wireless: bool):
        self.dev = dev
        self.online = True
        self.wireless = wireless
        self.name, self.kind, unit = info.name, "headset" if dev.centurion else "device", ""
        if not dev.centurion:
            if dev.has(0x0005):
                self.name = self._read_name() or self.name
                self.kind = KINDS.get(dev.call(0x0005, 2)[0], "device")
            if dev.has(0x0003):
                raw = dev.call(0x0003, 0)[1:5]
                unit = raw.hex() if any(raw) and raw != b"\xff" * 4 else ""
        self.id = unit or f"{info.pid:04x}-{info.uniq or dev.index}"
        self.controls = {c.id: c for c in controls.build(dev)}
        if not dev.centurion:
            for f in WATCHED:
                dev.has(f)
        self.battery = controls.battery(dev)
        self.mouse: dict | None = None  # DPI und Profil, siehe Manager._read_mouse
        self.mic: mic.Mic | None = None
        self.onboard: Onboard | None = None
        if self.kind == "mouse" and dev.has(0x8100):
            try:
                self.onboard = Onboard(dev)
            except (NotSupported, HidppError) as e:
                log.info("%s: Mausspeicher nicht bearbeitbar: %s", self.name, e)
        self.keys: list[str] = []
        if not dev.centurion and dev.has(0x8010):
            self.keys = [f"G{i + 1}" for i in range(dev.call(0x8010, 0)[0])]
            if dev.has(0x8020):
                self.keys += [f"M{i + 1}" for i in range(dev.call(0x8020, 0)[0])]
            if dev.has(0x8030):
                self.keys.append("MR")
        self.bindable = [k for k in self.keys if k[0] == "G" or k == "MR"]
        self.down: dict[int, set[str]] = {}

    def _read_name(self) -> str:
        size = self.dev.call(0x0005, 0)[0]
        raw = b""
        while len(raw) < size:
            part = self.dev.call(0x0005, 1, len(raw))
            raw += part[: size - len(raw)]
        return raw.decode("utf-8", "replace").strip("\0 ")

    def set_bank_leds(self, names: list[str]) -> None:
        d = self.dev
        if d.has(0x8020):
            d.call(0x8020, 1, sum(1 << int(n[1]) - 1 for n in names if n != "MR"))
        if d.has(0x8030):
            d.call(0x8030, 0, int("MR" in names))

    def keys_from(self, fid: int, data: bytes) -> list[tuple[str, bool]]:
        if fid == 0x8010:
            now = {f"G{i + 1}" for i in range(32) if int.from_bytes(data[:4], "little") >> i & 1}
        elif fid == 0x8020:
            now = {f"M{i + 1}" for i in range(8) if data[0] >> i & 1}
        else:
            now = {"MR"} if data[0] else set()
        old = self.down.get(fid, set())
        self.down[fid] = now
        return [(k, False) for k in sorted(old - now)] + [(k, True) for k in sorted(now - old)]


AnyDevice = HidppDevice | g19.G19 | space.SpaceMouse


class Node:
    """Ein geöffneter hidraw-Knoten mit einem oder (Empfänger) mehreren Geräten."""

    def __init__(self, info: HidrawInfo, channel: Channel | CenturionDevice):
        self.info = info
        self.channel = channel
        self.receiver = False
        self.devices: dict[int, HidppDevice] = {}
        self.mic: mic.Mic | None = None


BRIGHTNESS_STEPS = (("A", 100), ("B", 255)) * 6


class Manager:
    def __init__(
        self,
        config: cfg.Config,
        enumerate_nodes: Callable[[], list[HidrawInfo]] = enumerate_hidraw,
        open_node: Callable[[HidrawInfo], Transport] = lambda i: HidrawTransport(i.node),
        find_g19: Callable[[], Any] = g19.find,
        engine: macros.MacroEngine | None = None,
        emit: Callable[[dict], None] = lambda _e: None,
        find_space: Callable[[], space.Client | None] = space.connect,
        mic_audio: Callable[[int, mic.Listener], mic.Audio] = mic.PulseAudio,
        secrets: Any = None,
        audio: type[sound.Sound] = sound.Sound,
    ):
        self.config = config
        self.vault = secrets or vault.Vault()
        self._vault_wake, self._vault_idle = threading.Event(), threading.Event()
        self.vault_state = ""  # "", "locked" oder "missing"
        self.emit = emit
        self.sound = audio(config.data.get("sound", {}), self._keep_sound, cfg.state_dir() / "sound")
        self.engine = engine or macros.MacroEngine()
        self._enumerate, self._open, self._find_g19 = enumerate_nodes, open_node, find_g19
        self._lock = threading.RLock()  # schützt Geräteliste und Konfiguration
        self._work = threading.Lock()  # nur ein Mausspeicher-/LED-Vorgang gleichzeitig
        self.nodes: dict[str, Node] = {}
        self.g19: g19.G19 | None = None
        self._find_space, self._mic_audio = find_space, mic_audio
        self._space_client: space.Client | None = None
        self.space: space.SpaceMouse | None = None
        self.issues: dict[str, str] = {}
        self.testers: set[object] = set()
        self._presses: list[float] | None = None  # läuft der Zähltest, landen die Displaytasten hier
        self._tasks: queue.Queue[Callable[[], None] | None] = queue.Queue()
        self._stop = threading.Event()
        self._retry_at: dict[str, float] = {}
        self.focus: list[str] = []  # Kennungen des Programms im Vordergrund
        self.recent: dict[str, str] = {}  # zuletzt benutzte Programme: Kennung -> Name
        self._shown: dict[str, str | None] = {}  # zuletzt gemeldete Belegung je Gerät
        self.watcher: Watcher | None = None
        self._extension_seen = False
        self._unlocking = False
        self._windows: list[tuple[str, str, int]] = []  # offene Fenster laut GNOME-Erweiterung
        self._threads = [
            threading.Thread(target=self._worker, name="manager", daemon=True),
            threading.Thread(target=self._ticker, name="ticker", daemon=True),
            threading.Thread(target=self._vault_loop, name="vault", daemon=True),
        ]

    # -- Ton ---------------------------------------------------------------------------------
    def _keep_sound(self, values: dict) -> None:
        with self._lock:
            self.config.data["sound"] = dict(values)
            self.config.save()

    def sound_config(self, changes: dict | None = None) -> dict:
        if changes:
            self.sound.change(changes)
        return self.sound.state()

    def sound_test(self, part: str) -> None:
        self.sound.test(part, lambda text, done: self.emit({"event": "sound_test", "part": part, "text": text, "done": done}))

    # -- Schlüsselbund -----------------------------------------------------------------------
    def _vault_loop(self) -> None:
        """Eigener Thread: der Schlüsselbund kann beim Anmelden noch fehlen und darf sonst nichts aufhalten."""
        wait = 3
        while not self._stop.is_set():
            self._vault_wake.clear()
            try:
                self._sync_vault()
                self.vault_state = ""
            except (vault.Locked, vault.Unavailable) as e:
                state = "locked" if isinstance(e, vault.Locked) else "missing"
                if state != self.vault_state:
                    log.info("Schlüsselbund %s", "gesperrt" if state == "locked" else f"nicht nutzbar: {e}")
                self.vault_state = state
            self._vault_idle.set()
            self._vault_wake.wait(wait if self.vault_state else None)
            wait = min(60, wait * 2)

    def _sync_vault(self) -> None:
        """Bringt Token in den Schlüsselbund und holt sie nach dem Start von dort."""
        for k in cfg.SECRETS:
            with self._lock:
                value, kept = self.config.data["lcd"].get(k, ""), self.config.vaulted.get(k, "")
            if value != vault.MARK and value == kept:
                continue
            if value == vault.MARK:
                new = self.vault.get(k)
            elif value:
                self.vault.put(k, value)
                if self.vault.get(k) != value:  # erst wenn es dort sicher liegt, verschwindet es aus der Datei
                    raise vault.Unavailable("Eintrag nicht lesbar")
                new = value
            else:
                self.vault.delete(k)
                new = ""
            with self._lock:
                c = self.config.data["lcd"]
                if c.get(k, "") != value:
                    self._vault_wake.set()  # inzwischen geändert, gleich noch einmal
                    continue
                c[k] = self.config.vaulted[k] = new
                self.config.save()
                c, dev = dict(c), self.g19
            if dev and value == vault.MARK:
                dev.display.configure(c)

    def _unlock_vault(self) -> None:
        def run() -> None:
            with contextlib.suppress(vault.Locked, vault.Unavailable):
                self.vault.unlock()
            self._unlocking = False
            self._vault_wake.set()

        if not self._unlocking:
            self._unlocking = True
            threading.Thread(target=run, daemon=True).start()

    # -- Lebenszyklus ------------------------------------------------------------------------
    def start(self) -> None:
        for t in self._threads:
            t.start()
        self.sound.start()

    def stop(self) -> None:
        self._stop.set()
        self._vault_wake.set()
        self.sound.close()
        if self.watcher:
            self.watcher.stop()
        self._tasks.put(None)
        self._threads[0].join(5)
        self.engine.release_all()
        with self._lock:
            nodes, self.nodes = list(self.nodes.values()), {}
            keyboard, self.g19 = self.g19, None
            puck, self.space = self.space, None
        for n in nodes:
            if n.mic:
                n.mic.close()
            for dev in n.devices.values():
                if dev.online and dev.controls.get("gkeys") and dev.controls["gkeys"].value:
                    try:
                        dev.dev.call(0x8010, 2, 0)  # G-Tasten wieder an die Tastatur zurückgeben
                    except (HidppError, DeviceOffline):
                        pass
            n.channel.close()
        if keyboard:
            keyboard.close()
        if puck:
            puck.close()
        elif self._space_client:
            self._space_client.close()

    def _worker(self) -> None:
        while (task := self._tasks.get()) is not None:
            try:
                task()
            except (HidppError, DeviceOffline) as e:
                log.info("Vorgang nicht möglich: %s", e)
            except Exception:
                log.exception("Fehler in der Geräteverwaltung")

    def _ticker(self) -> None:
        tick = 0
        while not self._stop.is_set():
            if self._tasks.qsize() < 5:
                self._tasks.put(self.scan)
                if tick and tick % 150 == 0:
                    self._tasks.put(self._refresh_batteries)
            tick += 1
            self._stop.wait(2)

    # -- Erkennung ---------------------------------------------------------------------------
    def scan(self) -> None:
        infos = {i.key: i for i in self._enumerate() if i.is_hidpp or i.is_centurion}
        for key in [k for k, n in self.nodes.items() if k not in infos or n.channel.closed.is_set()]:
            self._drop(key)
        for key in [k for k in self.issues if k.startswith("/dev/") and k not in infos]:
            del self.issues[key]
        for key, info in infos.items():
            if key not in self.nodes:
                self._add(key, info)
            node = self.nodes.get(key)
            if node and time.monotonic() >= self._retry_at.get(key, 0):
                self._probe(key, node)
        self._scan_g19()
        self._scan_space()

    def _add(self, key: str, info: HidrawInfo) -> None:
        try:
            transport = self._open(info)
        except OSError as e:
            if self.issues.get(key) is None:
                log.warning("%s (%s): %s", info.name, info.node, e)
            self.issues[key] = tr("{}: kein Zugriff auf {} ({})", info.name, info.node, e.strerror)
            return
        self.issues.pop(key, None)

        def notify(index: int, feature: int, addr: int, data: bytes) -> None:
            self._notified(key, index, feature, addr, data)

        cls = CenturionDevice if info.is_centurion and not info.is_hidpp else Channel
        node = Node(info, cls(transport, info.report_ids, notify))
        with self._lock:
            self.nodes[key] = node
        self._retry_at[key] = 0

    def _drop(self, key: str) -> None:
        with self._lock:
            node = self.nodes.pop(key)
        node.channel.close()
        if node.mic:
            node.mic.close()
        self._retry_at.pop(key, None)
        for d in node.devices.values():
            self._release_keys(d)
        self._changed()

    def _probe(self, key: str, node: Node) -> None:
        """Sucht neue oder wieder erreichbare Geräte auf einem Knoten."""
        self._retry_at[key] = time.monotonic() + 15
        ch = node.channel
        if isinstance(ch, CenturionDevice):
            if not node.devices.get(0xFF) or not node.devices[0xFF].online:
                try:
                    ch.discover()
                    self._attach(node, ch, True)
                except (DeviceOffline, HidppError, NotSupported):
                    pass
            return
        if not node.receiver and not node.devices:
            for index in (0xFF, 0x00):
                version = ch.ping(index)
                if version is None:
                    continue
                if version >= 2:
                    self._attach(node, FeatureDevice(ch, index), False)
                    return
                if index == 0xFF:
                    node.receiver = True
                    self._enable_receiver_events(ch)
                break
        if node.receiver:
            for index in range(1, 7):
                known = node.devices.get(index)
                if (known is None or not known.online) and (ch.ping(index, 0.6) or 0) >= 2:
                    self._attach(node, FeatureDevice(ch, index), True)
        else:
            for index, d in list(node.devices.items()):
                if not d.online and (ch.ping(index) or 0) >= 2:
                    self._attach(node, FeatureDevice(ch, index), d.wireless)

    @staticmethod
    def _enable_receiver_events(ch: Channel) -> None:
        try:
            flags = bytearray(ch.raw(0xFF, 0x81, 0x00, b"\0\0\0")[:3])
            flags[1] |= 0x01  # Verbindungsmeldungen der Funkgeräte
            ch.raw(0xFF, 0x80, 0x00, bytes(flags))
        except (HidppError, DeviceOffline) as e:
            log.debug("Empfänger-Meldungen nicht aktivierbar: %s", e)

    def _attach(self, node: Node, dev: FeatureDevice | CenturionDevice, wireless: bool) -> None:
        try:
            d = HidppDevice(dev, node.info, wireless)
        except (DeviceOffline, HidppError, NotSupported, IndexError) as e:
            log.info("%s antwortet noch nicht vollständig: %s", node.info.name, e)
            return
        with self._lock:
            taken = {x.id for n in self.nodes.values() for i, x in n.devices.items() if (n, i) != (node, dev.index)}
            if d.id in taken:
                d.id += f"-{node.info.pid:04x}"
            node.devices[dev.index] = d
        log.info("Gerät bereit: %s (%s)", d.name, d.id)
        if node.info.pid in mic.PIDS and "sidetone" in d.controls and isinstance(node.channel, Channel):
            self._attach_mic(node, d)
        self._restore(d)
        if d.mic:
            d.mic.set_online(True)
        self._read_mouse(d)
        self._changed()

    def _attach_mic(self, node: Node, d: HidppDevice) -> None:
        if not node.mic:
            node.mic = mic.Mic(node.info.pid, lambda pressed: self._mic_changed(node, pressed), self._mic_audio)
            assert isinstance(node.channel, Channel)
            node.channel.on_other = lambda data: self._headset_report(node, data)
        m = d.mic = node.mic
        m.quiet(mic.AFTER_POWER)
        d.controls["mic_open"] = controls.Control(
            "mic_open", tr("Mikrofon offen halten"), tr("Audio"), "toggle", m.set_enabled, lambda: m.enabled, value=m.enabled,
            help=tr("Nötig für Mithören und die Stumm-Anzeige: Das Headset spielt deine Stimme nur ein, solange ein Programm "
                 "das Mikrofon benutzt. Aufgenommen oder gespeichert wird nichts, der Desktop zeigt das Mikrofon aber "
                 "als benutzt an."))  # fmt: skip

    def _headset_report(self, node: Node, data: bytes) -> None:
        """Läuft im Lese-Thread. Rad: 01 01 = lauter, 01 02 = leiser, 01 00 = losgelassen."""
        if node.mic:
            node.mic.report(data)
        if self.testers and len(data) >= 2 and data[0] == 1 and data[1] in (1, 2):
            d = next((x for x in node.devices.values() if x.mic), None)
            if d:
                self.emit({"event": "wheel", "device": d.id, "up": data[1] == 1})

    def _mic_changed(self, node: Node, pressed: bool) -> None:
        d = next((x for x in node.devices.values() if x.mic), None)
        if not d or not node.mic:
            return
        s = node.mic.state()
        self.emit({"event": "mic_state", "device": d.id, "name": d.name, "show": pressed and d.online, **s})
        if pressed and d.online and self.g19 and not self.g19.display.in_menu:
            self.g19.display.toast(tr("Mikrofon stumm") if s["muted"] else tr("Mikrofon an"))

    def _restore(self, d: AnyDevice) -> None:
        if isinstance(d, HidppDevice) and d.mic:
            d.mic.quiet(mic.AFTER_POWER)
        with self._lock:
            c = self.config.device(d.id)
            c["name"] = d.name
            saved, bank = dict(c["settings"]), c["bank"]
        for cid, control in d.controls.items():
            if isinstance(d, g19.G19) and cid == "lcd_brightness":
                saved.setdefault(cid, control.value)  # das Panel merkt sich seinen letzten Wert, nicht den angezeigten
            if control.persist and cid in saved and saved[cid] != (control.value if cid == "mode" else None):
                try:
                    control.set(saved[cid])
                except (ValueError, HidppError) as e:
                    log.warning("%s: %s nicht wiederhergestellt: %s", d.name, control.label, e)
                except DeviceOffline:
                    return
        if d.keys:
            self._leds(d, bank)

    def _leds(self, d: AnyDevice, bank: int) -> None:
        try:
            if isinstance(d, g19.G19):
                d.select_bank(bank)
            else:
                d.set_bank_leds([f"M{bank}"])
        except (HidppError, DeviceOffline, OSError, KeyError) as e:
            log.debug("M-LEDs: %s", e)

    def _scan_g19(self) -> None:
        if self.g19 or time.monotonic() < self._retry_at.get("g19", 0):
            return
        self._retry_at["g19"] = time.monotonic() + 4
        usb = self._find_g19()
        if usb is None:
            self.issues.pop("g19", None)
            return
        display = lcd.Display(self.config.data["lcd"], self._lcd_devices, self._lcd_changed, self._lcd_bindings)
        try:
            dev = g19.G19(usb, display, lambda k, down: self._key(dev, k, down), self._g19_lost)
        except OSError as e:  # USBError ist ein OSError
            if "g19" not in self.issues:
                log.warning("G19: %s", e)
            reason = tr("keine Berechtigung") if e.errno == 13 else tr("von anderem Programm belegt") if e.errno == 16 else str(e)
            self.issues["g19"] = tr("Logitech G19: kein Zugriff ({})", reason)
            return
        self.issues.pop("g19", None)
        with self._lock:
            self.g19 = dev
            saved = self.config.device(dev.id)["settings"]
            if "backlight" in saved:  # bis 0.1.0 gab es nur eine Farbe für alle Ebenen
                saved.setdefault("color.1", saved.pop("backlight"))
        try:
            self._restore(dev)
        except OSError as e:
            log.warning("G19: %s", e)
        dev.start()
        self._show_program(dev)
        log.info("Gerät bereit: Logitech G19")
        self._changed()

    def _scan_space(self) -> None:
        client = self._space_client
        if client and client.closed.is_set():
            client = self._space_client = None
            with self._lock:
                old, self.space = self.space, None
            if old:
                self._release_keys(old)
                old.close()
                self._changed()
        if self.space or time.monotonic() < self._retry_at.get("space", 0):
            return
        self._retry_at["space"] = time.monotonic() + 4
        if not client:
            try:
                client = self._space_client = self._find_space()
            except space.TooOld:
                self._retry_at["space"] = time.monotonic() + 60
                if name := space.plugged_in():
                    self.issues["space"] = tr("{}: Der Systemdienst spacenavd ist zu alt, nötig ist Version 1.0", name)
                return
            except OSError as e:
                log.info("spacenavd: %s", e)
                return
        if not client:
            name = space.plugged_in()
            if name:
                self.issues["space"] = tr("{}: Der Systemdienst spacenavd läuft nicht (Paket „spacenavd“)", name)
            else:
                self.issues.pop("space", None)
            return
        self.issues.pop("space", None)
        try:
            d = space.SpaceMouse(client, lambda k, down: self._key(d, k, down),
                                 lambda axes: self.emit({"event": "motion", "device": d.id, "axes": axes}))  # fmt: skip
        except ValueError:
            return  # Dienst läuft, aber keine SpaceMouse angesteckt
        except OSError as e:
            log.info("SpaceMouse: %s", e)
            client.close()
            return
        with self._lock:
            self.space = d
            self.config.device(d.id)["name"] = d.name
        d.set_test(bool(self.testers))
        self._show_program(d)
        log.info("Gerät bereit: %s", d.name)
        self._changed()

    def _apply_space(self, d: space.SpaceMouse) -> None:
        """Achsen und Tasten auf die Werte des aktiven Programms stellen."""

        def task() -> None:
            with self._lock:
                c = self.config.device(d.id)
                program = self._program(c)
                p = c["programs"][program] if program else {}
                settings = {**d.defaults, **c["settings"], **p.get("settings", {})}
                actions = {**c["bindings"].get("1", {}), **p.get("bindings", {}).get("1", {})}
                actions = {k: a for k, a in actions.items() if a["type"] != "pass"}
            try:
                d.apply({k: settings[k] for k in d.controls}, actions)
            except OSError as e:
                log.info("SpaceMouse: %s", e)

        self._tasks.put(task)

    def set_tester(self, client: object, on: bool) -> None:
        """Tastentest an/aus. Achsen werden nur währenddessen übertragen."""
        (self.testers.add if on else self.testers.discard)(client)

        def task() -> None:
            if self.space:
                try:
                    self.space.set_test(bool(self.testers))
                except OSError:
                    pass

        self._tasks.put(task)

    def _g19_lost(self) -> None:
        def drop() -> None:
            with self._lock:
                dev, self.g19 = self.g19, None
            if dev:
                self._release_keys(dev)
                dev.close()
                self._changed()

        self._tasks.put(drop)

    # -- Ereignisse --------------------------------------------------------------------------
    def _notified(self, key: str, index: int, feature: int, addr: int, data: bytes) -> None:
        """Läuft im Lese-Thread: darf keine Anfragen stellen, nur Aufgaben einreihen."""
        node = self.nodes.get(key)
        if not node:
            return
        if feature == 0x41:  # Empfänger: Funkverbindung auf-/abgebaut
            linked = not data[0] & 0x40
            known = node.devices.get(index)
            if known and not linked:
                self._offline(known)
            elif linked:
                self._tasks.put(lambda: self._reprobe(key, known))
            return
        d = node.devices.get(index)
        if not d or isinstance(node.channel, CenturionDevice):
            return
        fid = d.dev.by_index(feature)
        if fid in (0x8010, 0x8020, 0x8030) and addr >> 4 == 0:
            for name, down in d.keys_from(fid, data):
                self._key(d, name, down)
        elif fid == 0x1D4B:
            self._tasks.put(lambda: self._restore(d))
        elif fid == 0x1F20 and addr >> 4 == 0:  # Headset: 0 mV heißt ausgeschaltet
            if d.mic:
                d.mic.quiet(mic.AFTER_POWER)
            if not any(data[:2]):
                self._offline(d)
            elif d.online:
                self._tasks.put(lambda: self._battery(d))
            else:
                self._tasks.put(lambda: self._reprobe(key, d))
        elif fid in (0x1000, 0x1001, 0x1004) and addr >> 4 == 0:
            self._tasks.put(lambda: self._battery(d))
        elif fid == 0x8100 and addr >> 4 in (0, 1):
            what = "profile" if addr >> 4 == 0 else "dpi_step"
            self.emit({"event": "mouse", "device": d.id, "what": what, "value": data[1] if what == "profile" else data[0]})
            step = data[0] if what == "dpi_step" else None
            self._tasks.put(lambda: self._read_mouse(d, step, show=what))

    def _reprobe(self, key: str, known: HidppDevice | None) -> None:
        if node := self.nodes.get(key):
            if known and known.online:
                self._restore(known)
            else:
                self._probe(key, node)

    def _offline(self, d: HidppDevice) -> None:
        if d.online:
            d.online = False
            if d.mic:
                d.mic.set_online(False)
            self._release_keys(d)
            self._changed()

    def _release_keys(self, d: AnyDevice) -> None:
        for k in d.keys:
            self.engine.release((d.id, k))

    def _key(self, d: AnyDevice, key: str, down: bool) -> None:
        if isinstance(d, g19.G19) and key in g19.L_KEYS:
            if down and self._presses is not None:
                self._presses.append(time.monotonic())
            elif down and not self.testers:
                d.display.key(key)
            self.emit({"event": "key", "device": d.id, "key": key, "down": down})
            return
        self.emit({"event": "key", "device": d.id, "key": key, "down": down})
        if self.testers:  # im Tastentest nichts auslösen
            if not down:
                self.engine.release((d.id, key))
            return
        if key in ("M1", "M2", "M3"):
            if down:
                self.set_bank(d.id, int(key[1]))
        elif key in d.bindable:
            token = (d.id, key)
            if not down:
                self.engine.release(token)
                return
            with self._lock:
                c = self.config.device(d.id)
                bank, program = str(c["bank"]), self._program(c)
                own = c["programs"][program]["bindings"].get(bank, {}).get(key) if program else None
                action = own or c["bindings"].get(bank, {}).get(key)
                if action and action["type"] == "pass":
                    action = None
            if action and action["type"] != "space":  # die erledigt spacenavd
                self.engine.press(token, action, self.config.data["layout"])

    def _read_mouse(self, d: AnyDevice, step: int | None = None, show: str = "") -> None:
        """DPI und Profil lesen. show: an der Maus umgeschaltet ("profile" oder "dpi_step"), also einblenden."""
        if not isinstance(d, HidppDevice) or not d.online or d.kind != "mouse" or "dpi" not in d.controls:
            return
        old = d.mouse or {}
        new: dict = {"dpi": None, "steps": [], "step": None, "profile": None, "profile_name": ""}
        mode = d.controls.get("mode")
        if d.onboard and mode and mode.value == "onboard":
            if self._work.acquire(timeout=3):  # nicht mitten in einen Schreibvorgang lesen
                try:
                    new.update(d.onboard.current())
                except HidppError as e:
                    log.info("%s: Profil nicht lesbar: %s", d.name, e)
                finally:
                    self._work.release()
            else:
                new.update({k: v for k, v in old.items() if k in ("steps", "profile", "profile_name")})
        dpi = d.controls["dpi"]
        before = dpi.value
        if step is not None and step < len(new["steps"]):
            dpi.value = new["steps"][step]
        else:
            dpi.refresh()
        new["dpi"] = dpi.value
        if dpi.value in new["steps"]:
            new["step"] = new["steps"].index(dpi.value)
        d.mouse = new
        if dpi.value != before:
            self.emit({"event": "control", "device": d.id, "control": "dpi", "value": dpi.value})
        if new == old and not show:
            return
        self.emit({"event": "mouse_state", "device": d.id, "name": d.name, "show": show, **new})
        if show and self.g19 and not self.g19.display.in_menu and self.g19.display.page != "mouse":
            self.g19.display.toast(new["profile_name"] if show == "profile" and new["profile"] else f"{new['dpi']} DPI")

    def _battery(self, d: HidppDevice) -> None:
        try:
            new = controls.battery(d.dev)
        except DeviceOffline:
            self._offline(d)
            return
        if new != d.battery:
            d.battery = new
            self._changed()

    def _refresh_batteries(self) -> None:
        for d in self._devices():
            if isinstance(d, HidppDevice) and d.online:
                self._battery(d)

    def _changed(self) -> None:
        self.emit({"event": "devices"})

    def _lcd_devices(self) -> list[dict]:
        return [self._summary(d) for d in self._devices() if not isinstance(d, g19.G19)]

    def _lcd_bindings(self) -> dict[str, str]:
        """Was die G-Tasten der G19 gerade auslösen."""
        with self._lock:
            c = self.config.device(g19.G19.id)
            bank, program = str(c["bank"]), self._program(c)
            own = c["programs"][program]["bindings"].get(bank, {}) if program else {}
            merged = {**c["bindings"].get(bank, {}), **own}
            return {k: tools.describe_action(a).removeprefix("▸ ") for k, a in merged.items() if a["type"] != "pass"}

    def _save_page(self) -> None:
        with self._lock:
            state = self.config.snapshot()
        self.config.write(state)  # ohne Sperre: das Zeichnen braucht sie und soll nicht auf die Platte warten

    def _lcd_changed(self, name: str, value: Any) -> None:
        dev = self.g19
        if not dev:
            return
        if name == "notice":
            self.emit({"event": "notice", "text": value})
            return
        if name == "page":
            self.config.data["lcd"]["page"] = value
            self._tasks.put(self._save_page)  # die Platte darf die Tasten nicht aufhalten
            return

        def apply() -> None:
            if name == "program_step":
                with self._lock:
                    c = self.config.device(dev.id)
                    order = [None, "", *c["programs"]]
                    pinned = order[(order.index(c["pinned"]) + value) % len(order)]
                self.pin_program(dev.id, pinned)
            elif name == "theme":
                self.lcd_config({"theme": value})
            elif name == "color":
                bank, color = value
                self.set_control(dev.id, f"color.{bank}", color)
            else:
                v = max(10, min(100, dev.controls["lcd_brightness"].value + value))
                self.set_control(dev.id, "lcd_brightness", v)
                if not dev.display.in_menu:
                    dev.display.toast(tr("Helligkeit {} %", v))

        self._tasks.put(apply)

    # -- Schnittstelle für Oberfläche und Kommandozeile --------------------------------------
    def _devices(self) -> list[AnyDevice]:
        with self._lock:
            out: list[AnyDevice] = [d for d in (self.g19, self.space) if d]
            return out + [d for n in self.nodes.values() for d in n.devices.values()]

    def _find(self, dev_id: str) -> AnyDevice:
        for d in self._devices():
            if d.id == dev_id:
                return d
        raise ValueError(tr("Gerät nicht gefunden"))

    def _online(self, dev_id: str) -> AnyDevice:
        d = self._find(dev_id)
        if not d.online:
            raise DeviceOffline(tr("{} ist gerade nicht erreichbar", d.name))
        return d

    @staticmethod
    def _summary(d: AnyDevice) -> dict:
        return {
            "id": d.id, "name": d.name, "kind": d.kind, "online": d.online, "battery": d.battery,
            "wireless": isinstance(d, HidppDevice) and d.wireless, "mouse": getattr(d, "mouse", None),
            "mic": d.mic.state() if isinstance(d, HidppDevice) and d.mic else None,
        }  # fmt: skip

    def status(self) -> dict:
        issues = list(self.issues.values())
        issues += [f"{d.name}: {d.mic.problem}" for d in self._devices()
                   if isinstance(d, HidppDevice) and d.mic and d.online and d.mic.problem]  # fmt: skip
        if not os.access("/dev/uinput", os.W_OK):
            issues.append(tr("Virtuelle Tastatur: kein Zugriff auf /dev/uinput, Tastenmakros gehen nicht"))
        return {
            "devices": [self._summary(d) for d in self._devices()], "issues": issues,
            "unsupported": self._unsupported(), "layout": self.config.data["layout"],
        }  # fmt: skip

    def _unsupported(self) -> list[str]:
        """Angeschlossene Logitech-Geräte ohne steuerbare Schnittstelle."""
        handled = {n.info.pid for n in self.nodes.values()} | {0xC228, 0xC229} | space.USB_IDS
        out = []
        for p in Path("/sys/bus/usb/devices").glob("*/idVendor"):
            try:
                pid = int((p.parent / "idProduct").read_text(), 16)
                if int(p.read_text(), 16) == 0x046D and pid not in handled:
                    name = (p.parent / "product").read_text().strip()
                    out.append(f"{name} (046d:{pid:04x})")
            except (OSError, ValueError):
                continue
        return sorted(out)

    def device(self, dev_id: str) -> dict:
        d = self._find(dev_id)
        with self._lock:
            c = self.config.device(d.id)
            shown = [x.describe() for x in d.controls.values()]
            if isinstance(d, space.SpaceMouse):  # Grundwerte, nicht die gerade aktiven eines Programms
                for x in shown:
                    x["value"] = c["settings"].get(x["id"], d.defaults[x["id"]])
            return {
                **self._summary(d), "controls": shown, "banks": "M1" in d.keys,
                "program_settings": isinstance(d, space.SpaceMouse),
                "keys": d.keys, "bindable": d.bindable, "bank": c["bank"], "bindings": c["bindings"],
                "programs": [{"id": k, **v} for k, v in c["programs"].items()], "pinned": c["pinned"],
                "active_program": self._program(c),
                "onboard": d.onboard is not None, "lcd": isinstance(d, g19.G19),
            }  # fmt: skip

    def set_control(self, dev_id: str, control: str, value: Any, program: str | None = None) -> Any:
        d = self._online(dev_id)
        c = d.controls.get(control)
        if not c:
            raise ValueError(tr("{} hat keine Einstellung {!r}", d.name, control))
        if isinstance(d, space.SpaceMouse):
            value = c.normalize(value)
            with self._lock:
                conf = self.config.device(d.id)
                self._target(conf, program).setdefault("settings", {})[control] = value
                self.config.save()
            self._apply_space(d)
            self.emit({"event": "control", "device": d.id, "control": control, "value": value, "program": program})
            return value
        if isinstance(d, HidppDevice) and d.mic:
            d.mic.quiet()
        try:
            result = c.set(value)
        except DeviceOffline:
            if isinstance(d, HidppDevice):
                self._offline(d)
            raise
        if isinstance(d, HidppDevice) and d.mic:
            d.mic.quiet()  # das Headset quittiert Schreibzugriffe wie einen Tastendruck
        if c.persist:
            with self._lock:
                self.config.device(d.id)["settings"][control] = result
                self.config.save()
        self.emit({"event": "control", "device": d.id, "control": control, "value": result})
        if control == "mode":  # der Wechsel ändert DPI, Rate und Tastenverhalten
            for other in ("dpi", "report_rate"):
                if other in d.controls:
                    d.controls[other].refresh()
                    self.emit({"event": "control", "device": d.id, "control": other, "value": d.controls[other].value})
        if control in ("mode", "dpi"):
            self._tasks.put(lambda: self._read_mouse(d))
        return result

    def refresh(self, dev_id: str) -> dict:
        for c in self._online(dev_id).controls.values():
            c.refresh()
        return self.device(dev_id)

    def set_bank(self, dev_id: str, bank: int) -> None:
        if bank not in (1, 2, 3):
            raise ValueError(tr("Ebene muss 1, 2 oder 3 sein"))
        d = self._find(dev_id)
        with self._lock:
            self.config.device(d.id)["bank"] = bank
            self.config.save()
        self._tasks.put(lambda: self._leds(d, bank))
        self.emit({"event": "bank", "device": d.id, "bank": bank})

    # -- Belegung je Programm ----------------------------------------------------------------
    def _program(self, c: dict) -> str | None:
        """Welche Programmbelegung gilt gerade? None = Standardbelegung."""
        if c["pinned"] is not None:
            return c["pinned"] or None
        return next((i for i in self.focus if i in c["programs"]), None)

    def _show_program(self, d: AnyDevice) -> None:
        with self._lock:
            c = self.config.device(d.id)
            active = self._program(c)
            name = c["programs"][active]["name"] if active else tr("Standard")
            changed = self._shown.get(d.id) != active
            self._shown[d.id] = active
        if isinstance(d, space.SpaceMouse):
            self._apply_space(d)
        if isinstance(d, g19.G19):
            d.display.program = name if c["pinned"] is not None else f"Auto ({name})"
            if changed and not d.display.in_menu:
                d.display.toast(tr("Belegung: {}", name))
            d.display.wake.set()
        self.emit({"event": "program", "device": d.id, "active": active, "pinned": c["pinned"]})

    def set_focus(self, app: str = "", instance: str = "", pid: int = 0) -> None:
        ids = candidates(app, instance, pid)
        if "geartux" in ids:
            ids = []  # beim Einstellen gilt die Standardbelegung
        if ids == self.focus:
            return
        self.focus = ids
        if ids:
            self.recent[ids[0]] = self.recent.pop(ids[0], None) or app_name(ids, app or instance or ids[0])
            while len(self.recent) > 15:
                del self.recent[next(iter(self.recent))]
        for d in self._devices():
            if d.bindable and self._shown.get(d.id) != self._program(self.config.device(d.id)):
                self._show_program(d)

    def report_focus(self, app: str = "", instance: str = "", pid: int = 0, windows: list | None = None) -> None:
        """Meldung der GNOME-Erweiterung."""
        self._extension_seen = True
        self._windows = [(str(w[0]), str(w[1]), int(w[2])) for w in windows or []]
        self.set_focus(str(app), str(instance), int(pid))

    def gnome_found(self) -> None:
        """GNOME unter Wayland: ohne Erweiterung bliebe die Umschaltung je Programm aus."""
        with self._lock:
            needed = any(d.get("programs") for d in self.config.data["devices"].values())
        if needed:
            enable_gnome_extension()

    def apps(self) -> dict:
        mode = self.watcher.mode if self.watcher else ""
        if self._extension_seen:
            mode = "gnome"
        hint = {
            "gnome": "" if self._extension_seen else tr("Zum Einrichten der Erkennung bitte einmal ab- und wieder anmelden."),
            "manual": tr("Diese Oberfläche verrät nicht, welches Programm vorn ist. Umschalten geht hier von Hand: "
                      "unten bei „Es gilt“ oder am G19-Display."),
            "noxprop": tr("Für die automatische Erkennung fehlt das Programm „xprop“ (Paket x11-utils)."),
        }.get(mode, "")  # fmt: skip
        found: dict[str, str] = {}
        for ids, name in running(mode, self._windows):
            if "geartux" not in ids:
                found.setdefault(ids[0], name)
        return {"mode": mode, "hint": hint,
                "running": [{"id": k, "name": v} for k, v in sorted(found.items(), key=lambda x: x[1].lower())],
                "recent": [{"id": k, "name": v} for k, v in reversed(self.recent.items())]}  # fmt: skip

    def add_program(self, dev_id: str, program: str, name: str = "") -> None:
        d = self._find(dev_id)
        program = program.strip().lower()
        if not program or not d.bindable:
            raise ValueError(tr("Programm fehlt"))
        with self._lock:
            entry: dict = {"name": name.strip() or program, "bindings": {}, "settings": {}}
            self.config.device(d.id)["programs"].setdefault(program, entry)
            self.config.save()
        if self.watcher and self.watcher.mode == "gnome":
            enable_gnome_extension()
        self._show_program(d)
        self.emit({"event": "programs", "device": d.id})

    def remove_program(self, dev_id: str, program: str) -> None:
        d = self._find(dev_id)
        with self._lock:
            c = self.config.device(d.id)
            c["programs"].pop(program, None)
            if c["pinned"] == program:
                c["pinned"] = None
            self.config.save()
        self._show_program(d)
        self.emit({"event": "programs", "device": d.id})

    def reset_program_settings(self, dev_id: str, program: str) -> None:
        """Eigene Achsenwerte des Programms verwerfen, die Tasten bleiben."""
        d = self._find(dev_id)
        with self._lock:
            self._target(self.config.device(d.id), program)["settings"] = {}
            self.config.save()
        self._show_program(d)
        self.emit({"event": "programs", "device": d.id})

    @staticmethod
    def _target(c: dict, program: str | None) -> dict:
        """Wohin eine Änderung gehört: in die Grundeinstellung oder zu einem Programm."""
        if program and program not in c["programs"]:
            raise ValueError(tr("Für dieses Programm gibt es keine Belegung"))
        return c["programs"][program] if program else c

    def pin_program(self, dev_id: str, program: str | None) -> None:
        """None = automatisch, "" = immer Standard, sonst immer dieses Programm."""
        d = self._find(dev_id)
        with self._lock:
            c = self.config.device(d.id)
            if program and program not in c["programs"]:
                raise ValueError(tr("Für dieses Programm gibt es keine Belegung"))
            c["pinned"] = program
            self.config.save()
        self._show_program(d)

    def set_binding(self, dev_id: str, bank: int, key: str, action: dict | None, program: str | None = None) -> None:
        d = self._find(dev_id)
        if key not in d.bindable or bank not in (1, 2, 3):
            raise ValueError(tr("Diese Taste ist nicht belegbar"))
        if action and action.get("type") == "pass":
            if not program:
                raise ValueError(tr("Weitergeben gibt es nur für einzelne Programme"))
            action = {"type": "pass", "value": ""}
        elif action and action.get("type") == "space":
            if not isinstance(d, space.SpaceMouse) or action.get("value") not in space.FUNCTIONS:
                raise ValueError(tr("Diese Funktion gibt es nur auf der SpaceMouse"))
            action = {"type": "space", "value": action["value"]}
        else:
            action = macros.validate(action, self.config.data["layout"])
        with self._lock:
            keys = self._target(self.config.device(d.id), program)["bindings"].setdefault(str(bank), {})
            if action:
                keys[key] = action
            else:
                keys.pop(key, None)
            self.config.save()
        if isinstance(d, space.SpaceMouse):
            self._apply_space(d)
        if action and "gkeys" in d.controls and not d.controls["gkeys"].value and d.online:
            self.set_control(dev_id, "gkeys", True)

    def set_layout(self, layout: str) -> None:
        if layout not in macros.keys.CHARMAPS:
            raise ValueError(tr("Layout muss de oder us sein"))
        with self._lock:
            self.config.data["layout"] = layout
            self.config.save()

    def _onboard(self, dev_id: str) -> tuple[HidppDevice, Onboard]:
        d = self._online(dev_id)
        if not isinstance(d, HidppDevice) or not d.onboard:
            raise ValueError(tr("{} hat keinen bearbeitbaren Profilspeicher", d.name))
        return d, d.onboard

    def onboard_read(self, dev_id: str) -> dict:
        d, o = self._onboard(dev_id)
        with self._work:
            return {**o.read(), "backups": cfg.list_backups(d.id)}

    def onboard_write(self, dev_id: str, index: int, changes: dict) -> dict:
        d, o = self._onboard(dev_id)
        with self._work:
            if not cfg.list_backups(d.id):
                cfg.save_backup(d.id, o.backup())
            o.write(index, changes)
        self._after_profile(d)
        return self.onboard_read(dev_id)

    def onboard_activate(self, dev_id: str, index: int) -> dict:
        d, o = self._onboard(dev_id)
        with self._work:
            o.activate(index)
        self._after_profile(d)
        return self.onboard_read(dev_id)

    def _after_profile(self, d: HidppDevice) -> None:
        """Das Profil soll gelten: gespeicherte Live-Werte würden es sonst wieder überdecken."""
        with self._lock:
            saved = self.config.device(d.id)["settings"]
            for cid in [c for c in saved if c in ("mode", "dpi", "report_rate") or c.startswith("led.")]:
                del saved[cid]
            self.config.save()
        controls.take_led_control(d.dev, False)
        for cid, c in d.controls.items():
            if cid.startswith("led."):
                c.value = None
            elif cid in ("mode", "dpi", "report_rate"):
                c.refresh()
        self._tasks.put(lambda: self._read_mouse(d))
        self._changed()

    def onboard_backup(self, dev_id: str) -> str:
        d, o = self._onboard(dev_id)
        with self._work:
            return cfg.save_backup(d.id, o.backup())

    def onboard_restore(self, dev_id: str, name: str) -> dict:
        d, o = self._onboard(dev_id)
        with self._work:
            o.restore(cfg.load_backup(d.id, name))
        self._after_profile(d)
        return self.onboard_read(dev_id)

    def lcd_config(self, changes: dict | None = None) -> dict:
        changes = {k: v for k, v in (changes or {}).items() if k in lcd.DEFAULTS}
        with self._lock:
            if "pages" in changes:
                pages = changes["pages"]
                if not isinstance(pages, list) or not pages or any(p not in lcd.PAGES for p in pages):
                    raise ValueError(tr("Mindestens eine gültige Displayseite wählen"))
            if changes.get("theme", "dark") not in lcd.THEMES:
                raise ValueError(tr("Unbekanntes Design"))
            if changes.get("blue", 100) not in range(101):
                raise ValueError(tr("Blauanteil: 0 bis 100"))
            if "accent" in changes:
                controls.effects.parse_color(changes["accent"])
            if not all(isinstance(changes.get(k, True), bool) for k in ("ts_moves", "ts_chat")):
                raise ValueError(tr("{}: an/aus erwartet", "TeamSpeak"))
            if "servers" in changes:
                lcd.feeds.parse_servers(changes["servers"])
            if not isinstance(changes.get("command", ""), str) or changes.get("command_every", 10) not in range(1, 3601):
                raise ValueError(tr("Befehl oder Abstand ungültig"))
            c = self.config.data["lcd"]
            changes = online.check_changes(changes, c)
            c.update(changes)
        if any(k in changes for k in cfg.SECRETS) and self._threads[2].is_alive():  # möglichst gar nicht erst im Klartext auf die Platte
            self._vault_idle.clear()
            self._vault_wake.set()
            self._vault_idle.wait(3)
        with self._lock:
            if changes:
                self.config.save()
            c, dev = dict(self.config.data["lcd"]), self.g19
            safe = all(c.get(k, "") == self.config.vaulted.get(k, "") for k in cfg.SECRETS)
        # Außerhalb der Sperre: das Zeichnen hält die des Displays und fragt seinerseits hier nach
        if changes and dev:
            dev.display.configure(c)
        return {**lcd.DEFAULTS, **c, **{k: "" for k in cfg.SECRETS}, "saved": [k for k in cfg.SECRETS if c.get(k)], "vault": safe,
                "themes": [{"value": k, "label": v.label} for k, v in lcd.THEMES.items()],
                "available": [{"value": k, "label": v} for k, v in lcd.PAGES.items()]}  # fmt: skip

    def _online_source(self, page: str) -> Any:
        if page not in online.PREFIX:
            raise ValueError(tr("Unbekannte Seite: {}", page))
        with self._lock:
            source = online.build(page, self.config.data["lcd"])
            locked = self.config.data["lcd"].get(f"{online.PREFIX[page]}_token") == vault.MARK
        if locked and self.vault_state == "locked":
            self._unlock_vault()
            raise ValueError(tr("Der Schlüsselbund ist gesperrt. Entsperre ihn in der Abfrage des Systems und versuche es dann noch einmal."))
        if not source:
            raise ValueError(tr("Adresse oder Token fehlt noch"))
        return source

    def online_check(self, page: str) -> dict:
        """Verbindung prüfen. "certificate": Fingerabdruck, den die Person erst bestätigen muss."""
        try:
            return {"text": (mumble.Mumble() if page == "mumble" else self._online_source(page)).check()}
        except online.UnknownCertificate as e:
            return {"certificate": e.fingerprint}
        except online.Problem as e:
            raise ValueError(str(e)) from None

    def ha_list(self) -> list[dict]:
        try:
            return self._online_source("homeassistant").list()
        except online.Problem as e:
            raise ValueError(str(e)) from None

    def voice(self, program: str, what: str, room: str = "") -> str:
        """In TeamSpeak oder Mumble umschalten oder mit what="raum" den Raum wechseln."""
        kinds = {"teamspeak": teamspeak.TeamSpeak, "teamspeak6": teamspeak6.TeamSpeak6, "mumble": mumble.Mumble}
        if program not in kinds:
            raise ValueError(tr("Unbekannt: {}", program))
        can = [*kinds[program].switches, *(["raum"] if hasattr(kinds[program], "join_name") else [])]
        if what not in can:
            raise ValueError(tr("Unbekannt: {}, möglich sind {}", what, ', '.join(can)))
        if self.g19:
            screen = self.g19.display
            return screen.voice_join(program, room) if what == "raum" else screen.voice_toggle(program, what)
        client = kinds[program]()
        try:
            return client.join_name(room) if what == "raum" else client.toggle(what)
        except online.Problem as e:
            raise ValueError(str(e).replace("\n", " ")) from None
        finally:
            client.close()

    def lcd_preview(self) -> str:
        if not self.g19:
            raise ValueError(tr("Keine G19 angeschlossen"))
        buf = io.BytesIO()
        (self.g19.pattern or self.g19.display.render()).save(buf, "PNG")
        return base64.b64encode(buf.getvalue()).decode()

    def led_test(self, dev_id: str, step: float = 0.9) -> None:
        """Rot, Grün, Blau, Weiß, Aus je Zone; danach gilt wieder die vorherige Einstellung."""
        d = self._online(dev_id)
        zones = [c for c in d.controls.values() if c.kind == "color" or c.kind == "effect" and any(x["value"] == 1 for x in c.choices)]
        if isinstance(d, g19.G19):  # eine LED-Fläche, deren Farbe je Ebene gespeichert ist
            zones = [d.controls[f"color.{d.bank}"]]
        if not zones:
            raise ValueError(tr("{} hat keine steuerbaren LEDs", d.name))
        if not self._work.acquire(blocking=False):
            raise ValueError(tr("Es läuft bereits ein Vorgang mit diesem Gerät"))

        def say(text: str, color: str = "") -> None:
            self.emit({"event": "led_test", "device": d.id, "text": text, "color": color})

        def run() -> None:
            text = tr("LED-Test beendet, vorherige Beleuchtung wiederhergestellt.")
            try:
                for z in zones:
                    for name, color in ((tr("Rot"), "#ff0000"), (tr("Grün"), "#00ff00"), (tr("Blau"), "#0000ff"), (tr("Weiß"), "#ffffff"), (tr("Aus"), "#000000")):
                        say(f"{z.label}: {name}", color)
                        z.write(color if z.kind == "color" else {"effect": 1, "color": color})
                        if self._stop.wait(step):
                            return
                for led in [k for k in ("M1", "M2", "M3", "MR") if k in d.keys]:
                    say(f"LED {led}")
                    d.set_bank_leds([led])
                    self._stop.wait(step / 2)
                if isinstance(d, g19.G19):
                    say(tr("Display: Testbild"))
                    d.pattern = lcd.test_pattern()
                    d.display.wake.set()
                    self._stop.wait(step * 4)
            except (HidppError, DeviceOffline, OSError) as e:
                text = tr("LED-Test abgebrochen: {}", e)
            finally:
                try:
                    self._restore_leds(d, zones)
                except (HidppError, DeviceOffline, OSError, ValueError) as e:
                    text = tr("Vorherige Beleuchtung nicht wiederhergestellt: {}", e)
                self._work.release()
                say("")
                self.emit({"event": "led_test_done", "device": d.id, "text": text})

        threading.Thread(target=run, daemon=True).start()

    def lcd_key_count(self, start: float = 30, quiet: float = 2.5) -> None:
        """Zählt Tastendrücke bei ruhendem und bei dauernd beschriebenem Display.

        Fehlen nur im zweiten Durchgang welche, verschluckt sie die Tastatur beim Empfang der Bilder. Fehlen sie in
        beiden, liegt es an der Taste oder am USB-Weg, sind es zu viele, prellt der Kontakt.
        """
        d = self.g19
        if not d:
            raise ValueError(tr("Keine G19 verbunden"))
        if not self._work.acquire(blocking=False):
            raise ValueError(tr("Es läuft bereits ein Vorgang mit diesem Gerät"))

        def say(text: str, done: bool = False) -> None:
            self.emit({"event": "key_count", "device": d.id, "text": text, "done": done})

        def count(busy: bool) -> int:
            self._presses = presses = []
            began, step = time.monotonic(), 0
            while not self._stop.wait(0.05 if busy else 0.1) and self.g19 is d:
                if busy or not step:
                    d.pattern = lcd.count_pattern(2 if busy else 1, step if busy else None)
                    d.display.wake.set()
                step += 1
                now = time.monotonic()
                if now - presses[-1] > quiet if presses else now - began > start:
                    break
            return len(presses)

        def run() -> None:
            try:
                say(tr("Durchgang 1 von 2: drücke 20-mal zügig OK neben dem Display."))
                d.lcd_reports.clear()
                calm = count(False)
                d.frame_times.clear()
                say(tr("Durchgang 1: {} erkannt. Jetzt Durchgang 2, noch einmal 20-mal OK.", calm))
                busy = count(True)
                frames = sorted(d.frame_times) or [0.0]
                masks = [mask for _t, mask in d.lcd_reports]
                pairs = list(zip([0, *masks], masks, strict=False))
                lost_down = sum(a == b == 0 for a, b in pairs)
                lost_up = sum(a == b != 0 for a, b in pairs)
                text = (tr("Display in Ruhe: {} von 20 erkannt. Display in Betrieb: {} von 20. Ein Bild braucht {:.0f} ms, höchstens {:.0f} ms. Meldungen: {}, ohne Drücken: {}, ohne Loslassen: {}, Leseart: {}.", calm, busy, frames[len(frames) // 2] * 1000, frames[-1] * 1000, len(masks), lost_down, lost_up, tr('dauerhaft') if d.reading_always else tr('einzeln')))  # fmt: skip
                log.info("Zähltest: %s", text)
            finally:
                self._presses = None
                d.pattern = None
                d.display.wake.set()
                self._work.release()
            say(text, True)

        threading.Thread(target=run, daemon=True).start()

    def lcd_brightness_test(self, step: float = 1.5) -> None:
        """Wechselt zwischen 100 und 255: nur im direkten Wechsel fällt ein kleiner Unterschied auf."""
        d = self.g19
        if not d:
            raise ValueError(tr("Keine G19 verbunden"))
        if not self._work.acquire(blocking=False):
            raise ValueError(tr("Es läuft bereits ein Vorgang mit diesem Gerät"))

        def run() -> None:
            text = tr("Test beendet. War A heller, B heller, oder beides gleich?")
            try:
                for name, v in BRIGHTNESS_STEPS:
                    d.raw_brightness(v)
                    d.pattern = lcd.brightness_pattern(name)
                    d.display.wake.set()
                    self.emit({"event": "lcd_test", "device": d.id, "text": tr("{} (Wert {})", name, v), "done": False})
                    if self._stop.wait(step):
                        break
            except OSError as e:
                text = tr("Test abgebrochen: {}", e)
            finally:
                d.pattern = None
                d.display.wake.set()
                try:
                    d.raw_brightness(d.controls["lcd_brightness"].value)
                except OSError as e:
                    text = tr("Helligkeit nicht wiederhergestellt: {}", e)
                self._work.release()
                self.emit({"event": "lcd_test", "device": d.id, "text": text, "done": True})

        threading.Thread(target=run, daemon=True).start()

    def lcd_logo_test(self, pause: float = 12) -> None:
        """Startet das Zusatzgerät der G19 neu und lässt es eine Weile in Ruhe. Zeigt sich dabei das Logo, taugt das fürs Beenden."""
        with self._lock:
            d = self.g19
            if not d:
                raise ValueError(tr("Keine G19 verbunden"))
            if not self._work.acquire(blocking=False):
                raise ValueError(tr("Es läuft bereits ein Vorgang mit diesem Gerät"))
            self._retry_at["g19"] = time.monotonic() + pause
            self.g19 = None

        def run() -> None:
            try:
                self._release_keys(d)
                d.close(reset=True)
            finally:
                self._work.release()

        threading.Thread(target=run, daemon=True).start()

    def _restore_leds(self, d: AnyDevice, zones: list[controls.Control]) -> None:
        if isinstance(d, g19.G19):
            d.pattern = None
            d.display.wake.set()
            zones = []  # die Farbe setzt _leds zusammen mit der Ebene
        for z in zones:
            if z.value is not None:
                z.write(z.value)
        if isinstance(d, HidppDevice) and all(z.value is None for z in zones):
            controls.take_led_control(d.dev, False)
            if d.onboard and d.controls["mode"].value == "onboard":
                d.dev.call(0x8100, 1, 1)
        if d.keys:
            self._leds(d, self.config.device(d.id)["bank"])
