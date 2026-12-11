# Running PlantPulse

A step-by-step guide: set up the Raspberry Pi once, start everything at boot,
open every interface, check that the whole chain works, and run the demo.

## What runs where

Everything runs on the Raspberry Pi 5. The laptop only needs a browser on the
same network.

| Program | systemd service | What it does | Where to see it |
| --- | --- | --- | --- |
| Mosquitto | `mosquitto` | MQTT broker | port 1883 |
| `plantpulse/acquisition.py` | `plantpulse-acquisition` | Reads the 4 sensors every 5 min; writes `data/readings.csv`; publishes telemetry | MQTT `.../telemetry` |
| `plantpulse/subscriber.py` | `plantpulse-store` | Stores every reading in `data/plantpulse.db` (SQLite) | Web page, Grafana |
| `plantpulse/rule_engine.py --publish` | `plantpulse-rules` | Compares readings with the plant profile and the rain forecast; publishes the state | MQTT `.../state` |
| `plantpulse/led_service.py` | `plantpulse-screen` | Shows the state on the LCD | The 16x2 LCD |
| `web/web_server.py` | `plantpulse-web` | Web page and REST API | `http://<pi>:5000/` |
| Grafana | `grafana-server` | Teacher's dashboard | `http://<pi>:3000/` |

```
sensors -> acquisition -> MQTT telemetry -> store -> SQLite -> web page, Grafana
                \-> readings.csv -> rule engine (+ forecast) -> MQTT state -> LCD, web page
```

`<pi>` is the Pi's address: run `hostname -I` on the Pi (for example `192.168.1.140`).

## 1. First-time setup on the Pi

Do this once. Steps 1.1 to 1.4 may already be done from the labs.

### 1.1 Hardware and system

- Grove Base HAT on the Pi. Soil probe on **A0**, light sensor on **A2**, DHT on **D5**,
  LCD on an **I2C** port.
- Enable I2C: `sudo raspi-config` → *Interface Options* → *I2C* → *Yes*, then reboot.
- Check the devices: `i2cdetect -y 1` must show `08` (the ADC) and `3e` (the LCD).

### 1.2 Code and Python environment

```bash
git clone https://github.com/asiercorral/IoT-final-project.git
cd IoT-final-project
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Install the Grove libraries (`grove.py`, `seeed_dht`) in this `.venv` as in Lab 4.
Check: `python -m plantpulse.sensors` prints one reading of the four sensors.

From now on, every command runs **from the repository folder with the `.venv` active**
(`source .venv/bin/activate`).

### 1.3 Settings (`.env`)

```bash
cp .env.example .env
nano .env
```

Every line is optional. Set the ones that differ from the defaults:

- `PLANTPULSE_SOIL_DRY_MV`, `PLANTPULSE_SOIL_WET_MV`: soil calibration (T-12).
- `PLANTPULSE_PLANT`: plant profile, `basil` by default.
- Euskalmet forecast: `EUSKALMET_EMAIL` and the private key in `secrets/euskalmet_private.pem`.
  Without them, the forecast comes from Open-Meteo, which needs no key.

### 1.4 MQTT broker

```bash
sudo apt install -y mosquitto mosquitto-clients sqlite3
sudo cp config/mosquitto/plantpulse.conf /etc/mosquitto/conf.d/
sudo systemctl restart mosquitto
```

### 1.5 Grafana

```bash
bash scripts/setup_grafana.sh
```

Wait for `Grafana is ready`. Details: [config/grafana/README.md](config/grafana/README.md).

### 1.6 Start everything at boot

Stop any PlantPulse program you started by hand (Ctrl+C in its terminal), then:

```bash
bash scripts/install_services.sh
```

It installs the five PlantPulse services, enables Mosquitto and Grafana, starts
everything and lists the status of each service. From now on everything starts
by itself at every boot, with nobody logged in.

Readings taken before the store service existed are only in the CSV. Copy them
into the database once:

```bash
python scripts/fill_demo_db.py --from-csv data/readings.csv
```

## 2. Open everything

From a laptop on the same network:

| What | Address | Notes |
| --- | --- | --- |
| Web page | `http://<pi>:5000/` | State, reason, readings, forecast, 24 h / 7-day history |
| API: current state | `http://<pi>:5000/api/status` | JSON |
| API: history | `http://<pi>:5000/api/history?hours=24` | JSON; add `&format=csv` for a CSV file |
| Grafana | `http://<pi>:3000/` | First login `admin` / `admin`, then *Dashboards › PlantPulse* |
| LCD | on the Pi | Same state as the web page; legend: [docs/led-legend.pdf](docs/led-legend.pdf) |

To watch the MQTT messages live from the laptop (needs `mosquitto-clients`):

```bash
mosquitto_sub -h <pi> -t 'plantpulse/#' -v
```

Without `-h`, the same command works on the Pi itself.

## 3. Check that everything works

### 3.1 The automatic check

On the Pi:

```bash
python scripts/check_system.py
```

It checks every link of the chain and prints `OK`, `WARN` or `FAIL` with a hint:

- every service is running and enabled at boot;
- the broker answers, the acquisition says `online`, and the plant state is recent;
- the CSV and the database got a reading in the last ~10 minutes;
- the latest reading has a valid value for every sensor;
- the forecast is fresh (a `WARN` without Internet is expected: the advice then uses the sensors only);
- the web page and Grafana answer;
- the Pi itself: CPU temperature, load, memory and SD card space.

