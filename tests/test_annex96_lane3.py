"""The optimizer lanes 3 and 5 share, and lane 3's models and forecasts, on small made up homes. No simulator."""

import ast
import copy
import json
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(Path(__file__).parent)]

import harness as hs  # noqa: E402
import lane3  # noqa: E402
import mpc  # noqa: E402
from annex96_fakes import NAMES, FakeEnv, FakeHome, FakeThermostat  # noqa: E402

SETTINGS = {"margin_high": 1.0, "margin_low": 1.0, "surprise_c": 5.0, "heat_price": 0.03, "stored_value": 0.03,
            "tomorrow_weight": 0.5}
BATTERIES_ONLY = {**SETTINGS, "margin_high": 100.0, "margin_low": 100.0}
SIZE = {"battery_kwh": 10.0, "battery_kw": 2.5, "battery_depth_of_discharge": 0.9, "battery_charge_at_start": 0.0,
        "heat_pump_kw": 4.0, "solar_kw": 5.0}
HOME = {"indoor": [0.9, 0.0, 0.0], "heat": [0.1, 0.0, 0.0], "outdoor": [0.05, 0.0, 0.0], "sun": [0.0, 0.0, 0.0],
        "constant": 1.0, "inverse_cop": [0.3, 0.0], "standby_loss": 0.001, "efficiency_by_power": [0.95] * 11,
        "power_by_charge": [1.0] * 17 + [0.8, 0.6, 0.4, 0.2], "usable": True, "error_high_c": [0.5] * 24,
        "error_low_c": [0.5] * 24}
LAW = {"kp": 0.01, "ki": 0.05, "dead_band": 0.5, "sum_limit": 10.0}
MORE_NAMES = ["heating_demand"] + [f"{n}_predicted_{i}" for n in (lane3.OUTDOOR, lane3.SUN) for i in (2, 3)]


def parameters(homes="ab", **changes):
    return {"thermostat": LAW, "target_slope": -1.0, "solar_ratio": 0.6,
            "homes": {h: {**copy.deepcopy(HOME), **changes} for h in homes}}


def observed(indoor=21.0, soc=0.5, load=2.0, heat=0.0, solar=0.0, battery=0.0, outdoor=0.0):
    return {"indoor_dry_bulb_temperature": indoor, "indoor_dry_bulb_temperature_heating_set_point": 20.0,
            "electrical_storage_soc": soc, "non_shiftable_load": load, "dhw_electricity_consumption": 0.0,
            "cooling_electricity_consumption": 0.0, "solar_generation": solar, "heating_demand": heat / 0.3,
            "heating_electricity_consumption": heat, "electrical_storage_electricity_consumption": battery,
            "net_electricity_consumption": load + heat + battery - solar,
            **{f"{n}{x}": v for n, v in ((lane3.OUTDOOR, outdoor), (lane3.SUN, 0.0))
               for x in ("", "_predicted_1", "_predicted_2", "_predicted_3")}}


def planner(view, step=30, homes=None, targets=None, asked=None, sizes=None, settings=SETTINGS, only=False):
    """A planner that has taken in one hour, ready to plan, and what it was shown."""
    homes = homes or {"a": observed(), "b": observed()}
    p = mpc.Planner(settings, mpc.Law(**LAW), only)
    p.start(hs.RunInfo(tuple(homes), 72, {h: {**SIZE, **(sizes or {})} for h in homes}))
    shown = hs.Shown(step, homes, targets or {1: 5.0, 2: 5.0}, asked or {h: 0.0 for h in homes})
    p.observe(shown, view)
    return p, shown


class Room:
    """A temperature model that is not lane 3's: it bends, and it lives behind the same two calls."""

    def __init__(self, indoor):
        self.indoor = np.array(indoor, float)

    def start(self):
        return self.indoor

    def step(self, state, k, delivered):
        state = state + 0.1 * delivered - 0.02 * (state - 18) - 0.001 * delivered ** 2
        return state, state


def battery_for(homes=2, **sizes):
    size = {**SIZE, **sizes}
    models = lane3.Models(parameters("abcdefgh"[:homes]), "abcdefgh"[:homes])
    return lane3.Battery(models, np.full(homes, size["battery_kwh"]), np.full(homes, size["battery_kw"]),
                         np.full(homes, 1 - size["battery_depth_of_discharge"]))


def view(homes=2, hours=24, target=5.0, other=2.0, solar=0.0, indoor=21.0, **changes):
    full = (homes, hours)
    base = mpc.View(
        other=np.full(full, other), solar=np.broadcast_to(solar, full).astype(float), setpoint=np.full(full, 20.0),
        target=np.full(hours, target), released=np.ones(hours, bool), cop=np.full(full, 3.0),
        warm_up_heat=np.zeros(full), error_high=np.full((homes, 24), 0.5), error_low=np.full((homes, 24), 0.5),
        miss=np.zeros(homes), usable=np.ones(homes, bool), temperature=Room([indoor] * homes),
        battery=battery_for(homes))
    return replace(base, **changes)


# What each file may use

@pytest.mark.parametrize("name, allowed", [
    ("lane3.py", {"__future__", "json", "math", "pathlib", "typing", "numpy", "harness", "mpc", "scorer"}),
    ("mpc.py", {"__future__", "time", "dataclasses", "typing", "numpy", "scipy", "scipy.optimize", "harness",
                "scorer"})])
