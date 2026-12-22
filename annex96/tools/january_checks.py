"""Gate 4 and the January facts (PREREG.md), on the January copies only.

    python annex96/tools/january_checks.py

Runs the simulator's TemperatureBasedRBC and PITemperatureController, each with its shipped defaults and the battery
action set to zero, one process each. Compares each day's average neighborhood load with that day's target, with
and without the per home zero floor. A candidate passes if it is within 1 percent on all 31 days. Writes everything
to january_checks.json.
"""

from __future__ import annotations

import csv
import json
import math
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import runner  # noqa: E402
import scorer  # noqa: E402

CANDIDATES = ("TemperatureBasedRBC", "PITemperatureController")
README_BASELINE = "TemperatureBasedRBC"  # the README's deadband thermostat
TOLERANCE_PERCENT = 1.0
OUTPUT = HERE / "january_checks.json"
INDOOR = "indoor_dry_bulb_temperature"
SETPOINT = "indoor_dry_bulb_temperature_heating_set_point"


class Expected:
    """Each home's heating action worked out separately from that home's own temperature, setpoint and history."""

    def __init__(self, name: str, homes: int):
        self.name, self.integral = name, [0.0] * homes

    def action(self, i: int, indoor: float, setpoint: float) -> float:
        error = setpoint - indoor
        if self.name == "TemperatureBasedRBC":
            return 0.1 + min(error / 5.0, 1.0) * 0.9 if error > 2.0 else 0.0
        if abs(error) <= 0.5:
            self.integral[i] = 0.0
            return 0.0
        self.integral[i] = max(min(self.integral[i] + error, 10.0), -10.0)
        return min(max(0.2 * error + 0.005 * self.integral[i], 0.0), 1.0)


def simulate(name: str) -> dict:
    """One candidate's January: the hourly series, the per home control checks and the equipment."""
    env = runner.start()
    import torch
    from citylearn.agents import rbc

    torch.set_num_threads(1)
    agent = getattr(rbc, name)(env)
    buildings = env.buildings
    homes = [b.name for b in buildings]
    battery_at = [names.index("electrical_storage") for names in env.action_names]
    heating_at = [names.index("heating_device") for names in env.action_names]
    expected = Expected(name, len(homes))
    observations, _ = env.reset()
    agent.reset()
    default_battery_actions = 0
    worst_action_gap = 0.0
    not_followed = {h: [] for h in homes}  # hours in which the heat pump did not do what the action asked
    done = False
    while not done:
        now = env.time_step
        actions = [list(a) for a in agent.predict(observations, deterministic=True)]
        for i, b in enumerate(buildings):
            seen = dict(zip(agent.observation_names[i], observations[i]))
            assert seen[INDOOR] == b.energy_simulation.indoor_dry_bulb_temperature[now]
            assert seen[SETPOINT] == b.energy_simulation.indoor_dry_bulb_temperature_heating_set_point[now]
            want = expected.action(i, float(seen[INDOOR]), float(seen[SETPOINT]))
            worst_action_gap = max(worst_action_gap, abs(want - actions[i][heating_at[i]]))
            default_battery_actions += actions[i][battery_at[i]] != 0.0
            actions[i][battery_at[i]] = 0.0
        observations, _, done, _, _ = env.step(actions)
        now = env.time_step
        for i, b in enumerate(buildings):
            allowed = b.energy_simulation.hvac_mode[now] in (2, 3)
            asked = actions[i][heating_at[i]] * b.heating_device.nominal_power if allowed else 0.0
            if abs(b.heating_electricity_consumption[now] - asked) > 1e-3:
                not_followed[b.name].append(int(now))
    assert env.time_step == runner.LAST_JANUARY_STEP
    try:
        env.step(actions)
    except runner.Refused as exc:
        refusal = str(exc)
    else:
        raise AssertionError("the simulator went past January")

    def table(get):
        return {b.name: [float(v) for v in get(b)] for b in buildings}

    indoor, setpoints = table(lambda b: b.indoor_dry_bulb_temperature), table(
        lambda b: b.indoor_dry_bulb_temperature_heating_set_point)
    battery_kwh = table(lambda b: b.electrical_storage_electricity_consumption)
    balance = table(lambda b: b.electrical_storage.energy_balance)
    soc = table(lambda b: b.electrical_storage.soc)
    return {
        "homes": homes,
        "net_kwh": table(lambda b: b.net_electricity_consumption),
        "indoor_c": indoor,
        "battery_kwh": battery_kwh,
        "heat_pump_kwh": table(lambda b: b.heating_electricity_consumption),
        "battery_soc": soc,
        "without_storage_kwh": [float(v) for v in env.net_electricity_consumption_without_storage],
        "target_kwh": [float(v) for v in buildings[0].district_load_target.district_load_target],
        "control": {
            "central_agent": env.central_agent,
            "agents": len(agent.action_names),
            "distinct_indoor_series": len({tuple(v) for v in indoor.values()}),
            "distinct_setpoint_series": len({tuple(v) for v in setpoints.values()}),
            "distinct_controller_states": len(getattr(agent, "integral_errors", {})) or None,
            "largest_gap_to_recomputed_heating_action": float(worst_action_gap),
            "default_battery_actions_overridden": int(default_battery_actions),
            "battery_energy_moved_kwh": math.fsum(
                abs(v) for t in (battery_kwh, balance) for values in t.values() for v in values),
            "highest_battery_charge": max(max(v) for v in soc.values()),
            "hours_heat_pump_did_not_follow_the_action": sorted({h for v in not_followed.values() for h in v}),
            "homes_affected": sum(bool(v) for v in not_followed.values()),
            "step_past_january": refusal,
        },
        "equipment": {b.name: {
            "battery_kwh": float(b.electrical_storage.capacity),
            "battery_kw": float(b.electrical_storage.nominal_power),
            "battery_depth_of_discharge": float(b.electrical_storage.depth_of_discharge),
            "battery_charge_at_start": float(b.electrical_storage.soc[0]),
            "heat_pump_kw": float(b.heating_device.nominal_power),
            "solar_kw": float(b.pv.nominal_power),
        } for b in buildings},
    }


