"""Tests for scripts/make_low_light_demo.py (T-42 demo data)."""

import importlib.util
from pathlib import Path

import pytest

from plantpulse import config, rule_engine
from plantpulse.profile import load_profile

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "make_low_light_demo.py"
spec = importlib.util.spec_from_file_location("make_low_light_demo", SCRIPT)
demo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(demo)

MORNING = 1_800_000_000   # 09:00 in Bilbao
EVENING = MORNING + 10 * 3600  # 19:00, today's afternoon is over


@pytest.mark.parametrize("now", [MORNING, EVENING])
@pytest.mark.parametrize("dark, expected", [(3, "CHECK_LIGHT"), (2, "OK"), (0, "OK")])
def test_demo_data_gives_the_expected_state(now, dark, expected):
    basil = load_profile("basil")
    readings = demo.build_readings(now, dark, basil["light"])
    assert readings[-1]["timestamp"] == now
    result = rule_engine.evaluate(readings[-1], basil, readings[:-1])
    assert result["status_code"] == expected


def test_demo_refuses_to_overwrite_the_real_readings():
    with pytest.raises(SystemExit):
        demo.main(["--out", str(config.READINGS_CSV)])