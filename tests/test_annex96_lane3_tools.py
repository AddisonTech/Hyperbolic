"""The tools around lane 3: the fit and its check, the identification runs and the tuning list. No simulator."""

import collections
import itertools
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent)]

import fit_lane3 as fit  # noqa: E402
import harness as hs  # noqa: E402
import identify_lane3 as identify  # noqa: E402
import lane3  # noqa: E402
import mpc  # noqa: E402
import tune_lane3 as tune  # noqa: E402

LAW = mpc.Law(kp=0.01, ki=0.05, dead_band=0.5, sum_limit=10.0)
SIZE = {"battery_kwh": 10.0, "battery_kw": 3.0, "battery_depth_of_discharge": 0.9, "battery_charge_at_start": 0.0,
        "heat_pump_kw": 8.0, "solar_kw": 5.0}
TRUE = {"indoor": [0.7, 0.1, 0.05], "heat": [0.03, 0.005, 0.002], "outdoor": [0.05, 0.03, 0.02], "sun": [0.5, 0.3, 0.1],
        "constant": 2.0, "inverse_cop": [0.35, -0.01], "standby_loss": 0.002,
        "efficiency_by_power": np.linspace(0.9, 0.96, 11).tolist(),
        "power_by_charge": [0.95] * 17 + [0.8, 0.65, 0.5, 0.35], "usable": True,
        "error_high_c": [0.0] * 24, "error_low_c": [0.0] * 24}


def made_up_logs(runs=3, homes=("a", "b"), twist=0.0):
    """Runs of a world that follows lane 3's own equations. After day 21 the heating's effect grows by `twist`."""
    rng = np.random.default_rng(0)
    steps, n = fit.STEPS, len(homes)
    hours = np.arange(steps)
    outdoor = 2 + 5 * np.sin(hours / 24 * 2 * np.pi) + 4 * np.sin(hours / 100) + rng.normal(0, 0.5, steps)
    sun = np.maximum(0, np.sin((hours % 24 - 6) / 12 * np.pi)) * rng.uniform(100, 800, steps)
    sun[hours % 24 == 23] = 0.0
    setpoint = 20 + (hours % 24 > 7)[:, None] * np.ones((1, n))
    other, solar = rng.uniform(1, 3, (steps, n)), sun[:, None] / 1000 * 5.0 * 0.6 * np.ones((1, n))
    models = lane3.Models({"homes": {h: TRUE for h in homes}}, homes)
    battery = lane3.Battery(models, np.full(n, 10.0), np.full(n, 3.0), np.full(n, 0.1))
    logs = []
    for r in range(runs):
        noise = np.random.default_rng(r + 1)
        indoor, heat, power = np.full((steps, n), 21.0), np.zeros((steps, n)), np.zeros((steps, n))
        charge, moved, action, request = (np.zeros((steps, n)) for _ in range(4))
        indoor[:15] = noise.uniform(16, 22, (15, n))
        total = np.zeros(n)
        for t in range(steps):
            if t:
                power[t] = np.minimum(request[t - 1] + noise.uniform(0, 0.4, n) * (noise.random(n) < 0.5), 1) * 8.0
                heat[t] = power[t] / (0.35 - 0.01 * outdoor[t])
                charge[t], _, moved[t] = battery.step(charge[t - 1], action[t - 1] * 10.0)
            if t >= 15:
                indoor[t] = models.expected_now(indoor, heat * (1 + twist * (t >= fit.FIT_STEPS)), outdoor, sun, t)
            total, request[t] = LAW.advance(total, setpoint[t] - indoor[t])
            action[t] = noise.uniform(-0.3, 0.3, n)
        series = {"indoor": indoor, "heat": heat, "electricity": power, "charge": charge, "moved": moved,
                  "action": action, "setpoint": setpoint, "request": request, "other": other, "solar": solar,
                  "outdoor": np.repeat(outdoor[:, None], n, 1), "sun": np.repeat(sun[:, None], n, 1)}
        for name, values in (("outdoor", outdoor), ("sun", sun)):
            for lead in lane3.LEADS:
                later = values[np.minimum(hours + lead, steps - 1)]
                series[f"{name}_{lead}"] = np.repeat(later[:, None], n, 1)
        logs.append({"name": f"run{r}", "homes": list(homes), "equipment": {h: SIZE for h in homes}, "series": series,
                     "target": np.repeat(50 - 2 * outdoor.reshape(-1, 24).mean(1), 24), "sha256": str(r)})
    return logs


@pytest.fixture(scope="module")
def data():
    return fit.Data(made_up_logs())


