"""Erkennt, welches Programm gerade im Vordergrund ist.

X11: `xprop` meldet jeden Wechsel. GNOME unter Wayland: eine kleine Shell-Erweiterung meldet ihn über
den Socket des Dienstes. Andere Wayland-Oberflächen geben das nicht preis, dort wählt man von Hand.
"""

from __future__ import annotations

import ast
import logging
import os
import re
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

from .config import OLD_NAMES
from .macros import session_env

log = logging.getLogger(__name__)


def candidates(app: str, instance: str = "", pid: int = 0) -> list[str]:
    """Kennungen eines Fensters, die beste zuerst."""
    exe = ""
    if pid > 0:
        try:
            exe = os.path.basename(os.readlink(f"/proc/{pid}/exe"))
        except OSError:
            pass
    if re.match(r"python|java|electron|wine", exe):
        exe = ""  # sagt nichts über das Programm aus
    names = [n.strip().lower().removesuffix(".desktop") for n in (app, instance, exe)]
    return [*dict.fromkeys(n for n in names if n)]


def desktop_entries() -> list[tuple[str, dict[str, str]]]:
    """Startmenü-Einträge: (Dateiname ohne Endung, Felder)."""
    data = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    dirs = [Path.home() / ".local/share", *map(Path, data.split(":")), Path("/var/lib/snapd/desktop"),
            Path("/var/lib/flatpak/exports/share"), Path.home() / ".local/share/flatpak/exports/share"]  # fmt: skip
    out = []
    for folder in dict.fromkeys(dirs):
        for f in sorted(folder.glob("applications/*.desktop")):
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            m = re.search(r"^\[Desktop Entry\]\n(.*?)(?=^\[|\Z)", text, re.MULTILINE | re.DOTALL)
            fields = dict(re.findall(r"^(\w+)[ \t]*=[ \t]*(.*)$", m[1], re.MULTILINE)) if m else {}
            if fields.get("Name"):
                out.append((f.stem, fields))
    return out


def app_name(ids: list[str], fallback: str, entries: list[tuple[str, dict[str, str]]] | None = None) -> str:
    """Anzeigename aus den Startmenü-Einträgen."""
    for stem, e in desktop_entries() if entries is None else entries:
        if stem.lower() in ids or e.get("StartupWMClass", "").lower() in ids:
            return e["Name"].strip()
    return fallback


def running(mode: str, windows: list[tuple[str, str, int]]) -> list[tuple[list[str], str]]:
    """Laufende Programme als (Kennungen, Name). Am besten nach offenen Fenstern, sonst nach Prozessen."""
    entries = desktop_entries()
    if mode == "x11":
        windows = x11_windows()
    if windows:
        found = [(candidates(*w), w) for w in windows]
        return [(ids, app_name(ids, w[0] or w[1] or ids[0], entries)) for ids, w in found if ids]
    return _from_processes(entries)


def _from_processes(entries: list[tuple[str, dict[str, str]]]) -> list[tuple[list[str], str]]:
    names = set()
    for p in Path("/proc").glob("[0-9]*"):
        try:
            if p.stat().st_uid != os.getuid():
                continue
            argv = (p / "cmdline").read_bytes().split(b"\0")
            names |= {os.path.basename(os.fsdecode(a)).lower() for a in argv[:2] if a and not a.startswith(b"-")}
        except OSError:
            continue
    out = []
    for stem, e in entries:
        if e.get("NoDisplay") == "true" or e.get("Terminal") == "true":
            continue
        words = [os.path.basename(w.strip('"')) for w in e.get("Exec", "").split() if "=" not in w]
        exe = next((w for w in words if w not in ("env", "sh", "bash", "flatpak", "snap", "python3")), "").lower()
        if exe and exe in names:
            out.append((candidates(e.get("StartupWMClass", "") or exe, stem), e["Name"].strip()))
    return out


