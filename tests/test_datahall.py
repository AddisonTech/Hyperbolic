"""The data hall testbed: SustainDC pins, the adapter, the fixed setpoint baseline, the hall envelope,
the fault schedule (identical for every run), the runner's chunks, resume, replay and budget stop.

Tests that need SustainDC's files skip when they are not fetched (`python -m hyperbolic hall fetch`),
unless HYPERBOLIC_REQUIRE_SUSTAINDC is set, as in CI, where a missing fetch fails them instead."""

from __future__ import annotations

import json
import os
import re

import pytest

from hyperbolic import sustaindc
from hyperbolic.hall_envelope import HallEnvelope, HallEnvelopeConfig, parse_reply
from hyperbolic.hall_faults import default_schedule, hour_index, no_faults
from hyperbolic.model import Budget, CallResult


def _ready() -> bool:
    return sustaindc.available()


@pytest.fixture
def need_sustaindc():
    if not _ready():
        if os.environ.get("HYPERBOLIC_REQUIRE_SUSTAINDC"):
            pytest.fail("SustainDC is not fetched: python -m hyperbolic hall fetch")
        pytest.skip("SustainDC not fetched (python -m hyperbolic hall fetch)")


# -- pins ---------------------------------------------------------------------------------


def test_sustaindc_is_pinned_to_one_commit_with_hashed_files():
    assert re.fullmatch(r"[0-9a-f]{40}", sustaindc.COMMIT)
    assert sustaindc.REPO == "HewlettPackard/dc-rl"
    assert "LICENSE" in sustaindc.FILES and "MIT" in sustaindc.LICENSE_NOTE
    for rel, (digest, size) in sustaindc.FILES.items():
        assert re.fullmatch(r"[0-9a-f]{64}", digest) and size > 0, rel
    assert sustaindc.cache_dir().name == sustaindc.COMMIT


def test_cached_files_match_their_pins(need_sustaindc):
    assert sustaindc.problems() == []


def test_a_changed_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("HYPERBOLIC_SUSTAINDC_DIR", str(tmp_path))
    bad = sustaindc.problems()
    assert len(bad) == len(sustaindc.FILES) and all("missing" in b for b in bad)
    (tmp_path / sustaindc.COMMIT / "LICENSE").parent.mkdir(parents=True)
    (tmp_path / sustaindc.COMMIT / "LICENSE").write_text("not the license")
    assert "LICENSE: differs from the pinned sha256" in sustaindc.problems()


# -- adapter --------------------------------------------------------------------------------


def _sim(hours=24, faults=None):
    from hyperbolic.hall_sim import DataHallSimulator

    return DataHallSimulator(faults if faults is not None else default_schedule(), hours=hours)


def test_adapter_state_is_in_engineering_units(need_sustaindc):
    from hyperbolic.hall_sim import BASELINE_SETPOINT_C

    sim = _sim()
    st = sim.start()
    d = sim.describe()
    assert d["racks"] == 20 and d["rows"] == 4 and d["sustaindc_commit"] == sustaindc.COMMIT
    assert d["setpoint_range_c"] == [15.0, 21.6] and d["inlet_limit_c"] == 27.0
    assert 2300 < d["rated_cooling_kw"] < 2320  # SustainDC's own chiller sizing
    assert st["setpoint_c"] == BASELINE_SETPOINT_C == st["supply_air_c"]
    # Rack inlet is supply air plus SustainDC's approach: 5.3 C in rows 1 and 4, 5.0 C in rows 2 and 3.
    assert st["row_inlet_c"] == [23.3, 23.0, 23.0, 23.3]
    assert 10 < st["outdoor_c"] < 40 and len(st["outdoor_forecast_c"]) == 24
    assert 0 < st["it_utilization"] <= 1 and st["capacity_kw"] == round(sim.rated_w / 1000, 1)
    assert st["chillers"] == {"CH-1": "run", "CH-2": "run", "CH-3": "standby"}
    out, nxt = sim.step(18.0)
    assert 500 < out["it_kwh"] < 2000 and 0 < out["cooling_kwh"] < out["it_kwh"]
    assert out["pue"] == round((out["it_kwh"] + out["cooling_kwh"]) / out["it_kwh"], 5)
    assert len(out["rack_it_kw"]) == 20 and len(out["row_inlet_max_c"]) == 4 and nxt["hour"] == 1


