"""Zugriff auf /dev/hidraw*: Geräte finden, Report-Deskriptor lesen, senden/empfangen."""

from __future__ import annotations

import os
import re
import select
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from .i18n import tr

LOGITECH = 0x046D
SYS_HIDRAW = Path("/sys/class/hidraw")


class Transport(Protocol):
    """Was ein Kanal vom Gerät braucht. Der Simulator erfüllt dieselbe Schnittstelle."""

    def write(self, data: bytes) -> None: ...
    def read(self, timeout: float) -> bytes | None: ...
    def close(self) -> None: ...


@dataclass
class HidrawInfo:
    node: str
    pid: int
    name: str
    uniq: str
    phys: str
    report_ids: set[int] = field(default_factory=set)

    @property
    def key(self) -> str:
        return f"{self.node}|{self.pid:04x}|{self.phys}"

    @property
    def is_hidpp(self) -> bool:
        return bool(self.report_ids & {0x10, 0x11})

    @property
    def is_centurion(self) -> bool:
        return bool(self.report_ids & {0x50, 0x51})


def vendor_report_ids(descriptor: bytes) -> set[int]:
    """Report-IDs, die in herstellerspezifischen Usage Pages (0xFFxx) liegen."""
    ids: set[int] = set()
    page = 0
    stack: list[int] = []
    i = 0
    while i < len(descriptor):
        prefix = descriptor[i]
        if prefix == 0xFE:  # Long Item
            if i + 1 >= len(descriptor):
                break
            i += 3 + descriptor[i + 1]
            continue
        size = (0, 1, 2, 4)[prefix & 3]
        value = int.from_bytes(descriptor[i + 1 : i + 1 + size], "little")
        tag = prefix & 0xFC
        if tag == 0x04:
            page = value
        elif tag == 0xA4:
            stack.append(page)
        elif tag == 0xB4 and stack:
            page = stack.pop()
        elif tag == 0x84 and page >= 0xFF00:
            ids.add(value)
        i += 1 + size
    return ids


def enumerate_hidraw(base: Path = SYS_HIDRAW) -> list[HidrawInfo]:
    out = []
    for entry in sorted(base.glob("hidraw*")) if base.is_dir() else []:
        dev = entry / "device"
        try:
            uevent = dict(
                line.split("=", 1) for line in (dev / "uevent").read_text().splitlines() if "=" in line
            )
            _bus, vid, pid = (int(x, 16) for x in uevent["HID_ID"].split(":"))
            if vid != LOGITECH:
                continue
            # Vom Kernel (hid-logitech-dj) erzeugte Unterknoten eines Empfängers überspringen:
            # diese Geräte werden über den Empfänger selbst angesprochen.
            chain = re.findall(r"/[0-9A-F]{4}:046D:[0-9A-F]{4}\.[0-9A-F]+", str(dev.resolve()))
            if len(chain) > 1:
                continue
            info = HidrawInfo(
                node=f"/dev/{entry.name}",
                pid=pid,
                name=uevent.get("HID_NAME", "Logitech"),
                uniq=uevent.get("HID_UNIQ", ""),
                phys=uevent.get("HID_PHYS", ""),
                report_ids=vendor_report_ids((dev / "report_descriptor").read_bytes()),
            )
        except (OSError, KeyError, ValueError):
            continue
        out.append(info)
    return out


class HidrawTransport:
    def __init__(self, node: str):
        self._fd = os.open(node, os.O_RDWR | os.O_CLOEXEC | os.O_NONBLOCK)

    def write(self, data: bytes) -> None:
        if self._fd < 0:
            raise OSError(tr("Gerät geschlossen"))
        os.write(self._fd, data)

    def read(self, timeout: float) -> bytes | None:
        if self._fd < 0:
            raise OSError(tr("Gerät geschlossen"))
        ready, _, _ = select.select([self._fd], [], [], timeout)
        if not ready:
            return None
        data = os.read(self._fd, 64)
        if not data:
            raise OSError(tr("Gerät getrennt"))
        return data

    def close(self) -> None:
        fd, self._fd = self._fd, -1
        if fd >= 0:
            os.close(fd)
