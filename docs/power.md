# Power consumption of the complete system (T-45)

**Goal.** Measure how many watts the complete PlantPulse system draws and
compare it with the estimate in the backlog: **2.5–5 W**.

"Complete system" means what stays beside the plant: Raspberry Pi 5, Grove
Base HAT, soil probe, light sensor, DHT11 and the 16x2 LCD, with every
PlantPulse program, Mosquitto and Grafana running, as after a normal boot
(T-36). The charger and the laptop are not part of it.

## Equipment

- **USB-C power meter** between the official 27 W charger and the Pi. This is
  the reference: it sees everything the Pi, the HAT, the sensors and the LCD
  take. Use one that passes USB-PD through (5 V, 5 A). With one that does not,
  the Pi warns that the supply cannot give 5 A; it still works for this test,
  because the system draws far less than that.
- `scripts/measure_power.py`, a cross-check from inside the Pi. The Pi 5 power
  chip (PMIC) reports the voltage and current of its own rails, which the
  script samples every 5 s into `docs/power/<date>-<scenario>.csv`. It does
  not see what the HAT, the sensors and the LCD take from the 5 V pins, nor
  the PMIC's own losses, so it always reads **lower** than the meter. The
  difference is roughly what the peripherals and the losses take.

## How to read the meter

The current changes every second (a sensor reading, a web request), so do
not write down one value on the screen. Most meters count energy (Wh or mWh):

1. Reset the energy counter when the scenario starts.
2. At the end, average watts = Wh counted × 60 ÷ minutes.
   Example: 0.58 Wh in 10 min → 0.58 × 60 ÷ 10 = 3.5 W.

If the meter has no energy counter, note the value shown every 30 s and
average them. Also note the highest value you see (the peak).

## Scenarios

Measure each one for **10 minutes**, after the system has been running for at
least 5 minutes, with the Pi in its normal place, all the hardware plugged in
and nobody using its desktop. Run the commands on the Pi from the repository
folder with the `.venv` active, over `ssh` from the laptop.

Before you start, check that `.env` has **no** `PLANTPULSE_READ_INTERVAL_S`
line (the classroom interval is 5 min) and restart with
`sudo systemctl restart plantpulse.target`.

| # | Scenario | Label | What runs |
| --- | --- | --- | --- |
| 1 | Pi alone | `pi-idle` | The Pi and the hardware, none of our software: `sudo systemctl stop plantpulse.target grafana-server mosquitto` first |
| 2 | **Complete system** | `full-system` | Everything, as after a boot, nobody looking at it. **This is the result for the DoD** |
| 3 | Complete system, in use | `full-system-viewing` | As 2, with the web page and the Grafana dashboard open on the laptop (both refresh by themselves) |
| 4 | Boot | `boot` | Only the meter: the highest value during the first 2 minutes after plugging in the Pi |

For scenarios 1 to 3:

```bash
python scripts/measure_power.py --label full-system --minutes 10
```

At the end, the script asks for the average watts of the meter, prints a
summary and a row for the table below, and saves the samples in
`docs/power/`. After scenario 1, start everything again:

```bash
sudo systemctl start mosquitto grafana-server plantpulse.target
```

For scenario 4: `sudo poweroff`, wait for the green LED to stop, unplug the
charger, reset the meter, plug in the charger and watch the meter for 2
minutes.

Optionally, the demo set-up: add `PLANTPULSE_READ_INTERVAL_S=10` to `.env`,
restart, and measure with `--label demo-10s`.

## Results

Measured on: _date_, by _name_. Meter: _model_.

| Scenario | Duration | USB meter (W) | PMIC mean (W) | PMIC range (W) | Compared with estimate |
| --- | --- | --- | --- | --- | --- |
| pi-idle | | | | | |
| full-system | | | | | |
| full-system-viewing | | | | | |
| boot (peak) | 2 min | | — | — | |

The samples of each run are in [docs/power/](power/).

## Comparison with the estimate

Fill in after measuring:

- **Complete system:** _X.X_ W, _inside / below / above_ the 2.5–5 W estimate.
- **What PlantPulse adds** (full-system − pi-idle): _X.X_ W. The rest is the
  Pi itself.
- **Peripherals and losses** (meter − PMIC in full-system): _X.X_ W.
- **Energy:** _X.X_ W × 24 h = _XX_ Wh per day, × 365 = _X.X_ kWh per year.
  At the school's electricity price _p_ €/kWh, that is _X.X_ € per year.
- **Why it is inside or outside the estimate:** for example, the Pi spends
  most of the time idle (a reading every 5 min), Grafana is the heaviest
  program, Wi-Fi, the LCD backlight is always on.