def test_adapter_is_deterministic_and_its_racks_keep_their_order(need_sustaindc):
    """SustainDC builds its rack list in thread completion order; the adapter fixes it, so two runs match."""
    runs = []
    for _ in range(2):
        sim = _sim(6)
        sim.start()
        runs.append([sim.step(sp)[0] for sp in (18.0, 16.0, 21.6, 15.0, 19.0, 18.0)])
    assert json.dumps(runs[0], sort_keys=True) == json.dumps(runs[1], sort_keys=True)
    chars = sustaindc.config_reader().DC_Config(dc_config_file="dc_config.json").DEFAULT_SERVER_POWER_CHARACTERISTICS
    sim = _sim(1)
    sim.start()
    assert [r[0]["full_load_pwr"] for r in sim.cfg.RACK_CPU_CONFIG] == [c[0] for c in chars]


def test_setpoint_moves_inlets_and_it_power(need_sustaindc):
    """In SustainDC the servers draw more at warmer inlets; the adapter passes that through unchanged."""
    a, b = _sim(2), _sim(2)
    a.start(), b.start()
    a.step(15.0), b.step(21.6)  # the first hour carries the change: cooling the hall down takes plant capacity
    cold, warm = a.step(15.0)[0], b.step(21.6)[0]
    assert cold["max_inlet_c"] == pytest.approx(20.3) and warm["max_inlet_c"] == pytest.approx(26.9)
    assert cold["supply_c"] == [15.0] * 4 and warm["supply_c"] == [21.6] * 4
    assert warm["it_kwh"] > cold["it_kwh"]


def test_the_month_has_744_hours(need_sustaindc):
    from hyperbolic.hall_sim import HOURS

    assert HOURS == 744
    sim = _sim(HOURS, no_faults())
    st, n = sim.start(), 0
    while st is not None:
        _, st = sim.step(18.0)
        n += 1
    assert n == 744


# -- baseline -------------------------------------------------------------------------------------


def test_baseline_holds_18_c_with_no_model_and_no_envelope(need_sustaindc, tmp_path):
    from hyperbolic.hall_run import FixedSetpointBaseline, HallWriter, load_jsonl, run_hall

    ctl = FixedSetpointBaseline()
    d, _ = ctl.decide(0, {}, None)
    assert d.setpoint_c == 18.0 and d.status == "ok" and ctl.envelope_dict() is None
    res = run_hall(_sim(30), ctl, HallWriter(tmp_path / "b"), log=lambda *_: None)
    steps = load_jsonl(tmp_path / "b" / "steps.jsonl")
    assert res["complete"] and res["calls"] == 0 and len(steps) == 30
    assert {s["decision"]["setpoint_c"] for s in steps} == {18.0}
    assert (tmp_path / "b" / "calls.jsonl").read_text() == ""


# -- envelope ----------------------------------------------------------------------------------------


def test_envelope_range_rate_and_null():
    env = HallEnvelope()
    d = env.apply({"reason": "r", "setpoint": 12.0}, 16.0, 16.0)
    assert d.setpoint_c == 15.0 and [c.rule for c in d.clamps] == ["range"] and d.status == "clamped"
    d = env.apply({"reason": "r", "setpoint": 21.6}, 15.0, 15.0)
    assert d.setpoint_c == 19.0 and [c.rule for c in d.clamps] == ["rate"]
    d = env.apply({"reason": "keep", "setpoint": None}, 19.5, 19.5)
    assert d.setpoint_c == 19.5 and d.status == "ok" and d.requested_c is None
    d = env.apply({"reason": "fine", "setpoint": 20.0}, 18.0, 18.0)
    assert d.setpoint_c == 20.0 and d.status == "ok"


