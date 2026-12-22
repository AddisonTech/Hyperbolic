"""Amendment 1 (PREREG.md): lane 1 on the January copies, and how it compares with the organizers' own run.

    python annex96/tools/lane1_check.py

Lane 1 is the simulator's PITemperatureController with kp 0.01 and ki 0.05, every other setting at its default and
the battery action set to zero. The evidence file holds the January rows of the organizers' own baseline run. It
stays outside the repository, and it is refused unless its hash is the recorded one. Writes lane1_january.json, which
holds errors, totals and this run's own numbers, and no target values or evidence rows.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import sys
from pathlib import Path
from statistics import median
from typing import Mapping, Sequence

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "tools")]

import january_checks  # noqa: E402
import runner  # noqa: E402
import scorer  # noqa: E402
from january_checks import INDOOR, SETPOINT, against_target, rounded  # noqa: E402

KP, KI = 0.01, 0.05
EVIDENCE = Path.home() / "annex96_evidence" / "organizers_january.csv"
EVIDENCE_SHA256 = "04ad7d84f18a9f23f779a4271f71e57f3fba0b9c2a8b691e37f7c39e8ece887f"
EVIDENCE_COLUMNS = ("net", "solar", "heating", "battery", "indoor_c", "setpoint_c")
HOURS = scorer.JANUARY_DAYS * scorer.HOURS
OUTPUT = HERE / "lane1_january.json"

Table = Mapping[str, Sequence[float]]  # home name to hourly values


def swap_solar(net_kwh: Table, own_solar_kwh: Table, other_solar_kwh: Table) -> dict[str, list[float]]:
    """Each home's signed net electricity with another run's solar in place of its own.

    Solar is negative when it generates, as the simulator records it.
    """
    if not set(net_kwh) == set(own_solar_kwh) == set(other_solar_kwh):
        raise ValueError("homes differ")
    out = {}
    for home, net in net_kwh.items():
        own, other = own_solar_kwh[home], other_solar_kwh[home]
        if not len(net) == len(own) == len(other):
            raise ValueError(f"{home}: hours differ")
        if max(own) > 0 or max(other) > 0:
            raise ValueError(f"{home}: solar has to be zero or negative")
        out[home] = [n - a + b for n, a, b in zip(net, own, other)]
    return out


def comfort_numbers(indoor_c: Table, setpoint_c: Table) -> dict:
    """The supplementary comfort numbers in Amendment 1. The limits themselves are inside the band."""
    low, high = scorer.COMFORT_LOW_C, scorer.COMFORT_HIGH_C
    pairs = [(t, s) for home in indoor_c for t, s in zip(indoor_c[home], setpoint_c[home])]
    below = {home: sum(t < low for t in values) for home, values in indoor_c.items()}
    above = sum(t > high for t, _ in pairs)
    warm = [t for t, s in pairs if s >= low]

    def percent(count, of=len(pairs)):
        return count / of * 100 if of else None

    return {
        "home_hours": len(pairs),
        "percent_below_20c": percent(sum(below.values())),
        "percent_above_24c": percent(above),
        "percent_in_band": percent(len(pairs) - sum(below.values()) - above),
        "hours_outside": scorer.comfort(indoor_c)["hours_outside"],
        "hours_below_20c": below,
        "median_hours_below_20c": median(below.values()),
        "worst_hours_below_20c": max(below.values()),
        "homes_below_20c_every_hour": sum(below[home] == len(values) for home, values in indoor_c.items()),
        "degree_hours_below_20c": {h: math.fsum(max(low - t, 0.0) for t in v) for h, v in indoor_c.items()},
        "degree_hours_above_24c": {h: math.fsum(max(t - high, 0.0) for t in v) for h, v in indoor_c.items()},
        "coldest_indoor_c": min(t for t, _ in pairs),
        "percent_more_than_1c_below_setpoint": percent(sum(s - t > 1.0 for t, s in pairs)),
        "home_hours_with_setpoint_20c_or_more": len(warm),
        "percent_below_20c_when_setpoint_20c_or_more": percent(sum(t < low for t in warm), len(warm)),
    }


def nonbinding(lane_1_hours_outside: Mapping[str, int], scored_hours: int) -> dict:
    """Homes whose comfort condition no controller can fail: lane 1's hours plus the allowance fill the month."""
    homes = {h: n for h, n in lane_1_hours_outside.items() if n + scorer.COMFORT_ALLOWANCE_HOURS >= scored_hours}
    return {"homes": len(homes), "percent_of_homes": len(homes) / len(lane_1_hours_outside) * 100,
            "lane_1_hours_outside": homes}


