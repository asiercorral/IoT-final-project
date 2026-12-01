"""T-22: MQTT subscriber that stores every reading in the SQLite database.

It follows ``TOPIC_TELEMETRY`` (published by ``acquisition.py``, T-20) and
writes each reading to ``data/plantpulse.db`` (decision 002), where the web
page and Grafana read the history. It is the only program that writes to the
database. Built on the Lab 5 ``mqtt_sub.py``.

Run on the Pi, next to the acquisition loop:

    python -m plantpulse.subscriber

Nothing is lost on a short stop: the subscription uses QoS 1 and a persistent
session (fixed client id, ``clean_session=False``), so Mosquitto keeps the
readings that arrive while this program is down and delivers them when it
comes back. Readings from before the subscriber existed are only in the CSV;
import them once with ``python scripts/fill_demo_db.py --from-csv data/readings.csv``.

A message that is not JSON or has no timestamp is skipped with a warning. Each
sensor value is checked again with ``sensors.validate``: a value out of range
is stored as NULL, never as a wrong number. A reading that MQTT delivers twice
is stored once.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import signal
import sqlite3
from pathlib import Path

from plantpulse import config, sensors, storage

log = logging.getLogger(__name__)

CLIENT_ID = f"{config.DEVICE_ID}-store"


def parse_reading(payload):
    """The reading in a telemetry message, cleaned, or None if it is not one."""
    try:
        data = json.loads(payload)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None

    device_id = data.get("device_id")
    timestamp = data.get("timestamp")
    values = data.get("sensors")
    if not isinstance(device_id, str) or not device_id:
        return None
    if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)):
        return None
    if not math.isfinite(timestamp) or timestamp <= 0:
        return None
    if not isinstance(values, dict):
        return None

    return {
        "device_id": device_id,
        "timestamp": int(timestamp),
        "sensors": {key: sensors.validate(key, values.get(key)) for key in sensors.VALID_RANGES},
    }


class ReadingWriter:
    """Turns telemetry messages into database rows."""

    def __init__(self, conn):
        self.conn = conn

    def on_message(self, client, userdata, msg):
        reading = parse_reading(msg.payload)
        if reading is None:
            log.warning("skipped a message on %s that is not a reading: %r", msg.topic, msg.payload[:200])
            return
        try:
            stored = storage.insert_reading(self.conn, reading)
        except sqlite3.Error:
            log.exception("could not store the reading of %s; it is still in the CSV",
                          reading["timestamp"])
            return
        if stored:
            missing = [k for k, v in reading["sensors"].items() if v is None]
            log.info("stored reading %s%s", reading["timestamp"],
                     f" (missing: {', '.join(missing)})" if missing else "")
        else:
            log.info("reading %s was already stored", reading["timestamp"])


def make_client():
    """paho-mqtt v2 client with a persistent session. ImportError if paho is missing."""
    import paho.mqtt.client as mqtt

    return mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=CLIENT_ID, clean_session=False)


def run(client, writer, host, port):
    """Store readings until stopped; reconnects if the broker goes away."""

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            log.warning("broker refused the connection: %s", reason_code)
            return
        # Subscribing on every connect renews the subscription after a reconnect.
        client.subscribe(config.TOPIC_TELEMETRY, qos=1)
        log.info("connected to %s:%d, storing %s", host, port, config.TOPIC_TELEMETRY)

    def on_disconnect(client, userdata, flags, reason_code, properties):
        log.warning("lost the broker (%s); Mosquitto keeps new readings until we are back",
                    reason_code)

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = writer.on_message
    client.connect_async(host, port, keepalive=30)
    try:
        # Keeps trying when the broker is not up yet, as at boot.
        client.loop_forever(retry_first_connection=True)
    finally:
        client.disconnect()


def _stop(signum, frame):
    # systemd stops services with SIGTERM; end like Ctrl+C does.
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m plantpulse.subscriber",
        description="Store every telemetry reading from MQTT in the SQLite database.",
    )
    parser.add_argument("--db", type=Path, default=config.DB_PATH,
                        help="database file (default: %(default)s)")
    parser.add_argument("--host", default=config.MQTT_HOST, help="MQTT broker (default: %(default)s)")
    parser.add_argument("--port", type=int, default=config.MQTT_PORT, help="(default: %(default)s)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    signal.signal(signal.SIGTERM, _stop)

    try:
        client = make_client()
    except ImportError as exc:
        parser.exit(1, f"paho-mqtt not found ({exc}). Run: pip install -r requirements.txt\n")

    storage.init_db(args.db)
    conn = storage.connect(args.db)
    log.info("writing readings to %s (%d stored so far)", args.db, storage.count_readings(args.db))
    try:
        run(client, ReadingWriter(conn), args.host, args.port)
    except KeyboardInterrupt:
        log.info("stopped")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
