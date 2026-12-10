"""T-43: full-chain test with labelled scenarios. Runs on a laptop, no Pi needed.

``FakePi`` wires the real PlantPulse code together the way the services do on
the Pi:

    sensors -> acquisition (CSV + telemetry) -> subscriber -> SQLite
            -> rule engine (+ forecast cache) -> state message (JSON)
            -> LCD service (fake screen) and web page (/api/status)

Only what a laptop does not have is replaced: the Grove sensors by
``FakeSensors``, the LCD by ``FakeScreen``, the MQTT broker by handing the
JSON payloads on directly, and the forecast download by ``FakeInternet``,
which a test can switch off.

Each test is one scenario of the T-43 protocol
(docs/validation/full-chain-test.md). The name starts with the scenario
number, so ``python -m pytest tests/test_full_chain.py -k S4`` runs one.
"""

import copy
import json
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("flask")

from plantpulse import acquisition, config, forecast, rule_engine, storage, subscriber  # noqa: E402
from plantpulse.lcd import EMPTY, FULL  # noqa: E402
from plantpulse.led_service import BAR_CELLS, LedService  # noqa: E402
from plantpulse.profile import load_profile  # noqa: E402
from web import web_server  # noqa: E402

MADRID = ZoneInfo("Europe/Madrid")
START = int(datetime(2027, 1, 11, 9, 0, tzinfo=MADRID).timestamp())  # a Monday, 09:00
STEP = 300  # one reading every 5 min, as on the Pi (independent of .env)
HOUR = 3600


def soil_mv(pct):
    """Raw soil reading in mV for a soil index in %, with the configured calibration."""
    return round(config.SOIL_DRY_MV + (config.SOIL_WET_MV - config.SOIL_DRY_MV) * pct / 100)


# --- stand-ins for the hardware, the broker and the Internet ----------------------


class FakeSensors:
    """The Grove sensors. Set a value to None to unplug that sensor."""

    def __init__(self):
        self.soil = soil_mv(60)
        self.light = 60.0
        self.temperature = 19.0
        self.humidity = 55.0

    @staticmethod
    def _answer(value, name):
        if value is None:
            raise OSError(f"{name} sensor does not answer")
        return value

    def soil_moisture_raw(self):
        return self._answer(self.soil, "soil")

    def light_pct(self):
        return self._answer(self.light, "light")

    def temperature_humidity(self):
        return self._answer(self.temperature, "DHT"), self._answer(self.humidity, "DHT")


class FakeScreen:
    """The Grove LCD: keeps the two rows the LED service wrote last."""

    def __init__(self):
        self.rows = ("", "")

    def show(self, line1, line2=""):
        self.rows = (line1, line2)

    @property
    def text(self):
        return self.rows[0]

    @property
    def cells(self):
        """Lit cells of the bar on the second row: 10 is fine, 0 needs help."""
        row = self.rows[1]
        return row.count(bytes([FULL])) if isinstance(row, bytes) else 0

    @property
    def bar_shown(self):
        """True while the bar is on the screen (False while a blinking bar is off)."""
        row = self.rows[1]
        return isinstance(row, bytes) and (bytes([FULL]) in row or bytes([EMPTY]) in row)


class FakeInternet:
    """Stands in for Euskalmet: some rain per hour, or no connection at all."""

    def __init__(self):
        self.up = True
        self.rain_per_hour = 0.0

    def fetch(self, now):
        if not self.up:
            raise OSError("no Internet")
        start = now - now % HOUR
        return [[start + i * HOUR, self.rain_per_hour] for i in range(24)]


class FakeBroker:
    """MQTT: the telemetry JSON goes straight to the subscriber, as Mosquitto would."""

    def __init__(self, writer):
        self.writer = writer

    def publish(self, reading):
        msg = SimpleNamespace(topic=config.TOPIC_TELEMETRY, payload=json.dumps(reading).encode())
        self.writer.on_message(None, None, msg)


class FakeListener:
    """The web server's state listener; holds the last state message."""

    message = None