def test_imports_are_only_these(name, allowed):
    text = (ROOT / "annex96" / name).read_text()
    found = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module)
    assert found <= allowed
    assert not any(word in text for word in ("__import__", "importlib", "import citylearn", "schema.json", ".csv"))


def test_lane_3_reads_only_its_parameter_file():
    text = (ROOT / "annex96" / "lane3.py").read_text()
    assert text.count("read_text") == 1 and "open(" not in text and "read_bytes" not in text
    assert lane3.PARAMETERS.name == "lane3_parameters.json"
    assert "lane_5_information" not in text


def test_the_optimizer_does_not_know_which_lane_it_serves():
    text = (ROOT / "annex96" / "mpc.py").read_text()
    assert "lane_5_information" not in text and "import lane3" not in text and "perf_counter() -" in text
    assert "time_limit" not in text  # the clock is only read for the timing file


# The heating floor

def test_the_floor_is_the_thermostat_below_20_and_nothing_at_20_or_above():
    assert mpc.heating_floor(0.1, 0.4, 19.99) == 0.4
    assert mpc.heating_floor(0.6, 0.4, 19.99) == 0.6
    assert mpc.heating_floor(0.1, 0.4, 20.0) == 0.1
    assert mpc.heating_floor(np.zeros(2), np.array([0.4, 0.4]), np.array([19.0, 21.0])).tolist() == [0.4, 0.0]


def test_a_cold_home_never_gets_less_than_its_thermostat_asks_for_whatever_the_solver_says():
    v = view(target=0.5, indoor=19.0)  # far too much load, so the plan wants heating off
    p, shown = planner(v, homes={"a": observed(19.0), "b": observed(19.0)}, asked={"a": 0.06, "b": 0.06},
                       targets={1: 0.5, 2: 0.5})
    out = p.decide(shown, v)
    assert out.events["solve_status"] == "ok" and all(out.heating[h] >= 0.06 for h in "ab")
    path = p.roll(v, np.zeros((1, 2, 24)), np.zeros((1, 2, 24)))
    before = np.concatenate([np.full((1, 2, 1), 19.0), path.indoor[:, :, :-1]], 2)
    assert (path.heat[before < 20] >= (path.request * 4.0)[before < 20] - 1e-12).all()


# Batteries: one signed action that can really happen

def test_charging_and_discharging_in_the_same_hour_becomes_one_signed_action(monkeypatch):
    v = view()
    p, shown = planner(v)

    def both(self, program, drawing, loose):
        x = np.zeros(program.columns)
        x[:program.n], x[program.n:2 * program.n] = 2.0, 0.5  # 2 in and 0.5 out, in every home and hour
        self.iterations += 1
        return x

    monkeypatch.setattr(mpc.Planner, "solve", both)
    battery, _, _ = p.plan(shown, v)
    heat, planned = p.previous
    # 1.5 in, until full. Charge and load are worked out again from that one number.
    charge, store = np.full(2, 0.5), battery_for()
    path = p.roll(v, heat[None], planned[None])
    again = p.roll(v, np.zeros((1, 2, 24)), np.full((1, 2, 24), 1.5))
    for k in range(24):
        charge, _, moved = store.step(charge, np.full(2, 1.5))
        assert again.battery[0, :, k] == pytest.approx(moved) and again.charge[0, :, k] == pytest.approx(charge)
    assert again.battery[0, 0, 0] == 1.5 and again.battery.max() <= 1.5
    assert np.allclose(path.net, v.other + path.heat + path.battery - v.solar)
    assert abs(battery["a"]) <= 0.15 + 1e-12


def test_every_plan_keeps_the_battery_and_the_envelope_in_every_hour():
    solar = np.concatenate([np.zeros(8), np.full(8, 6.0), np.zeros(8)])
    v = view(solar=solar, target=1.0)
    p, _ = planner(v, targets={1: 1.0, 2: 1.0})
    p.plan(hs.Shown(30, {"a": observed(), "b": observed()}, {1: 1.0, 2: 1.0}, {"a": 0.0, "b": 0.0}), v)
    rough = np.random.default_rng(0).uniform(-6, 6, (5, 2, 24))
    path = p.roll(v, np.abs(rough), rough)
    need = np.maximum(v.other + path.heat - v.solar, 0)
    before = np.concatenate([np.broadcast_to(p.spare[None, :, None], (5, 2, 1)), need[:, :, :-1]], 2)
    out = np.maximum(-path.battery, 0)
    assert (out <= need + 1e-12).all() and (out <= before + 1e-12).all()  # never into the grid, by either hour
    assert (np.abs(path.battery) <= 2.5 + 1e-12).all()
    assert (path.charge <= 1 + 1e-12).all() and (path.charge >= 0.1 * 0.99 - 0.02).all()


