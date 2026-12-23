"""Lane 5: its horizon, its lasting and trial copies, and whole runs, on made up homes. No simulator."""

import copy
import dataclasses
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
import lane3  # noqa: E402
import lane5  # noqa: E402
import mpc  # noqa: E402
from annex96_fakes import FakeThermostat  # noqa: E402

LAWS = {"thermostat": {"kp": 0.01, "ki": 0.05, "dead_band": 0.5, "sum_limit": 10.0}}


@pytest.fixture(autouse=True)
def no_simulator(monkeypatch):
    monkeypatch.setattr(hs, "installed_packages", lambda: {})
    monkeypatch.setattr(hs, "code_state", lambda: ("0" * 40, True))
    monkeypatch.setattr(hs, "build_thermostat", FakeThermostat)
    monkeypatch.setattr(hs, "periodic_encoder", lambda: fakes.Encoder)
    monkeypatch.setattr(lane5, "replay_has_passed", lambda: True)
    torch.set_num_threads(1)  # as in a run


def begun(env=None, **changes):
    """Lane 5 at step 0 of a run, its information, and the environment it was made from."""
    env = env or fakes.neighborhood()
    controller = lane5.Lane5(LAWS, **changes)
    homes = tuple(b.name for b in env.buildings)
    info = hs.RunInfo(homes, env.steps, {b.name: hs.read_equipment(b) for b in env.buildings},
                      hs.lane_5_information(env, controller))
    controller.start(info)
    return controller, info, env


def shown(env):
    now = env.time_step
    seen = {b.name: dict(zip(fakes.NAMES + fakes.MORE_NAMES, map(float, b.observe(now)))) for b in env.buildings}
    target = env.buildings[0].district_load_target.district_load_target
    return hs.Shown(now, seen, hs.released_targets(target, now), {h: 0.1 for h in seen})


def drive(controller, env, hours):
    for _ in range(hours):
        out = controller.act(shown(env))
        env.step([[out.battery[b.name], out.heating[b.name]] for b in env.buildings])


# What it holds

def test_the_information_is_copies_only():
    controller, info, env = begun()
    held = info.lane_5_information
    assert not fp.shared(held, env)
    before = fp.fingerprint(env)
    for f in dataclasses.fields(held):
        value = getattr(held, f.name)
        if isinstance(value, np.ndarray) and value.dtype.kind == "f":
            value[...] = 7.0
    for m in held.models:
        m.battery.soc[:] = 0.7
        m.network._model_input[0][0] = 7.0
        m.network.linear.bias.data.fill_(7.0)
    assert fp.fingerprint(env) == before
    assert not fp.shared(controller.homes, held.models) and not fp.shared(controller.trials, controller.homes)


# The same optimizer, nothing to tune

def test_lane_5_is_lane_3s_optimizer_with_lane_3s_frozen_settings():
    controller = lane5.Lane5()
    assert type(controller.planner) is mpc.Planner
    assert controller.settings == {**lane3.FROZEN, "batteries_only": False}
    assert controller.planner.law == lane3.Lane3(**lane3.FROZEN).planner.law


def test_error_sizes_are_zero_and_no_home_is_ever_held_for_its_model():
    controller, _, _ = begun()
    view = controller.view(0)
    assert not view.error_high.any() and not view.error_low.any() and not view.miss.any()
    assert view.usable.all() and view.released.all()


def test_batteries_only_is_the_switch_and_not_the_margins():
    env = fakes.neighborhood()
    controller, _, env = begun(env, batteries_only=True, **{k: v for k, v in lane3.FROZEN.items()})
    assert controller.settings["batteries_only"] is True and controller.settings["margin_high"] == 0.5
    out = controller.act(shown(env))
    assert out.heating == {"a": 0.1, "b": 0.1} and out.events["homes_held_to_thermostat"] == 2
    assert out.events["homes_held_by_margins"] == 0


# The horizon

def blank_past_the_horizon(controller, now):
    """The same information with every hour past the horizon made unusable."""
    f, end = controller.future, now + mpc.HORIZON + 1
    changes = {}
    for name in ("outdoor", "sun", "target"):
        changes[name] = getattr(f, name).astype(float).copy()
        changes[name][end:] = np.nan
    for name in ("other", "solar", "setpoint", "inputs"):
        changes[name] = getattr(f, name).copy()
        changes[name][:, end:] = np.nan
    controller.future = dataclasses.replace(f, **changes)


def test_the_optimizer_reads_only_its_horizon():
    decisions = []
    for blank in (False, True):
        controller, _, env = begun(fakes.neighborhood(3))
        drive(controller, env, 20)
        if blank:
            blank_past_the_horizon(controller, 20)
        out = controller.act(shown(env))
        assert out.events["solve_status"] == "ok"
        decisions.append((out.battery, out.heating))
    assert decisions[0] == decisions[1]