class FakePi:
    """The whole PlantPulse chain with a clock the test moves forward."""

    def __init__(self, tmp_path, profile):
        self.profile = profile
        self.now = START
        self.sensors = FakeSensors()
        self.internet = FakeInternet()
        self.screen = FakeScreen()
        self.lcd = LedService(self.screen)

        self.csv = acquisition.CsvStore(tmp_path / "readings.csv")
        db_path = tmp_path / "plantpulse.db"
        storage.init_db(db_path)
        self.db = storage.connect(db_path)
        self.broker = FakeBroker(subscriber.ReadingWriter(self.db))
        self.cache = tmp_path / "forecast_cache.json"

        self.listener = FakeListener()
        app = web_server.create_app(
            db_path=db_path,
            state_listener=self.listener,
            forecast_cache=self.cache,
            profile=profile,
            clock=lambda: self.now,
        )
        self.web = app.test_client()

    def read(self, seconds=STEP):
        """One acquisition cycle: wait, read the sensors, CSV, telemetry -> SQLite."""
        self.now += seconds
        acquisition.acquire_once(
            self.csv, self.sensors, clock=lambda: self.now, publisher=self.broker
        )

    def decide(self):
        """One rules cycle: forecast (download or cache), rule engine, state -> LCD and web."""
        forecast_data = forecast.get_forecast(
            now=self.now,
            cache_path=self.cache,
            source="euskalmet",
            fetchers={"euskalmet": self.internet.fetch},
        )
        message = rule_engine.evaluate_latest(
            self.csv.path,
            self.profile,
            clock=lambda: self.now,
            stale_after_s=2 * STEP,
            forecast_data=forecast_data,
        )
        payload = json.dumps(message).encode()  # what MQTT carries on the state topic
        self.lcd.on_message(payload)
        self.listener.message = json.loads(payload)
        return message

    def cycle(self):
        """Read once, then decide: what the Pi does every 5 minutes."""
        self.read()
        return self.decide()

    def page(self):
        """What the web page shows (GET /api/status)."""
        return self.web.get("/api/status").get_json()

    def history(self, hours=24):
        """Stored readings (GET /api/history), as the chart and Grafana see them."""
        return self.web.get(f"/api/history?hours={hours}").get_json()["readings"]

    def close(self):
        self.db.close()


@pytest.fixture
def basil():
    return load_profile("basil")  # sheltered: rain_exposed is false


@pytest.fixture
def exposed(basil):
    profile = copy.deepcopy(basil)
    profile["rain_exposed"] = True
    return profile


@pytest.fixture
def pi(tmp_path, basil):
    fake = FakePi(tmp_path, basil)
    yield fake
    fake.close()


@pytest.fixture
def outdoor_pi(tmp_path, exposed):
    fake = FakePi(tmp_path, exposed)
    yield fake
    fake.close()


# --- S1 dry soil ------------------------------------------------------------------


def test_S1_dry_soil_gives_check_then_attention(pi):
    assert pi.cycle()["status_code"] == "OK"
    assert (pi.screen.text, pi.screen.cells) == ("All good", BAR_CELLS)

    pi.sensors.soil = soil_mv(35)
    assert pi.cycle()["status_code"] == "CHECK_DRY"  # within one reading cycle
    assert (pi.screen.text, pi.screen.cells) == ("Check the plant", 5)
    page = pi.page()
    assert page["state"] == "CHECK"
    assert "dry" in page["reason"]
    assert page["readings"]["soil_pct"] == pytest.approx(35, abs=1)

    pi.sensors.soil = soil_mv(10)
    assert pi.cycle()["status_code"] == "ATTENTION_DRY"
    assert (pi.screen.text, pi.screen.cells) == ("Plant needs help", 0)
    assert pi.page()["state"] == "ATTENTION"


# --- S2 watering ------------------------------------------------------------------


def test_S2_watering_brings_the_plant_back_to_normal(pi):
    pi.sensors.soil = soil_mv(10)
    pi.cycle()
    assert pi.screen.text == "Plant needs help"

    pi.sensors.soil = soil_mv(85)  # watered
    assert pi.cycle()["status_code"] == "OK"
    assert (pi.screen.text, pi.screen.cells) == ("All good", BAR_CELLS)
    assert pi.page()["state"] == "NORMAL"

    # both readings are stored, so the chart and Grafana show the jump
    soil = [r["soil_pct"] for r in pi.history()]
    assert soil[0] < 20
    assert soil[-1] > 80


# --- S3 rain forecast, plant under the roof ----------------------------------------


def test_S3_rain_does_not_delay_watering_under_the_roof(pi):
    pi.internet.rain_per_hour = 2.0
    pi.sensors.soil = soil_mv(35)

    assert pi.cycle()["status_code"] == "CHECK_DRY"  # rain cannot reach a sheltered plant
    assert pi.screen.text == "Check the plant"
    used = pi.page()["forecast"]
    assert used["status"] == "fresh"
    assert used["used"] is False
    assert "sheltered" in used["why"]


def test_S3b_the_same_rain_lets_an_outdoor_plant_wait(outdoor_pi):
    outdoor_pi.internet.rain_per_hour = 2.0
    outdoor_pi.sensors.soil = soil_mv(35)

    assert outdoor_pi.cycle()["status_code"] == "WAIT_RAIN"
    assert outdoor_pi.screen.text == "All good"
    assert outdoor_pi.page()["forecast"]["used"] is True

    outdoor_pi.sensors.soil = soil_mv(10)  # critically dry never waits for rain
    assert outdoor_pi.cycle()["status_code"] == "ATTENTION_DRY"


