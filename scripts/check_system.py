"""Check that every part of PlantPulse works, from the sensors to the web page.

Run it on the Pi from the repository root, with the virtual environment active:

    python scripts/check_system.py
    python scripts/check_system.py --log data/health.log   # also append one line

Each line is one check: OK, WARN (works, but look at it) or FAIL (broken),
with a hint for what to do. Exit code 1 when anything fails. It also reports
the Raspberry Pi itself: CPU temperature, load, memory and SD card.

plantpulse-health.timer runs it every 10 min with --log (T-36), so
data/health.log keeps one line per run: when something broke, and how hot and
busy the Pi was.
"""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from plantpulse import config, forecast, pi_status, state  # noqa: E402

SERVICES = [
    ("mosquitto", "MQTT broker"),
    ("plantpulse-acquisition", "reads the sensors"),
    ("plantpulse-store", "stores readings in SQLite"),
    ("plantpulse-rules", "decides the plant state"),
    ("plantpulse-screen", "drives the LCD"),
    ("plantpulse-web", "web page on port 5000"),
    ("grafana-server", "Grafana on port 3000"),
    ("plantpulse-health.timer", "runs this check every 10 min"),
]
# A new reading every interval; allow two missed ones before calling it late
FRESH_S = 2 * config.READ_INTERVAL_S + 60
# Above these the Pi still works, but look at it
BUSY_LOAD_PCT = 100     # every core busy
FULL_DISK_PCT = 90      # the database and the logs need room on the SD card
FULL_MEMORY_PCT = 90
LOG_MAX_BYTES = 512 * 1024  # then data/health.log moves to health.log.1

results = []    # (level, what, detail) of every check
COLOURS = {"OK": "\033[32m  OK \033[0m", "WARN": "\033[33mWARN \033[0m",
           "FAIL": "\033[31mFAIL \033[0m"}


def report(level, what, detail, hint=""):
    results.append((level, what, detail))
    # Colours only in a terminal; the journal and the log get plain text
    mark = COLOURS[level] if sys.stdout.isatty() else f"{level:>4} "
    print(f"{mark} {what:<22} {detail}")
    if hint and level != "OK":
        print(f"      {'':<22} -> {hint}")


def ago(seconds):
    if seconds < 120:
        return f"{seconds:.0f} s ago"
    if seconds < 7200:
        return f"{seconds / 60:.0f} min ago"
    return f"{seconds / 3600:.1f} h ago"


def check_services():
    if not shutil.which("systemctl"):
        report("WARN", "services", "systemctl not found (not on the Pi?)")
        return
    for name, role in SERVICES:
        status = subprocess.run(["systemctl", "is-active", name], capture_output=True,
                                text=True).stdout.strip()
        enabled = subprocess.run(["systemctl", "is-enabled", name], capture_output=True,
                                 text=True).stdout.strip()
        if status == "active" and enabled == "enabled":
            report("OK", name, f"running, starts at boot ({role})")
        elif status == "active":
            report("WARN", name, f"running but {enabled or 'not enabled'} at boot",
                   "bash scripts/install_services.sh")
        else:
            report("FAIL", name, f"{status or 'not installed'} ({role})",
                   f"journalctl -u {name} -n 30 --no-pager")


def check_mqtt():
    """Read the retained status and state topics from the broker."""
    try:
        client = state.make_client(f"{config.DEVICE_ID}-check")
    except ImportError:
        report("FAIL", "MQTT", "paho-mqtt not installed", "pip install -r requirements.txt")
        return
    retained = {}
    client.on_message = lambda c, u, msg: retained.setdefault(msg.topic, msg.payload)
    try:
        client.connect(config.MQTT_HOST, config.MQTT_PORT)
    except OSError as exc:
        report("FAIL", "MQTT broker", f"{config.MQTT_HOST}:{config.MQTT_PORT} unreachable ({exc})",
               "sudo systemctl restart mosquitto")
        return
    client.subscribe([(config.TOPIC_STATUS, 1), (config.TOPIC_STATE, 1)])
    client.loop_start()
    deadline = time.time() + 3
    while time.time() < deadline and len(retained) < 2:
        time.sleep(0.1)
    client.loop_stop()
    client.disconnect()
    report("OK", "MQTT broker", f"answers on {config.MQTT_HOST}:{config.MQTT_PORT}")

    status = retained.get(config.TOPIC_STATUS, b"").decode(errors="replace")
    if status == "online":
        report("OK", "acquisition status", "online")
    else:
        report("FAIL", "acquisition status", status or "nothing published",
               "journalctl -u plantpulse-acquisition -n 30 --no-pager")

    raw = retained.get(config.TOPIC_STATE)
    if raw is None:
        report("FAIL", "plant state", "nothing published",
               "journalctl -u plantpulse-rules -n 30 --no-pager")
        return
    try:
        msg = json.loads(raw)
    except ValueError:
        report("FAIL", "plant state", f"not JSON: {raw[:60]!r}")
        return
    age = time.time() - msg.get("timestamp", 0)
    detail = f"{msg.get('state')} ({msg.get('status_code')}), {ago(age)}: {msg.get('reason')}"
    if age > 3 * config.READ_INTERVAL_S:
        report("FAIL", "plant state", detail, "the rule engine stopped publishing")
    else:
        report("OK" if msg.get("state") != "FAULT" else "WARN", "plant state", detail,
               "a sensor or the acquisition has a problem: see the reason")