def test_the_battery_model_stops_at_full_at_the_lowest_charge_and_at_the_power_curve():
    b = battery_for(1)
    charge, _, moved = b.step(np.array([0.5]), np.array([2.0]))
    assert moved[0] == 2.0 and charge[0] == pytest.approx(0.5 * 0.999 + 2 * 0.95 / 10)
    charge, _, moved = b.step(np.array([0.5]), np.array([-2.0]))
    assert moved[0] == -2.0 and charge[0] == pytest.approx(0.5 * 0.999 - 2 / 0.95 / 10)
    assert b.step(np.array([1.0]), np.array([2.5]))[2][0] == pytest.approx(0.01)  # room is the standby loss
    assert b.step(np.array([0.1]), np.array([-2.5]))[2][0] == pytest.approx(0.0)
    assert b.step(np.array([0.05]), np.array([-2.5]))[2][0] == 0.0  # below its lowest charge, as at the start
    assert b.step(np.array([0.95 / 0.999]), np.array([-2.5]))[2][0] == pytest.approx(-2.5 * 0.4)


# Demand that is not real never decides

def test_load_that_only_the_relaxed_program_imagines_is_never_ranked():
    """Solar covers the homes with no room to charge: the real floored load is 0. The target is 5. The relaxed
    program may put load between 0 and the straight line, so it can claim to be nearer the target than it is."""
    v = view(solar=np.full((2, 24), 3.0), target=2.0, other=2.0)
    homes = {"a": observed(soc=1.0, solar=3.0), "b": observed(soc=1.0, solar=3.0)}
    p, shown = planner(v, homes=homes, targets={1: 2.0, 2: 2.0})
    seen, plain = [], mpc.Planner.solve

    def watched(self, program, drawing, loose):
        x = plain(self, program, drawing, loose)
        seen.append((program, x, loose.any()))
        return x

    p.solve = watched.__get__(p)
    p.plan(shown, v)
    program, x, _ = next(s for s in seen if s[2])
    imagined = x[5 * program.n:6 * program.n].reshape(program.shape)
    real = np.maximum(program.net(x), 0)
    assert (imagined - real).max() > 0.05  # the relaxed program does invent demand here
    heat, battery = p.previous
    path = p.roll(v, heat[None], battery[None])
    assert path.load[0] == pytest.approx(np.maximum(v.other + path.heat[0] + path.battery[0] - v.solar, 0).sum(0))
    reference = p.roll(v, np.zeros((1, 2, 24)), np.zeros((1, 2, 24)), follow=True)
    assert p.value(v, path)[0] <= p.value(v, reference)[0]


def test_a_program_that_lies_about_load_changes_nothing(monkeypatch):
    v = view()
    results = []
    for lie in (0.0, 1e6):
        p, shown = planner(v)
        plain = mpc.Planner.solve

        def lying(self, program, drawing, loose, lie=lie):
            x = plain(self, program, drawing, loose).copy()
            x[5 * program.n:] += lie  # loads, C outside and gaps
            return x

        p.solve = lying.__get__(p)
        results.append(p.plan(shown, v))
    assert results[0] == results[1]


# The objective

def test_a_day_past_the_horizon_counts_only_its_own_hours():
    """Step 30 is hour 7 of day 2. 17 hours of day 2 are ahead, and 7 of day 3."""
    v = view(target=10.0, released=np.arange(24) < 17)
    p, shown = planner(v, targets={1: 10.0, 2: 10.0})
    p.today = [0.1] * 7
    p.day, p.weight = np.arange(31, 55) // 24, np.where(v.released, 1.0, 0.5)
    load = np.full((1, 24), 12.0)  # 20 percent over
    days = list(p.counted_days(v, load))
    assert [(int(inside.sum()), w, count) for inside, w, count, _ in days] == [(17, 1.0, 24), (7, 0.5, 7)]
    assert days[0][3][0] == pytest.approx((7 * 0.01 + 17 * 0.04) / 24) and days[1][3][0] == pytest.approx(0.04)
    slopes = p.day_slopes(v, load[0])
    assert slopes[-1] == pytest.approx(0.5 / np.sqrt(0.04 + 0.05 ** 2))
    p.price, p.low, p.high = np.zeros(24), np.full((2, 24), 0.0), np.full((2, 24), 99.0)
    p.reference_heat = np.zeros((2, 24))
    names = ("wanted", "heat", "battery", "charge", "indoor", "request", "net")
    path = mpc.Path(**{k: np.zeros((1, 2, 24)) for k in names}, load=load)
    first, second = days[0][3][0], days[1][3][0]
    assert p.value(v, path)[0] == pytest.approx(np.sqrt(first + 0.0025) + 0.5 * 7 / 24 * np.sqrt(second + 0.0025))


def test_the_last_hours_of_a_run_are_planned_with_what_is_left():
    v = view(hours=1)
    p, shown = planner(v, step=70, targets={1: 5.0, 2: 5.0, 3: 5.0})
    assert p.decide(shown, v).events["solve_status"] == "ok"


def test_the_straight_pieces_meet_the_square():
    for gap in mpc.BREAKS[1:]:
        filled = np.clip(gap - mpc.BREAKS[:-1], 0, np.diff(mpc.BREAKS))
        assert filled @ mpc.PIECES == pytest.approx(gap ** 2)


def test_below_the_target_batteries_charge_and_above_it_they_discharge():
    for target, sign in ((8.0, 1), (2.0, -1)):
        v = view(hours=1, target=target, usable=np.zeros(2, bool))
        p, shown = planner(v, targets={1: target, 2: target})
        out = p.decide(shown, v)  # only one hour ahead, so nothing is worth waiting for
        assert out.events["solve_status"] == "ok" and np.sign(sum(out.battery.values())) == sign
        assert all(b * sign >= 0 for b in out.battery.values())