def differences(theirs: Table, ours: Table, apart_kwh: float = 0.01) -> dict:
    """How far two runs of the same homes are apart: per home, theirs minus ours, over the hours of the month."""
    gaps = {h: [a - b for a, b in zip(theirs[h], ours[h])] for h in ours}
    return {
        "mean_hourly_difference_kwh_by_home": {h: math.fsum(g) / len(g) for h, g in gaps.items()},
        "mean_hourly_absolute_difference_kwh_by_home": {
            h: math.fsum(abs(v) for v in g) / len(g) for h, g in gaps.items()},
        "largest_hourly_difference_kwh_by_home": {h: max(abs(v) for v in g) for h, g in gaps.items()},
        "first_step_apart_by_home": {
            h: next(n for n, v in enumerate(g) if abs(v) > apart_kwh)
            for h, g in gaps.items() if max(abs(v) for v in g) > apart_kwh},
        "apart_means_more_than_kwh": apart_kwh,
    }


def total(table: Table) -> float:
    return math.fsum(v for values in table.values() for v in values)


def simulate() -> dict:
    """Lane 1's January. Stops if a battery moved or a heating action is not the one recomputed for that home."""
    env = runner.start()
    import torch
    from citylearn.agents.rbc import PITemperatureController

    torch.set_num_threads(1)
    agent = PITemperatureController(env, kp=KP, ki=KI)
    buildings = env.buildings
    battery_at = [names.index("electrical_storage") for names in env.action_names]
    heating_at = [names.index("heating_device") for names in env.action_names]
    integral = [0.0] * len(buildings)
    worst_action_gap = 0.0
    observations, _ = env.reset()
    agent.reset()
    done = False
    while not done:
        now = env.time_step
        actions = [list(a) for a in agent.predict(observations, deterministic=True)]
        for i, b in enumerate(buildings):
            seen = dict(zip(agent.observation_names[i], observations[i]))
            assert seen[INDOOR] == b.energy_simulation.indoor_dry_bulb_temperature[now]
            assert seen[SETPOINT] == b.energy_simulation.indoor_dry_bulb_temperature_heating_set_point[now]
            error = float(seen[SETPOINT]) - float(seen[INDOOR])
            integral[i] = 0.0 if abs(error) <= 0.5 else max(min(integral[i] + error, 10.0), -10.0)
            want = 0.0 if abs(error) <= 0.5 else min(max(KP * error + KI * integral[i], 0.0), 1.0)
            worst_action_gap = max(worst_action_gap, abs(want - actions[i][heating_at[i]]))
            actions[i][battery_at[i]] = 0.0
        observations, _, done, _, _ = env.step(actions)
    assert env.time_step == runner.LAST_JANUARY_STEP
    assert worst_action_gap < 1e-6, f"a heating action is off by {worst_action_gap}"

    def table(get):
        return {b.name: [float(v) for v in get(b)] for b in buildings}

    battery_kwh = table(lambda b: b.electrical_storage_electricity_consumption)
    balance = table(lambda b: b.electrical_storage.energy_balance)
    moved = math.fsum(abs(v) for t in (battery_kwh, balance) for values in t.values() for v in values)
    assert moved == 0.0, f"the batteries moved {moved} kWh"
    return {
        "run": scorer.Run(
            net_kwh=table(lambda b: b.net_electricity_consumption),
            indoor_c=table(lambda b: b.indoor_dry_bulb_temperature),
            battery_kwh=battery_kwh,
            heat_pump_kwh=table(lambda b: b.heating_electricity_consumption),
            battery_soc=table(lambda b: b.electrical_storage.soc),
        ),
        "solar_kwh": table(lambda b: b.solar_generation),
        "setpoint_c": table(lambda b: b.indoor_dry_bulb_temperature_heating_set_point),
        "target_kwh": [float(v) for v in buildings[0].district_load_target.district_load_target],
        "solar_kw": {b.name: float(b.pv.nominal_power) for b in buildings},
        "control": {
            "agents": len(agent.action_names),
            "distinct_controller_states": len(agent.integral_errors),
            "largest_gap_to_recomputed_heating_action": float(worst_action_gap),
            "battery_energy_moved_kwh": moved,
        },
    }