def check_csv():
    path = config.READINGS_CSV
    if not path.is_file():
        report("FAIL", "readings CSV", f"{path} missing", "is plantpulse-acquisition running?")
        return
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        report("FAIL", "readings CSV", "empty")
        return
    age = time.time() - float(rows[-1]["timestamp"])
    level = "OK" if age <= FRESH_S else "FAIL"
    report(level, "readings CSV", f"{len(rows)} rows, last {ago(age)}",
           "journalctl -u plantpulse-acquisition -n 30 --no-pager")


def check_database():
    path = config.DB_PATH
    if not path.is_file():
        report("FAIL", "database", f"{path} missing", "python -m plantpulse.storage")
        return
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        count, last = conn.execute("SELECT COUNT(*), MAX(timestamp) FROM readings").fetchone()
        latest = conn.execute(
            "SELECT temperature_c, humidity_pct, soil_moisture_raw, light_pct FROM readings "
            "ORDER BY timestamp DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    if not count:
        report("FAIL", "database", "no readings", "journalctl -u plantpulse-store -n 30 --no-pager")
        return
    age = time.time() - last
    level = "OK" if age <= FRESH_S else "FAIL"
    report(level, "database", f"{count} readings, last {ago(age)}",
           "journalctl -u plantpulse-store -n 30 --no-pager")
    names = ["temperature", "humidity", "soil", "light"]
    missing = [n for n, v in zip(names, latest) if v is None]
    if missing:
        report("WARN", "sensors", f"no valid value from: {', '.join(missing)}",
               "check the cable and Grove port of that sensor")
    else:
        temp, hum, soil, light = latest
        report("OK", "sensors", f"{temp} °C, {hum} % humidity, soil {soil} mV, light {light} %")


def check_forecast():
    cached = forecast.load_cache(config.FORECAST_CACHE)
    summary = forecast.forecast_summary(cached, time.time(), 6)
    if summary["status"] == "fresh":
        report("OK", "forecast", f"{summary['source']}, {summary['age_h']} h old, "
                                 f"{summary['rain_mm']} mm in the next 6 h")
    else:
        # Not a failure: without Internet the advice uses the sensors only (US-06)
        report("WARN", "forecast", f"{summary['status']} (advice uses the sensors only)",
               "needs Internet; the rule engine downloads it every hour")


def check_pi(read=pi_status.read_status):
    """The Raspberry Pi itself: CPU temperature, load, memory and SD card."""
    p = read()
    temp, level = p["cpu_temp_c"], p["cpu_temp_level"]
    if temp is None:
        report("WARN", "CPU temperature", "not available (not on the Pi?)")
    elif level == "OK":
        report("OK", "CPU temperature", f"{temp} °C")
    else:
        report("WARN", "CPU temperature", f"{temp} °C ({level.lower()})",
               "give the Pi air: no closed box, cooler or fan connected")
    if p["load_pct"] is not None:
        level = "OK" if p["load_pct"] < BUSY_LOAD_PCT else "WARN"
        report(level, "CPU load", f"{p['load_pct']} % ({p['load_1m']} on {p['cpu_count']} cores)",
               "top shows which program keeps the CPU busy")
    for name, key, limit, hint in [
        ("memory", "memory_used_pct", FULL_MEMORY_PCT, "free -h; restart the biggest service"),
        ("SD card", "disk_used_pct", FULL_DISK_PCT, "df -h; delete old logs or copies"),
    ]:
        if p[key] is not None:
            report("OK" if p[key] < limit else "WARN", name, f"{p[key]} % used", hint)
    return p


def append_log(path, pi):
    """One line per run, e.g. "2026-12-10 12:00:00 OK=16 WARN=1 FAIL=0 cpu=52.3C load=0.4 | WARN forecast: ..."."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and path.stat().st_size > LOG_MAX_BYTES:
        path.replace(path.with_name(path.name + ".1"))
    counts = " ".join(f"{level}={sum(r[0] == level for r in results)}"
                      for level in ("OK", "WARN", "FAIL"))
    problems = "; ".join(f"{level} {what}: {detail}" for level, what, detail in results
                         if level != "OK")
    temp = "?" if pi["cpu_temp_c"] is None else f"{pi['cpu_temp_c']}C"
    load = "?" if pi["load_1m"] is None else pi["load_1m"]
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {counts} cpu={temp} load={load}"
    with path.open("a", encoding="utf-8") as f:
        f.write(line + (f" | {problems}" if problems else "") + "\n")


def check_http(name, url, expect):
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            body = response.read().decode(errors="replace")
    except OSError as exc:
        report("FAIL", name, f"{url} does not answer ({exc})",
               f"journalctl -u {'grafana-server' if '3000' in url else 'plantpulse-web'} -n 30")
        return
    if expect in body:
        report("OK", name, f"{url} answers")
    else:
        report("FAIL", name, f"{url} answers, but not as expected")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python scripts/check_system.py",
                                     description="Check every part of PlantPulse.")
    parser.add_argument("--log", type=Path,
                        help="also append a one-line summary to this file")
    args = parser.parse_args(argv)

    print(f"PlantPulse check, {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
    check_services()
    check_mqtt()
    check_csv()
    check_database()
    check_forecast()
    check_http("web page", "http://localhost:5000/api/status", '"device_id"')
    check_http("Grafana", "http://localhost:3000/api/health", '"database"')
    pi = check_pi()
    if args.log:
        append_log(args.log, pi)
    print()
    levels = [level for level, _, _ in results]
    if "FAIL" in levels:
        print(f"{levels.count('FAIL')} check(s) failed.")
        sys.exit(1)
    print("Everything works." if "WARN" not in levels else "Works, with warnings.")
    print("Also look at the LCD: it must show the same state as the web page.")


if __name__ == "__main__":
    main()
