"""Tests for plantpulse.subscriber. A fake MQTT client and a temporary database."""

import json
from contextlib import closing

import pytest

from plantpulse import config, storage, subscriber

START = 1_731_400_000

GOOD = {
    "temperature_c": 19.5,
    "humidity_pct": 78.0,
    "soil_moisture_raw": 420,
    "light_pct": 63.5,
}


def payload(**overrides):
    message = {"device_id": "plant-x", "timestamp": START, "sensors": dict(GOOD)}
    message.update(overrides)
    return json.dumps(message).encode()


class FakeMessage:
    def __init__(self, body, topic=config.TOPIC_TELEMETRY):
        self.payload = body
        self.topic = topic


class FakeReasonCode:
    def __init__(self, failure=False):
        self.is_failure = failure


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "plantpulse.db"
    storage.init_db(path)
    with closing(storage.connect(path)) as conn:
        yield conn


def rows(conn):
    return conn.execute("SELECT * FROM readings ORDER BY timestamp").fetchall()


# --- parse_reading ----------------------------------------------------------------


def test_a_valid_message_is_a_reading():
    assert subscriber.parse_reading(payload()) == {
        "device_id": "plant-x",
        "timestamp": START,
        "sensors": GOOD,
    }


def test_null_values_stay_none():
    reading = subscriber.parse_reading(payload(sensors={**GOOD, "light_pct": None}))

    assert reading["sensors"]["light_pct"] is None


@pytest.mark.parametrize(
    "name, bad",
    [
        ("temperature_c", 120.0),
        ("humidity_pct", -1),
        ("soil_moisture_raw", 9999),
        ("light_pct", "63.5"),
        ("light_pct", True),
    ],
)
def test_an_invalid_value_becomes_none_and_the_rest_is_kept(name, bad):
    reading = subscriber.parse_reading(payload(sensors={**GOOD, name: bad}))

    assert reading["sensors"][name] is None
    assert all(v == GOOD[k] for k, v in reading["sensors"].items() if k != name)


def test_a_missing_sensor_key_becomes_none():
    values = dict(GOOD)
    del values["humidity_pct"]

    assert subscriber.parse_reading(payload(sensors=values))["sensors"]["humidity_pct"] is None


def test_extra_keys_such_as_status_code_are_ignored():
    reading = subscriber.parse_reading(payload(status_code="CHECK_MOISTURE"))

    assert set(reading) == {"device_id", "timestamp", "sensors"}


def test_a_float_timestamp_is_stored_as_whole_seconds():
    assert subscriber.parse_reading(payload(timestamp=START + 0.7))["timestamp"] == START


@pytest.mark.parametrize(
    "body",
    [
        b"hello",  # not JSON
        b"\xff\xfe",  # not text
        b"[1, 2]",  # JSON, but not an object
        payload(timestamp=None),
        payload(timestamp="1731400000"),
        payload(timestamp=True),
        payload(timestamp=-5),
        payload(device_id=""),
        payload(device_id=None),
        payload(sensors=None),
        payload(sensors=[1, 2]),
    ],
)
def test_a_message_that_is_not_a_reading_is_rejected(body):
    assert subscriber.parse_reading(body) is None


# --- ReadingWriter ----------------------------------------------------------------


def test_a_message_becomes_a_row(db):
    subscriber.ReadingWriter(db).on_message(None, None, FakeMessage(payload()))

    assert rows(db) == [("plant-x", START, 19.5, 78.0, 420, 63.5)]


def test_a_message_delivered_twice_is_stored_once(db, caplog):
    caplog.set_level("INFO")
    writer = subscriber.ReadingWriter(db)

    writer.on_message(None, None, FakeMessage(payload()))
    writer.on_message(None, None, FakeMessage(payload()))

    assert len(rows(db)) == 1
    assert "already stored" in caplog.text


def test_a_bad_message_stores_nothing_and_warns(db, caplog):
    subscriber.ReadingWriter(db).on_message(None, None, FakeMessage(b"not json"))

    assert rows(db) == []
    assert "not a reading" in caplog.text


def test_a_database_error_is_logged_not_raised(tmp_path, caplog):
    path = tmp_path / "plantpulse.db"
    storage.init_db(path)
    conn = storage.connect(path)
    conn.close()  # every write now fails

    subscriber.ReadingWriter(conn).on_message(None, None, FakeMessage(payload()))

    assert "could not store" in caplog.text


# --- run ----------------------------------------------------------------------------


class FakeMqttClient:
    """Plays one session: connect, deliver ``messages``, then return."""

    def __init__(self, messages=(), refuse=False):
        self.messages = list(messages)
        self.refuse = refuse
        self.subscriptions = []
        self.calls = []

    def connect_async(self, host, port, keepalive=60):
        self.calls.append(("connect_async", host, port))

    def subscribe(self, topic, qos=0):
        self.subscriptions.append((topic, qos))

    def loop_forever(self, retry_first_connection=False):
        self.calls.append(("loop_forever", retry_first_connection))
        self.on_connect(self, None, None, FakeReasonCode(self.refuse), None)
        if not self.refuse:
            for body in self.messages:
                self.on_message(self, None, FakeMessage(body))

    def disconnect(self):
        self.calls.append("disconnect")


def test_run_subscribes_with_qos_1_and_stores_what_arrives(db):
    client = FakeMqttClient([payload(), payload(timestamp=START + 300)])

    subscriber.run(client, subscriber.ReadingWriter(db), "pi.local", 1883)

    assert client.subscriptions == [(config.TOPIC_TELEMETRY, 1)]
    assert [r[1] for r in rows(db)] == [START, START + 300]
    assert ("loop_forever", True) in client.calls  # keeps trying if the broker is not up yet
    assert client.calls[-1] == "disconnect"


def test_a_refused_connection_does_not_subscribe(db):
    client = FakeMqttClient(refuse=True)

    subscriber.run(client, subscriber.ReadingWriter(db), "pi.local", 1883)

    assert client.subscriptions == []


# --- command line ---------------------------------------------------------------------


def test_without_paho_the_program_stops_with_a_message(tmp_path, monkeypatch, capsys):
    def missing():
        raise ModuleNotFoundError("No module named 'paho'")

    monkeypatch.setattr(subscriber, "make_client", missing)

    with pytest.raises(SystemExit) as exc:
        subscriber.main(["--db", str(tmp_path / "plantpulse.db")])

    assert exc.value.code == 1
    assert "paho-mqtt not found" in capsys.readouterr().err


def test_command_line_creates_the_database_and_stores(tmp_path, monkeypatch):
    path = tmp_path / "data" / "plantpulse.db"
    client = FakeMqttClient([payload()])
    monkeypatch.setattr(subscriber, "make_client", lambda: client)

    subscriber.main(["--db", str(path), "--host", "pi.local"])

    assert storage.count_readings(path) == 1
    assert ("connect_async", "pi.local", config.MQTT_PORT) in client.calls
