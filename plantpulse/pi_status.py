"""Status of the Raspberry Pi itself: CPU temperature, load, memory, disk, uptime.

The values come straight from the Linux kernel files, so no extra package is
needed:

    /sys/class/thermal/thermal_zone0/temp   CPU temperature, in thousandths of °C
    /proc/loadavg                           average number of busy processes
    /proc/meminfo                           memory in use
    /proc/uptime                            seconds since boot

A value that cannot be read (on a laptop, for example) is None. The web API
(GET /api/status, "pi") and scripts/check_system.py use it. Run on the Pi:

    python -m plantpulse.pi_status
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from plantpulse import config

# The Pi 5 slows its CPU down from 80 °C to protect itself, and more at 85 °C.
WARM_FROM_C = 70
HOT_FROM_C = 80


def _read(path):
    try:
        return Path(path).read_text(encoding="ascii")
    except (OSError, UnicodeDecodeError):
        return None


def cpu_temp_c(root="/"):
    text = _read(Path(root, "sys/class/thermal/thermal_zone0/temp"))
    try:
        return round(int(text) / 1000, 1)
    except (TypeError, ValueError):
        return None


def load_average(root="/"):
    """(1 min, 5 min, 15 min) load averages, or (None, None, None)."""
    text = _read(Path(root, "proc/loadavg"))
    try:
        one, five, fifteen = (float(v) for v in text.split()[:3])
        return one, five, fifteen
    except (AttributeError, ValueError):
        return None, None, None


def memory_used_pct(root="/"):
    text = _read(Path(root, "proc/meminfo"))
    if text is None:
        return None
    fields = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        if rest.split():
            fields[name] = int(rest.split()[0])
    total, available = fields.get("MemTotal"), fields.get("MemAvailable")
    if not total or available is None:
        return None
    return round(100 * (total - available) / total, 1)


def uptime_s(root="/"):
    text = _read(Path(root, "proc/uptime"))
    try:
        return int(float(text.split()[0]))
    except (AttributeError, ValueError, IndexError):
        return None


def disk_used_pct(path=config.ROOT_DIR):
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return round(100 * usage.used / usage.total, 1)


def temp_level(temp):
    """OK, WARM or HOT for a CPU temperature; None when it is unknown."""
    if temp is None:
        return None
    if temp >= HOT_FROM_C:
        return "HOT"
    if temp >= WARM_FROM_C:
        return "WARM"
    return "OK"


def read_status(root="/", disk_path=config.ROOT_DIR, cpu_count=os.cpu_count):
    """Everything above in one dictionary, ready for JSON."""
    temp = cpu_temp_c(root)
    one, five, fifteen = load_average(root)
    cpus = cpu_count() or 1
    return {
        "cpu_temp_c": temp,
        "cpu_temp_level": temp_level(temp),
        "load_1m": one,
        "load_5m": five,
        "load_15m": fifteen,
        "cpu_count": cpus,
        # Load 4.0 on the 4-core Pi 5 means every core is busy: 100 %.
        "load_pct": None if one is None else round(100 * one / cpus, 1),
        "memory_used_pct": memory_used_pct(root),
        "disk_used_pct": disk_used_pct(disk_path),
        "uptime_s": uptime_s(root),
    }


if __name__ == "__main__":
    print(json.dumps(read_status(), indent=2))
