"""Temperaturen eines Servers über den Prometheus-„node_exporter“. Proxmox selbst verrät sie über seine Schnittstelle nicht."""

from __future__ import annotations

import http.client
import re
import time
from concurrent.futures import ThreadPoolExecutor

PORT = 9100
CPU = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz")  # der erste vorhandene zählt
LINE = re.compile(r'^(node_hwmon_temp_celsius|node_hwmon_chip_names|node_thermal_zone_temp)\{(.*)\} (\S+)$', re.MULTILINE)
LABEL = re.compile(r'(\w+)="([^"]*)"')


def parse(text: str) -> dict[str, float]:
    """{"cpu": ..., "disk": ...}, jeweils der heißeste Fühler. Fehlt einer, fehlt der Eintrag."""
    names, values = {}, []
    zone: dict[str, float] = {}
    for kind, raw, number in LINE.findall(text):
        labels = dict(LABEL.findall(raw))
        if kind == "node_hwmon_chip_names":
            names[labels.get("chip")] = labels.get("chip_name", "")
            continue
        try:
            v = float(number)
        except ValueError:
            continue
        if not 0 < v < 150:  # nicht belegte Fühler melden Unsinn
            continue
        if kind == "node_thermal_zone_temp":
            zone[labels.get("type", "")] = max(v, zone.get(labels.get("type", ""), 0))
        else:
            values.append((labels.get("chip"), v))
    by_name: dict[str, float] = {}
    for chip, v in values:
        name = names.get(chip) or str(chip)
        by_name[name] = max(v, by_name.get(name, 0))
    out = {}
    if cpu := next((by_name[n] for n in CPU if n in by_name), None) or zone.get("x86_pkg_temp") or zone.get("cpu-thermal"):
        out["cpu"] = cpu
    if disks := [v for n, v in by_name.items() if n in ("nvme", "drivetemp")]:
        out["disk"] = max(disks)
    return out


class Temperatures:
    """Fragt mehrere Rechner gleichzeitig. Wer nicht antwortet, wird erst nach fünf Minuten wieder gefragt."""

    def __init__(self, port: int = PORT) -> None:
        self.port = port
        self._skip: dict[str, float] = {}

    def _one(self, host: str) -> dict[str, float]:
        if time.monotonic() < self._skip.get(host, 0):
            return {}
        conn = http.client.HTTPConnection(host, self.port, timeout=1.5)
        try:
            conn.request("GET", "/metrics")
            r = conn.getresponse()
            if r.status == 200 and (found := parse(r.read(8 << 20).decode("utf-8", "replace"))):
                return found
        except (OSError, http.client.HTTPException, ValueError):
            pass
        finally:
            conn.close()
        self._skip[host] = time.monotonic() + 300
        return {}

    def read(self, hosts: dict[str, str]) -> dict[str, dict[str, float]]:
        """{Name: Adresse} -> {Name: Temperaturen}."""
        if not hosts:
            return {}
        with ThreadPoolExecutor(min(8, len(hosts))) as pool:
            return dict(zip(hosts, pool.map(self._one, hosts.values()), strict=True))
