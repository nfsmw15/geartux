"""Temperaturen eines Servers. Quellen sind die Ausgabe von `sensors`, die SMART-Werte aus Proxmox und der Prometheus-„node_exporter“."""

from __future__ import annotations

import http.client
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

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
    return _pick(by_name, zone.get("x86_pkg_temp") or zone.get("cpu-thermal"))


def _pick(by_name: dict[str, float], other_cpu: float | None = None) -> dict[str, float]:
    out = {}
    if cpu := next((by_name[n] for n in CPU if n in by_name), None) or other_cpu:
        out["cpu"] = cpu
    if disks := [v for n, v in by_name.items() if n in ("nvme", "drivetemp")]:
        out["disk"] = max(disks)
    return out


def from_status(status: Any) -> dict[str, float]:
    """Verbreitete Erweiterungen der Proxmox-Oberfläche hängen die Ausgabe von `sensors` an den Status des Knotens."""
    for key in ("sensorsOutput", "thermalstate"):
        if isinstance(status, dict) and (value := status.get(key)) and (found := parse_sensors(value)):
            return found
    return {}


def parse_sensors(value: Any) -> dict[str, float]:
    """Ausgabe von `sensors -j` oder `sensors`."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return _parse_sensors_text(value)
    by_name: dict[str, float] = {}
    for chip, parts in value.items() if isinstance(value, dict) else ():
        for part in parts.values() if isinstance(parts, dict) else ():
            for k, v in part.items() if isinstance(part, dict) else ():
                if re.fullmatch(r"temp\d+_input", k) and isinstance(v, (int, float)) and 0 < v < 150:
                    name = str(chip).split("-")[0]
                    by_name[name] = max(v, by_name.get(name, 0))
    return _pick(by_name)


def _parse_sensors_text(text: str) -> dict[str, float]:
    by_name: dict[str, float] = {}
    for block in re.split(r"\n\s*\n", text.strip()):
        name = block.split("-")[0].strip()
        for number in re.findall(r"^[^:\n]+:\s+\+?(\d+(?:\.\d+)?)\s*°?C", block, re.MULTILINE):
            if 0 < float(number) < 150:
                by_name[name] = max(float(number), by_name.get(name, 0))
    return _pick(by_name)


def from_smart(data: Any) -> float | None:
    """Antwort von Proxmox auf /disks/smart: Tabelle bei SATA, Text bei NVMe und SAS."""
    if not isinstance(data, dict):
        return None
    found = None
    for a in data.get("attributes") or []:
        if isinstance(a, dict) and str(a.get("id")).strip() in ("194", "190") and (m := re.match(r"\s*(\d+)", str(a.get("raw", "")))):
            found = float(m[1])
            if str(a["id"]).strip() == "194":
                break
    if found is None and (m := re.search(r"^(?:Temperature|Current Drive Temperature):\s+(\d+)", str(data.get("text") or ""), re.MULTILINE)):
        found = float(m[1])
    return found if found and found < 150 else None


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
