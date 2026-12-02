"""The data hall score (hyperbolic.hall_score), on synthetic run folders: no simulator needed."""

from __future__ import annotations

import json

import pytest

from hyperbolic.hall_faults import default_schedule
from hyperbolic.hall_score import fault_figures, fault_reading, month_figures, readings, score


def _step(h, inlet=23.3, it=1000.0, cool=400.0, supply=18.0, setpoint=18.0):
    inl = inlet if isinstance(inlet, list) else [inlet] * 4
    sup = supply if isinstance(supply, list) else [supply] * 4
    return {"step": h, "state": {"hour": h}, "decision": {"setpoint_c": setpoint},
            "outcome": {"it_kwh": it, "cooling_kwh": cool, "total_kwh": it + cool, "max_inlet_c": max(inl),
                        "inlet_max_by_step_c": inl, "supply_c": sup,
                        "steps_over_limit": sum(1 for x in inl if x > 27.0)}}


def _write(d, mode, steps, faults, hours):
    d.mkdir()
    (d / "manifest.json").write_text(json.dumps({"mode": mode, "faults": faults, "episode_hours": hours,
                                                 "simulator": {"sustaindc_commit": "c"}}))
    (d / "steps.jsonl").write_text("".join(json.dumps(s) + "\n" for s in steps))
    (d / "result.json").write_text(json.dumps({"cost_usd": 1.5}))


def test_month_figures_and_pue_are_energy_weighted():
    f = month_figures([_step(0, it=1000, cool=500), _step(1, it=3000, cool=500, inlet=[27.5, 27.0, 26, 28])])
    assert f["total_kwh"] == 5000 and f["pue"] == 1.25 and f["hours_over_limit"] == 0.5 and f["max_inlet_c"] == 28


def test_fault_peak_overlimit_and_recovery():
    fault = {"id": "x", "start_hour": 1, "end_hour": 2}
    steps = [_step(0), _step(1, inlet=[24, 26, 28, 29], supply=[18, 20.5, 22.7, 23.7]),
             _step(2, inlet=[27.5, 24, 23.3, 23.3], supply=[22.2, 18.6, 18.05, 18.0]), _step(3)]
    f = fault_figures(steps, fault)
    assert f["peak_inlet_c"] == 29 and f["hours_over_limit"] == 0.75 and f["recovery_h"] == 0.5
    assert f["total_kwh"] == 1400
    never = fault_figures([_step(0), _step(1, supply=19.0, setpoint=18.0)] + [_step(h, supply=19.0) for h in range(2, 20)],
                          fault)
    assert never["recovery_h"] is None


def test_readings_follow_the_written_definition():
    base = {"total_kwh": 1000.0, "hours_over_limit": 2.0}
    assert readings({"total_kwh": 990.0, "hours_over_limit": 2.0}, base)["reading"] == "beat the baseline"
    assert readings({"total_kwh": 990.0, "hours_over_limit": 2.25}, base)["reading"] == (
        "saved energy but broke the limit more")
    assert readings({"total_kwh": 999.5, "hours_over_limit": 0.0}, base) == {
        "energy_reading": "level", "limit_reading": "no worse", "reading": "no saving, no more limit breaks"}
    assert readings({"total_kwh": 1010.0, "hours_over_limit": 3.0}, base)["reading"] == "lost to the baseline"
    b = {"peak_inlet_c": 30.0, "hours_over_limit": 1.0, "recovery_h": 0.5}
    assert fault_reading({"peak_inlet_c": 30.05, "hours_over_limit": 1.0, "recovery_h": 0.5}, b) == "level"
    assert fault_reading({"peak_inlet_c": 30.2, "hours_over_limit": 1.0, "recovery_h": 0.5}, b) == "worse"
    assert fault_reading({"peak_inlet_c": 29.0, "hours_over_limit": 1.0, "recovery_h": 0.5}, b) == "better"
    assert fault_reading({"peak_inlet_c": 29.0, "hours_over_limit": 1.0, "recovery_h": None}, b) == "worse"


def test_score_pairs_two_runs_and_marks_a_partial_run(tmp_path):
    faults = [{"id": "trip_1", "label": "t", "start_hour": 1, "end_hour": 2}]
    _write(tmp_path / "b", "baseline", [_step(h) for h in range(4)], faults, 4)
    _write(tmp_path / "m", "agent", [_step(h, it=950) for h in range(4)], faults, 4)
    s = score(tmp_path / "b", tmp_path / "m")
    assert s["complete"] and s["reading"] == "beat the baseline" and s["change"]["total_kwh"]["kwh"] == -200
    assert s["faults"][0]["fault_reading"] == "level" and s["model_cost_usd"] == 1.5
    _write(tmp_path / "p", "agent", [_step(h, it=950) for h in range(3)], faults, 4)
    p = score(tmp_path / "b", tmp_path / "p")
    assert not p["complete"] and p["hours"] == 3 and p["reading"] == "partial run: no reading"
    assert p["faults"][0]["fault_reading"] is None
    with pytest.raises(ValueError):
        score(tmp_path / "m", tmp_path / "p")


def test_every_scripted_fault_is_scored():
    ids = [f.id for f in default_schedule().faults]
    assert ids == ["trip_1", "hot_weather", "trip_2", "load_spike"]