def test_envelope_clamps_any_request_that_would_break_the_inlet_limit():
    # A wider range than SustainDC's, so the limit itself has something to clamp: 27.0 - 5.3 = 21.7.
    env = HallEnvelope(HallEnvelopeConfig(setpoint_max_c=25.0, max_change_c_per_hour=10.0))
    d = env.apply({"reason": "warm", "setpoint": 24.0}, 20.0, 20.0)
    assert d.setpoint_c == pytest.approx(21.7) and d.clamps[-1].rule == "inlet_limit"
    # Supply air already too warm (capacity short): the minimum setpoint, past the rate limit.
    env = HallEnvelope()
    d = env.apply({"reason": "hold", "setpoint": 20.0}, 20.0, 22.5)
    assert d.setpoint_c == 15.0 and d.clamps[-1].rule == "inlet_limit" and "supply air 22.50" in d.clamps[-1].why
    for sp in (15.0, 18.0, 21.6):  # inside SustainDC's range no request can pass the limit by itself
        assert env.apply({"reason": "r", "setpoint": sp}, sp, sp).status == "ok"


def test_envelope_fallback_uses_the_baseline_setpoint():
    env = HallEnvelope()
    d = env.apply(None, 21.0, 21.0, "invalid reply: x")
    assert d.status == "fallback" and d.setpoint_c == 18.0 and d.fallback == "invalid reply: x"
    d = env.fallback(15.0, 23.0, "budget stop")
    assert d.setpoint_c == 15.0 and d.clamps[-1].rule == "inlet_limit"  # the limit still applies


def test_reply_parsing():
    assert parse_reply('{"reason":"ok","supply_air_setpoint_c":17}') == ({"reason": "ok", "setpoint": 17.0}, None)
    assert parse_reply('{"reason":"ok","supply_air_setpoint_c":null}')[0]["setpoint"] is None
    for bad in (None, "", "not json", "[1]", '{"reason":"x"}', '{"reason":"x","supply_air_setpoint_c":"18"}',
                '{"reason":"x","supply_air_setpoint_c":18,"extra":1}', '{"reason":"","supply_air_setpoint_c":18}',
                '{"reason":"' + "x" * 301 + '","supply_air_setpoint_c":18}'):
        p, err = parse_reply(bad)
        assert p is None and err, bad


# -- faults ------------------------------------------------------------------------------------------


def test_fault_schedule_has_the_required_events():
    fs = default_schedule()
    kinds = [f.kind for f in fs.faults]
    assert kinds.count("chiller_trip") >= 2 and kinds.count("load_spike") == 1 and kinds.count("hot_weather") == 1
    t1, hot, t2, spike = (fs.by_id(x) for x in ("trip_1", "hot_weather", "trip_2", "load_spike"))
    assert (t1.start_hour, t1.end_hour, t1.chiller, t1.standby_fails) == (hour_index(4, 12), hour_index(4, 16),
                                                                          "CH-1", False)
    assert t2.standby_fails and t2.chiller == "CH-2" and hot.start_hour <= t2.start_hour < t2.end_hour <= hot.end_hour
    assert hot.add_c == 6.0 and spike.util_add == 0.30
    i = t1.start_hour * 4
    assert fs.chillers(i) == ({"CH-1"}, False) and fs.chillers(i - 1) == (set(), False)
    assert fs.weather_offset_c(hot.start_hour * 4) == 6.0 and fs.weather_offset_c(hot.end_hour * 4) == 0.0
    assert fs.util_offset(spike.start_hour * 4 + 3) == 0.30 and fs.util_offset(spike.end_hour * 4) == 0.0


def _run_controller(controller, hours, tmp_path, name):
    from hyperbolic.hall_run import HallWriter, load_jsonl, run_hall

    run_hall(_sim(hours), controller, HallWriter(tmp_path / name), log=lambda *_: None)
    return load_jsonl(tmp_path / name / "steps.jsonl")