DAYS_1_TO_21 = np.arange(fit.STEPS) < fit.FIT_STEPS


def test_the_fit_finds_the_equations_the_logs_were_made_with(data):
    found = fit.fit(data, np.arange(3), DAYS_1_TO_21)
    law = found["thermostat"]
    assert (law["kp"], law["ki"]) == (0.01, 0.05) and law["sum_limit"] == pytest.approx(10.0)
    assert law["dead_band"] == pytest.approx(0.5, abs=0.02)
    assert found["target_slope"] == pytest.approx(-2.0, abs=1e-6) and found["solar_ratio"] == pytest.approx(0.6)
    home = found["homes"]["a"]
    for name in ("indoor", "heat", "outdoor", "sun"):
        assert home[name] == pytest.approx(TRUE[name], abs=0.02)
    assert home["inverse_cop"] == pytest.approx(TRUE["inverse_cop"], abs=1e-6)
    assert home["standby_loss"] == pytest.approx(0.002, abs=1e-3)
    assert home["efficiency_by_power"] == pytest.approx(TRUE["efficiency_by_power"], abs=0.01)
    assert home["usable"] and home["largest_eigenvalue"] < 1


def test_nothing_fitted_for_the_check_depends_on_days_22_to_31(data):
    other = fit.Data(made_up_logs(twist=0.5))
    assert not np.array_equal(other.indoor, data.indoor)
    assert np.array_equal(other.indoor[:, :fit.FIT_STEPS], data.indoor[:, :fit.FIT_STEPS])
    a, b = (fit.fit(d, np.arange(3), DAYS_1_TO_21) for d in (data, other))
    assert a == b


def test_a_repeated_run_gets_no_extra_weight(data):
    logs = made_up_logs()
    again = fit.Data([*logs, {**logs[0], "name": "copy", "sha256": "copy"}, {**logs[0], "name": "c2", "sha256": "c2"}])
    a, b = fit.fit_home(data, np.arange(3), 0, DAYS_1_TO_21), fit.fit_home(again, np.arange(5), 0, DAYS_1_TO_21)
    for name in ("indoor", "heat", "outdoor", "sun", "inverse_cop", "efficiency_by_power", "power_by_charge"):
        assert a[name] == pytest.approx(b[name], rel=1e-9, abs=1e-12)
    starts = np.arange(520, 530)
    rows = [fit.once(fit.rolled(d, r, {"homes": {h: TRUE for h in "ab"}}, starts, False), d.indoor[r], starts)
            for d, r in ((data, np.arange(3)), (again, np.arange(5)))]
    assert [len(x) for x in rows[0]] == [len(x) for x in rows[1]] == [30, 30]


def test_predictions_are_never_refreshed_with_what_was_observed(data):
    """Changing what happened after the start changes the error by exactly that change, and nothing else."""
    parameters = {"homes": {h: TRUE for h in "ab"}}
    start = np.array([600])
    before = fit.rolled(data, np.arange(3), parameters, start, False)
    assert np.abs(before).max() < 1e-6  # the made up world is the model
    logs = made_up_logs()
    for log in logs:
        log["series"]["indoor"][601:] += 3.0
        log["series"]["charge"][601:] += 0.2
    moved = fit.Data(logs)
    after = fit.rolled(moved, np.arange(3), parameters, start, False)
    assert after == pytest.approx(before - 3.0, abs=1e-9)
    battery = [fit.rolled_battery(d, np.arange(3), parameters, start) for d in (data, moved)]
    assert np.abs(battery[0]).max() < 1e-6 and battery[1] == pytest.approx(battery[0] - 20.0, abs=1e-9)


def test_the_two_ways_of_the_check_differ_only_in_the_weather(data):
    parameters = {"homes": {h: TRUE for h in "ab"}}
    starts = np.array([600, 610])
    exact, forecast = (fit.rolled(data, np.arange(3), parameters, starts, way) for way in (False, True))
    assert forecast == pytest.approx(exact, abs=1e-6)  # the forecasts here are perfect
    data.forecasts["outdoor"] = {lead: v + 1.0 for lead, v in data.forecasts["outdoor"].items()}
    assert fit.rolled(data, np.arange(3), parameters, starts, True)[..., 0] == pytest.approx(0.05 + exact[..., 0])
    data.forecasts["outdoor"] = {lead: v - 1.0 for lead, v in data.forecasts["outdoor"].items()}


def test_target_errors_use_the_last_ten_targets_only(data):
    errors = fit.target_errors(data, -2.0)
    assert errors["targets"] == 10 and set(errors["by_hour_of_day_made"]) == {"1", "7", "13", "19", "23"}
    assert errors["all_hours"]["mean_absolute_percent"] < errors["keeping_today"]["mean_absolute_percent"] + 20


