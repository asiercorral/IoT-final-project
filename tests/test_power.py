"""Tests for scripts/measure_power.py (T-45), with recorded vcgencmd output."""

import csv
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "measure_power.py"
spec = importlib.util.spec_from_file_location("measure_power", SCRIPT)
measure_power = importlib.util.module_from_spec(spec)
spec.loader.exec_module(measure_power)

# Shape of "vcgencmd pmic_read_adc" on a Raspberry Pi 5 (shortened)
PMIC = """\
     3V7_WL_SW_A current(0)=0.10000000A
       3V3_SYS_A current(1)=0.05000000A
     DDR_VDD2_A current(4)=0.02000000A
     VDD_CORE_A current(7)=2.00000000A
     3V7_WL_SW_V volt(8)=3.70000000V
       3V3_SYS_V volt(9)=3.30000000V
     DDR_VDD2_V volt(12)=1.10000000V
     VDD_CORE_V volt(15)=0.80000000V
         EXT5V_V volt(24)=5.10000000V
         BATT_V volt(25)=0.00000000V
"""
PMIC_W = 0.1 * 3.7 + 0.05 * 3.3 + 0.02 * 1.1 + 2.0 * 0.8  # 2.157


def fake_run(*args):
    return PMIC if args == ("pmic_read_adc",) else "temp=48.3'C\n"


def test_pmic_power_is_the_sum_of_the_rails():
    watts, input_v = measure_power.parse_pmic(PMIC)

    assert watts == pytest.approx(PMIC_W)
    assert input_v == 5.1


def test_a_rail_without_its_voltage_is_left_out():
    watts, _ = measure_power.parse_pmic("   X_A current(0)=1.0A\n   Y_A current(1)=1.0A\n"
                                        "   Y_V volt(2)=2.0V\n")

    assert watts == 2.0


def test_output_without_currents_is_an_error():
    with pytest.raises(ValueError):
        measure_power.parse_pmic("error=1 error_msg=\"Command not registered\"")


def test_cpu_temperature():
    assert measure_power.parse_temp("temp=48.3'C") == 48.3
    assert measure_power.parse_temp("") is None


@pytest.mark.parametrize("watts, word", [(1.9, "below"), (2.5, "inside"), (4.2, "inside"),
                                         (5.0, "inside"), (5.6, "above")])
def test_comparison_with_the_estimate(watts, word):
    assert measure_power.compare(watts).startswith(word)


def test_summary_with_the_meter_reading():
    rows = [{"timestamp": 0, "pmic_w": 2.0, "input_v": 5.1},
            {"timestamp": 600, "pmic_w": 3.0, "input_v": 5.0}]

    lines, row = measure_power.summarise(rows, "full-system", meter_w=3.6)

    text = "\n".join(lines)
    assert "2.50 W (min 2.00, max 3.00)" in text
    assert "3.60 W, inside the 2.5-5 W estimate" in text
    assert "about 1.10 W" in text                 # meter minus PMIC
    assert "86 Wh per day" in text
    assert row == "| full-system | 10 min | 3.60 | 2.50 | 2.00-3.00 | inside the 2.5-5 W estimate |"


def test_summary_without_the_meter_reading():
    _, row = measure_power.summarise([{"timestamp": 0, "pmic_w": 2.0, "input_v": None}], "x")

    assert row == "| x | 0 min | ? | 2.00 | 2.00-2.00 | ? |"


def test_a_whole_run_writes_the_csv(tmp_path, capsys):
    clock = iter(range(1_796_000_000, 1_796_001_000, 5))

    rows = measure_power.main(
        ["--label", "full-system", "--minutes", "1", "--every", "5", "--meter-w", "3,4",
         "--out", str(tmp_path)],
        run=fake_run, sleep=lambda s: None, now=lambda: next(clock),
    )

    assert len(rows) == 12
    (path,) = tmp_path.glob("*-full-system.csv")
    with path.open(newline="") as f:
        saved = list(csv.DictReader(f))
    assert len(saved) == 12
    assert float(saved[0]["pmic_w"]) == pytest.approx(PMIC_W, abs=0.001)
    assert saved[0]["cpu_temp_c"] == "48.3"
    out = capsys.readouterr().out
    assert "| full-system | 1 min | 3.40 | 2.16 |" in out


def test_without_the_pmic_the_script_stops_with_a_message(tmp_path, capsys):
    def no_pmic(*args):
        return 'error=1 error_msg="Command not registered"'

    with pytest.raises(SystemExit) as exc:
        measure_power.main(["--label", "x", "--out", str(tmp_path)], run=no_pmic)

    assert exc.value.code == 1
    assert "Raspberry Pi 5" in capsys.readouterr().err