def _scripted_controller(budget=15.0):
    from hyperbolic.hall_run import HallAgentController, RecordedFirst, ScriptedHallSupervisor

    sup = ScriptedHallSupervisor("opus", ScriptedHallSupervisor.default_faults(744))
    return HallAgentController(supervisor=RecordedFirst([], sup, "opus"), envelope=HallEnvelope(),
                               budget=Budget(limit_usd=budget))


def test_baseline_and_model_runs_see_the_same_faults(need_sustaindc, tmp_path):
    """The weather, utilization, chiller trips and running capacity of every 15 minutes do not depend on the
    controller: the baseline and a run with other setpoints see the same faults at the same times."""
    from hyperbolic.hall_run import FixedSetpointBaseline

    hours = hour_index(4, 20)  # through the first trip and its aftermath
    base = _run_controller(FixedSetpointBaseline(), hours, tmp_path, "base")
    model = _run_controller(_scripted_controller(), hours, tmp_path, "model")
    assert len(base) == len(model) == hours
    assert any(s["decision"]["setpoint_c"] != 18.0 for s in model)  # the runs did differ in control
    for a, b in zip(base, model):
        oa, ob = a["outcome"], b["outcome"]
        for k in ("faults", "chillers", "capacity_kw_min", "util", "outdoor_c"):
            assert oa[k] == ob[k], (a["step"], k)
        for k in ("outdoor_c", "wet_bulb_c", "outdoor_forecast_c", "it_utilization", "chillers", "capacity_kw"):
            assert a["state"][k] == b["state"][k], (a["step"], k)
    trip = base[hour_index(4, 12)]["outcome"]
    assert trip["faults"] == ["trip_1"]
    # CH-3 starts by itself 30 minutes after CH-1 trips: half capacity for two 15 minute steps.
    assert [c["CH-3"] for c in trip["chillers"]] == ["starting", "starting", "run", "run"]
    assert trip["capacity_kw_min"] == pytest.approx(round(base[0]["state"]["rated_kw"] / 2, 1), abs=0.1)


def test_hot_weather_and_the_spike_reach_the_inputs(need_sustaindc):
    from hyperbolic.hall_faults import FaultSchedule

    fs = default_schedule()
    plain = _sim(744, FaultSchedule([]))
    hot = _sim(744, fs)
    plain.start(), hot.start()
    h = fs.by_id("hot_weather").start_hour * 4 + 50
    assert hot.inputs(h)[0] - plain.inputs(h)[0] == pytest.approx(6.0)
    assert hot.inputs(h)[1] - plain.inputs(h)[1] == pytest.approx(6.0)
    s = fs.by_id("load_spike").start_hour * 4 + 8
    assert hot.inputs(s)[2] == pytest.approx(min(1.0, plain.inputs(s)[2] + 0.30))


def test_a_capacity_loss_warms_the_supply_air_whatever_the_setpoint(need_sustaindc):
    """With the standby failed, half capacity at peak load cannot hold the setpoint: the supply air rises,
    and asking for the minimum setpoint during the shortfall does not bring it down."""
    t2 = default_schedule().by_id("trip_2")
    runs = {}
    for low in (False, True):
        sim = _sim(t2.end_hour)
        sim.start()
        for h in range(t2.end_hour):
            out, _ = sim.step(15.0 if (low and h >= t2.start_hour + 1) else 18.0)
        runs[low] = out
    assert runs[False]["shortfall_kwh"] > 0 and runs[False]["max_inlet_c"] > 27.0
    assert runs[False]["supply_c"][-1] > 18.0
    assert runs[True]["supply_c"] == runs[False]["supply_c"]


# -- runner: chunks, resume, replay, budget -------------------------------------------------------------