# Comfort

def test_the_margin_is_never_less_than_a_tenth_of_a_degree():
    v = view(error_high=np.zeros((2, 24)), error_low=np.zeros((2, 24)))
    p, shown = planner(v)
    p.plan(shown, v)
    assert (p.high == np.maximum(23.9, p.reference_indoor)).all()
    assert (p.low == np.minimum(20.1, p.reference_indoor)).all()
    p, shown = planner(view())
    p.plan(shown, view())
    assert (p.high == np.maximum(23.5, p.reference_indoor)).all()
    assert mpc.BUFFER_C == 0.1 and "BUFFER_C" not in SETTINGS


def test_planned_temperatures_past_a_limit_are_reported_apart_from_measured_ones():
    assert set(hs.EVENT_COLUMNS) >= {"plan_past_limits_home_hours", "plan_past_limits_degree_hours",
                                     "plan_added_home_hours_outside_band", "homes_held_to_thermostat",
                                     "simplex_iterations"}
    v = view()
    p, shown = planner(v)
    p.plan(shown, v)
    path = p.roll(v, np.zeros((1, 2, 24)), np.zeros((1, 2, 24)))
    path.indoor[:] = 25.0
    p.reference_indoor = np.full((2, 24), 22.0)
    p.low, p.high = np.full((2, 24), 20.5), np.full((2, 24), 23.5)
    _, _, events = p.send(shown, path)
    assert events["plan_past_limits_home_hours"] == 48 and events["plan_past_limits_degree_hours"] == pytest.approx(72)
    assert events["plan_added_home_hours_outside_band"] == 48


@pytest.mark.parametrize("why", ["margins", "surprise", "unusable"])
def test_a_home_held_to_the_thermostat_gets_exactly_its_request(why):
    asked = {"a": 0.12345678901234567, "b": 0.2345678901234567}
    changes = {"unusable": {"usable": np.array([False, True])}, "surprise": {"miss": np.array([5.1, 0.0])},
               "margins": {"error_high": np.array([[4.0] * 24, [0.5] * 24])}}[why]
    v = view(target=30.0, indoor=21.0, **changes)
    p, shown = planner(v, targets={1: 30.0, 2: 30.0}, asked=asked)
    out = p.decide(shown, v)
    assert out.heating["a"] == asked["a"] and out.heating["b"] != asked["b"]  # b is raised toward the target
    assert out.events["homes_held_to_thermostat"] == 1
    if why == "surprise":  # and stays there when the next hours are as expected
        p.observe(shown, view())
        assert p.surprised.tolist() == [True, False]


# Which part of a program's answer is accepted

def four_homes(**changes):
    """Four homes at 21 C, 4 kWh short of the target in every hour, with batteries that hold nothing back."""
    names = "abcd"
    v = view(homes=4, target=16.0, **{"battery": battery_for(4), **changes})
    p, shown = planner(v, homes={h: observed() for h in names}, targets={1: 16.0, 2: 16.0})
    p.plan(shown, v)  # sets up the hour: limits, prices and the thermostat path
    p.counts = dict.fromkeys(mpc.COUNTS, 0)
    start = p.roll(v, np.zeros((1, 4, 24)), np.zeros((1, 4, 24)))
    return p, v, start, p.value(v, start)[0]


def overheating_a():
    """A program's answer that is good for b, c and d, takes a far past 24 C, and charges the batteries a little."""
    heat = np.full((4, 24), 0.35)
    heat[0] = 4.0
    return heat, np.full((4, 24), 0.2)


def test_one_home_past_its_limits_no_longer_blocks_the_others_or_the_batteries():
    p, v, start, worth = four_homes()
    heat, battery = overheating_a()
    steps = np.array(mpc.STEPS)[:, None, None]
    assert (p.value(v, p.roll(v, start.heat + steps * heat, steps * battery)) > worth).all()  # the first rule: nothing
    plan, better = p.accept(v, start, worth, heat, battery)
    assert better < worth and better == pytest.approx(p.value(v, plan)[0], rel=1e-12)
    assert (plan.heat[0, 0] == start.heat[0, 0]).all()  # a is left alone
    assert all(plan.heat[0, h].sum() > start.heat[0, h].sum() for h in (1, 2, 3))
    assert plan.battery[0].sum() > 0
    assert p.counts["battery_steps_accepted"] == 1 and p.counts["heating_steps_accepted"] == 3
    assert p.counts["rejected_for_comfort"] == 2  # a's heating, and the joint step
    assert p.counts["joint_steps_accepted"] == p.counts["passes_accepting_nothing"] == 0


def test_a_battery_change_is_accepted_when_no_heating_is():
    p, v, start, worth = four_homes()
    plan, better = p.accept(v, start, worth, np.full((4, 24), 4.0), np.full((4, 24), 0.2))
    assert better < worth and (plan.heat == start.heat).all() and (plan.battery > 0).any()
    assert p.counts["battery_steps_accepted"] == 1 and p.counts["heating_steps_accepted"] == 0