def test_all_logs_are_listed_once_and_run_53_is_left_out():
    assert len(fit.OLD_LOGS) == 61 == len(set(fit.OLD_LOGS)) and "lane2_tuning_53" not in fit.OLD_LOGS
    assert fit.NEW_LOGS == [r["name"] for r in identify.RUNS]


# Identification runs

def test_identification_runs_keep_the_floor_and_the_battery_limits_and_follow_their_seed():
    homes = {"a": 19.0, "b": 22.0}
    info = hs.RunInfo(("a", "b"), 200, {h: SIZE for h in homes})

    def observed(indoor):
        return {"indoor_dry_bulb_temperature": indoor, "net_electricity_consumption": 2.0,
                "electrical_storage_electricity_consumption": 0.0}

    def play(heating, seed):
        c = identify.Identification(heating, seed)
        c.start(info)
        return [c.act(hs.Shown(t, {h: observed(v) for h, v in homes.items()}, {1: 1.0}, {"a": 0.4, "b": 0.4}))
                for t in range(200)]

    for heating in ("add", "cut", "either"):
        out = play(heating, 4)
        assert play(heating, 4) == out != play(heating, 5)
        assert all(d.heating["a"] >= 0.4 for d in out)  # below 20 C
        assert all(-0.2 <= d.battery[h] <= 0.3 for d in out for h in homes)  # 2 kWh of load, 3 kW of power
        warm = [d.heating["b"] for d in out]
        assert 0.3 < sum(x == 0.4 for x in warm) / 200 < 0.7
        assert (max(warm) > 0.4) == (heating != "cut") and (min(warm) < 0.4) == (heating != "add")
        assert [d.battery["a"] for d in out] != [d.battery["b"] for d in out]


def test_the_committed_identification_list_is_the_one_the_tool_runs():
    if not identify.LIST.exists():
        pytest.skip("not written yet")
    content = json.loads(identify.LIST.read_text())
    assert content["rules"] == identify.RULES and len(content["runs"]) == 4
    keep = ("name", "heating", "seed")
    assert [{k: r[k] for k in keep} for r in content["runs"]] == [{k: r[k] for k in keep} for r in identify.RUNS]


# Tuning

def test_the_list_has_59_different_settings_with_batteries_only_first_and_the_middle_second():
    settings = tune.settings_to_try()
    assert len(settings) == 59 == len({tuple(s.values()) for s in settings})
    assert all(tuple(s) == mpc.SETTINGS for s in settings)
    assert settings[1] == {k: v[1] for k, v in tune.VALUES.items()}
    assert settings[0] == {**settings[1], "margin_high": 100.0, "margin_low": 100.0}
    for rows, times in ((settings[14:41], 3), (settings[41:], 2)):
        for i, j in itertools.combinations(mpc.SETTINGS, 2):
            pairs = collections.Counter((s[i], s[j]) for s in rows)
            assert len(pairs) == 9 and set(pairs.values()) == {times}


SAME = {"decisions": 743, "different_battery": 0, "different_heating": 0, "not_solved": 0}


def recorded(**replay):
    proof = {"optimizer_commit": "c1", "as_recorded": SAME, "with_the_switch": {**SAME, **replay}}
    return {"settings_to_try": tune.settings_to_try(), "runs": [{"run": 1}, {"run": 2}],
            "corrected_optimizer": {"run_1_replay": proof, "runs": []}}


def test_no_corrected_run_before_run_1_is_proven_for_this_optimizer():
    tune.allowed(recorded(), [2], "c1")
    without = {k: v for k, v in recorded().items() if k != "corrected_optimizer"}
    for content, commit in ((without, "c1"), (recorded(), "c2"), (recorded(different_battery=1), "c1"),
                            (recorded(different_heating=1), "c1"), (recorded(decisions=742), "c1")):
        with pytest.raises(SystemExit):
            tune.allowed(content, [2], commit)


def test_corrected_runs_come_middle_first_never_twice_and_never_past_60():
    content = recorded()
    for numbers in ([], [1], [3], [2, 3], [60]):
        with pytest.raises(SystemExit):
            tune.allowed(content, numbers, "c1")
    content["corrected_optimizer"]["runs"] = [{"run": 2}]
    tune.allowed(content, list(range(3, 60)), "c1")  # 2 made at first, 1 corrected and 57 more: 60
    with pytest.raises(SystemExit, match="recorded already"):
        tune.allowed(content, [2], "c1")
    content["runs"].append({"run": 0})
    with pytest.raises(SystemExit, match="at most 60"):
        tune.allowed(content, list(range(3, 60)), "c1")


