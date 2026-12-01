"""Acquisition loop: read the sensors on a fixed interval, timestamp each
reading, append it to a local CSV file and publish it over MQTT (T-20).

Run on the Pi:

    python -m plantpulse.acquisition                 # every 5 min, until stopped
    python -m plantpulse.acquisition --interval 10   # short demo interval
    python -m plantpulse.acquisition --once          # one reading, then exit
    python -m plantpulse.acquisition --no-mqtt       # CSV only, no broker needed

Missing values are written as empty cells in the CSV and as null in the JSON,
never as zero. Each reading goes to ``TOPIC_TELEMETRY`` (QoS 1, not
retained). ``TOPIC_STATUS`` says ``online`` while the program runs and
``offline`` when it stops or vanishes (MQTT last will), as in Lab 5.

The CSV is always written first: if the broker is down the loop keeps
recording, paho reconnects by itself and sends the queued readings later.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import signal
import time
from datetime import datetime
from pathlib import Path

from plantpulse import config, sensors, state

log = logging.getLogger(__name__)

SENSOR_KEYS = list(sensors.VALID_RANGES)
CSV_FIELDS = ["timestamp", "time_local", *SENSOR_KEYS]


def build_reading(values, timestamp, device_id=config.DEVICE_ID):
    """One reading in the telemetry payload format (report section 7.2).

    The report's ``status_code`` is not part of it: the rule engine decides
    the state and publishes it on ``TOPIC_STATE``.
    """
    return {
        "device_id": device_id,
        "timestamp": int(timestamp),
        "sensors": {key: values.get(key) for key in SENSOR_KEYS},
    }


def to_csv_row(reading):
    """Flatten a reading into one CSV row; None becomes an empty cell."""
    timestamp = reading["timestamp"]
    row = {
        "timestamp": timestamp,
        # Local time with its UTC offset, so day and night are easy to read
        # in the file and stay correct across the change to winter time.
        "time_local": datetime.fromtimestamp(timestamp)
        .astimezone()
        .isoformat(timespec="seconds"),
    }
    for key in SENSOR_KEYS:
        value = reading["sensors"][key]
        row[key] = "" if value is None else value
    return row


class CsvStore:
    """Append-only CSV file of readings, one row per reading."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._set_aside_if_other_columns()

    def _is_empty(self):
        return not self.path.is_file() or self.path.stat().st_size == 0

    def _set_aside_if_other_columns(self):
        # A file written by an older version with other columns would be
        # misread if rows were appended to it, so keep it under another name.
        if self._is_empty():
            return
        with self.path.open(newline="", encoding="utf-8") as f:
            header = next(csv.reader(f), [])
        if header != CSV_FIELDS:
            old = self.path.with_name(f"{self.path.stem}-{int(time.time())}{self.path.suffix}")
            self.path.rename(old)
            log.warning("%s had other columns; moved it to %s", self.path.name, old.name)

    def append(self, reading):
        write_header = self._is_empty()
        with self.path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
            if write_header:
                writer.writeheader()
            writer.writerow(to_csv_row(reading))
            # Each row reaches the SD card before the next cycle, so a power
            # cut loses at most the reading being written.
            f.flush()
            os.fsync(f.fileno())


class MqttPublisher:
    """Publishes readings and the online/offline status over MQTT.

    ``client`` is a paho-mqtt v2 client (``state.make_client``). The
    connection is made in paho's background thread, which keeps retrying
    while the broker is unreachable, so the acquisition loop never waits.
    """

    def __init__(self, client, host=config.MQTT_HOST, port=config.MQTT_PORT):
        self.client = client
        self.host = host
        self.port = port
        self._closing = False
        # Sent by the broker if this program vanishes (power cut, kill -9).
        client.will_set(config.TOPIC_STATUS, "offline", qos=1, retain=True)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect

    def start(self):
        self.client.connect_async(self.host, self.port, keepalive=30)
        self.client.loop_start()

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            log.warning("MQTT broker refused the connection: %s", reason_code)
            return
        # Again on every reconnect: the last will may have set "offline".
        client.publish(config.TOPIC_STATUS, "online", qos=1, retain=True)
        log.info("connected to MQTT broker %s:%d", self.host, self.port)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        if self._closing:
            return
        log.warning("lost the MQTT broker (%s); readings are queued until it is back", reason_code)

    def publish(self, reading):
        """Send one reading. QoS 1: if the broker is away, paho keeps it and resends."""
        info = self.client.publish(config.TOPIC_TELEMETRY, json.dumps(reading), qos=1)
        if info.rc != 0:
            log.warning("MQTT broker not reachable; reading queued (rc=%s)", info.rc)

    def close(self):
        """Say offline on purpose, then disconnect."""
        self._closing = True
        try:
            if self.client.is_connected():
                info = self.client.publish(config.TOPIC_STATUS, "offline", qos=1, retain=True)
                info.wait_for_publish(timeout=5)
        except Exception:
            log.exception("could not publish the offline status")
        finally:
            self.client.loop_stop()
            self.client.disconnect()


