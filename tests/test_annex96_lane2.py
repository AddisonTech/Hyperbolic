"""Lane 2's rules on hand built hours. The simulator is not needed."""

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(Path(__file__).parent)]

import harness as hs  # noqa: E402
import lane2  # noqa: E402
from annex96_fakes import FakeEnv, FakeHome, FakeThermostat  # noqa: E402

SETTINGS = {"gain": 1.0, "discharge_share": 1.0, "raise_margin_c": 1.0, "raise_max": 0.5, "ease_margin_c": 0.5,
            "ease_max": 0.5}
SIZE = {"battery_kwh": 10.0, "battery_kw": 5.0, "battery_depth_of_discharge": 0.9, "battery_charge_at_start": 0.0,
        "heat_pump_kw": 8.0, "solar_kw": 5.0}


def observed(indoor=21.0, soc=0.5, load=2.0, heat=0.0, solar=0.0, battery=0.0):
    return {"indoor_dry_bulb_temperature": indoor, "electrical_storage_soc": soc, "non_shiftable_load": load,
            "dhw_electricity_consumption": 0.0, "cooling_electricity_consumption": 0.0, "solar_generation": solar,
            "direct_solar_irradiance": 0.0, "direct_solar_irradiance_predicted_1": 0.0,
            "heating_electricity_consumption": heat, "electrical_storage_electricity_consumption": battery,
            "net_electricity_consumption": load + heat + battery - solar}


def decide(homes, target, asked, step=20, sizes=None, **settings):
    """One decision on day 1, where the next hour's other load and solar are taken to be the latest ones."""
    controller = lane2.Lane2(**{**SETTINGS, **settings})
    controller.start(hs.RunInfo(tuple(homes), 48, {h: {**SIZE, **(sizes or {}).get(h, {})} for h in homes}))
    return controller.act(hs.Shown(step, homes, {1: target}, asked))


def test_below_the_target_batteries_charge_by_the_room_they_have_left():
    # Load 2 + 2, heating 0, target 7: 3 kWh short. Room is 8 and 4 kWh, so 2 and 1 kWh, 0.2 and 0.1 of 10 kWh.
    out = decide({"a": observed(soc=0.2), "b": observed(soc=0.6)}, 7.0, {"a": 0.0, "b": 0.0})
    assert out.battery == {"a": pytest.approx(0.2), "b": pytest.approx(0.1)}
    assert out.heating == {"a": 0.0, "b": 0.0}


def test_when_batteries_cannot_fill_the_gap_heating_is_added_below_the_top_margin():
    # Both full. 4 kWh short. a is at 21 C, b at 23.5 C, above 24 - 1. a gets it all: 4 of 8 kW.
    out = decide({"a": observed(soc=1.0), "b": observed(soc=1.0, indoor=23.5)}, 8.0, {"a": 0.0, "b": 0.0})
    assert out.battery == {"a": 0.0, "b": 0.0}
    assert out.heating == {"a": pytest.approx(0.5), "b": 0.0}
    # raise_max caps it.
    out = decide({"a": observed(soc=1.0)}, 9.0, {"a": 0.1}, raise_max=0.25)
    assert out.heating == {"a": pytest.approx(0.35)}


def test_above_the_target_batteries_discharge_by_the_energy_they_hold():
    # Load 6 + 6, target 9: 3 over. They hold 6 and 3 kWh above the tenth that stays in: 2 and 1 kWh.
    out = decide({"a": observed(soc=0.7, load=6.0), "b": observed(soc=0.4, load=6.0)}, 9.0, {"a": 0.0, "b": 0.0})
    assert out.battery == {"a": pytest.approx(-0.2), "b": pytest.approx(-0.1)}


def test_discharge_stays_inside_the_envelope():
    # b could give 5 kWh but its net load is 1, so a makes up the rest and the harness has nothing to cut.
    homes = {"a": observed(soc=1.0, load=6.0), "b": observed(soc=1.0, load=1.0)}
    out = decide(homes, 2.0, {"a": 0.0, "b": 0.0})
    assert out.battery["b"] >= -0.1 - 1e-9 and out.battery["a"] == pytest.approx(-0.4)
    assert all(hs.envelope(out.battery[h], homes[h], SIZE) == pytest.approx(out.battery[h]) for h in homes)
    # A home that charged last hour is judged on its load of 1, not on the 4 it drew.
    out = decide({"a": observed(soc=1.0, load=1.0, battery=3.0)}, 0.1, {"a": 0.0})
    assert out.battery["a"] == pytest.approx(-0.09)
    out = decide({"a": observed(soc=1.0, load=6.0)}, 1.0, {"a": 0.0}, discharge_share=0.1)
    assert out.battery["a"] == pytest.approx(-0.09)  # a tenth of the 9 kWh it holds


