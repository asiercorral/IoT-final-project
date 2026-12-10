"""Log the power of the Raspberry Pi 5 during one test scenario (T-45).

The Pi 5 power chip (PMIC) reports the voltage and current of each of its
internal rails through ``vcgencmd pmic_read_adc``. This script samples it
every few seconds, writes the samples to a CSV file and prints a summary
compared with the 2.5-5 W estimate.

The PMIC sees only the Pi's own rails (processor, memory, Wi-Fi, ...). It
does not see what the Grove HAT, the sensors and the LCD take from the 5 V
pins, nor the losses of the PMIC itself, so it always reads lower than the
real total. The USB-C power meter between the charger and the Pi is the
reference: give its reading with --meter-w (or type it when asked) and the
summary compares that one with the estimate. See docs/power.md.

Run on the Pi from the repository root:

    python scripts/measure_power.py --label full-system --minutes 10
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "docs" / "power"

# Backlog T-45: the complete system should draw between 2.5 and 5 W.
ESTIMATE_W = (2.5, 5.0)

# One line of "vcgencmd pmic_read_adc", for example
#     VDD_CORE_A current(7)=2.31000000A
#     VDD_CORE_V volt(15)=0.72000000V
LINE = re.compile(r"^\s*(?P<rail>\S+)_(?P<kind>[AV])\s+\w+\(\d+\)=(?P<value>[\d.]+)[AV]\s*$")
INPUT_RAIL = "EXT5V"  # the 5 V input; the PMIC gives its voltage, not its current

FIELDS = ["timestamp", "time", "pmic_w", "input_v", "cpu_temp_c", "load_1m"]


def parse_pmic(text):
    """``vcgencmd pmic_read_adc`` output -> (watts of all rails, input volts).

    A rail counts only when both its current and its voltage are listed.
    """
    amps, volts = {}, {}
    for line in text.splitlines():
        m = LINE.match(line)
        if m:
            target = amps if m["kind"] == "A" else volts
            target[m["rail"]] = float(m["value"])
    if not amps:
        raise ValueError("no rail currents in the PMIC output")
    watts = sum(a * volts[rail] for rail, a in amps.items() if rail in volts)
    return watts, volts.get(INPUT_RAIL)


def parse_temp(text):
    """``vcgencmd measure_temp`` output ("temp=48.3'C") -> 48.3, or None."""
    m = re.search(r"temp=([\d.]+)", text)
    return float(m[1]) if m else None


def vcgencmd(*args):
    return subprocess.run(["vcgencmd", *args], capture_output=True, text=True,
                          check=True, timeout=5).stdout


def sample(run=vcgencmd, now=time.time, load=getattr(os, "getloadavg", None)):
    """One row of the CSV file."""
    watts, input_v = parse_pmic(run("pmic_read_adc"))
    try:
        temp = parse_temp(run("measure_temp"))
    except (OSError, subprocess.SubprocessError):
        temp = None
    ts = now()
    return {
        "timestamp": int(ts),
        "time": datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds"),
        "pmic_w": round(watts, 3),
        "input_v": None if input_v is None else round(input_v, 3),
        "cpu_temp_c": temp,
        "load_1m": None if load is None else round(load()[0], 2),
    }


def compare(watts, estimate=ESTIMATE_W):
    low, high = estimate
    if watts < low:
        return f"below the {low:g}-{high:g} W estimate"
    if watts > high:
        return f"above the {low:g}-{high:g} W estimate"
    return f"inside the {low:g}-{high:g} W estimate"


def summarise(rows, label, meter_w=None):
    """The summary lines and one Markdown row for docs/power.md."""
    watts = [r["pmic_w"] for r in rows]
    minutes = (rows[-1]["timestamp"] - rows[0]["timestamp"]) / 60 if len(rows) > 1 else 0
    pmic = f"{mean(watts):.2f} W (min {min(watts):.2f}, max {max(watts):.2f})"
    volts = [r["input_v"] for r in rows if r["input_v"] is not None]
    lines = [
        f"Scenario      {label}",
        f"Samples       {len(rows)} over {minutes:.1f} min",
        f"PMIC rails    {pmic}  (Pi only, lower than the real total)",
    ]
    if volts:
        lines.append(f"Input voltage {mean(volts):.2f} V (min {min(volts):.2f})")
    if meter_w is not None:
        lines.append(f"USB meter     {meter_w:.2f} W, {compare(meter_w)}")
        lines.append(f"Peripherals and losses: about {meter_w - mean(watts):.2f} W "
                     "(meter minus PMIC)")
        lines.append(f"Energy        {meter_w * 24:.0f} Wh per day")
    meter = f"{meter_w:.2f}" if meter_w is not None else "?"
    verdict = compare(meter_w) if meter_w is not None else "?"
    row = (f"| {label} | {minutes:.0f} min | {meter} | {mean(watts):.2f} | "
           f"{min(watts):.2f}-{max(watts):.2f} | {verdict} |")
    return lines, row


def ask_meter():
    if not sys.stdin.isatty():
        return None
    answer = input("Average watts on the USB meter (Enter to skip): ").strip().replace(",", ".")
    try:
        return float(answer) if answer else None
    except ValueError:
        print(f"'{answer}' is not a number; skipped.")
        return None


def main(argv=None, run=vcgencmd, sleep=time.sleep, now=time.time):
    parser = argparse.ArgumentParser(
        prog="python scripts/measure_power.py",
        description="Log the Raspberry Pi 5 power during one scenario (T-45).",
    )
    parser.add_argument("--label", required=True,
                        help="scenario name, e.g. pi-idle, full-system, demo-10s")
    parser.add_argument("--minutes", type=float, default=10,
                        help="how long to measure (default: %(default)s)")
    parser.add_argument("--every", type=float, default=5,
                        help="seconds between samples (default: %(default)s)")
    parser.add_argument("--meter-w", type=lambda v: float(v.replace(",", ".")),
                        help="average watts read on the USB meter (asked at the end if not given)")
    parser.add_argument("--out", type=Path, default=OUT_DIR,
                        help="folder for the CSV file (default: docs/power)")
    args = parser.parse_args(argv)
    if args.minutes <= 0 or args.every <= 0:
        parser.error("--minutes and --every must be positive")

    if run is vcgencmd and not shutil.which("vcgencmd"):
        parser.exit(1, "vcgencmd not found: run this on the Raspberry Pi 5.\n")
    try:
        first = sample(run, now)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        parser.exit(1, f"Cannot read the PMIC ({exc}). This needs a Raspberry Pi 5.\n")

    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"{datetime.fromtimestamp(now()).strftime('%Y-%m-%d')}-{args.label}.csv"
    count = max(1, round(args.minutes * 60 / args.every))
    print(f"Measuring '{args.label}' for {args.minutes:g} min, a sample every {args.every:g} s.")
    print("Read the average on the USB meter during the same time. Ctrl+C stops early.\n")

    rows = [first]
    try:
        with path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerow(first)
            for n in range(1, count):
                sleep(args.every)
                row = sample(run, now)
                writer.writerow(row)
                f.flush()
                rows.append(row)
                print(f"\r{n + 1}/{count}  {row['pmic_w']:.2f} W  ", end="", flush=True)
    except KeyboardInterrupt:
        print("\nstopped early")
    print()

    meter_w = args.meter_w if args.meter_w is not None else ask_meter()
    lines, row = summarise(rows, args.label, meter_w)
    print("\n".join(lines))
    print(f"\nSamples saved in {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")
    print("Row for the results table in docs/power.md:")
    print(row)
    return rows


if __name__ == "__main__":
    main()
