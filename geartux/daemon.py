"""Hintergrunddienst: Geräteverwaltung plus Unix-Socket (eine JSON-Nachricht je Zeile)."""

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import signal
import socket
import struct
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import __version__
from .config import Config, adopt_old_name, socket_path
from .focus import Watcher
from .hidpp import DeviceOffline, HidppError, NotSupported
from .i18n import LANGUAGE, tr
from .manager import Manager
from .mumble import offer_plugin
from .onboard import FlashError

log = logging.getLogger(__name__)
EXPECTED = (ValueError, KeyError, TypeError, OSError, HidppError, DeviceOffline, NotSupported, FlashError)


class Client:
    def __init__(self, conn: socket.socket):
        self.conn = conn
        self.subscribed = False
        self._lock = threading.Lock()
        # Ein hängender Client darf die Tastenverarbeitung nicht aufhalten
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, struct.pack("ll", 1, 0))

    def send(self, msg: dict) -> None:
        data = json.dumps(msg, ensure_ascii=False).encode() + b"\n"
        with self._lock:
            try:
                self.conn.sendall(data)
            except OSError:
                self.subscribed = False
                with contextlib.suppress(OSError):
                    self.conn.shutdown(socket.SHUT_RDWR)


class Server:
    def __init__(self, manager: Manager, path: Path):
        self.m = manager
        self.path = path
        self.clients: set[Client] = set()
        manager.emit = self.broadcast
        m = manager
        self.methods: dict[str, Callable[..., Any]] = {
            "status": lambda: {**m.status(), "version": __version__, "language": LANGUAGE}, "device": m.device, "refresh": m.refresh,
            "set_control": m.set_control, "set_bank": m.set_bank, "set_binding": m.set_binding,
            "set_layout": m.set_layout, "onboard_read": m.onboard_read, "onboard_write": m.onboard_write,
            "onboard_activate": m.onboard_activate, "onboard_backup": m.onboard_backup,
            "onboard_restore": m.onboard_restore, "lcd_config": m.lcd_config, "lcd_preview": m.lcd_preview,
            "online_check": m.online_check, "ha_list": m.ha_list, "voice": m.voice, "sound": m.sound_config, "sound_test": m.sound_test,
            "led_test": m.led_test, "lcd_brightness_test": m.lcd_brightness_test, "lcd_key_count": m.lcd_key_count, "lcd_logo_test": m.lcd_logo_test, "focus": m.report_focus, "apps": m.apps, "add_program": m.add_program,
            "remove_program": m.remove_program, "pin_program": m.pin_program,
            "reset_program_settings": m.reset_program_settings,
        }  # fmt: skip
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._bind()

    def _bind(self) -> None:
        if self.path.exists():
            probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                probe.connect(str(self.path))
            except OSError:
                self.path.unlink()  # Rest eines abgestürzten Dienstes
            else:
                raise SystemExit(tr("GearTux läuft bereits."))
            finally:
                probe.close()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        old = os.umask(0o177)
        try:
            self.sock.bind(str(self.path))
        finally:
            os.umask(old)
        self.sock.listen(8)

    def broadcast(self, event: dict) -> None:
        for c in list(self.clients):
            if c.subscribed:
                c.send(event)

    def serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn: socket.socket) -> None:
        client = Client(conn)
        self.clients.add(client)
        try:
            with conn.makefile("rb") as f:
                while line := f.readline(1 << 20):
                    client.send(self._handle(client, line))
        except (OSError, ValueError):
            pass
        finally:
            self.clients.discard(client)
            if client in self.m.testers:
                self.m.set_tester(client, False)
            conn.close()

    def _handle(self, client: Client, line: bytes) -> dict:
        rid = None
        try:
            req = json.loads(line)
            rid, method, params = req.get("id"), req["method"], req.get("params") or {}
            if method == "subscribe":
                client.subscribed = True
                result = None
            elif method == "key_test":
                self.m.set_tester(client, bool(params.get("on")))
                result = None
            elif method in self.methods:
                result = self.methods[method](**params)
            else:
                raise ValueError(tr("Unbekannter Befehl {!r}", method))
            return {"id": rid, "result": result}
        except EXPECTED as e:
            return {"id": rid, "error": str(e) or type(e).__name__}
        except Exception as e:
            log.exception("Interner Fehler")
            return {"id": rid, "error": tr("Interner Fehler: {}", e)}

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.sock.shutdown(socket.SHUT_RDWR)
        self.sock.close()
        self.path.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="geartux daemon", description=tr("GearTux-Hintergrunddienst"))
    p.add_argument("--demo", action="store_true", help=tr("simulierte Geräte statt echter Hardware"))
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if a.demo:
        from . import sim

        tmp = Path(tempfile.mkdtemp(prefix="geartux-demo-"))
        os.environ["XDG_STATE_HOME"] = str(tmp)
        manager = sim.demo_manager(Config(tmp / "config.json"))
    else:
        adopt_old_name()
        manager = Manager(Config())
        offer_plugin()  # schon jetzt, damit sie beim nächsten Start von Mumble zur Wahl steht
    server = Server(manager, socket_path())
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: threading.Thread(target=server.close).start())
    manager.watcher = Watcher(manager.set_focus, manager.gnome_found)
    manager.start()
    manager.watcher.start()
    try:
        server.serve()
    finally:
        manager.stop()


if __name__ == "__main__":
    main()
