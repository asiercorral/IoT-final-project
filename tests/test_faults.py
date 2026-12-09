"""T-38: every fault case of US-05 gives the FAULT state, end to end.

Each test runs the real chain on a laptop: sensor read (fake hardware) ->
validation -> acquisition CSV -> rule engine -> state message -> screen. The
three cases of the Definition of done are a missing sensor, a physically
invalid value and telemetry older than two 5-minute cycles.
"""

import pytest

from plantpulse import acquisition, led_service, rule_engine, sensors
from plantpulse.profile import load_profile

NOW = 1_800_000_000

GOOD = {
    "temperature_c": 19.5,
    "humidity_pct": 60.0,
    "soil_moisture_raw": 1200,  # normally watered substrate (T-12)
    "light_pct": 63.5,
}


class FakeSensors:
    """Stands in for GroveSensors. A value that is an exception is raised."""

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


def state_after_reading(tmp_path, source, taken_at=NOW, now=NOW):
    """Take one reading with ``source`` into a fresh CSV, then let the rule engine judge it."""
    store = acquisition.CsvStore(tmp_path / "readings.csv")
    acquisition.acquire_once(store, source, clock=lambda: taken_at)
    return rule_engine.evaluate_latest(store.path, load_profile("basil"), clock=lambda: now)


def test_all_sensors_fine_is_not_a_fault(tmp_path):
    message = state_after_reading(tmp_path, FakeSensors())

    assert message["state"] != "FAULT"


# --- 1. missing sensor ----------------------------------------------------------


@pytest.mark.parametrize("key", ["soil_moisture_raw", "light_pct"])
def test_an_analog_sensor_that_does_not_answer_is_a_fault(tmp_path, key):
    message = state_after_reading(tmp_path, FakeSensors(**{key: OSError("ADC does not answer")}))

    assert message["state"] == "FAULT"
    assert message["status_code"] == "FAULT_SENSOR"
    assert rule_engine.SENSOR_NAMES[key] in message["reason"]


@pytest.mark.parametrize("soil_mv", [0, 30])
def test_an_unplugged_soil_probe_is_a_fault(tmp_path, soil_mv):
    # An analog port cannot say whether something is plugged in: an empty A0
    # port, or a probe pulled out of the pot, reads about 0 mV.
    message = state_after_reading(tmp_path, FakeSensors(soil_moisture_raw=soil_mv))

    assert message["state"] == "FAULT"
    assert message["status_code"] == "FAULT_SENSOR"
    assert "soil" in message["reason"]


def test_darkness_is_not_a_fault(tmp_path):
    # Known limit: an unplugged light sensor also reads about 0 %, like night.
    message = state_after_reading(tmp_path, FakeSensors(light_pct=0.0))

    assert message["state"] != "FAULT"


def test_an_unplugged_dht_is_a_fault_naming_both_readings(tmp_path):
    message = state_after_reading(tmp_path, FakeSensors(temperature_c=OSError("no frame")))

    assert message["state"] == "FAULT"
    assert message["status_code"] == "FAULT_SENSOR"
    assert "temperature" in message["reason"]
    assert "humidity" in message["reason"]


# --- 2. physically invalid value ------------------------------------------------------


@pytest.mark.parametrize(
    "key, impossible",
    [
        ("temperature_c", 120.0),
        ("temperature_c", -60.0),
        ("humidity_pct", 150.0),
        ("humidity_pct", -1.0),
        ("soil_moisture_raw", 5000),  # above the ADC's 3.3 V
        ("light_pct", 100.1),
        ("light_pct", float("nan")),
    ],
)
def test_a_physically_invalid_value_is_a_fault(tmp_path, key, impossible):
    message = state_after_reading(tmp_path, FakeSensors(**{key: impossible}))

    assert message["state"] == "FAULT"
    assert message["status_code"] == "FAULT_SENSOR"
    assert rule_engine.SENSOR_NAMES[key] in message["reason"]


def test_an_invalid_value_is_never_stored_as_a_number(tmp_path):
    store = acquisition.CsvStore(tmp_path / "readings.csv")

    reading = acquisition.acquire_once(store, FakeSensors(humidity_pct=150.0), clock=lambda: NOW)

    assert reading["sensors"]["humidity_pct"] is None


# --- 3. outdated telemetry -------------------------------------------------------------


def test_telemetry_older_than_two_cycles_is_a_fault(tmp_path):
    two_cycles = 2 * acquisition.config.READ_INTERVAL_S

    message = state_after_reading(tmp_path, FakeSensors(), taken_at=NOW - two_cycles - 1)

    assert message["state"] == "FAULT"
    assert message["status_code"] == "FAULT_STALE"


def test_telemetry_exactly_two_cycles_old_is_not_yet_a_fault(tmp_path):
    two_cycles = 2 * acquisition.config.READ_INTERVAL_S

    message = state_after_reading(tmp_path, FakeSensors(), taken_at=NOW - two_cycles)

    assert message["state"] != "FAULT"


def test_no_telemetry_at_all_is_a_fault(tmp_path):
    message = rule_engine.evaluate_latest(
        tmp_path / "readings.csv", load_profile("basil"), clock=lambda: NOW
    )

    assert message["state"] == "FAULT"
    assert message["status_code"] == "FAULT_STALE"


# --- the signal ---------------------------------------------------------------------------


def test_fault_wins_over_a_plant_problem(tmp_path):
    # Soil far too dry would be ATTENTION, but a broken sensor must be seen first.
    source = FakeSensors(soil_moisture_raw=120, temperature_c=OSError("no frame"))

    message = state_after_reading(tmp_path, source)

    assert message["state"] == "FAULT"


def test_the_fault_state_makes_the_screen_blink():
    assert "FAULT" in led_service.BLINKING


def test_validation_ranges_cover_every_telemetry_reading():
    assert set(sensors.VALID_RANGES) == set(rule_engine.SENSOR_KEYS)