def test_every_accepted_plan_can_happen_and_lowers_the_rebuilt_objective(monkeypatch):
    p, v, start, worth = four_homes()
    seen, plain = [], mpc.Planner.better

    def watched(self, view_, plan, before, tries, kind, *rest):
        out, after = plain(self, view_, plan, before, tries, kind, *rest)
        seen.append((plan, before, out, after))
        return out, after

    monkeypatch.setattr(mpc.Planner, "better", watched)
    rng = np.random.default_rng(3)
    for _ in range(5):  # rough answers, far outside every limit
        p.accept(v, start, worth, rng.uniform(-3, 8, (4, 24)), rng.uniform(-9, 9, (4, 24)))
    changed = [s for s in seen if s[2] is not s[0]]
    assert len(changed) > 5
    for plan, before, out, after in seen:
        assert after < before - mpc.MIN_GAIN if out is not plan else after == before
        again = p.roll(v, out.heat, out.wanted)  # rebuilt from nothing but its heating and battery requests
        assert all(np.array_equal(getattr(again, k), getattr(out, k)) for k in vars(out))
        assert p.value(v, again)[0] == pytest.approx(after, rel=1e-12)  # sums of one plan or three: the last bit
        need = np.maximum(v.other + out.heat - v.solar, 0)
        assert (np.maximum(-out.battery, 0) <= need + 1e-12).all() and (np.abs(out.battery) <= 2.5 + 1e-12).all()
        assert (out.heat >= 0).all() and (out.heat <= 4.0).all() and (out.charge <= 1 + 1e-12).all()
        cold = np.concatenate([np.full((1, 4, 1), 21.0), out.indoor[:, :, :-1]], 2) < 20
        assert (out.heat[cold] >= (out.request * 4.0)[cold] - 1e-12).all()


def test_the_current_plan_stays_unless_something_beats_it():
    p, v, start, worth = four_homes()
    plan, same = p.accept(v, start, worth, start.heat[0], start.battery[0])  # the answer is the plan itself
    assert plan is start and same == worth
    assert p.counts["passes_accepting_nothing"] == 1 and p.counts["rejected_no_change"] == 6


def test_the_joint_step_is_still_tried_and_wins_when_only_both_together_help(monkeypatch):
    p, v, start, worth = four_homes()
    heat, battery = np.full((4, 24), 0.3), np.full((4, 24), 0.2)
    plain = mpc.Planner.better

    def refuse_apart(self, view_, plan, before, tries, kind, *rest):
        if kind != "joint_steps_accepted":
            return plan, before
        return plain(self, view_, plan, before, tries, kind, *rest)

    _, separate = p.accept(v, start, worth, heat, battery)
    assert p.counts["joint_steps_beaten"] + p.counts["joint_steps_accepted"] == 1
    monkeypatch.setattr(mpc.Planner, "better", refuse_apart)
    p.counts = dict.fromkeys(mpc.COUNTS, 0)
    _, joint = p.accept(v, start, worth, heat, battery)
    assert p.counts["joint_steps_accepted"] == 1 and separate <= joint < worth


def test_homes_are_visited_by_gain_and_equal_ones_as_listed():
    assert mpc.visiting_order(np.array([-0.1, -0.5, 0.0, -0.5, -0.2])).tolist() == [1, 3, 4, 0, 2]
    text = (ROOT / "annex96" / "mpc.py").read_text()
    names = {line.split("|")[1].strip() for line in (ROOT / "annex96" / "PREREG.md").read_text().splitlines()
             if line.startswith("| ")}
    names = {n for n in names if n.isdigit() and len(n) > 3}
    assert len(names) == 25 and not any(n in text + (ROOT / "annex96" / "lane3.py").read_text() for n in names)


def test_reversing_the_order_of_homes_does_not_change_a_clear_case(monkeypatch):
    results, forward = [], mpc.visiting_order
    for order in (forward, lambda gains: forward(gains)[::-1]):
        monkeypatch.setattr(mpc, "visiting_order", order)
        p, v, start, worth = four_homes()
        plan, better = p.accept(v, start, worth, *overheating_a())
        results.append(((plan.heat[0].sum(1) > start.heat[0].sum(1)).tolist(), better))
    assert results[0][0] == results[1][0] == [False, True, True, True]
    assert results[0][1] == pytest.approx(results[1][1], rel=0.05)


def played(order, monkeypatch, sees_the_future, hours=14):
    """A made up neighborhood run hour by hour with the shared optimizer. One lane is told the real other load, the
    other only its mean. Returns the root mean square gap in percent."""
    monkeypatch.setattr(mpc, "visiting_order", order)
    names, steps = "abc", 24 + hours + 1
    other = 2.0 + 1.8 * np.sin(np.arange(steps) * 2.0 + np.arange(3)[:, None] * 0.3)
    store, target = battery_for(3), 9.0
    p = mpc.Planner(SETTINGS, mpc.Law(**LAW))
    p.start(hs.RunInfo(tuple(names), steps, {h: SIZE for h in names}))
    indoor, charge, heat, moved, gaps = np.full(3, 21.0), np.full(3, 0.5), np.zeros(3), np.zeros(3), []
    for t in range(24, steps - 1):
        k = min(12, steps - 1 - t)
        real = other[:, t + 1:t + 1 + k]
        v = view(homes=3, hours=k, target=target, battery=store, temperature=Room(indoor))
        v = replace(v, other=real if sees_the_future else np.full((3, k), 2.0))
        shown = hs.Shown(t, {h: observed(indoor[i], charge[i], other[i, t], heat[i], battery=moved[i])
                             for i, h in enumerate(names)}, {1: target, 2: target}, dict.fromkeys(names, 0.0))
        out = p.decide(shown, v)
        assert out.events["solve_status"] == "ok"
        heat = np.array([out.heating[h] for h in names]) * 4.0
        charge, _, moved = store.step(charge, np.array([out.battery[h] for h in names]) * 10.0)
        _, indoor = Room(indoor).step(indoor, 0, heat * 3.0)
        gaps.append((np.maximum(other[:, t + 1] + heat + moved, 0).sum() - target) / target)
    return 100 * float(np.sqrt(np.mean(np.square(gaps))))


