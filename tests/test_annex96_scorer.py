"""The Annex 96 scorer on cases small enough to work out by hand. The working is in each test."""

import ast
import importlib.util
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCORER = ROOT / "annex96" / "scorer.py"


def load():
    spec = importlib.util.spec_from_file_location("annex96_scorer", SCORER)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses look the module up by name
    spec.loader.exec_module(mod)
    return mod


sc = load()


def make_run(net, indoor=None, battery=None, heat_pump=None, soc=None):
    """Homes a, b, c... from lists of hourly net values. Anything not given is quiet: 21 C, idle and empty."""
    names = [chr(ord("a") + i) for i in range(len(net))]
    hours = len(net[0])

    def table(values, default):
        return dict(zip(names, values if values is not None else [[default] * hours for _ in names]))

    return sc.Run(net_kwh=table(net, 0.0), indoor_c=table(indoor, 21.0), battery_kwh=table(battery, 0.0),
                  heat_pump_kwh=table(heat_pump, 0.0), battery_soc=table(soc, 0.0))


def test_scorer_does_not_import_the_simulator():
    tree = ast.parse(SCORER.read_text(encoding="utf-8"))
    names = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    names += [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    assert sorted(names) == ["__future__", "dataclasses", "math", "statistics", "typing"]


def test_known_offset():
    # Target 100 all day, load 110 all day. Every error is +10.
    # NMBE = 10 / 100 x 100 = 10. CV-RMSE = sqrt(10^2) / 100 x 100 = 10.
    out = sc.score(make_run([[110.0] * 24]), [100.0] * 24, days=1, homes=1)["tracking"]
    assert out["daily_nmbe"] == pytest.approx([10.0])
    assert out["daily_cv_rmse"] == pytest.approx([10.0])
    assert out["deciding_number"] == pytest.approx(10.0)


def test_errors_that_cancel_in_nmbe_still_count_in_cv_rmse():
    # Half the day 30 over a target of 100, half 30 under. NMBE 0, CV-RMSE sqrt(900) / 100 x 100 = 30.
    out = sc.score(make_run([[130.0] * 12 + [70.0] * 12]), [100.0] * 24, days=1, homes=1)["tracking"]
    assert out["daily_nmbe"] == pytest.approx([0.0], abs=1e-12)
    assert out["daily_cv_rmse"] == pytest.approx([30.0])


def test_deciding_number_is_the_mean_of_daily_values():
    # Three days, targets 100, 200, 50, loads 110, 200, 65: daily CV-RMSE 10, 0 and 15 / 50 = 30.
    # Mean 40 / 3, median 10, worst 30 on day 3. One CV-RMSE over all 72 hours would be
    # sqrt((100 + 0 + 225) / 3) / (350 / 3) x 100 = 8.92, a different number.
    net = [110.0] * 24 + [200.0] * 24 + [65.0] * 24
    target = [100.0] * 24 + [200.0] * 24 + [50.0] * 24
    out = sc.score(make_run([net]), target, days=3, homes=1)["tracking"]
    assert out["daily_cv_rmse"] == pytest.approx([10.0, 0.0, 30.0])
    assert out["daily_nmbe"] == pytest.approx([10.0, 0.0, 30.0])
    assert out["deciding_number"] == pytest.approx(40 / 3)
    assert out["median_cv_rmse"] == pytest.approx(10.0)
    assert (out["worst_day"], out["worst_cv_rmse"]) == (3, pytest.approx(30.0))


def test_negative_net_is_floored():
    # One home: 12 hours at 20, 12 hours at -8. Floored: 20 and 0. Target 10.
    # NMBE = ((10 x 12) + (-10 x 12)) / 24 / 10 = 0. CV-RMSE = 10 / 10 = 100.
    # Without the floor the low half would be -18 off the target and NMBE would be -40.
    run = make_run([[20.0] * 12 + [-8.0] * 12])
    out = sc.score(run, [10.0] * 24, days=1, homes=1)
    assert out["tracking"]["daily_nmbe"] == pytest.approx([0.0], abs=1e-12)
    assert out["tracking"]["daily_cv_rmse"] == pytest.approx([100.0])
    assert out["energy_kwh"] == pytest.approx(240.0)
    assert sum(sc.neighborhood(run.net_kwh, floor=False)) == pytest.approx(12 * 20 - 12 * 8)


def test_one_homes_surplus_does_not_cancel_the_others_demand():
    # Home a sends out 4 all day, home b uses 10. Floored total 0 + 10 = 10, on a target of 10: no error.
    # A signed sum would be 6, which is a CV-RMSE of 40.
    run = make_run([[-4.0] * 24, [10.0] * 24])
    out = sc.score(run, [10.0] * 24, days=1, homes=2)
    assert out["tracking"]["deciding_number"] == 0.0
    assert out["load_shape"]["peak_kw"] == 10.0
    assert sc.cv_rmse(sc.neighborhood(run.net_kwh, floor=False), [10.0] * 24) == pytest.approx(40.0)


def test_surplus_is_split_by_cause():
    # Hour 1: net -5 while discharging 2. Battery 2, solar 3.
    # Hour 2: net -1 while discharging 3. Battery 1 (never more than the surplus), solar 0.
    # Hour 3: net -4 while charging 1. All solar, 4.
    # Hour 4: net +2 while discharging 6. No surplus.
    # Total 3 home hours and 10 kWh: battery 3 kWh in 2 hours, solar 7 kWh in 2 hours.
    net = [[-5.0, -1.0, -4.0, 2.0] + [1.0] * 20]
    battery = [[-2.0, -3.0, 1.0, -6.0] + [0.0] * 20]
    out = sc.score(make_run(net, battery=battery), [1.0] * 24, days=1, homes=1)["surplus"]
    assert out == {"home_hours": 3, "battery_home_hours": 2, "solar_home_hours": 2,
                   "battery_kwh": pytest.approx(3.0), "solar_kwh": pytest.approx(7.0), "kwh": pytest.approx(10.0)}


def test_comfort_hours_and_share():
    # Home a: 19.9 and 24.1 are outside, 20.0 and 24.0 are inside. 2 hours.
    # Home b: 19.0 for 5 hours. 5 hours. Together 7 of 48 home hours, 14.58 percent.
    indoor = [[19.9, 20.0, 24.0, 24.1] + [22.0] * 20, [19.0] * 5 + [21.0] * 19]
    out = sc.score(make_run([[1.0] * 24, [1.0] * 24], indoor=indoor), [2.0] * 24, days=1, homes=2)["comfort"]
    assert out["hours_outside"] == {"a": 2, "b": 5}
    assert out["percent_outside"] == pytest.approx(7 / 48 * 100)


def test_comfort_condition_is_per_home():
    # 7 hours beyond lane 1 is allowed, 8 is not, and a home that improves does not make up for it.
    lane_1 = {"a": 10, "b": 10}
    assert sc.comfort_condition({"a": 17, "b": 10}, lane_1)["met"] is True
    out = sc.comfort_condition({"a": 18, "b": 0}, lane_1)
    assert (out["met"], out["failing_homes"], out["extra_hours"]) == (False, ["a"], {"a": 8, "b": -10})


def test_peak_to_valley_is_undefined_on_a_day_with_a_zero_hour():
    # Day 1: 2 to 10, ratio 5. Day 2: a home at net -3 floors the lowest hour to 0, undefined and counted.
    # Load factors: day 1 mean (10 + 23 x 2) / 24 = 56 / 24 over 10, day 2 mean (23 x 4) / 24 over 4 = 23 / 24.
    net = [10.0] + [2.0] * 23 + [-3.0] + [4.0] * 23
    out = sc.score(make_run([net]), [5.0] * 48, days=2, homes=1)["load_shape"]
    assert out["daily_peak_to_valley"] == [pytest.approx(5.0), None]
    assert out["undefined_peak_to_valley_days"] == 1
    assert out["daily_load_factor"] == pytest.approx([56 / 240, 23 / 24])


def test_peak_time_and_ramping():
    # Day 1 is flat at 3 except 7 in its last hour: changes of 4, once. Day 2 opens at 5 (change 2 from the evening
    # before), stays, then ends at 9 in hour 24 (change 4). Ramping 4 and 6, total 10. Peak 9 on day 2, hour 24.
    net = [3.0] * 23 + [7.0] + [5.0] * 23 + [9.0]
    out = sc.score(make_run([net]), [5.0] * 48, days=2, homes=1)["load_shape"]
    assert out["daily_ramping_kw"] == pytest.approx([4.0, 6.0])
    assert out["total_ramping_kw"] == pytest.approx(10.0)
    assert (out["peak_kw"], out["peak_day"], out["peak_hour"]) == (9.0, 2, 24)


def test_shares_energy_change_and_battery_charge():
    # Battery: a charges 3 and discharges 1 (activity 4), b charges 12. Shares 25 and 75 percent.
    # Heat pump: a 6, b 2. Shares 75 and 25. Energy 24 x 3 = 72 against lane 1's 80: -10 percent.
    battery = [[3.0, -1.0] + [0.0] * 22, [12.0] + [0.0] * 23]
    heat_pump = [[6.0] + [0.0] * 23, [2.0] + [0.0] * 23]
    soc = [[0.0] + [0.5] * 23, [0.1] + [0.2] * 22 + [0.9]]
    run = make_run([[1.0] * 24, [2.0] * 24], battery=battery, heat_pump=heat_pump, soc=soc)
    out = sc.score(run, [3.0] * 24, lane_1_energy_kwh=80.0, days=1, homes=2)
    assert out["battery_share_percent"] == pytest.approx({"a": 25.0, "b": 75.0})
    assert out["heat_pump_share_percent"] == pytest.approx({"a": 75.0, "b": 25.0})
    assert out["energy_change_percent"] == pytest.approx(-10.0)
    assert out["battery_soc_start"] == {"a": 0.0, "b": 0.1}
    assert out["battery_soc_end"] == {"a": 0.5, "b": 0.9}


def test_idle_batteries_have_no_shares():
    out = sc.score(make_run([[1.0] * 24, [1.0] * 24]), [2.0] * 24, days=1, homes=2)
    assert out["battery_share_percent"] == {"a": None, "b": None}
    assert out["energy_change_percent"] is None


def january(first_hour=4.0):
    return make_run([[first_hour] + [4.0] * 743] + [[4.0] * 744 for _ in range(24)])


def test_january_is_744_hours_31_days_and_25_homes():
    out = sc.score(january(), [100.0] * 744)
    assert (out["scored_hours"], out["scored_days"], out["homes"]) == (744, 31, 25)
    assert len(out["tracking"]["daily_cv_rmse"]) == len(out["tracking"]["daily_nmbe"]) == 31
    assert out["tracking"]["deciding_number"] == pytest.approx(0.0, abs=1e-12)


def test_the_first_uncontrolled_hour_is_scored():
    # Only hour 1 is off, by 24 on a target of 100: day 1 is sqrt(24^2 / 24) = 4.899, the other 30 days are 0.
    out = sc.score(january(first_hour=28.0), [100.0] * 744)["tracking"]
    assert out["daily_cv_rmse"][0] == pytest.approx(math.sqrt(24))
    assert out["deciding_number"] == pytest.approx(math.sqrt(24) / 31)


@pytest.mark.parametrize("net, target, message", [
    ([[4.0] * 743] * 25, [100.0] * 744, "743 hours, expected 744"),
    ([[4.0] * 744] * 24, [96.0] * 744, "24 homes, expected 25"),
    ([[4.0] * 744] * 25, [100.0] * 720, "target: 720 hours"),
    ([[4.0] * 744] * 25, [100.0] * 743 + [99.0], "day 31 is not one positive value"),
    ([[4.0] * 743 + [float("nan")]] + [[4.0] * 744] * 24, [100.0] * 744, "not finite"),
])
def test_anything_but_a_whole_january_is_refused(net, target, message):
    with pytest.raises(ValueError, match=message):
        sc.score(make_run(net), target)
