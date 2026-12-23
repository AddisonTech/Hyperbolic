"""The replay that lane 5 has to pass, on a recorded run of made up homes. No simulator."""

import json
import sys
from pathlib import Path

import numpy as np
import pytest
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent)]

import annex96_lane5_fakes as fakes  # noqa: E402
import fingerprint as fp  # noqa: E402
import harness as hs  # noqa: E402
import lane5  # noqa: E402
import prove_lane5 as prove  # noqa: E402
from annex96_fakes import FakeThermostat  # noqa: E402
from lane1 import Lane1  # noqa: E402
from test_annex96_lane5 import begun, drive, shown  # noqa: E402

LAWS = {"thermostat": {"kp": 0.01, "ki": 0.05, "dead_band": 0.5, "sum_limit": 10.0}}


@pytest.fixture(autouse=True)
def no_simulator(monkeypatch):
    monkeypatch.setattr(hs, "installed_packages", lambda: {})
    monkeypatch.setattr(hs, "code_state", lambda: ("0" * 40, True))
    monkeypatch.setattr(hs, "build_thermostat", FakeThermostat)
    monkeypatch.setattr(hs, "periodic_encoder", lambda: fakes.Encoder)
    monkeypatch.setattr(lane5, "replay_has_passed", lambda: True)
    torch.set_num_threads(1)


@pytest.mark.parametrize("hours", [5, 20])
def test_every_plan_that_was_tried_is_what_the_simulator_makes_of_it(hours):
    controller, _, env = begun(fakes.neighborhood(3))
    drive(controller, env, hours)
    tried = prove.Tried(controller.planner)
    before = fp.fingerprint(env)
    controller.act(shown(env))
    assert {p[0] for p in tried.plans} == {"thermostat path", "candidate", "slope"} and len(tried.plans) > 60
    assert tried.on_the_path > 0 and tried.off_the_path == 0.0
    for kind, heating, battery, indoor, charge, energy in tried.plans:
        real = prove.carried_out(env, heating, battery)
        assert (real[0] == indoor).all()
        if kind != "slope":
            assert (real[1] == charge).all() and (real[2] == energy.astype("float32")).all()
    heating[0, 12] = 1.0 - heating[0, 12]  # another plan is not taken for this one
    assert not (prove.carried_out(env, heating, battery)[0] == indoor).all()
    assert fp.fingerprint(env) == before


def test_every_quantity_is_counted_and_the_difference_without_rounding_is_kept_apart(tmp_path, monkeypatch):
    path, plans = tmp_path / "one.jsonl", []
    controller = lane5.Lane5(LAWS)
    act = controller.act

    def watched(shown):
        tried = prove.Tried(controller.planner) if not plans else watched.tried
        watched.tried, tried.plans = tried, []
        out = act(shown)
        plans.append(tried.plans)
        return out

    controller.act = watched
    hs.run(controller, path, start=fakes.neighborhood)
    monkeypatch.setattr(prove.runner, "start", fakes.neighborhood)
    decisions = {step: plans[step] for step in (3, 9)}
    tried = [p for step in decisions for p in decisions[step]]
    with_battery = [p for p in tried if p[0] != "slope"]
    assert 0 < len(with_battery) < len(tried)
    found = prove.put_together([prove.against_the_simulator((path, {step: p})) for step, p in decisions.items()])
    assert sum(found["plans"].values()) == len(tried)
    assert found["plans_compared"] == {"indoor_c": len(tried), "battery_soc": len(with_battery),
                                       "battery_kwh": len(with_battery)}
    assert found["largest_difference_in_any_hour"] == {"indoor_c": 0.0, "battery_soc": 0.0, "battery_kwh": 0.0}
    apart = found[prove.UNROUNDED]
    lost = max(float(np.abs(p[5] - p[5].astype("float32")).max()) for p in with_battery)
    assert apart["plans_compared"] == len(with_battery) and apart["largest_difference_in_any_hour"] == lost > 0.0


