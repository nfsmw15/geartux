"""Einstellungen als JSON unter ~/.config/geartux, Sicherungen unter ~/.local/state/geartux."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path

from .vault import MARK

SECRETS = ("ha_token", "pve_token")  # verlassen den Dienst nicht
log = logging.getLogger(__name__)
OLD_NAMES = ("pultwerk", "logipilot")  # 0.5.0 und bis 0.3.0, der jüngste zuerst


def _dir(var: str, fallback: str) -> Path:
    return Path(os.environ.get(var) or Path.home() / fallback) / "geartux"


def adopt_old_name() -> None:
    """Einstellungen und Sicherungen aus der Zeit unter anderem Namen übernehmen, das Original bleibt liegen."""
    for new in (config_dir(), state_dir()):
        old = next((p for n in OLD_NAMES if (p := new.with_name(n)).is_dir()), None)
        if new.exists() or not old:
            continue
        tmp = Path(tempfile.mkdtemp(dir=new.parent, prefix=".geartux-"))
        try:
            shutil.copytree(old, tmp, dirs_exist_ok=True)
            os.rename(tmp, new)
        except OSError as e:  # auch: der andere Prozess war schneller
            log.info("Alte Einstellungen nicht übernommen: %s", e)
            shutil.rmtree(tmp, ignore_errors=True)


def config_dir() -> Path:
    return _dir("XDG_CONFIG_HOME", ".config")


def state_dir() -> Path:
    return _dir("XDG_STATE_HOME", ".local/state")


def socket_path() -> Path:
    if custom := os.environ.get("GEARTUX_SOCKET"):
        return Path(custom)
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "geartux.sock"


def write_atomic(path: Path, data: dict | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2))
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


class Config:
    def __init__(self, path: Path | None = None):
        self.path = path or config_dir() / "config.json"
        self.data: dict = {}
        self._disk = threading.Lock()
        self._number = self._written = 0
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError("kein JSON-Objekt")
            self.data = loaded
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            broken = self.path.with_suffix(f".defekt-{int(time.time())}")
            log.error("Konfiguration unlesbar (%s), verschoben nach %s", e, broken)
            try:
                os.replace(self.path, broken)
            except OSError:
                pass
        self.data.setdefault("layout", "de")
        self.data.setdefault("lcd", {})
        self.data.setdefault("devices", {})
        # Token, die im Schlüsselbund liegen, mit ihrem Wert dort. In der Datei steht dann nur der Vermerk
        self.vaulted = {k: v for k, v in self.data["lcd"].items() if k in SECRETS and v == MARK}

    def device(self, dev_id: str) -> dict:
        d = self.data["devices"].setdefault(dev_id, {})
        d.setdefault("settings", {})
        d.setdefault("bank", 1)
        d.setdefault("bindings", {})
        d.setdefault("programs", {})  # Kennung -> {"name", "bindings"}
        d.setdefault("pinned", None)  # None = automatisch, "" = Standardbelegung, sonst Kennung
        return d

    def snapshot(self) -> tuple[int, str]:
        """Stand zum Speichern, unter der Sperre des Managers aufzurufen. Schreiben kann man ihn danach ohne sie."""
        self._number += 1
        lcd = {k: MARK if v and v == self.vaulted.get(k) else v for k, v in self.data["lcd"].items()}
        return self._number, json.dumps({**self.data, "lcd": lcd}, ensure_ascii=False, indent=2)

    def write(self, snapshot: tuple[int, str]) -> None:
        number, text = snapshot
        with self._disk:
            if number > self._written:  # sonst steht schon ein neuerer Stand auf der Platte
                write_atomic(self.path, text)
                self._written = number

    def save(self) -> None:
        self.write(self.snapshot())


def _backup_dir(dev_id: str) -> Path:
    return state_dir() / "backups" / re.sub(r"[^\w-]", "_", dev_id)


def save_backup(dev_id: str, data: dict) -> str:
    name = time.strftime("%Y-%m-%d_%H-%M-%S") + ".json"
    write_atomic(_backup_dir(dev_id) / name, data)
    return name


def list_backups(dev_id: str) -> list[str]:
    return sorted((p.name for p in _backup_dir(dev_id).glob("*.json")), reverse=True)


def load_backup(dev_id: str, name: str) -> dict:
    if name not in list_backups(dev_id):
        from .i18n import tr  # i18n braucht dieses Modul seinerseits schon beim Laden

        raise ValueError(tr("Diese Sicherung gibt es nicht"))
    return json.loads((_backup_dir(dev_id) / name).read_text())