def test_heating_is_eased_only_inside_the_band_by_the_margin():
    # Batteries empty. Each asks 4 kWh on a load of 2, 3 kWh over. Only a (21 C) is above 20.5 and not above 24.
    homes = {"a": observed(soc=0.1), "b": observed(soc=0.1, indoor=20.3), "c": observed(soc=0.1, indoor=24.5)}
    out = decide(homes, 15.0, {h: 0.5 for h in homes})
    assert out.battery == {"a": 0.0, "b": 0.0, "c": 0.0}
    assert out.heating == {"a": pytest.approx(0.25), "b": 0.5, "c": 0.5}  # half its request, no more


@pytest.mark.parametrize("target", [0.5, 5.0, 12.0, 60.0])
@pytest.mark.parametrize("indoor", [5.0, 17.0, 19.99])
def test_never_less_heating_than_asked_below_20_c(target, indoor):
    homes = {"a": observed(indoor=indoor), "b": observed(indoor=22.0)}
    asked = {"a": 0.4, "b": 0.4}
    out = decide(homes, target, asked, ease_margin_c=-20.0, ease_max=1.0)  # even with a margin that would allow it
    assert out.heating["a"] >= asked["a"]


def test_a_surplus_counts_as_zero_until_it_is_used_up():
    # Home a makes 5 and uses 2: 3 kWh of surplus. The target is 1. Its battery has to take 4 to show 1 at the meter.
    out = decide({"a": observed(soc=0.0, solar=5.0)}, 1.0, {"a": 0.0})
    assert out.battery["a"] == pytest.approx(0.4, abs=0.002)


def test_the_gain_scales_the_correction():
    out = decide({"a": observed(soc=0.0)}, 6.0, {"a": 0.0}, gain=0.5)
    assert out.battery["a"] == pytest.approx(0.2)


def test_heating_is_left_alone_while_it_cannot_be_changed():
    # The action lands in step 14. The heating in the data goes on (4 kWh), so 2 + 4 already meets the target.
    out = decide({"a": observed(soc=1.0, heat=4.0)}, 6.0, {"a": 0.2}, step=13)
    assert out.battery == {"a": 0.0} and out.heating == {"a": 0.2}
    # One step later the thermostat's 0.2 of 8 kW is what comes, and 2.4 kWh are missing.
    out = decide({"a": observed(soc=1.0, heat=4.0)}, 6.0, {"a": 0.2}, step=14)
    assert out.heating == {"a": pytest.approx(0.5)}


def test_the_estimate_uses_the_same_hour_of_earlier_days():
    # 3 days shown, latest hour index 71, so the next is hour 0. Hour 0 had loads 1, 2 and 6.
    past = [dict(observed(load=9.0, solar=0.5)) for _ in range(72)]
    for day, (load, sun, solar) in enumerate([(1.0, 100.0, 1.0), (2.0, 300.0, 3.0), (6.0, 500.0, 5.0)]):
        past[day * 24].update(non_shiftable_load=load, direct_solar_irradiance=sun, solar_generation=solar)
    past[66]["direct_solar_irradiance_predicted_1"] = 320.0  # shown at step 66, about step 72
    assert lane2.expected_other_load(past) == pytest.approx(3.0)
    assert lane2.expected_solar(past) == 3.0
    assert lane2.expected_other_load(past[:23]) == 9.0 and lane2.expected_solar(past[:23]) == 0.5


def test_it_takes_exactly_six_numbers():
    assert len(lane2.SETTINGS) == 6
    with pytest.raises(ValueError, match="exactly these settings"):
        lane2.Lane2(**SETTINGS, extra=1.0)
    with pytest.raises(ValueError, match="exactly these settings"):
        lane2.Lane2(gain=1.0)


def test_no_optimizer_is_imported():
    tree = ast.parse((ROOT / "annex96" / "lane2.py").read_text())
    modules = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    modules |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert modules == {"__future__", "math", "typing", "harness", "scorer"}


def test_a_whole_run_is_repeatable_and_keeps_the_rules(tmp_path, monkeypatch):
    monkeypatch.setattr(hs, "installed_packages", lambda: {})
    monkeypatch.setattr(hs, "code_state", lambda: ("c" * 40, True))
    monkeypatch.setattr(hs, "build_thermostat", FakeThermostat)

    def go(name):
        homes = [FakeHome("a", 96, load=2.0), FakeHome("b", 96, load=1.0, solar_peak=6.0, soc=0.5)]
        env = FakeEnv(homes, days=4, target=[t for t in (7.0, 3.0, 7.0, 3.0) for _ in range(24)])
        return hs.run(lane2.Lane2(**SETTINGS), tmp_path / name, start=lambda: env)

    a, b = go("a"), go("b")
    assert a["sha256"] == b["sha256"] and hs.score_from_log(a["path"]) == a["score"]
    rows = hs.read_log(a["path"])["home_rows"][:-2]
    assert any(r["battery_action_applied"] > 0 for r in rows) and any(r["battery_action_applied"] < 0 for r in rows)
    for r in rows:
        assert r["battery_action_applied"] == pytest.approx(r["battery_action_requested"])
        if r["indoor_c"] < 20.0:
            assert r["heating_action_applied"] >= r["shown_thermostat_heating"]
