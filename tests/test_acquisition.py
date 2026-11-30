"""Tests for plantpulse.acquisition. They run on a laptop with fake sensors and a fake clock."""

import csv
import json
from datetime import datetime

import pytest

from plantpulse import acquisition, config, sensors

START = 1_731_400_000  # 12 Nov 2024, any fixed instant will do

GOOD = {
    "temperature_c": 19.5,
    "humidity_pct": 78.0,
    "soil_moisture_raw": 420,
    "light_pct": 63.5,
}


class FakeSensors:
    def __init__(self, **overrides):
        self.values = {**GOOD, **overrides}

    def _get(self, name):
        value = self.values[name]
        if isinstance(value, BaseException):
            raise value
        return value

    def soil_moisture_raw(self):
        return self._get("soil_moisture_raw")

    def light_pct(self):
        return self._get("light_pct")

    def temperature_humidity(self):
        return self._get("temperature_c"), self._get("humidity_pct")


class FakeTime:
    """Wall clock and monotonic clock in one; sleeping moves both forward."""

    def __init__(self, start=START):
        self.now = float(start)
        self.sleeps = []

    def time(self):
        return self.now

    monotonic = time

    def sleep(self, seconds):
        assert seconds >= 0
        self.sleeps.append(seconds)
        self.now += seconds