def make_publisher(host=config.MQTT_HOST, port=config.MQTT_PORT):
    """Create and start the MQTT publisher; ImportError if paho-mqtt is missing."""
    client = state.make_client(f"{config.DEVICE_ID}-acquisition")
    publisher = MqttPublisher(client, host, port)
    publisher.start()
    return publisher


def acquire_once(store, sensor_source=None, clock=time.time, publisher=None):
    """Read every sensor once, timestamp the result, store it, publish it and return it.

    The CSV comes first, so a reading is kept even if publishing fails.
    """
    timestamp = clock()
    reading = build_reading(sensors.read_all(sensor_source), timestamp)
    store.append(reading)
    if publisher is not None:
        try:
            publisher.publish(reading)
        except Exception:
            log.exception("could not publish the reading; it is in the CSV")
    return reading


def run(
    store,
    sensor_source,
    interval,
    cycles=None,
    clock=time.time,
    monotonic=time.monotonic,
    sleep=time.sleep,
    publisher=None,
):
    """Take a reading every ``interval`` seconds; ``cycles=None`` runs forever.

    Readings stay on a fixed schedule instead of drifting by the time each
    read takes. A cycle that fails is logged and the loop carries on.
    """
    next_due = monotonic()
    done = 0
    while cycles is None or done < cycles:
        try:
            reading = acquire_once(store, sensor_source, clock, publisher)
            missing = [key for key, value in reading["sensors"].items() if value is None]
            log.info(
                "reading stored: %s%s",
                reading["sensors"],
                f" (missing: {', '.join(missing)})" if missing else "",
            )
        except Exception:
            log.exception("reading cycle failed; trying again next cycle")
        done += 1
        if cycles is not None and done >= cycles:
            break

        next_due += interval
        now = monotonic()
        if next_due < now:
            skipped = int((now - next_due) // interval) + 1
            next_due += skipped * interval
            log.warning("reading took longer than the interval; skipping %d slot(s)", skipped)
        sleep(next_due - now)


def _stop(signum, frame):
    # systemd stops services with SIGTERM; end the loop like Ctrl+C does.
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m plantpulse.acquisition",
        description="Read the PlantPulse sensors on a fixed interval, store them in a CSV file "
        "and publish them over MQTT.",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=config.READ_INTERVAL_S,
        help="seconds between readings (default: %(default)s)",
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=config.READINGS_CSV,
        help="file to append readings to (default: %(default)s)",
    )
    parser.add_argument("--once", action="store_true", help="take one reading and exit")
    parser.add_argument("--no-mqtt", action="store_true", help="only write the CSV, do not publish")
    parser.add_argument("--host", default=config.MQTT_HOST, help="MQTT broker (default: %(default)s)")
    parser.add_argument("--port", type=int, default=config.MQTT_PORT, help="(default: %(default)s)")
    args = parser.parse_args(argv)
    if args.interval <= 0:
        parser.error("--interval must be a positive number of seconds")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    signal.signal(signal.SIGTERM, _stop)

    # Open the sensors before the loop, so a missing library or a wrong
    # setting stops the program at once instead of failing every cycle.
    try:
        sensor_source = sensors.GroveSensors()
    except ImportError as exc:
        parser.exit(1, f"Grove libraries not found ({exc}). Run this on the Pi.\n")
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")

    publisher = None
    if not args.no_mqtt:
        try:
            publisher = make_publisher(args.host, args.port)
        except ImportError as exc:
            parser.exit(
                1,
                f"paho-mqtt not found ({exc}). Run: pip install -r requirements.txt, "
                "or use --no-mqtt for CSV only.\n",
            )

    store = CsvStore(args.csv)
    log.info(
        "reading every %d s into %s%s",
        args.interval,
        store.path,
        "" if publisher is None else f" and {config.TOPIC_TELEMETRY}",
    )
    try:
        if publisher is not None and args.once:
            # One reading only: give the connection a moment so it is sent now.
            _wait_connected(publisher.client, timeout=5)
        run(store, sensor_source, args.interval, cycles=1 if args.once else None,
            publisher=publisher)
    except KeyboardInterrupt:
        log.info("stopped")
    finally:
        if publisher is not None:
            publisher.close()


def _wait_connected(client, timeout, sleep=time.sleep):
    deadline = time.monotonic() + timeout
    while not client.is_connected() and time.monotonic() < deadline:
        sleep(0.1)


if __name__ == "__main__":
    main()