def test_nothing_handed_to_the_optimizer_reaches_the_whole_run():
    controller, info, env = begun(fakes.neighborhood(3))
    view = controller.view(0)
    assert not fp.shared(view, controller.future)
    for f in dataclasses.fields(view):
        value = getattr(view, f.name)
        assert not isinstance(value, np.ndarray) or value.shape[-1] in (2, 24)
    assert view.temperature.rows.shape[1] == fakes.LOOKBACK + 24
    # The last hours of the run are planned with what is left of it, as in lane 3.
    assert [len(controller.view(t).target) for t in (47, 48, 60, 70)] == [24, 23, 11, 1]


# The lasting copies

def test_the_copies_follow_the_homes_exactly_on_their_own_state():
    controller, _, env = begun()
    made = np.random.default_rng(3)
    for t in range(1, env.steps):
        battery = dict(zip("ab", made.uniform(-0.25, 0.25, 2)))
        heating = dict(zip("ab", made.uniform(0, 1, 2)))
        env.step([[battery[h], heating[h]] for h in "ab"])
        controller.advance(battery, heating)
        for own, real in zip(controller.homes, env.buildings):
            assert own.indoor == real.indoor[t] and own.charge == real.store.soc[t]
            assert own.battery._efficiency_history[-1] == real.store._efficiency_history[-1]
            assert own.battery._capacity_history[-1] == real.store._capacity_history[-1]
    assert len({round(float(v), 3) for v in env.buildings[0].indoor[15:]}) > 10  # the temperature really moves


def test_the_copies_move_only_with_what_was_taken_and_are_never_corrected():
    controller, _, env = begun()
    drive(controller, env, 20)
    assert controller.now == 19  # the last action has not landed in them yet
    assert controller.largest_difference == {"indoor_c": 0.0, "battery_soc": 0.0}
    env.buildings[0].store.soc[20] += 1e-4  # the run does something the copies do not know of
    with pytest.raises(RuntimeError, match="battery_soc is off by"):
        controller.act(shown(env))


def test_an_action_changed_on_the_way_stops_the_run():
    controller, _, env = begun()
    drive(controller, env, 20)
    controller.act(shown(env))
    env.step([[0.2, 1.0], [0.2, 1.0]])
    with pytest.raises(RuntimeError, match="is off by"):
        controller.act(shown(env))


# Trials

def test_trying_plans_changes_neither_the_run_nor_the_lasting_copies():
    controller, _, env = begun()
    plain, checked = controller.planner.decide, []

    def watched(s, view):
        before = fp.fingerprint(env, controller.homes), fp.random_states()
        out = plain(s, view)
        checked.append(before == (fp.fingerprint(env, controller.homes), fp.random_states()))
        return out

    controller.planner.decide = watched
    drive(controller, env, 24)
    assert checked == [True] * 24


@pytest.mark.parametrize("hours", [3, 13, 20])
def test_a_trial_gives_what_the_lasting_copies_then_do(hours):
    """Before, across and after the warm up: several plans at once against each plan carried out for real."""
    controller, info, env = begun(fakes.neighborhood(3))
    drive(controller, env, hours)
    controller.advance(*controller.taken)
    view, ahead = controller.view(hours), 12
    made = np.random.default_rng(5)
    heating, battery = made.uniform(0, 1, (3, 2, ahead)), made.uniform(-0.25, 0.25, (3, 2, ahead))
    battery[0], battery[1] = 0.25, -0.25  # into the limits at both ends
    thermal, store = view.temperature.start(), view.battery.at(np.array([[h.charge for h in controller.homes]] * 3))
    trial = []
    for k in range(ahead):
        used = heating[:, :, k] * 4.0 if hours + 1 + k > 14 else np.repeat(view.warm_up_heat[None, :, k], 3, 0)
        thermal, indoor = view.temperature.step(thermal, k, used * view.cop[:, k])
        store, charge, moved = view.battery.step(store, battery[:, :, k] * 10.0)
        trial.append((indoor, charge, moved))
    for plan in range(3):
        real = copy.deepcopy(controller)
        for k in range(ahead):
            sent = trial[k][2][plan] / 10.0  # the optimizer sends what would move, not what it asked for
            real.advance(dict(zip("ab", sent)), dict(zip("ab", heating[plan, :, k])))
            for i, home in enumerate(real.homes):
                assert trial[k][0][plan, i] == home.indoor and trial[k][1][plan, i] == home.charge
                assert np.float32(trial[k][2][plan, i]) == home.battery.electricity_consumption[hours + 1 + k]


