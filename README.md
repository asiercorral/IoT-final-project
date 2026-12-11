# PlantPulse · challenge-scope MVP

One plant and one Raspberry Pi 5: soil moisture, light, air temperature and humidity; local MQTT, SQLite storage, a rule engine, a 16x2 LCD state screen for pupils, a Flask REST API and web page, and Grafana for the teacher. The rain forecast is the only part that needs Internet.

**Run it:** step-by-step setup and checks in [run.md](run.md). **How it works:** [Architecture](#architecture).

## Scope and backlog
The baseline is **7 user stories and 48 tasks** from Backlog (challenge scope). Tasks link to their story with `Part of #N`; Setup tasks are project work. Closed legacy issues are excluded from the active backlog.

- [US-01 LED signal tells pupils when to check the plant](https://github.com/asiercorral/IoT-final-project/issues/3) · Must
- [US-02 Short explanation of each recommendation](https://github.com/asiercorral/IoT-final-project/issues/8) · Must
- [US-03 Teacher views sensor history](https://github.com/asiercorral/IoT-final-project/issues/4) · Must
- [US-04 Recommendations consider rain and rain exposure](https://github.com/asiercorral/IoT-final-project/issues/9) · Must
- [US-05 Distinct fault signal](https://github.com/asiercorral/IoT-final-project/issues/11) · Must
- [US-06 Monitoring continues without Internet](https://github.com/asiercorral/IoT-final-project/issues/31) · Must
- [US-07 Warning about low light over several afternoons](https://github.com/asiercorral/IoT-final-project/issues/32) · Should

## Sprint plan
| Sprint | Working dates | Goal | Review / deadline |
|---|---|---|---|
| Sprint 1 | 5–16 Nov 2026 | Sensing, calibration, local readings, basic status, forecast spike | Review 1: 17 Nov, 5 min |
| Sprint 2 | 17 Nov–2 Dec 2026 | MQTT, storage, rules, LED, Flask API, web, Grafana, forecast | Review 2: 3 Dec, 5 min |
| Sprint 3 | 3–11 Dec 2026 | Faults, Internet loss, validation, protection, power, docs, release | v1.0 and ALUD: 11 Dec |

Sprints transition on review dates. Rehearse on 16 Nov and 2 Dec. Integrate on 30 Nov. Freeze features on 9 Dec. Final demo: week of 14 Dec, 15 min, every member presents.

## Working agreement
- Status: To do → In progress → Review → Done. Backlog holds only untriaged items.
- Priority: Must, except US-07, T-13 and T-42 which are Should.
- Exactly one assignee per issue; task ownership can be rebalanced by the team.
- Branch per issue; pull request with `Closes #N`; one reviewer before merge.
- All four members commit weekly from their own accounts. Pair work uses `Co-authored-by:`.
- A story is Done only when all its tasks are Done and its acceptance criteria are shown on the Pi.
- Keep secrets in ignored `.env`; commit only placeholder values in `.env.example`.

## Initial ownership
| Area | Assignee |
|---|---|
| Sensing and LED | @asiercorral |
| Messaging and storage | @Ibonerdoiza2004 |
| Rules and weather | @eliaszlr |
| Web and docs | @ayaaitkassi0-01 |

Product Owner and Scrum Master remain a team decision tracked in T-02. The decisions taken since are listed in [Decisions and validation](#decisions-and-validation).

## Behaviour to preserve
Normal = full bar; Check = half bar; Attention = empty bar; Fault = blinking empty bar (the bar reads like a battery: full is good, empty is bad). Read every 5 min. Missing or invalid sensors, or telemetry older than 10 min, produce Fault. Forecasts older than 6 h are outdated. Rain can delay advice only if the plant is exposed and soil is not critically dry. Soil wet for 24 h gives Check, soaking wet for 48 h gives Attention. Air colder or hotter than the plant profile allows for 30 min gives Check, very cold air gives Attention. Humidity is context. Persistent low light means three afternoons; night is ignored.

## Out of scope
Pump or automatic watering, phone alerts, weekly report endpoint, care button, PIR or voice calls, BLE, visits tracking, city map/dashboard, LoRaWAN, solar/battery nodes, multiple gardens, growth tracking, UV sensing and cloud analytics.

## Sources
- [Backlog (challenge scope)](https://drive.google.com/file/d/132IHZQTUt1mHTtIUlpEJLhnseDWigi8o/view)
- [Project plan](https://drive.google.com/file/d/1OE76R1GGBCSVXh0cgwe8XrwoHGQM-PIs/view)

## Architecture

Everything runs on the Raspberry Pi 5 and keeps working without Internet; only the rain forecast needs it.

```mermaid
flowchart TD
  Sensors[Soil A0, light A2, DHT11 D5] --> Acquisition[acquisition.py]
  Acquisition --> CSV[data/readings.csv]
  Acquisition -- telemetry --> Broker[Local Mosquitto]
  Broker -- telemetry --> Subscriber[subscriber.py]
  Subscriber --> Database[SQLite data/plantpulse.db]
  CSV --> Rules[rule_engine.py]
  Profile[Plant profile config/plants] --> Rules
  Forecast[forecast.py: Euskalmet, Open-Meteo, local cache] --> Rules
  Rules -- state --> Broker
  Broker -- state --> Screen[led_service.py and 16x2 LCD]
  Broker -- state --> Web[Flask web_server.py]
  Database --> Web
  Database --> Grafana[Local Grafana]
  Web --> Browser[Local web page and REST API]
```

| Program | Service (T-36) | Job |
|---|---|---|
| `plantpulse/acquisition.py` | `plantpulse-acquisition` | Reads the four sensors every 5 min, appends to `data/readings.csv`, publishes telemetry |
| `plantpulse/subscriber.py` | `plantpulse-store` | Stores every telemetry message in SQLite |
| `plantpulse/rule_engine.py --publish` | `plantpulse-rules` | Compares the readings with the plant profile and the forecast, publishes the state |
| `plantpulse/led_service.py` | `plantpulse-screen` | Shows the state on the LCD |
| `web/web_server.py` | `plantpulse-web` | Web page and REST API on port 5000 |
| Grafana | `grafana-server` | Teacher's dashboard on port 3000 |

**To install, start and check everything on the Pi, follow [run.md](run.md).**

## Interfaces

| Interface | Purpose |
|---|---|
| `plantpulse/school01/plant01/telemetry` | Non-retained timestamped sensor JSON |
| `plantpulse/school01/plant01/state` | Retained state, status code, reason and forecast used |
| `plantpulse/school01/plant01/status` | Retained online/offline state, with MQTT last will |
| `GET /api/status` | Current state, reason, readings, forecast and age, and the Raspberry Pi's CPU temperature, load, memory and disk |
| `GET /api/history?hours=24` | Timestamped history for the requested period (1–744 h) with average, median, range and trend of each reading; `&format=csv` downloads it |
| `GET /` | Local readings, history and care explanation |

The REST API is described in [docs/openapi.yaml](docs/openapi.yaml) and [web/README.md](web/README.md).

Telemetry, one message per reading:

```json
{
  "device_id": "plantpulse-school01-plant01",
  "timestamp": 1764000000,
  "sensors": {
    "temperature_c": 19.5,
    "humidity_pct": 78.0,
    "soil_moisture_raw": 1432,
    "light_pct": 63.5
  }
}
```

Unavailable readings are JSON `null`, never 0. `soil_moisture_raw` is millivolts from the ADC; the calibrated soil index `soil_pct` (0 % dry, 100 % waterlogged) is computed from it with the T-12 references (`PLANTPULSE_SOIL_DRY_MV`, `PLANTPULSE_SOIL_WET_MV`). Light is a relative percentage, not lux.

State, retained:

```json
{
  "device_id": "plantpulse-school01-plant01",
  "timestamp": 1764000060,
  "state": "CHECK",
  "status_code": "CHECK_DRY",
  "reason": "Soil is getting dry (38 %). Feel the soil and water if it is dry below the surface.",
  "forecast": {"status": "fresh", "source": "euskalmet", "rain_mm": 0.0, "window_h": 6},
  "soil_pct": 38.0,
  "findings": [{"sensor": "soil", "level": "CHECK", "code": "CHECK_DRY", "reason": "..."}]
}
```

`state` is one of `NORMAL`, `CHECK`, `ATTENTION`, `FAULT`. `findings` lists every rule that applies; `reason` is the most severe one.

## MQTT broker (T-19)

Mosquitto runs on the Pi and every program connects to it. Programs on the Pi use `localhost:1883`; a laptop sets `PLANTPULSE_MQTT_HOST` to the Pi's address. Topic names live in `plantpulse/config.py`; they follow `plantpulse/<site>/<plant>/<kind>`, all lowercase.

| Topic | Published by | Read by | Retained | QoS | Payload |
|---|---|---|---|---|---|
| `plantpulse/school01/plant01/telemetry` | `acquisition.py`, every 5 min (T-20) | storage subscriber (T-22) | no | 1 | One reading, as in the example above |
| `plantpulse/school01/plant01/state` | `rule_engine.py --publish` (by hand: `state.py`, `status.py --publish`) | `led_service.py`, web page | yes | 1 | State, status code, reason and forecast (`plantpulse/state.py`) |
| `plantpulse/school01/plant01/status` | `acquisition.py`: `online` on connect, `offline` as its last will (T-20) | `scripts/check_system.py` | yes | 1 | `online` or `offline` |

Telemetry is not retained: every reading is a new message and the storage subscriber keeps it. State and status are retained, so a program that starts later gets the current value at once.

The payloads are the ones in [Interfaces](#interfaces): the acquisition program only reads sensors, and the state with its status code travels on the state topic.

The acquisition loop (T-15, T-20) appends every reading to `data/readings.csv` and publishes it. It runs as a service; by hand, with `plantpulse-acquisition` stopped:

```bash
python -m plantpulse.acquisition                  # every 5 min, CSV + MQTT, until stopped
python -m plantpulse.acquisition --interval 10    # short interval for a demo
python -m plantpulse.acquisition --once           # one reading, then exit
python -m plantpulse.acquisition --no-mqtt        # CSV only, no broker needed
```

If the broker is down, readings still go to the CSV; the program reconnects by itself and sends the queued readings when the broker is back.

Install on the Pi (once):

```bash
sudo apt install -y mosquitto mosquitto-clients
sudo cp config/mosquitto/plantpulse.conf /etc/mosquitto/conf.d/
sudo systemctl restart mosquitto
systemctl is-enabled mosquitto      # "enabled": it starts at boot
hostname -I                         # the Pi's address, for the laptop
```

Check from a laptop on the same network, with the Mosquitto clients installed:

```bash
mosquitto_sub -h <pi-address> -t "plantpulse/#" -v     # on the laptop: leave it running
mosquitto_pub -t plantpulse/test -m "hello from the Pi" # on the Pi
```

The laptop prints `plantpulse/test hello from the Pi`. `python -m plantpulse.state NORMAL` on the Pi shows a real state message the same way.

`config/mosquitto/plantpulse.conf` allows clients without a password, so anyone on the same network can read the readings and publish a fake state. This is accepted for the classroom demo; if the Pi joins a shared network, add a password file and client credentials.

## Storage (T-21)

The sensor history is kept in **SQLite**, one file on the Pi: `data/plantpulse.db` ([decision 002](docs/decisions/002-database.md)). The table `readings` has a row per reading and a column per sensor, with the telemetry names: `device_id`, `timestamp` (Unix seconds), `temperature_c`, `humidity_pct`, `soil_moisture_raw`, `light_pct`. A missing value is `NULL`. The MQTT subscriber (T-22) writes it; the web API (T-28) and Grafana (T-31) only read it.

Create it on the Pi (once; repeating it keeps the rows):

```bash
sudo apt install -y sqlite3                         # command-line tool to look inside
python -m plantpulse.storage                        # creates data/plantpulse.db
sqlite3 data/plantpulse.db ".schema readings"       # shows the table
```

### Storing every reading (T-22)

`plantpulse/subscriber.py` follows the telemetry topic and writes each reading to the database; it creates the table itself if needed. It runs as the `plantpulse-store` service; by hand:

```bash
python -m plantpulse.subscriber                                              # until stopped
sqlite3 data/plantpulse.db "SELECT * FROM readings ORDER BY timestamp DESC LIMIT 5"   # newest rows
```

- **Nothing lost on a short stop:** it subscribes with QoS 1 and a persistent session, so Mosquitto keeps the readings that arrive while it is down and delivers them when it starts again.
- **Clean data:** a message that is not JSON or has no timestamp is skipped with a warning; a sensor value out of its valid range is stored as `NULL`; a reading delivered twice is stored once.
- **Older readings** taken before the subscriber ran are only in the CSV. Import them once with `python scripts/fill_demo_db.py --from-csv data/readings.csv`.

## Rules and forecast (US-02, US-04, US-07)

`plantpulse/rule_engine.py` reads the newest readings from `data/readings.csv` after every cycle, applies the rules of [Behaviour to preserve](#behaviour-to-preserve) and publishes the most severe result with a short reason for pupils (US-02). Every threshold comes from the plant profile `config/plants/<name>.json`, chosen with `PLANTPULSE_PLANT` in `.env` (default `basil`); the format is in [docs/plant-profile.md](docs/plant-profile.md).

- **Rain (US-04, T-33, T-34).** `plantpulse/forecast.py` downloads the hourly forecast for Bilbao once an hour from Euskalmet, or from Open-Meteo when Euskalmet fails ([decision 001](docs/decisions/001-forecast-source.md)), and keeps it in `data/forecast_cache.json`. Rain only delays "soil getting dry" when the profile says the plant is exposed (`rain_exposed`), at least `rain.min_mm` is expected in the next `rain.window_h` hours, and the soil is not critically dry. The demo basil is sheltered, so the forecast is shown but not used.
- **No Internet (US-06).** A forecast older than 6 h is outdated and never used; everything else is local, so the readings, the state, the LCD, the web page and Grafana keep working. The web page says when the forecast is outdated.
- **Little light (US-07, T-42).** Check after three afternoons in a row (14:00–18:00 in the profile) with little light; darkness at night is ignored. `python scripts/make_low_light_demo.py` builds test data for the demo.

## State screen (US-01)

The signal for pupils is a Grove 16x2 LCD (White on Blue) on an **I2C port** of the Base HAT (address 0x3E); the backlog calls it the LED bar. `plantpulse/led_service.py` follows the state topic and rewrites the screen as soon as a new state arrives: a message on the first row and a 10-cell bar on the second. The bar reads like a battery, full when the plant is fine and empty when it needs help.

| State | First row | Bar |
|---|---|---|
| NORMAL | All good | 10 cells (full) |
| CHECK | Check the plant | 5 cells (half) |
| ATTENTION | Plant needs help | 0 cells (empty) |
| FAULT | Sensor problem | empty, **blinking** half a second on, half a second off (T-39) |

FAULT is the only screen that moves. An unreadable message or no state shows "No plant state", never "All good". The printed legend beside the plant is [docs/led-legend.pdf](docs/led-legend.pdf), drawn by `scripts/make_led_legend.py`; the web page shows the same bar.

To try the screen by hand, stop the service first (`sudo systemctl stop plantpulse-screen`, start it again afterwards):

```bash
python -m plantpulse.lcd                    # check the screen
python -m plantpulse.led_service --demo     # the four screens (FAULT blinks), no MQTT
python -m plantpulse.state ATTENTION        # publish a state by hand (stop plantpulse-rules first)
```

## Faults (US-05, T-38)

Missing data must never look like a healthy plant. Each case below gives the **FAULT** state: the screen shows "Sensor problem" with the empty bar blinking, and the web page names the problem. FAULT wins over every plant state.

| Case | Where it is caught | Status code | Reason shown |
|---|---|---|---|
| A sensor does not answer (DHT11 unplugged, no valid frame; ADC not answering on I2C) | `sensors.py` gives `null` instead of a value | `FAULT_SENSOR` | "No valid reading from the *temperature, humidity* sensor. Tell the teacher." |
| Soil probe unplugged or out of the soil (reads under 50 mV) | `sensors.validate()`: the driest substrate in the T-12 calibration read 107 mV, an empty port about 0 mV, so anything under `PLANTPULSE_SOIL_MIN_MV` (default 50) is `null` | `FAULT_SENSOR` | Names the soil sensor |
| A physically invalid value (temperature outside −40…80 °C, humidity outside 0…100 %, soil above 3300 mV, light outside 0…100 %, not a number) | `sensors.validate()` turns it into `null`; the MQTT subscriber checks again before storing | `FAULT_SENSOR` | Names the sensor, as above |
| Telemetry older than two 5-minute cycles (10 min), or no readings at all | `rule_engine.py` compares the newest reading's timestamp with the clock | `FAULT_STALE` | "No new sensor reading for *N* min. Tell the teacher." |

**Known limit: an unplugged light sensor.** An analog port cannot tell whether something is plugged in. An empty A2 port reads about 0 %, and so does the light sensor at night (0.6 % beside the plant, T-13). Darkness is a real measurement, so the light reading has no floor and an unplugged light sensor is not reported.

A `null` is never replaced by 0 or by the previous value, so the fault cannot be hidden on its way through the CSV, MQTT and the database. `tests/test_faults.py` runs each case through the whole chain (sensor → CSV → rule engine → state) on a laptop.

## Web page (US-03, T-27–T-30, T-35)

`web/web_server.py` serves the local page at `http://<pi-address>:5000/`: the plant state with its reason and explanation, the latest reading of each sensor, the forecast used and why, the 24 h or 7-day history of the four readings with a CSV download, a summary of the period, and the status of the Raspberry Pi. It reads the state from MQTT and the readings from SQLite, read-only, and needs no Internet. It refreshes with every new reading. Details: [web/README.md](web/README.md).

- **Summary of the period (simple analytics).** For each reading: average, median, lowest and highest value, and the trend: the change of the least-squares line through the period, shown as rising, falling or steady (a change under 5 % for soil and humidity, 10 % for light, 1 °C for temperature is steady). One noisy reading barely moves the line, unlike "last minus first". Computed in `web/data.py`, `summarise()`.
- **Raspberry Pi.** CPU temperature (warm from 70 °C, hot from 80 °C, when the Pi 5 starts to slow down), load as a percentage of the four cores, memory, SD card space and time since boot, read from the Linux kernel files by `plantpulse/pi_status.py` (`python -m plantpulse.pi_status` prints them).

## Grafana (T-31)

The teacher's dashboard, **PlantPulse – plant readings**, shows the current value and the history of the four readings from `data/plantpulse.db`, read-only. Install it on the Pi with `bash scripts/setup_grafana.sh` and open `http://<pi-address>:3000/`. Details, panels and troubleshooting: [config/grafana/README.md](config/grafana/README.md).

## Start at boot (T-36)

Every program runs as a systemd service, so the Pi works after a reboot with nobody logged in: `plantpulse-acquisition`, `plantpulse-store`, `plantpulse-rules`, `plantpulse-screen` and `plantpulse-web`, grouped by `plantpulse.target`, plus Mosquitto and Grafana. The unit templates are in `systemd/`; install them with `bash scripts/install_services.sh` and check the whole chain with `python scripts/check_system.py`. Step-by-step setup, every address and the demo recipes: **[run.md](run.md)**.

**Monitoring and logs.** `plantpulse-health.timer` runs `scripts/check_system.py` 5 min after boot and then every 10 min. It checks every service, the broker, the data, the forecast, the web page, Grafana and the Pi itself (CPU temperature, load, memory, SD card), and appends one line per run to `data/health.log`, for example `2026-12-10 12:00:00 OK=17 WARN=1 FAIL=0 cpu=52.3C load=0.4 | WARN forecast: outdated`. A failed check leaves `plantpulse-health.service` failed, so `systemctl --failed` shows it. Every program logs through systemd: `journalctl -u 'plantpulse-*'`.

## Power consumption (T-45)

The complete system (Pi 5, Grove HAT, sensors, LCD and every program) is measured with a USB-C power meter and compared with the 2.5–5 W estimate. `python scripts/measure_power.py --label full-system` logs the Pi's own power chip (PMIC) during the same time as a cross-check. Method, scenarios and results: [docs/power.md](docs/power.md).

## Tests

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest
```

They run on a laptop without the hardware: fake sensors, a fake LCD and a fake broker stand in for the Pi. `tests/test_full_chain.py` runs the labelled scenarios of T-43 (dry soil, watering, rain, sensor fault, Internet loss, little light) through the whole chain. `tests/unit_test/` talks to the Grove modules, so it only runs on the Pi and is skipped elsewhere.

## Repository layout

| Folder | Contents |
|---|---|
| `plantpulse/` | The programs on the Pi: sensors, acquisition, subscriber, storage, rule engine, forecast, state, LCD; settings in `config.py` (overridden by `.env`) |
| `web/` | Flask server, page and API |
| `config/` | Plant profiles, Mosquitto and Grafana configuration |
| `systemd/` | Service templates (T-36) |
| `scripts/` | Install, check, demo and measurement scripts |
| `docs/` | Decisions, calibration data, plant, legend card, OpenAPI, validation protocol, power |
| `tests/` | Automatic tests |
| `data/` | Created on the Pi, not committed: readings CSV, SQLite database, forecast cache |

Settings: copy `.env.example` to `.env`; every line is optional. Secrets (the Euskalmet e-mail and private key) stay in `.env` and `secrets/`, both ignored by git.

## Decisions and validation

- Product Owner and Scrum Master: T-02 (#56).
- Hardware: Raspberry Pi 5 with Grove Base HAT; soil probe on A0, light sensor on A2, DHT11 on D5, 16x2 LCD on I2C (T-05, #7).
- Demo plant: sweet basil in universal potting soil, sheltered from rain, [docs/plant.md](docs/plant.md) (T-06, #33).
- Soil calibration: dry 118 mV, wet 1989 mV, samples in [docs/calibration/](docs/calibration/) (T-12).
- Forecast: Euskalmet, with Open-Meteo as fallback, [decision 001](docs/decisions/001-forecast-source.md) (T-17, #34).
- Database: SQLite, [decision 002](docs/decisions/002-database.md) (T-21, #50).
- Full-chain validation: T-43 (#38), protocol in [docs/validation/full-chain-test.md](docs/validation/full-chain-test.md).
- Rebuild instructions: [run.md](run.md) (T-47, #64).

An issue is closed only when its behaviour has been shown on the Pi. The labelled scenarios run automatically in `tests/test_full_chain.py`; the live checks on the Pi follow the protocol in [docs/validation/full-chain-test.md](docs/validation/full-chain-test.md).