@pytest.mark.parametrize("off", [0.0, 1e-7])  # less than lane 5's own limit, which would end the run
def test_the_plan_of_every_decision_in_the_stretch_is_compared_the_last_one_included(tmp_path, monkeypatch, off):
    hours, observe = 16, fakes.Home.observe

    def seen(home, t):
        row = [float(v) for v in observe(home, t)]
        row[fakes.NAMES.index("indoor_dry_bulb_temperature")] += off if t == hours else 0.0
        return row

    monkeypatch.setattr(fakes.Home, "observe", seen)
    monkeypatch.setattr(prove, "STRETCH_HOURS", hours)
    monkeypatch.setattr(prove, "FOLDER", tmp_path)
    monkeypatch.setattr(prove.runner, "start", fakes.neighborhood)
    monkeypatch.setattr(prove, "trial_plans", lambda path, plans: {"largest_difference_in_any_hour": {}})
    found = prove.stretch("one")
    assert len(found["hours"]) == len(found["sent_plans_off_by"]) == hours
    assert found["sent_plans_off_by"][:-1] == [[0.0, 0.0]] * (hours - 1)
    assert found["sent_plans_off_by"][-1] == [pytest.approx(off, rel=1e-6), 0.0]
    both = prove.in_the_stretch([found, found])
    assert both["sent_plans_compared_each"] == hours
    assert both["passed"] is (off == 0.0)


def test_the_replay_repeats_a_recorded_run_and_notices_a_changed_one(tmp_path):
    made = hs.run(Lane1(), tmp_path / "one.jsonl", start=fakes.neighborhood)
    log = hs.read_log(made["path"])
    found = prove.replay(log, fakes.neighborhood(), LAWS)
    assert found["hours"] == 48 and found["homes"] == 2
    assert found["largest_difference"]["indoor_c"] == found["largest_difference"]["battery_soc"] == 0.0
    assert prove.replay_passes(found, hours=48, homes=2)
    row = log["home_rows"][2 * 20]
    row["heating_action_applied"] = 0.0 if row["heating_action_applied"] > 0.5 else 1.0
    changed = prove.replay(log, fakes.neighborhood(), LAWS)
    assert changed["largest_difference"]["indoor_c"] > 1e-6 and not prove.replay_passes(changed, hours=48, homes=2)


def test_the_replay_is_held_to_the_first_parts_logs_whatever_the_results_file_says(tmp_path, monkeypatch):
    proven = json.loads(lane5.PROOF.read_text())["replay"]["lanes"]
    assert prove.PART_1_LOGS == {int(lane): r["log_sha256"] for lane, r in proven.items()}
    official = json.loads((ROOT / "annex96" / "january_results.json").read_text())["lanes"]
    assert not set(prove.PART_1_LOGS.values()) & {r["log_sha256"] for r in official.values()}
    monkeypatch.setattr(hs, "RUNS", tmp_path)
    monkeypatch.setattr(prove.runner, "start", fakes.neighborhood)
    monkeypatch.setattr(prove, "weights_differ", lambda env: 0)
    made = hs.run(Lane1(), tmp_path / "lane1_a.jsonl", start=fakes.neighborhood)
    with pytest.raises(SystemExit, match="first part"):
        prove.replay_lane(1)
    monkeypatch.setattr(prove, "PART_1_LOGS", {1: made["sha256"]})
    found = prove.replay_lane(1)
    assert found["log_sha256"] == made["sha256"] and prove.replay_passes(found, hours=48, homes=2)


def test_a_new_record_keeps_the_one_it_replaces():
    first = prove.with_record({}, "replay", {"passed": True, "code_commit": "a"})
    assert first == {"replay": {"passed": True, "code_commit": "a"}}
    second = prove.with_record(first, "replay", {"passed": False, "code_commit": "b"})
    third = prove.with_record(second, "stretch", {"passed": True})
    assert third == {"replay": {"passed": False, "code_commit": "b"}, "stretch": {"passed": True},
                     "earlier": [{"proof": "replay", "passed": True, "code_commit": "a"}]}


@pytest.mark.parametrize("fails", [None, "replay"])
def test_proofs_named_together_share_a_commit_and_stop_at_the_first_that_fails(tmp_path, monkeypatch, fails):
    file, ran = tmp_path / "proof.json", []
    file.write_text(json.dumps({"replay": {"passed": True, "code_commit": "before"}}))
    unwritten = file.read_bytes()

    def one(proof, commit):
        assert file.read_bytes() == unwritten  # the tree stays clean until the last one is done
        ran.append((proof, commit))
        return {"passed": proof != fails}

    monkeypatch.setattr(lane5, "PROOF", file)
    monkeypatch.setattr(prove, "prove", one)
    assert prove.main(["replay", "stretch"]) == (1 if fails else 0)
    names = ["replay"] if fails else ["replay", "stretch"]
    assert ran == [(name, "0" * 40) for name in names]
    written = json.loads(file.read_text())
    assert set(written) == {*names, "earlier"} and written["replay"]["passed"] is (fails is None)
    assert written["earlier"] == [{"proof": "replay", "passed": True, "code_commit": "before"}]