def test_reversing_the_order_does_not_change_which_lane_wins_a_clear_case(monkeypatch):
    forward = mpc.visiting_order

    def reverse(gains):
        return forward(gains)[::-1]

    knows, guesses = ([played(order, monkeypatch, sees) for order in (forward, reverse)] for sees in (True, False))
    assert max(knows) < 0.5 * min(guesses)
    print(f"root mean square gap, forward and reversed: knows {knows}, guesses {guesses}")


# Batteries only, as a switch

@pytest.mark.parametrize("error", [0.0, 0.5])
def test_the_switch_holds_every_home_whatever_the_error_sizes_are(error):
    asked = {"a": 0.12345678901234567, "b": 0.2345678901234567}
    sizes = np.full((2, 24), error)
    v = view(target=30.0, error_high=sizes, error_low=sizes)
    p, shown = planner(v, targets={1: 30.0, 2: 30.0}, asked=asked, only=True)
    out = p.decide(shown, v)
    assert out.heating == asked and any(b > 0 for b in out.battery.values())
    assert out.events["homes_held_to_thermostat"] == 2 and out.events["homes_held_by_margins"] == 0
    # Margins of 100 do the same only where there is an error to multiply.
    p, shown = planner(v, targets={1: 30.0, 2: 30.0}, asked=asked, settings=BATTERIES_ONLY)
    by_margins = p.decide(shown, v)
    assert (by_margins.heating == asked) == (error > 0)
    if error:
        assert by_margins.battery == out.battery


def test_homes_held_by_margins_and_by_surprise_are_counted_apart():
    v = view(error_high=np.array([[4.0] * 24, [0.5] * 24]), miss=np.array([9.0, 9.0]))
    p, shown = planner(v)
    events = p.decide(shown, v).events
    assert (events["homes_held_by_margins"], events["homes_held_by_surprise"]) == (1, 1)
    assert events["homes_held_to_thermostat"] == 2


def test_acceptance_is_logged_apart_from_the_solver():
    v = view(target=9.0)
    p, shown = planner(v, targets={1: 9.0, 2: 9.0})
    events = p.decide(shown, v).events
    assert events["solve_status"] == "ok" and set(events) <= set(hs.EVENT_COLUMNS)
    tried = sum(events[k] for k in mpc.COUNTS if k != "passes_accepting_nothing")
    assert tried == mpc.PASSES * (1 + 2 + 1)  # batteries, two homes, both together


# When a solve fails

@pytest.mark.parametrize("answer, status", [
    (SimpleNamespace(status=1, x=None, nit=20000), "fallback: solver"),
    (SimpleNamespace(status=2, x=None, nit=0), "fallback: solver"),
    ("nan", "fallback: not finite"), ("raise", "fallback: error")])
def test_a_failed_solve_gives_the_thermostat_and_idle_batteries(monkeypatch, answer, status):
    def broken(c, **_):
        if answer == "raise":
            raise ValueError("broken")
        return SimpleNamespace(status=0, x=np.full(len(c), np.nan), nit=1) if answer == "nan" else answer

    v = view(target=30.0)
    p, shown = planner(v, targets={1: 30.0, 2: 30.0}, asked={"a": 0.3, "b": 0.1})
    p.previous = np.zeros((2, 24)), np.zeros((2, 24))
    monkeypatch.setattr(mpc, "linprog", broken)
    out = p.decide(shown, v)
    assert (out.battery, out.heating) == ({"a": 0.0, "b": 0.0}, {"a": 0.3, "b": 0.1})
    assert out.events == {"solve_status": status} and p.previous is None
    monkeypatch.undo()
    assert p.decide(shown, v).events["solve_status"] == "ok"  # the next hour starts afresh


def test_the_solver_has_a_fixed_iteration_limit(monkeypatch):
    options = []
    plain = mpc.linprog
    monkeypatch.setattr(mpc, "linprog", lambda *a, **k: options.append(k) or plain(*a, **k))
    v = view()
    p, shown = planner(v)
    p.decide(shown, v)
    assert len(options) == 4
    assert all(o["method"] == "highs-ds" and o["options"] == {"maxiter": 20000, "presolve": True} for o in options)


# The same optimizer for both lanes

