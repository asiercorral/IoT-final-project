"""Tests for plantpulse/pi_status.py and the Raspberry Pi checks of
scripts/check_system.py, with a fake /sys and /proc."""

import importlib.util
from pathlib import Path

import pytest

from plantpulse import pi_status

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_system.py"
spec = importlib.util.spec_from_file_location("check_system", SCRIPT)
check_system = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_system)


@pytest.fixture
def fake_root(tmp_path):
    """A Raspberry Pi as the kernel files describe it."""
    (tmp_path / "sys/class/thermal/thermal_zone0").mkdir(parents=True)
    (tmp_path / "sys/class/thermal/thermal_zone0/temp").write_text("52300\n")
    (tmp_path / "proc").mkdir()
    (tmp_path / "proc/loadavg").write_text("0.42 0.30 0.25 1/250 12345\n")
    (tmp_path / "proc/meminfo").write_text(
        "MemTotal:        8000000 kB\nMemFree:         5000000 kB\nMemAvailable:    6000000 kB\n")
    (tmp_path / "proc/uptime").write_text("7260.55 25000.10\n")
    return tmp_path


def test_status_of_the_pi(fake_root):
    p = pi_status.read_status(root=fake_root, disk_path=fake_root, cpu_count=lambda: 4)

    assert p["cpu_temp_c"] == 52.3        # thousandths of °C
    assert p["cpu_temp_level"] == "OK"
    assert (p["load_1m"], p["load_5m"], p["load_15m"]) == (0.42, 0.30, 0.25)
    assert p["load_pct"] == 10.5          # 0.42 on 4 cores
    assert p["memory_used_pct"] == 25.0   # (8 - 6) / 8
    assert p["uptime_s"] == 7260
    assert 0 <= p["disk_used_pct"] <= 100


def test_on_a_laptop_missing_values_are_none(tmp_path):
    p = pi_status.read_status(root=tmp_path, disk_path=tmp_path / "missing", cpu_count=lambda: 8)

    assert p["cpu_temp_c"] is None and p["cpu_temp_level"] is None
    assert p["load_1m"] is None and p["load_pct"] is None
    assert p["memory_used_pct"] is None and p["uptime_s"] is None
    assert p["disk_used_pct"] is None


@pytest.mark.parametrize("temp, level", [(45.0, "OK"), (69.9, "OK"), (70.0, "WARM"),
                                         (79.9, "WARM"), (80.0, "HOT"), (None, None)])
def test_temperature_levels(temp, level):
    assert pi_status.temp_level(temp) == level


def fake_pi(**changes):
    p = {"cpu_temp_c": 52.3, "cpu_temp_level": "OK", "load_1m": 0.4, "load_5m": 0.3,
         "load_15m": 0.2, "cpu_count": 4, "load_pct": 10.0, "memory_used_pct": 31.0,
         "disk_used_pct": 22.5, "uptime_s": 7200}
    return {**p, **changes}


@pytest.fixture
def fresh_results(monkeypatch):
    monkeypatch.setattr(check_system, "results", [])
    return check_system.results


def test_check_pi_all_ok(fresh_results, capsys):
    check_system.check_pi(read=lambda: fake_pi())

    assert [level for level, _, _ in fresh_results] == ["OK"] * 4
    assert "52.3 °C" in capsys.readouterr().out


def test_check_pi_warns_when_hot_busy_or_full(fresh_results):
    check_system.check_pi(read=lambda: fake_pi(cpu_temp_c=82.0, cpu_temp_level="HOT",
                                               load_pct=130.0, disk_used_pct=95.0))

    levels = {what: level for level, what, _ in fresh_results}
    assert levels == {"CPU temperature": "WARN", "CPU load": "WARN",
                      "memory": "OK", "SD card": "WARN"}


def test_log_gets_one_line_per_run(fresh_results, tmp_path):
    log = tmp_path / "data" / "health.log"
    check_system.report("OK", "database", "100 readings")
    check_system.report("WARN", "forecast", "outdated")

    check_system.append_log(log, fake_pi())
    check_system.append_log(log, fake_pi())

    lines = log.read_text().splitlines()
    assert len(lines) == 2
    assert "OK=1 WARN=1 FAIL=0 cpu=52.3C load=0.4 | WARN forecast: outdated" in lines[0]


def test_a_big_log_is_moved_aside(fresh_results, tmp_path, monkeypatch):
    log = tmp_path / "health.log"
    log.write_text("x" * 100)
    monkeypatch.setattr(check_system, "LOG_MAX_BYTES", 50)

    check_system.append_log(log, fake_pi())

    assert (tmp_path / "health.log.1").read_text() == "x" * 100
    assert len(log.read_text().splitlines()) == 1


def test_plain_output_without_a_terminal(fresh_results, capsys):
    check_system.report("FAIL", "web page", "does not answer")

    out = capsys.readouterr().out
    assert "\033[" not in out
    assert "FAIL  web page" in out