def against_target(load: list[float], target: list[float]) -> dict:
    """Daily average load against the day's target, in percent of the target."""
    errors = [(math.fsum(y) / 24 - t[0]) * 100 / t[0] for y, t in zip(scorer.by_day(load), scorer.by_day(target))]
    worst = max(range(len(errors)), key=lambda d: abs(errors[d]))
    bias = math.fsum(errors) / len(errors)
    return {
        "days_within_1_percent": sum(abs(e) <= TOLERANCE_PERCENT for e in errors),
        "days": len(errors),
        "passes": len(errors) == scorer.JANUARY_DAYS and all(abs(e) <= TOLERANCE_PERCENT for e in errors),
        "worst_error_percent": errors[worst],
        "worst_day": worst + 1,
        "mean_absolute_error_percent": math.fsum(abs(e) for e in errors) / len(errors),
        "mean_error_percent": bias,
        "days_above": sum(e > 0 for e in errors),
        "days_below": sum(e < 0 for e in errors),
        "direction": "above the target" if bias > 0 else "below the target",
        "daily_error_percent": errors,
    }


def solar_forecast_lead(folder: Path) -> dict:
    """For each solar forecast column, the lead (0 to 48 hours) at which it is closest to what happened."""
    with open(folder / "weather.csv", newline="") as f:
        rows = [{k: float(v) for k, v in r.items()} for r in csv.DictReader(f)]
    out = {}
    for kind in ("direct_solar_irradiance", "diffuse_solar_irradiance"):
        actual = [r[kind] for r in rows]
        for k in (1, 2, 3):
            column = [r[f"{kind}_predicted_{k}"] for r in rows]
            error = {h: math.fsum(abs(p - a) for p, a in zip(column, actual[h:])) / (len(rows) - h)
                     for h in range(49)}
            best = sorted(error, key=error.get)[:2]
            out[f"{kind}_predicted_{k}"] = {
                "best_lead_hours": best[0], "mean_error_w_m2": error[best[0]],
                "next_best_lead_hours": best[1], "next_best_mean_error_w_m2": error[best[1]],
            }
    out["january_mean_w_m2"] = {k: math.fsum(r[k] for r in rows) / len(rows)
                                for k in ("direct_solar_irradiance", "diffuse_solar_irradiance")}
    return out


def gate_4(candidates: dict) -> str:
    """The rule in PREREG.md, Gate 4."""
    if candidates[README_BASELINE]["floored"]["passes"]:
        return f"passed: {README_BASELINE} with the per home zero floor is lane 1"
    others = [f"{n} ({kind})" for n, c in candidates.items() for kind in ("floored", "signed") if c[kind]["passes"]]
    if others:
        return "stopped: only another setup passes, which needs a dated amendment: " + ", ".join(others)
    return "failed: no candidate passes, development stops"


def rounded(value):
    """Six decimals in the committed file, so it does not carry noise from the last bits of a float."""
    if isinstance(value, dict):
        return {k: rounded(v) for k, v in value.items()}
    if isinstance(value, list):
        return [rounded(v) for v in value]
    return round(value, 6) if isinstance(value, float) else value


def main() -> int:
    with ProcessPoolExecutor(max_workers=len(CANDIDATES)) as pool:
        runs = dict(zip(CANDIDATES, pool.map(simulate, CANDIDATES)))
    first = runs[CANDIDATES[0]]
    assert all(r["equipment"] == first["equipment"] and r["target_kwh"] == first["target_kwh"] for r in runs.values())
    candidates = {}
    for name, r in runs.items():
        run = scorer.Run(**{k: r[k] for k in ("net_kwh", "indoor_c", "battery_kwh", "heat_pump_kwh", "battery_soc")})
        assert r["control"]["battery_energy_moved_kwh"] == 0.0
        candidates[name] = {
            "floored": against_target(scorer.neighborhood(run.net_kwh), r["target_kwh"]),
            "signed": against_target(scorer.neighborhood(run.net_kwh, floor=False), r["target_kwh"]),
            "diagnostic_simulator_without_storage": against_target(r["without_storage_kwh"], r["target_kwh"]),
            "control": r["control"],
            "score": scorer.score(run, r["target_kwh"]),
        }
    result = {
        "gate_4": gate_4(candidates),
        "candidates": candidates,
        "equipment": first["equipment"],
        "solar_forecast_lead": solar_forecast_lead(runner.JANUARY),
    }
    OUTPUT.write_bytes((json.dumps(rounded(result), indent=2) + "\n").encode())
    print(result["gate_4"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