# --- S4 sensor fault ----------------------------------------------------------------


def test_S4_unplugged_sensor_blinks_and_is_named(pi):
    pi.cycle()
    pi.sensors.light = None  # light sensor unplugged

    message = pi.cycle()
    assert message["status_code"] == "FAULT_SENSOR"
    assert "light" in message["reason"]
    assert (pi.screen.text, pi.screen.cells) == ("Sensor problem", 0)  # empty bar
    assert pi.screen.bar_shown
    pi.lcd.blink()
    assert not pi.screen.bar_shown  # bar off ...
    pi.lcd.blink()
    assert pi.screen.bar_shown  # ... and on again
    page = pi.page()
    assert page["state"] == "FAULT"
    assert page["screen_blink"] is True
    assert [s["label"] for s in page["faulty_sensors"]] == ["Light sensor"]

    pi.sensors.light = 60.0  # plugged in again
    assert pi.cycle()["status_code"] == "OK"
    assert pi.screen.text == "All good"
    assert pi.page()["faulty_sensors"] == []


def test_S4b_impossible_value_is_a_fault_and_stored_as_missing(pi):
    pi.sensors.soil = 5000  # more than the 3.3 V ADC can measure

    message = pi.cycle()
    assert message["status_code"] == "FAULT_SENSOR"
    assert "soil" in message["reason"]
    assert pi.page()["readings"]["soil_moisture_raw"] is None  # NULL, never 5000


# --- S5 acquisition stops ---------------------------------------------------------


def test_S5_no_new_readings_is_a_fault(pi):
    pi.cycle()
    pi.now += 15 * 60  # acquisition stopped: no reading for 15 min

    assert pi.decide()["status_code"] == "FAULT_STALE"
    assert pi.screen.text == "Sensor problem"
    assert pi.page()["state"] == "FAULT"


# --- S6 Internet loss -----------------------------------------------------------------


def test_S6_internet_loss_keeps_the_local_chain_working(outdoor_pi):
    outdoor_pi.internet.rain_per_hour = 2.0
    outdoor_pi.sensors.soil = soil_mv(35)
    assert outdoor_pi.cycle()["status_code"] == "WAIT_RAIN"  # forecast downloaded and cached

    outdoor_pi.internet.up = False  # uplink of the school router cut
    message = outdoor_pi.cycle()
    assert message["status_code"] == "WAIT_RAIN"  # the cached forecast is still fresh
    assert message["forecast"]["status"] == "fresh"

    for _ in range(7 * 12):  # seven hours without Internet, a reading every 5 min
        message = outdoor_pi.cycle()

    assert message["forecast"]["status"] == "outdated"
    assert message["status_code"] == "CHECK_DRY"  # an outdated forecast never delays advice
    assert outdoor_pi.screen.text == "Check the plant"
    used = outdoor_pi.page()["forecast"]
    assert used["status"] == "outdated"
    assert used["used"] is False
    assert len(outdoor_pi.history(hours=8)) == 2 + 7 * 12  # every reading stored offline


def test_S6b_no_internet_from_the_start_uses_only_the_sensors(pi):
    pi.internet.up = False
    pi.sensors.soil = soil_mv(35)

    message = pi.cycle()
    assert message["status_code"] == "CHECK_DRY"
    assert message["forecast"]["status"] == "unavailable"
    assert "only the sensors" in pi.page()["forecast"]["why"]


# --- S7 little light over several afternoons (T-42) ---------------------------------------


def test_S7_three_dark_afternoons_give_a_light_check(pi):
    def one_day():
        """24 h of readings: Monday's afternoon is bright, later ones dark."""
        for _ in range(24 * HOUR // STEP):
            local = datetime.fromtimestamp(pi.now + STEP, MADRID)
            if 14 <= local.hour < 18:
                pi.sensors.light = 70.0 if local.weekday() == 0 else 5.0
            elif 8 <= local.hour < 20:
                pi.sensors.light = 60.0
            else:
                pi.sensors.light = 0.0  # night: dark, and ignored
            pi.read()

    for _ in range(3):  # Monday 09:00 -> Thursday 09:00
        one_day()
    assert pi.decide()["status_code"] == "OK"  # only Tuesday and Wednesday were dark

    one_day()  # -> Friday 09:00, Thursday afternoon dark as well
    message = pi.decide()
    assert message["status_code"] == "CHECK_LIGHT"
    assert (pi.screen.text, pi.screen.cells) == ("Check the plant", 5)
    page = pi.page()
    assert page["status_code"] == "CHECK_LIGHT"
    assert page["explanation"]  # the web page says why light matters