def read_evidence(homes: list[str], path: Path = EVIDENCE, sha256: str = EVIDENCE_SHA256) -> dict[str, dict]:
    """The organizers' January by column and home name. The file numbers the homes in the dataset's order."""
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha256:
        raise SystemExit(f"{path.name} does not have the recorded hash")
    out = {c: {h: [] for h in homes} for c in EVIDENCE_COLUMNS}
    for n, row in enumerate(csv.DictReader(raw.decode().splitlines())):
        home, hour = divmod(n, HOURS)
        if (int(row["home"]), int(row["hour"])) != (home, hour):
            raise SystemExit(f"{path.name}: row {n + 1} is not home {home}, hour {hour}")
        for c in EVIDENCE_COLUMNS:
            out[c][homes[home]].append(float(row[c]))
    if any(len(v) != HOURS for v in out["net"].values()):
        raise SystemExit(f"{path.name}: not {len(homes)} homes of {HOURS} hours")
    return out


def compare(lane_1: dict, theirs: dict) -> dict:
    """The organizers' run beside lane 1. Solar size is worked out from each home's monthly totals only."""
    run, target = lane_1["run"], lane_1["target_kwh"]
    homes = list(run.net_kwh)
    # Same home and same hour on both sides, or none of the comparison means anything.
    gap = max(abs(a - b) for h in homes for a, b in zip(lane_1["setpoint_c"][h], theirs["setpoint_c"][h]))
    if gap > 1e-4:
        raise SystemExit(f"the evidence setpoints differ from this run's by up to {gap} C")
    solar_kw = {h: math.fsum(theirs["solar"][h]) / math.fsum(lane_1["solar_kwh"][h]) * lane_1["solar_kw"][h]
                for h in homes}

    def floored(net):
        return against_target(scorer.neighborhood(net), target)

    return {
        "evidence_sha256": EVIDENCE_SHA256,
        "organizers_floored": floored(theirs["net"]),
        "organizers_battery_energy_kwh": math.fsum(abs(v) for values in theirs["battery"].values() for v in values),
        "solar": {
            "lane_1_kw": math.fsum(lane_1["solar_kw"].values()),
            "organizers_estimated_kw": math.fsum(solar_kw.values()),
            "organizers_estimated_kw_by_home": solar_kw,
            "lane_1_generation_kwh": -total(lane_1["solar_kwh"]),
            "organizers_generation_kwh": -total(theirs["solar"]),
        },
        "heating": {
            "lane_1_kwh": total(run.heat_pump_kwh),
            "organizers_kwh": total(theirs["heating"]),
            **differences(theirs["heating"], run.heat_pump_kwh),
        },
        "diagnostic_swaps": {
            "lane_1_load_with_organizers_solar": floored(
                swap_solar(run.net_kwh, lane_1["solar_kwh"], theirs["solar"])),
            "organizers_load_with_lane_1_solar": floored(
                swap_solar(theirs["net"], theirs["solar"], lane_1["solar_kwh"])),
        },
    }


def main() -> int:
    lane_1 = simulate()
    run, target = lane_1["run"], lane_1["target_kwh"]
    gate_4 = json.loads(january_checks.OUTPUT.read_text())["equipment"]
    assert rounded(lane_1["solar_kw"]) == {h: e["solar_kw"] for h, e in gate_4.items()}
    score = scorer.score(run, target)
    comfort = comfort_numbers(run.indoor_c, lane_1["setpoint_c"])
    assert comfort["hours_outside"] == score["comfort"]["hours_outside"]
    result = {
        "controller": {"name": "PITemperatureController", "kp": KP, "ki": KI, "other_settings": "default",
                       "battery": "idle"},
        "floored": against_target(scorer.neighborhood(run.net_kwh), target),
        "signed": against_target(scorer.neighborhood(run.net_kwh, floor=False), target),
        "control": lane_1["control"],
        "score": score,
        "comfort": comfort,
        "nonbinding_comfort_condition": nonbinding(comfort["hours_outside"], score["scored_hours"]),
        "organizers": compare(lane_1, read_evidence(list(run.net_kwh))),
    }
    OUTPUT.write_bytes((json.dumps(rounded(result), indent=2) + "\n").encode())
    print(f"wrote {OUTPUT.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