def x11_windows() -> list[tuple[str, str, int]]:
    env = {**session_env(), "LC_ALL": "C.UTF-8"}
    try:
        out = subprocess.run(["xprop", "-root", "_NET_CLIENT_LIST"], env=env, text=True, capture_output=True,
                             timeout=2, check=False).stdout  # fmt: skip
        return [Watcher._window(w, env) for w in re.findall(r"0x[0-9a-f]+", out)[:60]]
    except (OSError, subprocess.SubprocessError):
        return []


def enable_gnome_extension() -> None:
    """Schaltet die mitgelieferte Erweiterung ein. Wirkt spätestens nach der nächsten Anmeldung."""
    env = session_env()

    def run(*cmd: str) -> str:
        return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=5, check=True).stdout.strip()

    try:
        version = re.search(r"\d+", run("gnome-shell", "--version"))
        uuid = "geartux@geartux" if version and int(version[0]) >= 45 else "geartux-legacy@geartux"
        current = ast.literal_eval(run("gsettings", "get", "org.gnome.shell", "enabled-extensions").removeprefix("@as "))
        wanted = [x for x in current if x.partition("@")[2] not in OLD_NAMES and x != uuid] + [uuid]
        if sorted(wanted) != sorted(current):
            run("gsettings", "set", "org.gnome.shell", "enabled-extensions", str(wanted))
    except (OSError, subprocess.SubprocessError, ValueError, SyntaxError) as e:
        log.warning("GNOME-Erweiterung nicht eingeschaltet: %s", e)


class Watcher:
    """Beobachtet die Sitzung. Der Dienst startet vor ihr, deshalb wird regelmäßig nachgesehen."""

    def __init__(self, report: Callable[..., None], gnome_found: Callable[[], None] = lambda: None):
        self._gnome_found = gnome_found
        self._report = report  # (app, instance, pid)
        self.mode = ""  # x11 | gnome | manual | noxprop, leer = noch keine Sitzung
        self._stop = threading.Event()
        self._proc: subprocess.Popen[str] | None = None
        self._thread = threading.Thread(target=self._run, name="focus", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._proc:
            self._proc.terminate()

    def _run(self) -> None:
        while not self._stop.is_set():
            env = session_env()
            if env.get("XDG_SESSION_TYPE") == "wayland" or env.get("WAYLAND_DISPLAY"):
                mode = "gnome" if "GNOME" in env.get("XDG_CURRENT_DESKTOP", "") else "manual"
                if mode == "gnome" != self.mode:
                    self._gnome_found()
                self.mode = mode
            elif env.get("DISPLAY"):
                try:
                    self._x11(env)
                except FileNotFoundError:
                    self.mode = "noxprop"
                except OSError as e:
                    log.warning("xprop: %s", e)
            else:
                self.mode = ""
            self._stop.wait(5)

    def _x11(self, env: dict[str, str]) -> None:
        env = {**env, "LC_ALL": "C.UTF-8"}
        with subprocess.Popen(["xprop", "-root", "-spy", "_NET_ACTIVE_WINDOW"], env=env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as self._proc:  # fmt: skip
            assert self._proc.stdout
            for line in self._proc.stdout:
                self.mode = "x11"
                m = re.search(r"# (0x[0-9a-f]+)", line)
                self._report(*(self._window(m[1], env) if m and int(m[1], 16) else ("", "", 0)))
                if self._stop.is_set():
                    self._proc.terminate()

    @staticmethod
    def _window(wid: str, env: dict[str, str]) -> tuple[str, str, int]:
        try:
            out = subprocess.run(["xprop", "-id", wid, "WM_CLASS", "_NET_WM_PID"], env=env, text=True,
                                 capture_output=True, timeout=2, check=False).stdout  # fmt: skip
        except subprocess.SubprocessError:
            return "", "", 0
        cls = re.findall(r'"((?:[^"\\]|\\.)*)"', out.split("\n", 1)[0])
        pid = re.search(r"_NET_WM_PID\S* = (\d+)", out)
        return (cls[-1] if cls else ""), (cls[0] if cls else ""), int(pid[1]) if pid else 0
