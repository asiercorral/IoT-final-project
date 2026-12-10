"""T-42 demo: a readings CSV with dark afternoons, ending now.

The low-light rule needs several real afternoons, which cannot be waited for
in a review. This writes four days of made-up readings (one every 5 min) in
the format of the acquisition CSV: soil, air and humidity are fine, nights
are dark, and the last three afternoons (14-18 h) are dark. The newest
reading is from now, so the rule engine does not report FAULT_STALE.

    python scripts/make_low_light_demo.py                 # -> data/demo_low_light.csv
    python -m plantpulse.rule_engine --once --no-forecast --csv data/demo_low_light.csv
    # CHECK (CHECK_LIGHT): The plant has had little light for 3 afternoons in a row. ...

    python scripts/make_low_light_demo.py --dark 2        # only two: stays NORMAL
    python -m plantpulse.rule_engine --once --no-forecast --csv data/demo_low_light.csv

Add ``--publish`` to the rule engine command to show the state on the LCD and
the web page. Stop the rules service first (``sudo systemctl stop
plantpulse-rules``), otherwise it overwrites the demo state with the real one
within one interval; start it again afterwards.

Never write this into data/readings.csv: that file holds the real readings.
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from plantpulse import acquisition, config, rule_engine  # noqa: E402
from plantpulse.profile import load_profile  # noqa: E402

STEP_S = 300
DAYS = 4


def light_at(local, dark_dates, light):
    """Made-up light level in % for one local time."""
    hour = local.hour + local.minute / 60
    if light["afternoon_from_h"] <= hour < light["afternoon_to_h"]:
        return 8.0 if local.date() in dark_dates else 65.0
    if 8 <= hour < 20:
        return 55.0
    return 0.0  # night: dark, and ignored by the rule


def build_readings(now, dark, light, step_s=STEP_S, days=DAYS):
    """Readings from ``days`` days ago up to ``now``; the last ``dark``
    finished afternoons are dark."""
    tz = rule_engine.TZ
    local_now = datetime.fromtimestamp(now, tz)
    last = local_now.date()
    if local_now.hour + local_now.minute / 60 < light["afternoon_to_h"]:
        last -= timedelta(days=1)  # today's afternoon is not over yet
    dark_dates = {last - timedelta(days=i) for i in range(dark)}

    soil_mv = round(config.SOIL_DRY_MV + 0.6 * (config.SOIL_WET_MV - config.SOIL_DRY_MV))
    start = now - days * 24 * 3600
    readings = []
    for ts in range(start - start % step_s, now + 1, step_s):
        readings.append({
            "timestamp": ts,
            "sensors": {
                "temperature_c": 19.0,
                "humidity_pct": 60.0,
                "soil_moisture_raw": soil_mv,  # about 60 %: fine
                "light_pct": light_at(datetime.fromtimestamp(ts, tz), dark_dates, light),
            },
        })
    readings[-1]["timestamp"] = now
    return readings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=config.DATA_DIR / "demo_low_light.csv",
                        help="CSV to write (default: %(default)s)")
    parser.add_argument("--dark", type=int, default=3,
                        help="dark afternoons in a row, ending with the last one (default: 3)")
    parser.add_argument("--plant", default=None, help="plant profile (default: PLANTPULSE_PLANT)")
    args = parser.parse_args(argv)

    if args.out.resolve() == config.READINGS_CSV.resolve():
        parser.error("refusing to overwrite the real readings file")
    if not 0 <= args.dark <= DAYS - 1:
        parser.error(f"--dark must be between 0 and {DAYS - 1}")

    light = load_profile(args.plant)["light"]
    readings = build_readings(int(time.time()), args.dark, light)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=acquisition.CSV_FIELDS)
        writer.writeheader()
        for r in readings:
            writer.writerow(acquisition.to_csv_row(r))
    print(f"{len(readings)} readings, last {args.dark} afternoons dark -> {args.out}")


if __name__ == "__main__":
    main()