The same check runs by itself every 10 minutes (`plantpulse-health.timer`) and
adds one line per run to `data/health.log`:

```bash
tail -5 data/health.log                       # the latest runs
systemctl list-timers plantpulse-health.timer # when it runs next
```

All `OK` means the whole chain works. Then look at the LCD: it must show the
same state as the web page.

### 3.2 By hand

```bash
systemctl status 'plantpulse-*' --no-pager              # all five "active (running)"
journalctl -u plantpulse-acquisition -n 20 --no-pager   # "reading stored" every 5 min
journalctl -u plantpulse-rules -n 20 --no-pager         # the state and reason of each cycle
sqlite3 data/plantpulse.db "SELECT COUNT(*), datetime(MAX(timestamp), 'unixepoch', 'localtime') FROM readings"
```

### 3.3 The boot test (T-36)

1. `sudo reboot`.
2. Do **not** log in on the Pi.
3. Wait 2 to 3 minutes (Grafana is the slowest).
4. From the laptop, open `http://<pi>:5000/` and `http://<pi>:3000/`. The LCD shows the state.
5. Optionally, `ssh` into the Pi and run `python scripts/check_system.py`.

## 4. Everyday commands

| Task | Command |
| --- | --- |
| Status of everything | `systemctl status 'plantpulse-*' --no-pager` |
| Follow all logs live | `journalctl -u 'plantpulse-*' -f` |
| Health log (every 10 min) | `tail data/health.log` |
| Status of the Pi | `python -m plantpulse.pi_status` |
| Logs of one program | `journalctl -u plantpulse-rules -n 50 --no-pager` |
| Restart everything | `sudo systemctl restart plantpulse.target` |
| Stop everything | `sudo systemctl stop plantpulse.target` |
| Start everything | `sudo systemctl start plantpulse.target` |
| Restart one program | `sudo systemctl restart plantpulse-web` |
| After `git pull` | `sudo systemctl restart plantpulse.target`; if `systemd/` changed, `bash scripts/install_services.sh` |
| After editing `.env` | `sudo systemctl restart plantpulse.target` |
| Remove the services | `bash scripts/install_services.sh --remove` |

## 5. Demo recipes

**Faster readings.** Add `PLANTPULSE_READ_INTERVAL_S=10` to `.env` and run
`sudo systemctl restart plantpulse.target`: a reading every 10 s, the state
follows, and the web page refreshes every 10 s too.
Remove the line and restart again after the demo.

**Show each LCD screen.** The rule engine publishes the real state every
cycle, so stop it first:

```bash
sudo systemctl stop plantpulse-rules
python -m plantpulse.state NORMAL        # then CHECK, ATTENTION, FAULT
sudo systemctl start plantpulse-rules    # back to the real state
```

To cycle through the screens without MQTT: `sudo systemctl stop plantpulse-screen`,
then `python -m plantpulse.led_service --demo`, and Ctrl+C when done.

**Dry or wet soil.** Move the soil probe between the dry and the wet calibration
cups. With the 10 s interval, the LCD and the web page change within one cycle.
The `basil_demo` plant profile (`PLANTPULSE_PLANT=basil_demo` in `.env`) reaches
the "wet for hours" states after a few minutes instead of hours.

**Sensor fault (US-05).** Unplug a sensor. On the next cycle the LCD says
"Sensor problem" and its bar blinks (T-39), the web page names the sensor and
blinks the same bar, and Grafana shows "No valid reading". Plug it back in and
the state recovers on its own: the bar stops blinking.

**No Internet (US-06).** Disconnect the router from the Internet, but keep the
local network up so the laptop can still reach the Pi. Readings, LCD, web
page, database and Grafana keep working. The forecast card keeps using the
last downloaded forecast while it is less than 6 h old, then says it is
outdated and not used. To show that at once, age the cache as in scenario S6
of [docs/validation/full-chain-test.md](docs/validation/full-chain-test.md).

## 6. Troubleshooting

| Symptom | What to do |
| --- | --- |
| A service is not `active` | `journalctl -u <service> -n 30 --no-pager` shows the error |
| "Grove libraries not found" in a log | The service uses the wrong Python: activate the `.venv`, run `bash scripts/install_services.sh` again |
| Web page says "No plant state received yet" | `plantpulse-rules` is not running, or Mosquitto is down |
| Readings tiles say "No readings stored yet" | `plantpulse-store` is not running; check its log |
| LCD blank | `i2cdetect -y 1` must show `3e`; then `journalctl -u plantpulse-screen -n 20` |
| Sensor shows "No valid reading" | Check that sensor's cable and Grove port |
| Grafana does not open | Wait 2 minutes after boot; then see [config/grafana/README.md](config/grafana/README.md) |
| Times look wrong after a boot without Internet | The Pi had no network time yet; check `timedatectl` |

## 7. On a laptop, without the Pi

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest --ignore=tests/unit_test                # unit tests; tests/unit_test needs the hardware
python scripts/fill_demo_db.py --demo                    # 7 days of made-up readings
python web/web_server.py                                 # http://127.0.0.1:5000/
```

Do not copy the demo database to the Pi.