def test_the_answer_depends_on_the_information_and_not_on_who_gives_it():
    class Elsewhere(Room):
        pass

    first, second = view(), view(temperature=Elsewhere([21.0, 21.0]))
    a, shown = planner(first)
    b, _ = planner(second)
    one, two = a.decide(shown, first), b.decide(shown, second)
    assert (one.battery, one.heating, one.events) == (two.battery, two.heating, two.events)
    c, _ = planner(first)
    warmer = replace(first, target=np.full(24, 9.0))
    assert c.decide(shown, warmer).battery != one.battery


def test_lane_3_has_no_optimizer_of_its_own():
    controller = lane3.Lane3(parameters(), **SETTINGS)
    assert type(controller.planner) is mpc.Planner and controller.settings == {**SETTINGS, "batteries_only": False}
    with pytest.raises(ValueError):
        lane3.Lane3(parameters(), **{**SETTINGS, "extra": 1.0})
    with pytest.raises(ValueError):
        lane3.Lane3(parameters(), **{k: v for k, v in SETTINGS.items() if k != "heat_price"})


def test_trying_plans_changes_nothing_the_models_start_from():
    v = view()
    p, shown = planner(v)
    before = v.temperature.indoor.copy(), p.charge.copy(), p.total.copy()
    p.plan(shown, v)
    assert all((x == y).all() for x, y in zip(before, (v.temperature.indoor, p.charge, p.total)))


# What lane 3 expects of the next hours

def test_weather_ahead_uses_the_newest_forecast_already_issued():
    seen = np.arange(100.0)
    forecasts = {lead: 1000.0 * lead + np.arange(100.0) for lead in (6, 12, 24)}  # says who issued it, and when
    out = lane3.ahead(seen, forecasts, 50, 24)
    assert out[0] == 6000 + 45 and out[5] == 6000 + 50  # hour 51 from step 45, hour 56 from step 50
    assert out[6] == 12000 + 45 and out[11] == 12000 + 50 and out[12] == 24000 + 39 and out[23] == 24000 + 50
    forecasts = {lead: np.arange(100.0) + lead for lead in (6, 12, 24)}
    assert lane3.ahead(seen, forecasts, 0, 24).tolist() == list(range(1, 25))  # gaps read off the line between


def test_nothing_looks_past_the_present():
    now, late = 60, np.arange(100) > 60
    series = np.random.default_rng(1).uniform(1, 5, (100, 2))
    spoiled = np.where(late[:, None], np.nan, series)
    sun = np.random.default_rng(2).uniform(0, 500, 100)
    sun_ahead = np.full(24, 200.0)
    for f in (lambda s: lane3.expected_other_load(s, now, 24), lambda s: lane3.expected_setpoint(s, now, 24),
              lambda s: lane3.expected_error(s, now, 24),
              lambda s: lane3.expected_solar(s, np.where(late, np.nan, sun), sun_ahead, np.ones(2), 0.6, now)):
        assert np.isfinite(f(spoiled)).all() and (f(spoiled) == f(series)).all()
    issued = {lead: np.where(late, np.nan, sun) for lead in (6, 12, 24)}
    assert np.isfinite(lane3.ahead(np.where(late, np.nan, sun), issued, now, 24)).all()


def test_other_load_solar_and_setpoint_rules():
    other = np.arange(48.0)[:, None]
    # Hour 49: the same hour is 25 and 1, each with its two neighbors at half weight.
    assert lane3.expected_other_load(other, 47, 2)[0, 1] == pytest.approx((25 + 1) / 2)
    assert lane3.expected_other_load(other, 3, 1)[0, 0] == pytest.approx(1.5)  # first day: the mean so far
    solar, sun = np.arange(72.0)[:, None], np.zeros(72)
    sun[1], sun[25], sun[49] = 100, 300, 500
    assert lane3.expected_solar(solar, sun, np.array([0.0, 310.0]), np.ones(1), 0.6, 71)[0, 1] == 25
    assert lane3.expected_solar(solar, sun, np.array([500.0]), np.array([10.0]), 0.6, 3)[0, 0] == pytest.approx(3.0)
    setpoint = np.arange(72.0)[:, None]
    assert lane3.expected_setpoint(setpoint, 50, 24)[0].tolist() == list(range(27, 51))
    assert lane3.expected_setpoint(setpoint, 5, 2)[0].tolist() == [5, 5]


def test_the_next_target_is_estimated_only_from_released_targets_and_forecasts_and_stays_positive():
    outdoor = np.zeros(100)
    out, released = lane3.expected_targets({1: 40.0, 2: 50.0}, outdoor, np.full(24, 5.0), -2.0, 30)
    assert released.tolist() == [True] * 17 + [False] * 7
    assert out[:17].tolist() == [50.0] * 17 and out[17:] == pytest.approx([40.0] * 7)  # 5 C warmer, 2 kWh less a C
    out, _ = lane3.expected_targets({1: 40.0, 2: 50.0}, outdoor, np.full(24, 500.0), -2.0, 30)
    assert out[17:].tolist() == [12.5] * 7  # never under a quarter of today's
    for bad in (0.0, -3.0):
        with pytest.raises(ValueError, match="not positive"):
            planner(view(), targets={1: 5.0, 2: bad})