def test_chunked_run_resumes_and_replays_exactly(need_sustaindc, tmp_path):
    from hyperbolic.hall_run import (HallWriter, RecordedFirst, ScriptedHallSupervisor, controller_from_manifest,
                                     load_jsonl, replay_hall, run_hall)

    d = tmp_path / "run"
    first = run_hall(_sim(40), _scripted_controller(), HallWriter(d), stop_after=15, log=lambda *_: None)
    assert not first["complete"] and first["stopped_for"] == "chunk" and first["steps"] == 15
    m = json.loads((d / "manifest.json").read_text())
    assert m["supervisor"]["scripted_faults"]["7"] == "out_of_range"
    faults = {int(k): v for k, v in m["supervisor"]["scripted_faults"].items()}
    ctl = controller_from_manifest(m, ScriptedHallSupervisor("opus", faults), load_jsonl(d / "calls.jsonl"))
    assert isinstance(ctl.supervisor, RecordedFirst)
    done = run_hall(_sim(40), ctl, HallWriter(d, resume=True), log=lambda *_: None)
    assert done["complete"] and done["steps"] == 40 and ctl.supervisor.recorded_used == 15
    steps = load_jsonl(d / "steps.jsonl")
    assert [s["step"] for s in steps] == list(range(40)) and len(load_jsonl(d / "calls.jsonl")) == 40
    assert steps[7]["decision"]["status"] == "clamped"
    rep = replay_hall(d)
    assert rep.deterministic and rep.steps == 40 and rep.identical == 40


def test_resume_refuses_a_changed_record(need_sustaindc, tmp_path):
    from hyperbolic.hall_run import HallWriter, ReplayMismatch, controller_from_manifest, load_jsonl, run_hall

    d = tmp_path / "run"
    run_hall(_sim(10), _scripted_controller(), HallWriter(d), stop_after=4, log=lambda *_: None)
    lines = (d / "steps.jsonl").read_text().splitlines()
    rec = json.loads(lines[2])
    rec["outcome"]["it_kwh"] += 1.0
    lines[2] = json.dumps(rec)
    (d / "steps.jsonl").write_text("\n".join(lines) + "\n")
    m = json.loads((d / "manifest.json").read_text())
    from hyperbolic.hall_run import ScriptedHallSupervisor

    ctl = controller_from_manifest(m, ScriptedHallSupervisor("opus"), load_jsonl(d / "calls.jsonl"))
    with pytest.raises(ReplayMismatch):
        run_hall(_sim(10), ctl, HallWriter(d, resume=True), log=lambda *_: None)


class _Pricey:
    """Replies like the scripted stand-in but reports tokens, so the budget is spent."""

    kind = "live"
    model_key = "opus"

    def call(self, step, request):
        return CallResult(json.dumps({"reason": "hold", "supply_air_setpoint_c": 18.0}), input_tokens=1000,
                          output_tokens=100, stop_reason="end_turn")


def test_budget_stops_the_run_cleanly_as_partial(need_sustaindc, tmp_path):
    from hyperbolic.hall_run import HallAgentController, HallWriter, RecordedFirst, load_jsonl, run_hall
    from hyperbolic.model import call_cost_usd

    per_call = call_cost_usd("opus", 1000, 100)
    ctl = HallAgentController(supervisor=RecordedFirst([], _Pricey(), "opus"), envelope=HallEnvelope(),
                              budget=Budget(limit_usd=0.12))
    res = run_hall(_sim(48), ctl, HallWriter(tmp_path / "r"), log=lambda *_: None)
    steps = load_jsonl(tmp_path / "r" / "steps.jsonl")
    assert res["budget_stopped"] and not res["complete"] and res["stopped_for"] == "budget"
    assert 0 < res["steps"] == len(steps) < 48 and res["calls"] == len(steps)
    assert res["cost_usd"] <= 0.12 and res["cost_usd"] == pytest.approx(per_call * len(steps), abs=1e-6)
    assert all(s["decision"]["status"] == "ok" for s in steps)  # no budget hour was simulated
