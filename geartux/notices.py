"""Meldungen aus TeamSpeak fürs Display: wer den eigenen Raum betritt oder verlässt, dazu Chatnachrichten und Anstupser."""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable
from typing import Any

from .i18n import tr
from .online import Problem

log = logging.getLogger(__name__)
TAGS = re.compile(r"\[/?(?:b|i|u|s|url|img|color|size|center|left|right|list|\*)(?:=[^\]]*)?\]", re.IGNORECASE)


def plain(text: str) -> str:
    """Chattext ohne Formatierung und Steuerzeichen."""
    return " ".join("".join(ch if ch.isprintable() else " " for ch in TAGS.sub("", text)).split())


class Presence:
    """Vergleicht die Leute im eigenen Raum mit dem letzten Mal."""

    def __init__(self) -> None:
        self._room: Any = None
        self._people: dict[Any, str] = {}

    def update(self, v: dict) -> list[str]:
        if not v["connected"]:
            self._room = None
            return []
        people = {p["id"]: p["name"] for p in v["people"] if not p["me"]}
        same, old = v["room"] == self._room, self._people
        self._room, self._people = v["room"], people
        if not same:  # selbst gewechselt oder gerade erst verbunden
            return []
        return [*(tr("{} ist gekommen", n) for i, n in people.items() if i not in old),
                *(tr("{} ist gegangen", n) for i, n in old.items() if i not in people)]  # fmt: skip


class Watcher:
    """Hört einem TeamSpeak zu, solange wanted() etwas will: "moves", "chat" oder beides."""

    def __init__(self, client: Any, wanted: Callable[[], set[str]], show: Callable[[str, str], None]):
        self._client, self._wanted, self._show = client, wanted, show
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="notices", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(3)

    def _run(self) -> None:
        while not self._stop.is_set():
            if not self._wanted():
                self._stop.wait(1)
                continue
            presence = Presence()
            try:
                self._client.follow(lambda: not self._stop.is_set() and bool(self._wanted()), lambda v: self._moves(presence, v), self._chat)
            except (Problem, OSError) as e:  # TeamSpeak läuft meist einfach nicht
                log.debug("Meldungen: %s", e)
            except Exception:
                log.exception("Meldungen aus TeamSpeak")
            self._stop.wait(5)

    def _moves(self, presence: Presence, v: dict) -> None:
        lines = presence.update(v)  # auch wenn abgeschaltet, sonst kämen später alte Änderungen
        if lines and "moves" in self._wanted():
            self._show(v["channel"], ", ".join(lines))

    def _chat(self, name: str, text: str, kind: str) -> None:
        if "chat" not in self._wanted():
            return
        text, name = plain(text), plain(name)
        if kind == "poke":
            self._show(tr("{} stupst dich an", name), text or tr("Ohne Nachricht"))
        elif text:
            self._show(tr("{} (privat)", name) if kind else name, text)