def test_no_other_function_is_given_a_target_and_no_model_a_calendar():
    tree = ast.parse((ROOT / "annex96" / "lane3.py").read_text())
    users = {f.name for f in ast.walk(tree) if isinstance(f, ast.FunctionDef)
             if any(isinstance(n, ast.Attribute) and n.attr == "targets" or isinstance(n, ast.arg) and
                    n.arg == "targets" for n in ast.walk(f))}
    assert users == {"expected_targets", "view"}
    text = (ROOT / "annex96" / "lane3.py").read_text()
    assert not any(f'"{name}"' in text for name in ("hour", "month", "day_type"))


# Sizes

def test_models_follow_the_sizes_they_are_given():
    small, large = battery_for(1), battery_for(1, battery_kwh=20.0, battery_kw=5.0)
    a, b = small.step(np.array([0.5]), np.array([-2.0])), large.step(np.array([0.5]), np.array([-4.0]))
    assert b[2][0] == 2 * a[2][0] and b[1][0] == pytest.approx(a[1][0])
    assert large.step(np.array([0.5]), np.array([99.0]))[2][0] == 5.0
    v = view(hours=1, target=99.0)
    moved = []
    for sizes in ({}, {"battery_kwh": 20.0, "battery_kw": 5.0, "heat_pump_kw": 8.0}):
        bigger = replace(v, battery=battery_for(2, **sizes))
        p, shown = planner(bigger, targets={1: 99.0, 2: 99.0}, sizes=sizes)
        out = p.decide(shown, bigger)
        moved.append(out.battery["a"] * {**SIZE, **sizes}["battery_kwh"])
    assert moved == pytest.approx([2.5, 5.0])


def test_parameters_hold_no_equipment_size():
    keys = set(HOME)
    assert not any(word in k for k in keys for word in ("kwh_size", "battery_kwh", "battery_kw", "heat_pump_kw"))


# Whole runs through the harness, on the fake neighborhood

class FakeHome3(FakeHome):
    def observe(self, t):
        outdoor = self.weather.outdoor_dry_bulb_temperature
        later = [outdoor[min(t + lead, self.steps - 1)] for lead in (12, 24)]
        return [*super().observe(t), self.heat[t] / 0.3, *later, 0.0, 0.0]


def fake(days=2):
    steps = days * 24
    env = FakeEnv([FakeHome3("a", steps, indoor=21.0), FakeHome3("b", steps, load=2.0, solar_peak=6.0, soc=0.5)], days)
    env.observation_names = [NAMES + MORE_NAMES for _ in env.buildings]
    return env


@pytest.fixture
def through_the_harness(monkeypatch, tmp_path):
    monkeypatch.setattr(hs, "code_state", lambda: ("0" * 40, True))
    monkeypatch.setattr(hs, "installed_packages", lambda: {})
    monkeypatch.setattr(hs, "build_thermostat", FakeThermostat)

    def go(name, settings=SETTINGS):
        controller = lane3.Lane3(parameters(), **settings)
        given = []
        plain = controller.start
        controller.start = lambda info: (given.append(info), plain(info))
        return hs.run(controller, tmp_path / name, start=fake), controller, given[0]

    return go


def test_a_run_solves_every_hour_twice_the_same_and_the_harness_has_nothing_to_cut(through_the_harness):
    (a, controller, info), (b, _, _) = through_the_harness("a.jsonl"), through_the_harness("b.jsonl")
    assert a["path"].read_bytes() == b["path"].read_bytes()
    assert info.lane_5_information is None
    log = hs.read_log(a["path"])
    rows = [r for r in log["home_rows"] if r["battery_action_requested"] is not None]
    assert all(r["battery_action_requested"] == r["battery_action_applied"] for r in rows)
    assert all(r["heating_action_requested"] == r["heating_action_applied"] for r in rows)
    assert any(abs(r["battery_action_applied"]) > 0.01 for r in rows)
    states = [r["solve_status"] for r in log["hour_rows"]]
    assert states == ["ok"] * 47 + [None]
    assert controller.parameters == parameters()  # nothing is fitted during a run
    cold = [r for r in rows if r["indoor_c"] < 20]
    assert cold and all(r["heating_action_applied"] >= r["shown_thermostat_heating"] for r in cold)


def test_batteries_only_leaves_every_home_to_its_thermostat(through_the_harness):
    result, _, _ = through_the_harness("only.jsonl", BATTERIES_ONLY)
    log = hs.read_log(result["path"])
    rows = [r for r in log["home_rows"] if r["battery_action_requested"] is not None]
    assert all(r["heating_action_requested"] == r["shown_thermostat_heating"] for r in rows)
    assert any(abs(r["battery_action_applied"]) > 0.01 for r in rows)
    assert {r["homes_held_to_thermostat"] for r in log["hour_rows"][:-1]} == {2}


def test_the_parameter_file_is_calculated_numbers_only():
    if not lane3.PARAMETERS.exists():
        pytest.skip("not fitted yet")
    content = json.loads(lane3.PARAMETERS.read_text())
    assert set(content) == {"fitted_on", "logs_sha256", "thermostat", "target_slope", "solar_ratio", "homes"}
    assert len(content["homes"]) == 25
    for home in content["homes"].values():
        assert sum(len(v) if isinstance(v, list) else 1 for v in home.values()) < 120
        assert len(home["error_high_c"]) == len(home["error_low_c"]) == 24
