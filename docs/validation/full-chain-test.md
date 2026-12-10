# Full-chain test with labelled scenarios (T-43)

Checks the whole chain, from the sensors to the LCD, the web page, SQLite and
Grafana, against the scenarios of the challenge report: dry soil, watering,
rain under the roof, sensor fault and Internet loss, plus the low-light rule
(T-42). Done when every scenario passes in both parts.

- **Part A** runs the real code on a laptop with fake sensors, screen,
  broker and Internet: `tests/test_full_chain.py`, one test per scenario.
- **Part B** is the same scenarios live on the Pi with the real hardware.

## Part A: automatic test (laptop)

```bash
python -m pytest tests/test_full_chain.py -v
python -m pytest tests/test_full_chain.py -v -k S4    # one scenario
```

## Part B: live test on the Pi

### Preparation

1. `git pull`, then `sudo systemctl restart plantpulse.target`.
2. `python scripts/check_system.py`: every line OK (WARN is fine for the forecast).
3. Demo timing: add `PLANTPULSE_READ_INTERVAL_S=10` to `.env`, then
   `sudo systemctl restart plantpulse.target`. A reading every 10 s.
4. Start with the probe in the wet calibration cup and every sensor plugged in.
   The LCD shows "All good".
5. On the laptop, open `http://<pi>:5000/` and Grafana `http://<pi>:3000/`.
6. Follow the rules log in a second terminal: `journalctl -u plantpulse-rules -f`.

For each scenario, note what you saw, Pass or Fail, and the file name of the
photo or screenshot (store them in `docs/validation/img/`).

### Scenarios

| # | Scenario | What to do | Expected |
| --- | --- | --- | --- |
| S1 | Dry soil | Move the probe from the wet cup into the dry cup. | Within one cycle: LCD "Check the plant" (half bar) or "Plant needs help" (empty bar); web page shows the same state and "Soil is ... dry"; soil drop visible in Grafana. |
| S2 | Watering | Put the probe back into the wet cup. | Within one cycle: LCD "All good" (full bar); web page NORMAL; Grafana and the web chart show the jump back up. |
| S3 | Rain under the roof | Look at the forecast card while the soil is dry (repeat S1 if needed). | The basil profile is sheltered: state stays Check/Attention; forecast card says the plant is sheltered and the forecast is not used. |
| S4 | Sensor fault | Unplug the DHT sensor from **D5**. Then plug it back in. | LCD "Sensor problem", empty bar **blinks**; web page names the temperature and humidity sensors and blinks the bar; Grafana shows no valid reading. After plugging in: back to the normal state, bar stops blinking. |
| S4b | Analogue sensor unplugged | Unplug the light sensor from **A2**. Then plug it back in. | Record what happens. An open analogue input can float and still give values inside the valid range, so this may **not** be detected. Note it as a known limit if so. |
| S5 | Acquisition stops | `sudo systemctl stop plantpulse-acquisition`, wait 30 s, then `sudo systemctl start plantpulse-acquisition`. | After 2 missed readings: LCD "Sensor problem" (blinking); web page: "No new sensor reading for ... min". After the start: normal state again. |
| S6 | Internet loss | Cut the Internet but keep the local network (see below). Then make the cached forecast 7 h old (see below). Restore the Internet at the end. | With the cut: LCD, web page, SQLite and Grafana keep working; new readings keep arriving. Forecast card first still uses the cached forecast (it is less than 6 h old), then, after aging it: "The forecast is 7 h old ... not used". After restoring: a fresh forecast within one hour or after `sudo systemctl restart plantpulse-rules`. |
| S7 | Little light (T-42) | `sudo systemctl stop plantpulse-rules`; `python scripts/make_low_light_demo.py`; `python -m plantpulse.rule_engine --once --no-forecast --publish --csv data/demo_low_light.csv`; then `sudo systemctl start plantpulse-rules`. | LCD "Check the plant" (half bar); web page: "little light for 3 afternoons in a row" with the explanation. With `--dark 2` instead: "All good". |

**Cutting the Internet (S6).** Best: unplug the router's Internet cable, or
switch off mobile data on the phone hotspot, so the Pi and the laptop stay on
the same network. If that is not possible, remove the Pi's default route
(the local network keeps working):

```bash
ip route | grep default                     # note the gateway, e.g. 192.168.1.1, and the device, e.g. wlan0
sudo ip route del default
ping -c 2 api.euskadi.eus                   # must fail
# ... test ...
sudo ip route add default via 192.168.1.1 dev wlan0
```

**Aging the cached forecast (S6).** With the Internet cut, a forecast
older than 6 h cannot be replaced, so the rules must ignore it:

```bash
python -c "import json, time; p = 'data/forecast_cache.json'; d = json.load(open(p)); d['fetched_at'] = int(time.time()) - 7 * 3600; json.dump(d, open(p, 'w'))"
```

The next cycle shows the forecast as outdated; nothing else changes.

### After the test

Remove `PLANTPULSE_READ_INTERVAL_S=10` from `.env`, run
`sudo systemctl restart plantpulse.target`, and check that the LCD shows the
real state again.