def read_rows(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def run(store, fake_time, interval, cycles, sensor_source=None):
    acquisition.run(
        store,
        sensor_source or FakeSensors(),
        interval,
        cycles=cycles,
        clock=fake_time.time,
        monotonic=fake_time.monotonic,
        sleep=fake_time.sleep,
    )


# --- payload and CSV format -------------------------------------------------


def test_reading_uses_the_telemetry_payload_format():
    reading = acquisition.build_reading(GOOD, START + 0.7, device_id="plant-x")

    assert reading == {
        "device_id": "plant-x",
        "timestamp": START,
        "sensors": GOOD,
    }


def test_csv_has_header_and_one_row_per_reading(tmp_path):
    store = acquisition.CsvStore(tmp_path / "readings.csv")

    acquisition.acquire_once(store, FakeSensors(), clock=lambda: START)

    lines = (tmp_path / "readings.csv").read_text(encoding="utf-8").splitlines()
    assert lines[0] == ",".join(acquisition.CSV_FIELDS)
    assert len(lines) == 2
    row = read_rows(tmp_path / "readings.csv")[0]
    assert row["timestamp"] == str(START)
    assert row["soil_moisture_raw"] == "420"
    assert row["light_pct"] == "63.5"


def test_local_time_column_matches_the_timestamp(tmp_path):
    store = acquisition.CsvStore(tmp_path / "readings.csv")

    acquisition.acquire_once(store, FakeSensors(), clock=lambda: START)

    row = read_rows(tmp_path / "readings.csv")[0]
    assert datetime.fromisoformat(row["time_local"]).timestamp() == START


def test_missing_value_is_an_empty_cell_and_zero_stays_zero(tmp_path):
    store = acquisition.CsvStore(tmp_path / "readings.csv")
    source = FakeSensors(soil_moisture_raw=OSError("unplugged"), light_pct=0.0)

    reading = acquisition.acquire_once(store, source, clock=lambda: START)

    assert reading["sensors"]["soil_moisture_raw"] is None
    row = read_rows(tmp_path / "readings.csv")[0]
    assert row["soil_moisture_raw"] == ""
    assert row["light_pct"] == "0.0"


def test_data_folder_is_created(tmp_path):
    store = acquisition.CsvStore(tmp_path / "data" / "readings.csv")

    acquisition.acquire_once(store, FakeSensors(), clock=lambda: START)

    assert (tmp_path / "data" / "readings.csv").is_file()


def test_restart_appends_without_a_second_header(tmp_path):
    path = tmp_path / "readings.csv"
    acquisition.acquire_once(acquisition.CsvStore(path), FakeSensors(), clock=lambda: START)

    acquisition.acquire_once(acquisition.CsvStore(path), FakeSensors(), clock=lambda: START + 300)

    assert [r["timestamp"] for r in read_rows(path)] == [str(START), str(START + 300)]


def test_file_with_other_columns_is_moved_aside_not_appended_to(tmp_path):
    path = tmp_path / "readings.csv"
    path.write_text("timestamp,soil\n1,2\n", encoding="utf-8")

    store = acquisition.CsvStore(path)
    acquisition.acquire_once(store, FakeSensors(), clock=lambda: START)

    assert len(read_rows(path)) == 1
    kept = [p for p in tmp_path.iterdir() if p.name != "readings.csv"]
    assert len(kept) == 1
    assert kept[0].read_text(encoding="utf-8") == "timestamp,soil\n1,2\n"


# --- the loop -----------------------------------------------------------------


def test_loop_reads_every_interval_with_timestamps(tmp_path):
    path = tmp_path / "readings.csv"
    fake_time = FakeTime()

    run(acquisition.CsvStore(path), fake_time, interval=300, cycles=3)

    assert [int(r["timestamp"]) for r in read_rows(path)] == [START, START + 300, START + 600]
    assert fake_time.sleeps == [300, 300]


def test_a_full_day_at_five_minutes_is_288_rows(tmp_path):
    path = tmp_path / "readings.csv"

    run(acquisition.CsvStore(path), FakeTime(), interval=300, cycles=288)

    rows = read_rows(path)
    assert len(rows) == 288
    assert int(rows[-1]["timestamp"]) - int(rows[0]["timestamp"]) == 287 * 300


class SlowStore(acquisition.CsvStore):
    """Writing takes ``delay`` seconds of fake time."""

    def __init__(self, path, fake_time, delay):
        super().__init__(path)
        self.fake_time = fake_time
        self.delay = delay

    def append(self, reading):
        super().append(reading)
        self.fake_time.now += self.delay


def test_slow_reads_do_not_make_the_schedule_drift(tmp_path):
    path = tmp_path / "readings.csv"
    fake_time = FakeTime()

    run(SlowStore(path, fake_time, delay=4), fake_time, interval=10, cycles=3)

    assert [int(r["timestamp"]) for r in read_rows(path)] == [START, START + 10, START + 20]
    assert fake_time.sleeps == [6, 6]


def test_a_cycle_longer_than_the_interval_skips_to_the_next_slot(tmp_path):
    path = tmp_path / "readings.csv"
    fake_time = FakeTime()

    run(SlowStore(path, fake_time, delay=25), fake_time, interval=10, cycles=2)

    assert [int(r["timestamp"]) for r in read_rows(path)] == [START, START + 30]


class FlakyStore(acquisition.CsvStore):
    """The first write fails, as with a full or read-only SD card."""

    failed = False

    def append(self, reading):
        if not self.failed:
            self.failed = True
            raise OSError("disk full")
        super().append(reading)


def test_a_failed_cycle_does_not_stop_the_loop(tmp_path):
    path = tmp_path / "readings.csv"

    run(FlakyStore(path), FakeTime(), interval=300, cycles=3)

    assert [int(r["timestamp"]) for r in read_rows(path)] == [START + 300, START + 600]


def test_all_sensors_failing_still_stores_a_timestamped_row(tmp_path):
    path = tmp_path / "readings.csv"
    broken = FakeSensors(
        temperature_c=OSError(), soil_moisture_raw=OSError(), light_pct=OSError()
    )

    run(acquisition.CsvStore(path), FakeTime(), interval=300, cycles=1, sensor_source=broken)

    row = read_rows(path)[0]
    assert row["timestamp"] == str(START)
    assert all(row[key] == "" for key in acquisition.SENSOR_KEYS)


# --- command line ---------------------------------------------------------------


def test_once_writes_one_reading_and_exits(tmp_path, monkeypatch):
    monkeypatch.setattr(sensors, "GroveSensors", FakeSensors)
    path = tmp_path / "readings.csv"

    acquisition.main(["--once", "--no-mqtt", "--csv", str(path)])

    assert len(read_rows(path)) == 1


def test_without_grove_libraries_the_program_stops_with_a_message(tmp_path, monkeypatch, capsys):
    def missing():
        raise ModuleNotFoundError("No module named 'grove'")

    monkeypatch.setattr(sensors, "GroveSensors", missing)

    with pytest.raises(SystemExit) as exc:
        acquisition.main(["--once", "--csv", str(tmp_path / "readings.csv")])

    assert exc.value.code == 1
    assert "Run this on the Pi" in capsys.readouterr().err
    assert not (tmp_path / "readings.csv").exists()


@pytest.mark.parametrize("interval", ["0", "-5"])
def test_interval_must_be_positive(interval):
    with pytest.raises(SystemExit) as exc:
        acquisition.main(["--interval", interval])

    assert exc.value.code == 2


# --- MQTT publishing (T-20) ---------------------------------------------------
#
# FakeMqttClient copies the parts of the paho-mqtt v2 client we use. It checks
# what we send, not the network.


class FakeReasonCode:
    def __init__(self, failure=False):
        self.is_failure = failure


class FakeInfo:
    def __init__(self, rc=0):
        self.rc = rc

    def wait_for_publish(self, timeout=None):
        pass


class FakeMqttClient:
    def __init__(self, connected=True):
        self.connected = connected
        self.will = None
        self.published = []
        self.calls = []

    def will_set(self, topic, payload, qos=0, retain=False):
        self.will = (topic, payload, qos, retain)

    def connect_async(self, host, port, keepalive=60):
        self.calls.append(("connect_async", host, port))

    def loop_start(self):
        self.calls.append("loop_start")

    def loop_stop(self):
        self.calls.append("loop_stop")

    def disconnect(self):
        self.calls.append("disconnect")

    def is_connected(self):
        return self.connected

    def publish(self, topic, payload, qos=0, retain=False):
        self.published.append((topic, payload, qos, retain))
        return FakeInfo(0 if self.connected else 4)  # 4: MQTT_ERR_NO_CONN, message queued

    def connect(self):
        """Pretend the broker accepted us, as paho does from its thread."""
        self.on_connect(self, None, None, FakeReasonCode(), None)

    def telemetry(self):
        return [json.loads(p) for t, p, _, _ in self.published if t == config.TOPIC_TELEMETRY]

    def status(self):
        return [(p, q, r) for t, p, q, r in self.published if t == config.TOPIC_STATUS]


def started_publisher(connected=True):
    client = FakeMqttClient(connected)
    publisher = acquisition.MqttPublisher(client, "pi.local", 1883)
    publisher.start()
    return client, publisher


def test_reading_is_published_as_json_telemetry_with_qos_1_not_retained():
    client, publisher = started_publisher()
    reading = acquisition.build_reading(GOOD, START)

    publisher.publish(reading)

    topic, payload, qos, retain = client.published[0]
    assert topic == config.TOPIC_TELEMETRY
    assert (qos, retain) == (1, False)
    assert json.loads(payload) == reading


def test_telemetry_matches_the_report_payload_and_missing_is_null(tmp_path):
    client, publisher = started_publisher()
    store = acquisition.CsvStore(tmp_path / "readings.csv")
    source = FakeSensors(soil_moisture_raw=OSError("unplugged"))

    acquisition.acquire_once(store, source, clock=lambda: START, publisher=publisher)

    message = client.telemetry()[0]
    assert set(message) == {"device_id", "timestamp", "sensors"}
    assert set(message["sensors"]) == set(acquisition.SENSOR_KEYS)
    assert message["timestamp"] == START
    assert message["sensors"]["soil_moisture_raw"] is None


def test_last_will_is_offline_retained_on_the_status_topic():
    client, _ = started_publisher()

    assert client.will == (config.TOPIC_STATUS, "offline", 1, True)
    assert client.calls[:2] == [("connect_async", "pi.local", 1883), "loop_start"]


def test_online_is_published_retained_on_every_connect():
    client, _ = started_publisher()

    client.connect()
    client.connect()  # after a reconnect the last will may have said offline

    assert client.status() == [("online", 1, True), ("online", 1, True)]


def test_a_refused_connection_publishes_nothing():
    client, _ = started_publisher()

    client.on_connect(client, None, None, FakeReasonCode(failure=True), None)

    assert client.published == []


def test_close_says_offline_and_disconnects():
    client, publisher = started_publisher()

    publisher.close()

    assert client.status() == [("offline", 1, True)]
    assert client.calls[-2:] == ["loop_stop", "disconnect"]


def test_close_without_a_broker_still_stops_the_network_thread():
    client, publisher = started_publisher(connected=False)

    publisher.close()

    assert client.status() == []
    assert client.calls[-2:] == ["loop_stop", "disconnect"]


def test_without_a_broker_the_reading_is_still_stored_and_queued(tmp_path, caplog):
    client, publisher = started_publisher(connected=False)
    path = tmp_path / "readings.csv"

    acquisition.acquire_once(acquisition.CsvStore(path), FakeSensors(), clock=lambda: START,
                             publisher=publisher)

    assert len(read_rows(path)) == 1
    assert len(client.telemetry()) == 1  # handed to paho, which resends it later
    assert "queued" in caplog.text


class BrokenPublisher:
    def publish(self, reading):
        raise RuntimeError("paho blew up")


def test_a_publish_error_does_not_lose_the_csv_row(tmp_path):
    path = tmp_path / "readings.csv"

    reading = acquisition.acquire_once(acquisition.CsvStore(path), FakeSensors(),
                                       clock=lambda: START, publisher=BrokenPublisher())

    assert reading["timestamp"] == START
    assert len(read_rows(path)) == 1


def test_loop_publishes_every_reading(tmp_path):
    client, publisher = started_publisher()
    fake_time = FakeTime()

    acquisition.run(acquisition.CsvStore(tmp_path / "readings.csv"), FakeSensors(), 300,
                    cycles=3, clock=fake_time.time, monotonic=fake_time.monotonic,
                    sleep=fake_time.sleep, publisher=publisher)

    assert [m["timestamp"] for m in client.telemetry()] == [START, START + 300, START + 600]


def test_command_line_publishes_and_says_offline_at_the_end(tmp_path, monkeypatch):
    monkeypatch.setattr(sensors, "GroveSensors", FakeSensors)
    client = FakeMqttClient()

    def fake_make_publisher(host, port):
        publisher = acquisition.MqttPublisher(client, host, port)
        publisher.start()
        return publisher

    monkeypatch.setattr(acquisition, "make_publisher", fake_make_publisher)

    acquisition.main(["--once", "--csv", str(tmp_path / "readings.csv"), "--host", "pi.local"])

    assert len(client.telemetry()) == 1
    assert client.status()[-1] == ("offline", 1, True)
    assert ("connect_async", "pi.local", config.MQTT_PORT) in client.calls


def test_no_mqtt_does_not_touch_the_broker(tmp_path, monkeypatch):
    monkeypatch.setattr(sensors, "GroveSensors", FakeSensors)

    def must_not_be_called(host, port):
        raise AssertionError("make_publisher called with --no-mqtt")

    monkeypatch.setattr(acquisition, "make_publisher", must_not_be_called)

    acquisition.main(["--once", "--no-mqtt", "--csv", str(tmp_path / "readings.csv")])

    assert len(read_rows(tmp_path / "readings.csv")) == 1


def test_without_paho_the_program_stops_and_suggests_no_mqtt(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sensors, "GroveSensors", FakeSensors)

    def missing(host, port):
        raise ModuleNotFoundError("No module named 'paho'")

    monkeypatch.setattr(acquisition, "make_publisher", missing)

    with pytest.raises(SystemExit) as exc:
        acquisition.main(["--once", "--csv", str(tmp_path / "readings.csv")])

    assert exc.value.code == 1
    assert "--no-mqtt" in capsys.readouterr().err