def test_the_first_run_2_can_not_be_kept():
    def run(number, score, **more):
        return {"run": number, "deciding_number": score, "comfort_condition_met": True, **more}

    content = {"runs": [run(1, 9.0), run(2, 1.0)], "corrected_optimizer": {"runs": [run(2, 8.0, new=True)]}}
    assert tune.kept(tune.can_be_kept(content)) == run(2, 8.0, new=True)
    content["corrected_optimizer"]["runs"] = []
    assert tune.kept(tune.can_be_kept(content)) == run(1, 9.0)


def test_the_first_two_runs_are_still_recorded_as_they_were():
    runs = json.loads(tune.TUNING.read_text())["runs"]
    assert [(r["run"], r["deciding_number"], r["code_commit"][:7], r["log_sha256"][:8]) for r in runs] == [
        (1, 15.94088, "1994d59", "456ae0ff"), (2, 20.000116, "acd9707", "8cf1417e")]
    assert tune.log_path(2).name == "lane3_tuning_02_corrected.jsonl"


def test_the_frozen_setting_is_the_one_the_rule_keeps():
    content = json.loads(tune.TUNING.read_text())
    first, corrected = content["runs"], content["corrected_optimizer"]["runs"]
    assert len(first) + len(corrected) == tune.MOST_RUNS
    assert [r["run"] for r in first] == [1, 2] and [r["run"] for r in corrected] == list(range(2, 60))
    assert all(r["settings"] == content["settings_to_try"][r["run"] - 1] for r in first + corrected)
    # The rule, written out: run 1 and the corrected runs, comfort condition met, lowest deciding number.
    met = sorted((r["deciding_number"], r["run"]) for r in [first[0], *corrected] if r["comfort_condition_met"])
    assert len(met) == 50 and met[0][1] == 53 and met[0][0] < met[1][0]
    best = tune.kept(tune.can_be_kept(content))
    assert best == content["kept"] == corrected[51]
    assert lane3.FROZEN == best["settings"] == content["settings_to_try"][52]
    assert tuple(lane3.FROZEN) == mpc.SETTINGS


def test_the_offline_comparison_sees_any_difference():
    class Repeats:
        def __init__(self, battery):
            self.battery = battery

        def start(self, info):
            assert info.homes == ("a",) and info.lane_5_information is None

        def act(self, shown):
            assert shown.observations == {"a": {"x": float(shown.step)}} and shown.targets[1] == 5.0
            return hs.Decision({"a": self.battery}, dict(shown.thermostat), {"solve_status": "ok"})

    rows = [{"step": t, "home": "a", "obs_x": float(t), "shown_thermostat_heating": 0.1,
             "battery_action_requested": 0.2, "heating_action_requested": 0.1} for t in range(24)]
    log = {"header": {"homes": ["a"], "steps": 24, "equipment": {"a": SIZE}}, "home_rows": rows,
           "target_kwh": [5.0] * 24}
    assert tune.decisions_that_differ(Repeats(0.2), log) == {**SAME, "decisions": 23}
    assert tune.decisions_that_differ(Repeats(0.2 + 1e-16 * 2), log)["different_battery"] == 23


def test_the_report_counts_fallbacks_cut_batteries_and_accepted_steps():
    names = ("plan_past_limits_home_hours", "plan_past_limits_degree_hours", "plan_added_home_hours_outside_band",
             "homes_held_to_thermostat", "simplex_iterations", "homes_held_by_margins", "homes_held_by_surprise",
             *mpc.COUNTS)
    hours = [{"solve_status": s, **dict.fromkeys(names, v)} for s, v in (("ok", 2), ("fallback: solver", None),
                                                                        ("ok", 3))]
    log = {"hour_rows": [*hours, {"solve_status": None}],
           "home_rows": [{"step": t, "battery_action_requested": -0.2, "battery_action_applied": a}
                         for t, a in ((0, -0.2), (1, -0.1), (1, -0.1))]}
    out = tune.plan_numbers(log)
    assert out["solve_status"] == {"ok": 2, "fallback: solver": 1} and out["fallback_hours"] == 1
    assert out["hours_with_a_battery_request_cut"] == 1 and out["predicted"]["plan_past_limits_home_hours"] == 5
    assert out["steps"] == dict.fromkeys(mpc.COUNTS, 5)
    assert out["homes_held_by_margins_from_the_start"] == 2 and out["homes_held_by_surprise_at_the_end"] == 3
