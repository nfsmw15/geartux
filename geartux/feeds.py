"""Daten für die Displayseiten, die nur gesammelt werden, solange ihre Seite zu sehen ist."""

from __future__ import annotations

import os
import re
import signal
import socket
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .i18n import tr


class Feed:
    """Ruft fn höchstens alle `every` Sekunden im Hintergrund auf und merkt sich das Ergebnis."""

    def __init__(self, fn: Callable[[], Any], every: float):
        self.fn, self.every = fn, every
        self.value: Any = None
        self._due = 0.0
        self._lock = threading.Lock()
        self._running: object = None  # die gültige Abfrage, falls eine läuft

    def poll(self, done: Callable[[], None] = lambda: None) -> None:
        me = object()
        with self._lock:
            if self._running or time.monotonic() < self._due:
                return
            self._running, self._due = me, float("inf")

        def run() -> None:
            value = None
            try:
                value = self.fn()
            finally:
                with self._lock:
                    if current := self._running is me:  # sonst galt sie noch den alten Einstellungen
                        self.value, self._running = value, None
                        if self._due:  # 0: soll gleich noch einmal laufen
                            self._due = time.monotonic() + self.every
            if current:
                done()

        threading.Thread(target=run, daemon=True).start()

    def again(self) -> None:
        """So bald wie möglich neu holen, der alte Wert bleibt so lange stehen."""
        self._due = 0.0

    def reset(self) -> None:
        """Einstellungen geändert: alter Wert und laufende Abfrage gelten nicht mehr."""
        with self._lock:
            self.value, self._due, self._running = None, 0.0, None


def disks() -> list[tuple[str, int, int]]:
    """(Einhängepunkt, belegt, gesamt) der örtlichen Laufwerke. Netzlaufwerke können hängen und fehlen daher."""
    out, seen = [], set()
    for line in Path("/proc/mounts").read_text(encoding="utf-8", errors="replace").splitlines():
        source, mount, kind = line.split()[:3]
        if source in seen or not (source.startswith("/dev/") or kind == "zfs"):
            continue
        if source.startswith("/dev/loop") or kind in ("squashfs", "iso9660") or mount.startswith(("/boot", "/snap", "/var/snap")):
            continue
        seen.add(source)
        mount = re.sub(r"\\(\d{3})", lambda m: chr(int(m[1], 8)), mount)
        try:
            s = os.statvfs(mount)
        except OSError:
            continue
        if s.f_blocks:
            used = s.f_blocks - s.f_bfree
            out.append((mount, used * s.f_frsize, (used + s.f_bavail) * s.f_frsize))
    return out


class Processes:
    """Programme nach Prozessorlast, gleichnamige zusammengezählt."""

    def __init__(self) -> None:
        self._last: dict[int, int] = {}
        self._time = 0.0

    def __call__(self) -> list[tuple[str, float, int]]:
        now, ticks, load, mem = time.monotonic(), {}, {}, {}
        page = os.sysconf("SC_PAGE_SIZE")
        for p in Path("/proc").glob("[0-9]*"):
            try:
                text = (p / "stat").read_text(errors="replace")
            except OSError:
                continue
            name, rest = text[text.index("(") + 1 : text.rindex(")")], text[text.rindex(")") + 2 :].split()
            pid, used = int(p.name), int(rest[11]) + int(rest[12])
            ticks[pid] = used
            load[name] = load.get(name, 0) + max(used - self._last.get(pid, used), 0)
            mem[name] = mem.get(name, 0) + int(rest[21]) * page
        span = (now - self._time) * os.sysconf("SC_CLK_TCK") * (os.cpu_count() or 1)
        first, self._last, self._time = not self._last, ticks, now
        if first:
            return []
        rows = [(n, 100 * v / span, mem[n]) for n, v in load.items()]
        return sorted(rows, key=lambda r: (-r[1], -r[2]))[:6]


def parse_servers(text: str) -> list[tuple[str, str, int | None]]:
    """Je Zeile „Name Adresse“ oder „Name Adresse:Port“. Ohne Port wird gepingt."""
    out = []
    for line in filter(None, map(str.strip, text.splitlines())):
        *words, address = line.split()
        m = re.fullmatch(r"\[?([^\[\]]+?)\]?:(\d+)", address) if address.count(":") == 1 or "]" in address else None
        host, port = (m[1], int(m[2])) if m else (address.strip("[]"), None)
        if not re.fullmatch(r"[\w.:%-]+", host) or host.startswith("-") or port is not None and not 0 < port < 65536:
            raise ValueError(tr("Adresse nicht verstanden: {}", address))
        out.append((" ".join(words) or host, host, port))
    if len(out) > 12:
        raise ValueError(tr("Höchstens 12 Server"))
    return out


def check_server(host: str, port: int | None) -> float | None:
    """Antwortzeit in ms, None = nicht erreichbar."""
    start = time.monotonic()
    try:
        if port:
            socket.create_connection((host, port), 2).close()
            return (time.monotonic() - start) * 1000
        r = subprocess.run(["ping", "-n", "-c1", "-W2", "--", host], capture_output=True, text=True, timeout=5,
                           env={**os.environ, "LC_ALL": "C"})  # fmt: skip
        m = re.search(r"time[=<]([\d.]+)", r.stdout)
        return float(m[1]) if r.returncode == 0 and m else None
    except (OSError, subprocess.SubprocessError):
        return None


def check_servers(servers: list[tuple[str, str, int | None]]) -> list[tuple[str, float | None]]:
    result: list[float | None] = [None] * len(servers)

    def one(i: int) -> None:
        result[i] = check_server(*servers[i][1:])

    threads = [threading.Thread(target=one, args=(i,), daemon=True) for i in range(len(servers))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(8)
    return [(s[0], ms) for s, ms in zip(servers, result)]


def command_output(command: str) -> str:
    if not command:
        return ""
    try:
        p = subprocess.Popen(["/bin/sh", "-c", command], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, start_new_session=True)  # fmt: skip
    except OSError as e:
        return str(e)
    try:
        out = p.communicate(timeout=10)[0]
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.communicate()
        return tr("Der Befehl hat nach 10 s nicht geantwortet")
    text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", out[:4000].decode("utf-8", "replace")).expandtabs(4)
    return text.strip("\n") or tr("(keine Ausgabe)")
