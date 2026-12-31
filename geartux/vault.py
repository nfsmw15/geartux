"""Token im Schlüsselbund des Systems (GNOME-Schlüsselbund, KWallet) über den Secret Service."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from typing import Any

MARK = "@schlüsselbund"  # steht in der Datei an Stelle des Tokens. Ein Token kann so nicht aussehen, siehe online.check_token


class Unavailable(Exception):
    """Es gibt keinen brauchbaren Schlüsselbund."""


class Locked(Exception):
    pass


class Vault:
    def _collection(self, conn: Any) -> Any:
        import secretstorage

        for path in ("/org/freedesktop/secrets/aliases/default", "/org/freedesktop/secrets/collection/login"):
            with contextlib.suppress(secretstorage.ItemNotFoundException):
                return secretstorage.Collection(conn, path)
        raise Unavailable("kein Schlüsselbund angelegt")

    @contextlib.contextmanager
    def _open(self, locked_ok: bool = False) -> Iterator[Any]:
        try:
            import secretstorage

            conn = secretstorage.dbus_init()
        except Exception as e:  # Paket fehlt, kein D-Bus: je nach Fassung andere Fehlerklassen
            raise Unavailable(str(e)) from None
        try:
            c = self._collection(conn)
            if c.is_locked() and not locked_ok:
                raise Locked
            yield c
        except (Unavailable, Locked):
            raise
        except secretstorage.LockedException:
            raise Locked from None
        except Exception as e:
            raise Unavailable(f"{type(e).__name__}: {e}") from None
        finally:
            conn.close()

    @staticmethod
    def _attributes(name: str) -> dict[str, str]:
        return {"application": "geartux", "name": name}

    def get(self, name: str) -> str:
        """Leer, wenn es den Eintrag nicht gibt."""
        with self._open() as c:
            for item in c.search_items(self._attributes(name)):
                return item.get_secret().decode()
        return ""

    def put(self, name: str, value: str) -> None:
        with self._open() as c:
            c.create_item(f"GearTux: {name}", self._attributes(name), value.encode(), replace=True)

    def delete(self, name: str) -> None:
        with self._open() as c:
            for item in list(c.search_items(self._attributes(name))):
                item.delete()

    def unlock(self) -> None:
        """Zeigt die Abfrage des Systems und wartet, bis sie beantwortet ist."""
        with self._open(locked_ok=True) as c:
            if c.is_locked():
                c.unlock()


class Memory:
    """Für Demo und Tests."""

    def __init__(self) -> None:
        self.items: dict[str, str] = {}
        self.error: Exception | None = None

    def _check(self) -> None:
        if self.error:
            raise self.error

    def get(self, name: str) -> str:
        self._check()
        return self.items.get(name, "")

    def put(self, name: str, value: str) -> None:
        self._check()
        self.items[name] = value

    def delete(self, name: str) -> None:
        self._check()
        self.items.pop(name, None)

    def unlock(self) -> None:
        if isinstance(self.error, Locked):
            self.error = None
