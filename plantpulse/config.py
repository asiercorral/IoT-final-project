"""Shared settings for every PlantPulse program.

Values come from environment variables or from a local ``.env`` file at the
repository root. The defaults match the project plan, so a standard install
needs no configuration. Import from here instead of repeating a topic name,
a pin number or a path in each program.
"""

import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent


def _load_env_file(path):
    """Copy KEY=VALUE lines from ``path`` into the environment.

    Variables that are already set win, so systemd or the shell can override
    the file.
    """
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def _env_int(name, default):
    """Read an integer setting; accepts decimal or 0x-prefixed values."""
    return int(os.environ.get(name, str(default)), 0)


_load_env_file(ROOT_DIR / ".env")

# Identity
DEVICE_ID = os.environ.get("PLANTPULSE_DEVICE_ID", "plantpulse-school01-plant01")

# MQTT: the broker runs on the Pi itself
MQTT_HOST = os.environ.get("PLANTPULSE_MQTT_HOST", "localhost")
MQTT_PORT = _env_int("PLANTPULSE_MQTT_PORT", 1883)
TOPIC_BASE = "plantpulse/school01/plant01"
TOPIC_TELEMETRY = TOPIC_BASE + "/telemetry"  # one reading, not retained
TOPIC_STATE = TOPIC_BASE + "/state"          # state and reason, retained
TOPIC_STATUS = TOPIC_BASE + "/status"        # online / offline, retained

# Acquisition
READ_INTERVAL_S = _env_int("PLANTPULSE_READ_INTERVAL_S", 300)
# A relative path is taken from the repository root, not the current directory.
DATA_DIR = ROOT_DIR / os.environ.get("PLANTPULSE_DATA_DIR", "data")
READINGS_CSV = DATA_DIR / "readings.csv"

# Storage (T-21, decision 002): the sensor history, one SQLite file
DB_PATH = DATA_DIR / "plantpulse.db"

# Grove ports on the Base HAT (confirm against the wiring, T-05)
ADC_I2C_ADDRESS = _env_int("PLANTPULSE_ADC_I2C_ADDRESS", 0x08)
SOIL_ADC_CHANNEL = _env_int("PLANTPULSE_SOIL_ADC_CHANNEL", 0)    # port A0
LIGHT_ADC_CHANNEL = _env_int("PLANTPULSE_LIGHT_ADC_CHANNEL", 2)  # port A2
DHT_TYPE = os.environ.get("PLANTPULSE_DHT_TYPE", "11")  # "11" digital, "20" I2C
DHT_PIN = _env_int("PLANTPULSE_DHT_PIN", 5)             # port D5, DHT11 only

# State screen: Grove 16x2 LCD (White on Blue), on any I2C port
LCD_I2C_ADDRESS = _env_int("PLANTPULSE_LCD_I2C_ADDRESS", 0x3E)

# T-12 calibration, 2026-11-15, median mV (docs/calibration/): 0 % = dry
# substrate (118), 100 % = waterlogged substrate (1989).
# Normally watered substrate reads about 1197 mV, i.e. 58 %.
SOIL_DRY_MV = _env_int("PLANTPULSE_SOIL_DRY_MV", 118)
# T-38: below this the soil probe is unplugged or out of the soil, so the
# reading counts as missing (FAULT). The driest substrate in the T-12
# calibration never read under 107 mV; an empty A0 port or a probe in the
# air reads about 0 mV.
SOIL_MIN_MV = _env_int("PLANTPULSE_SOIL_MIN_MV", 50)
SOIL_WET_MV = _env_int("PLANTPULSE_SOIL_WET_MV", 1989)

# Plant profile (T-23): config/plants/<name>.json
PLANTS_DIR = ROOT_DIR / "config" / "plants"
PLANT_PROFILE = os.environ.get("PLANTPULSE_PLANT", "basil")


# Weather forecast (T-32, decision 001): Euskalmet first, Open-Meteo as fallback
FORECAST_SOURCE = os.environ.get("FORECAST_SOURCE", "euskalmet")  # or "open-meteo"
EUSKALMET_PRIVATE_KEY = ROOT_DIR / os.environ.get(
    "EUSKALMET_PRIVATE_KEY", "secrets/euskalmet_private.pem"
)
EUSKALMET_EMAIL = os.environ.get("EUSKALMET_EMAIL", "")
LATITUDE, LONGITUDE = 43.26, -2.93  # Bilbao, for Open-Meteo
FORECAST_CACHE = DATA_DIR / "forecast_cache.json"
# Download a new forecast at most this often; in between the cache is used.
FORECAST_REFRESH_S = _env_int("PLANTPULSE_FORECAST_REFRESH_S", 3600)
# A forecast older than this is outdated and never delays advice (T-34).
FORECAST_MAX_AGE_S = 6 * 3600