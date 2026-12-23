"""The arithmetic behind january_results.json, on made up numbers. No log, data or simulator is needed."""

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools")]

import january_results as jr  # noqa: E402


def test_a_forecast_is_compared_with_the_hour_it_is_about():
    # Two hours ahead: 5 against 3, 4 against 4. The last two forecasts are about hours outside the series.
    out = jr.forecast_error([1.0, 2.0, 3.0, 4.0], [5.0, 4.0, 99.0, 99.0], 2)
    assert out == {"pairs": 2, "mean_absolute_error": 1.0}


def test_the_forecast_check_finds_the_lead(tmp_path, monkeypatch):
    hours = 100
    monkeypatch.setattr(jr.runner, "LAST_JANUARY_STEP", hours - 1)
    actual = [10.0 * ((7 * t) % 31) for t in range(hours + 24)]  # steps far larger than the errors below
    names = [n for w in jr.WEATHER for n in (w, f"{w}_predicted_1", f"{w}_predicted_2", f"{w}_predicted_3")]
    lines = [",".join(names)]
    for t in range(hours):
        lines.append(",".join(str(v) for _ in jr.WEATHER for v in
                              (actual[t], actual[t + 6] + 1, actual[t + 12] - 2, actual[t + 24])))
    (tmp_path / "weather.csv").write_text("\n".join(lines) + "\n")
    out = jr.forecast_check(tmp_path)["direct_solar_irradiance"]
    assert out["6_hours_ahead"] == {"pairs": 94, "mean_absolute_error": 1.0, "best_matching_lead_hours": 6}
    assert out["12_hours_ahead"] == {"pairs": 88, "mean_absolute_error": 2.0, "best_matching_lead_hours": 12}
    assert out["24_hours_ahead"] == {"pairs": 76, "mean_absolute_error": 0.0, "best_matching_lead_hours": 24}
    (tmp_path / "weather.csv").write_text("\n".join(lines[:-1]) + "\n")
    with pytest.raises(SystemExit, match="not January"):
        jr.forecast_check(tmp_path)


def test_change_against_lane_1():
    now = {"percent": 60.0, "by_home": {"a": 5, "b": 7}, "none": None}
    before = {"percent": 70.0, "by_home": {"a": 6, "b": 3}, "none": 2.0}
    assert jr.change(now, before) == {"percent": -10.0, "by_home": {"a": -1, "b": 4}, "none": None}


def test_the_largest_rise_is_from_one_hour_to_the_next():
    assert jr.largest_one_hour_rise({"a": [10.0, 14.0, 12.0, 15.0], "b": [20.0, 19.0, 18.5]}) == {"a": 4.0, "b": -0.5}


def test_the_largest_increase_counts_both_sides_of_the_band():
    before = {"degree_hours_below_20c": {"a": 10.0, "b": 10.0}, "degree_hours_above_24c": {"a": 0.0, "b": 0.0}}
    now = {"degree_hours_below_20c": {"a": 12.0, "b": 9.0}, "degree_hours_above_24c": {"a": 0.0, "b": 4.0}}
    assert jr.largest_discomfort_increase(now, before) == {"home": "b", "degree_hours": 3.0}
    # It is negative when every home got better.
    assert jr.largest_discomfort_increase(before, now)["degree_hours"] == -2.0


def test_the_spending_gate_is_read_from_the_unrounded_numbers():
    assert jr.spending_gate(10.0, 9.0)["lane_4"] == "to be built"  # exactly 10 percent
    just_under = jr.spending_gate(10.0, 9.00000001)
    assert just_under["lane_4"] == "not tested, for cost" and round(just_under["improvement_percent"], 6) == 10.0
    assert jr.spending_gate(10.0, 12.0)["improvement_percent"] == pytest.approx(-20)


def lane_5_runs(folder, **changes):
    for x in "ab":
        log = folder / f"lane5_{x}.jsonl"
        log.write_text("a log")
        found = {"log_sha256": hashlib.sha256(b"a log").hexdigest(), "hours_compared": 744, "homes": 25,
                 "largest_difference": {"indoor_c": 0.0, "battery_soc": 2e-7 if x == "b" else 0.0}}
        jr.harness.check_path(log).write_text(json.dumps({**found, **(changes if x == "b" else {})}))


def test_lane_5_has_to_have_been_compared_with_the_simulator_in_every_hour(tmp_path, monkeypatch):
    monkeypatch.setattr(jr, "FOLDER", tmp_path)
    lane_5_runs(tmp_path)
    assert jr.lane_5_checks()["largest_difference"] == {"indoor_c": 0.0, "battery_soc": 2e-7}
    for wrong in ({"hours_compared": 743}, {"homes": 24}, {"log_sha256": "another"},
                  {"largest_difference": {"indoor_c": 1.1e-6, "battery_soc": 0.0}}):
        lane_5_runs(tmp_path, **wrong)
        with pytest.raises(SystemExit):
            jr.lane_5_checks()


def test_the_diagnostic_run_has_to_be_from_the_commit_of_the_lanes(tmp_path, monkeypatch):
    monkeypatch.setattr(jr, "DIAGNOSTIC_LOG", tmp_path / "log.jsonl")
    lanes = {n: {"code_commit": "abc"} for n in jr.LANES}
    for commit, clean, good in (("abc", True, True), ("abc", False, False), ("abd", True, False)):
        jr.DIAGNOSTIC_LOG.write_text(json.dumps({"code_commit": commit, "clean_tree": clean}) + "\n")
        assert jr.same_commit(lanes) is good
    jr.DIAGNOSTIC_LOG.write_text(json.dumps({"code_commit": "abc", "clean_tree": True}) + "\n")
    lanes[5]["code_commit"] = "abd"
    assert not jr.same_commit(lanes)


def test_every_difference_between_two_results_is_found():
    one = {"a": 1.0, "b": {"c": [1, 2], "d": None}}
    assert jr.differences(one, {"a": 1.0, "b": {"c": [1, 2], "d": None}}) == []
    assert jr.differences(one, {"a": 1.0, "b": {"c": [1, 3], "d": 0}, "e": 1}) == ["/b/c/1", "/b/d", "/e"]
    assert jr.differences(one, {"a": 1.0, "b": {"c": [1], "d": None}}) == ["/b/c"]
