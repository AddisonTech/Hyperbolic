"""The Gate 4 comparison and rule, on made up numbers. The simulator is not needed."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load():
    path = ROOT / "annex96" / "tools" / "january_checks.py"
    spec = importlib.util.spec_from_file_location("annex96_january_checks", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


jc = load()


def month(changes):
    """31 days at 100 kWh an hour, except the given days (1 to 31)."""
    return [float(changes.get(d, 100.0)) for d in range(1, 32) for _ in range(24)]


def test_within_1_percent_on_every_day_passes():
    out = jc.against_target(month({3: 101.0, 9: 99.0}), month({}))
    assert out["passes"] is True and out["days_within_1_percent"] == 31
    # +1 and -1 over 31 days: no mean error, mean absolute error 2 / 31.
    assert out["mean_error_percent"] == pytest.approx(0.0, abs=1e-9)
    assert out["mean_absolute_error_percent"] == pytest.approx(2 / 31)


def test_one_day_outside_fails():
    # Day 5 at 90 is -10 percent, day 6 at 104 is +4: 29 days inside, mean error -6 / 31.
    out = jc.against_target(month({5: 90.0, 6: 104.0}), month({}))
    assert out["passes"] is False and out["days_within_1_percent"] == 29
    assert (out["worst_day"], out["worst_error_percent"]) == (5, pytest.approx(-10.0))
    assert (out["days_above"], out["days_below"]) == (1, 1)
    assert out["mean_error_percent"] == pytest.approx(-6 / 31)
    assert out["direction"] == "below the target"


def test_a_day_just_over_1_percent_fails():
    # Day 17 at 101.05 is +1.05 percent, the other 30 days are exact.
    out = jc.against_target(month({17: 101.05}), month({}))
    assert out["passes"] is False and out["days_within_1_percent"] == 30


def test_a_short_month_never_passes():
    assert jc.against_target([100.0] * 720, [100.0] * 720)["passes"] is False


@pytest.mark.parametrize("passing, expected", [
    ({("TemperatureBasedRBC", "floored"), ("PITemperatureController", "floored")}, "passed"),
    ({("TemperatureBasedRBC", "signed")}, "stopped"),
    ({("PITemperatureController", "floored")}, "stopped"),
    (set(), "failed"),
])
def test_gate_4_rule(passing, expected):
    candidates = {n: {k: {"passes": (n, k) in passing} for k in ("floored", "signed")} for n in jc.CANDIDATES}
    assert jc.gate_4(candidates).startswith(expected)
