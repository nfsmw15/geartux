"""Neue Fassungen bei GitHub suchen, laden und prüfen. Installiert wird über data/install-update mit den Rechten der Verwaltung."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .i18n import tr

PROJECT = "https://github.com/nfsmw15/geartux"
LATEST = "https://api.github.com/repos/nfsmw15/geartux/releases/latest"
HELPER = Path(__file__).parent.parent / "install-update"
MOST = 50 << 20


class Problem(Exception):
    """Text für die Oberfläche."""


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    url: str
    sha256: str


def number(version: str) -> tuple[int, ...]:
    """Zum Vergleichen, 0.10.0 ist neuer als 0.9.0. Unverständliches zählt als uralt."""
    return tuple(map(int, version.split("."))) if re.fullmatch(r"\d+(\.\d+){1,3}", version) else ()


def _open(url: str, accept: str) -> urllib.request.addinfourl:
    try:
        return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "GearTux", "Accept": accept}), timeout=15)
    except urllib.error.HTTPError as e:
        raise Problem(tr("GitHub antwortet mit Fehler {}", e.code)) from None
    except OSError:
        raise Problem(tr("GitHub ist nicht erreichbar")) from None


def parse(data: dict) -> Release | None:
    """None, solange kein geprüftes Paket an der Veröffentlichung hängt."""
    version = str(data.get("tag_name", "")).removeprefix("v")
    if not number(version):
        return None
    name = f"geartux_{version}_all.deb"
    url = f"{PROJECT}/releases/download/v{version}/{name}"
    for a in data.get("assets") or []:
        digest = re.fullmatch(r"sha256:([0-9a-f]{64})", str(a.get("digest")))
        if a.get("name") == name and a.get("browser_download_url") == url and digest:
            return Release(version, str(data.get("body") or "").replace("\r", "").strip(), url, digest[1])
    return None


def find() -> Release | None:
    """Die neueste Fassung, wenn sie neuer ist als diese hier."""
    with _open(LATEST, "application/vnd.github+json") as r:
        try:
            release = parse(json.loads(r.read(4 << 20)))
        except (OSError, ValueError, AttributeError, TypeError):
            raise Problem(tr("Antwort von GitHub nicht verstanden")) from None
    return release if release and number(release.version) > number(__version__) else None


def download(release: Release, folder: Path, progress: Callable[[int], None] = lambda _p: None) -> Path:
    path, check, size = folder / f"geartux_{release.version}_all.deb", hashlib.sha256(), 0
    with _open(release.url, "application/octet-stream") as r, path.open("wb") as f:
        whole = int(r.headers.get("Content-Length") or 0)
        try:
            while block := r.read(1 << 16):
                size += len(block)
                if size > MOST:
                    raise Problem(tr("Das Paket ist unerwartet groß"))
                check.update(block)
                f.write(block)
                if whole:
                    progress(min(100, size * 100 // whole))
        except OSError:
            raise Problem(tr("Der Download wurde unterbrochen")) from None
    if check.hexdigest() != release.sha256:
        path.unlink()
        raise Problem(tr("Die Prüfsumme stimmt nicht, das Paket wurde verworfen"))
    return path


def can_install() -> bool:
    """Nur auf Debian und Verwandten und bei einer richtigen Installation: die Hilfe muss der Verwaltung gehören und darf für andere nicht änderbar sein."""
    try:
        s = HELPER.stat()
    except OSError:
        return False
    return s.st_uid == 0 and not s.st_mode & 0o022 and os.access(HELPER, os.X_OK) and all(map(shutil.which, ("pkexec", "apt-get")))