def test_the_same_heating_gives_the_same_numbers_however_many_plans_are_tried():
    controller, _, env = begun(fakes.neighborhood(3))
    drive(controller, env, 20)
    controller.advance(*controller.taken)
    heat = np.random.default_rng(6).uniform(0, 12, (25, 2, 12))
    heat[7] = heat[0]
    heat[9, :, :6] = heat[0, :, :6]

    def rolled(plans):
        temperature = controller.view(20).temperature
        state, out = temperature.start(), []
        for k in range(12):
            state, indoor = temperature.step(state, k, plans[:, :, k])
            out.append(indoor)
        return np.stack(out, 2)

    together = rolled(heat)
    assert (together[7] == together[0]).all() and (together[9, :, :6] == together[0, :, :6]).all()
    assert (together[9, :, 6:] != together[0, :, 6:]).any()
    for i in (0, 9, 24):
        assert (rolled(heat[i:i + 1])[0] == together[i]).all()


def test_the_networks_are_only_ever_asked_about_one_plan():
    controller, _, env = begun()
    sizes = set()
    for network, _ in controller.trials:
        forward = network.forward
        network.forward = lambda x, h, forward=forward: sizes.add((len(x), torch.is_grad_enabled())) or forward(x, h)
    drive(controller, env, 3)
    assert sizes == {(1, True)}


# Whole runs

class Glued(lane5.Lane5):
    """Lane 5's copies and checks on idle batteries and the thermostat's heating, for tests that need no plan."""

    def begin(self, info):
        super().begin(info)
        self.planner.decide = lambda shown, view: hs.Decision(dict.fromkeys(self.names, 0.0), dict(shown.thermostat))


@pytest.mark.parametrize("what, gap", [("indoor", 1e-3), ("soc", 1e-3)])
def test_the_last_hour_is_compared_too_although_nothing_is_decided_in_it(tmp_path, what, gap):
    def start(last=None):
        env = fakes.neighborhood()
        step = env.step

        def stepped(actions):
            out = step(actions)
            if env.time_step == last:
                home = env.buildings[1]
                (home.indoor if what == "indoor" else home.store.soc)[last] += gap
                return ([list(map(float, b.observe(last))) for b in env.buildings], *out[1:])
            return out

        env.step = stepped
        return env

    made = hs.run(Glued(LAWS), tmp_path / "good.jsonl", start=start)
    assert made["checks"]["hours_compared"] == 48 and made["checks"]["homes"] == 2
    with pytest.raises(RuntimeError, match="step 47, b: .* is off by"):
        hs.run(Glued(LAWS), tmp_path / "bad.jsonl", start=lambda: start(47))
    assert not hs.check_path(tmp_path / "bad.jsonl").exists()
    with pytest.raises(ValueError):  # and the log it leaves is not a whole one
        hs.read_log(tmp_path / "bad.jsonl")


def test_a_run_through_the_harness_twice_the_same_with_nothing_cut(tmp_path):
    results = [hs.run(lane5.Lane5(LAWS), tmp_path / f"{x}.jsonl", start=fakes.neighborhood) for x in "ab"]
    for r in results:
        assert json.loads(hs.check_path(r["path"]).read_text()) == {
            "log": r["path"].name, "log_sha256": r["sha256"], "hours_compared": 48, "homes": 2,
            "largest_difference": {"indoor_c": 0.0, "battery_soc": 0.0}, "tolerance": 1e-6}
    assert results[0]["path"].read_bytes() == results[1]["path"].read_bytes()
    log = hs.read_log(results[0]["path"])
    assert log["header"]["lane"] == 5
    assert [r["solve_status"] for r in log["hour_rows"]] == ["ok"] * 47 + [None]
    rows = [r for r in log["home_rows"] if r["battery_action_requested"] is not None]
    assert all(r["battery_action_requested"] == r["battery_action_applied"] for r in rows)
    assert all(r["heating_action_requested"] == r["heating_action_applied"] for r in rows)
    assert any(abs(r["battery_action_applied"]) > 0.01 for r in rows)
    assert any(r["heating_action_applied"] != r["shown_thermostat_heating"] for r in rows)


def test_lane_5_does_not_run_without_a_replay_of_this_very_code(tmp_path, monkeypatch):
    monkeypatch.undo()
    path = tmp_path / "proof.json"
    assert not lane5.replay_has_passed(path)
    for passed, code, answer in ((True, lane5.code_hash(), True), (False, lane5.code_hash(), False),
                                 (True, "0" * 64, False)):
        path.write_text(json.dumps({"replay": {"passed": passed, "code_sha256": code}}))
        assert lane5.replay_has_passed(path) is answer
    monkeypatch.setattr(lane5, "replay_has_passed", lambda: False)
    with pytest.raises(RuntimeError, match="before the replay check has passed"):
        lane5.Lane5(LAWS).start(None)
