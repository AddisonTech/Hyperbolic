"""Writes january_results.json from the official January logs, and the forecast check (PREREG.md, Gate 5).

    python annex96/tools/january_results.py

Everything about a lane is worked out from its log alone. Holds calculated numbers only: no target values and no
rows of data. No simulation is run.

The logs are those of part 2: lanes 1, 2, 3 and 5, twice each, all from one commit. Before anything is written, lanes 1
and 2 have to repeat what was recorded in part 1, and lane 3 has to repeat the tuning run it was frozen at. Then the
spending gate is read from the unrounded scores. Lane 5's own copies of the homes have to have been compared with the
simulator in every hour of both its runs, and the diagnostic run has to come from the same commit. Only its commit is
read here: it has no part in any number.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Mapping, Sequence

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "tools")]

import harness  # noqa: E402
import runner  # noqa: E402
import scorer  # noqa: E402
from january_checks import rounded  # noqa: E402
from lane1_check import comfort_numbers  # noqa: E402
from lane5 import TOLERANCE  # noqa: E402

OUTPUT = HERE / "january_results.json"
TUNING = HERE / "lane3_tuning.json"
FOLDER = harness.RUNS / "part2"
DIAGNOSTIC_LOG = harness.RUNS / "part2_diagnostic" / f"{harness.DIAGNOSTIC}.jsonl"
LANES = (1, 2, 3, 5)
CHECKED = ("indoor_c", "battery_soc")
LANE_4_FROM = 10.0  # percent. PREREG.md, Spending gate
LEADS = {1: 6, 2: 12, 3: 24}  # forecast column to hours ahead
SCANNED_LEADS = 48
WEATHER = {  # name in weather.csv to its unit and whether controllers are shown it
    "outdoor_dry_bulb_temperature": ("C", True),
    "direct_solar_irradiance": ("W/m2", True),
    "diffuse_solar_irradiance": ("W/m2", False),
}


def change(now, before):
    """The same shape as the comfort numbers, each value less lane 1's. None where either has no value."""
    if isinstance(now, Mapping):
        return {k: change(now[k], before[k]) for k in now}
    return None if now is None or before is None else now - before


def largest_one_hour_rise(indoor_c: Mapping[str, Sequence[float]]) -> dict:
    """Each home's largest rise in indoor temperature from one hour to the next. C."""
    return {h: max(b - a for a, b in zip(v, v[1:])) for h, v in indoor_c.items()}


def largest_discomfort_increase(now: Mapping, before: Mapping) -> dict:
    """The home whose degree hours outside the band, both sides added, went up the most against lane 1."""
    def total(comfort, home):
        return comfort["degree_hours_below_20c"][home] + comfort["degree_hours_above_24c"][home]

    extra = {h: total(now, h) - total(before, h) for h in now["degree_hours_below_20c"]}
    home = max(extra, key=extra.__getitem__)
    return {"home": home, "degree_hours": extra[home]}


def forecast_error(actual: Sequence[float], forecast: Sequence[float], lead: int) -> dict:
    """What was forecast at hour t against what happened at t + lead, only where both hours are in the series."""
    pairs = list(zip(forecast, actual[lead:]))
    return {"pairs": len(pairs), "mean_absolute_error": math.fsum(abs(f - a) for f, a in pairs) / len(pairs)}


def forecast_check(folder: Path = runner.JANUARY) -> dict:
    with open(folder / "weather.csv", newline="") as f:
        rows = [{k: float(v) for k, v in r.items()} for r in csv.DictReader(f)]
    if len(rows) != runner.LAST_JANUARY_STEP + 1:
        raise SystemExit(f"weather.csv has {len(rows)} hours, not January's")
    out = {}
    for name, (unit, shown) in WEATHER.items():
        actual = [r[name] for r in rows]
        out[name] = {"unit": unit, "shown_to_controllers": shown, "january_mean": math.fsum(actual) / len(actual)}
        for column, lead in LEADS.items():
            forecast = [r[f"{name}_predicted_{column}"] for r in rows]
            by_lead = {h: forecast_error(actual, forecast, h)["mean_absolute_error"] for h in range(SCANNED_LEADS + 1)}
            out[name][f"{lead}_hours_ahead"] = {**forecast_error(actual, forecast, lead),
                                                "best_matching_lead_hours": min(by_lead, key=by_lead.__getitem__)}
    return out


def lane_result(lane: int, lane_1: dict | None) -> dict:
    """One lane from its two official logs, which have to be the same bytes."""
    paths = [FOLDER / f"lane{lane}_{x}.jsonl" for x in "ab"]
    digests = {hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    if len(digests) != 1:
        raise SystemExit(f"lane {lane}: the two official logs differ")
    log = harness.read_log(paths[0])
    header = log["header"]
    if not (header["official"] and header["clean_tree"] and header["lane"] == lane):
        raise SystemExit(f"lane {lane}: not an official log from a clean tree")
    score = harness.score(log, lane_1 and lane_1["score"]["energy_kwh"])
    comfort = comfort_numbers(log["run"].indoor_c, log["setpoint_c"])
    out = {
        "settings": header["settings"], "code_commit": header["code_commit"], "log_sha256": digests.pop(),
        "identical_runs": len(paths), "score": score, "supplementary_comfort": comfort,
        "largest_one_hour_rise_c": largest_one_hour_rise(log["run"].indoor_c),
    }
    if lane_1:
        before = lane_1["supplementary_comfort"]
        out["comfort_condition_against_lane_1"] = scorer.comfort_condition(score["comfort"]["hours_outside"],
                                                                           lane_1["score"]["comfort"]["hours_outside"])
        out["supplementary_comfort_change_against_lane_1"] = change(comfort, before)
        out["largest_increase_in_discomfort_degree_hours_in_a_home"] = largest_discomfort_increase(comfort, before)
    return out


def lane_5_checks(steps: int = runner.LAST_JANUARY_STEP + 1, homes: int = 25) -> dict:
    """How far lane 5's copies were from the simulator, the most over both runs. Every hour and home has to be in."""
    largest = dict.fromkeys(CHECKED, 0.0)
    for x in "ab":
        path = FOLDER / f"lane5_{x}.jsonl"
        found = json.loads(harness.check_path(path).read_text())
        if found["log_sha256"] != hashlib.sha256(path.read_bytes()).hexdigest():
            raise SystemExit(f"{path.name}: the check is not of this log")
        if (found["hours_compared"], found["homes"]) != (steps, homes) or not all(
                found["largest_difference"][k] <= TOLERANCE for k in CHECKED):
            raise SystemExit(f"{path.name}: the copies were not within {TOLERANCE} of the simulator in every hour")
        largest = {k: max(v, found["largest_difference"][k]) for k, v in largest.items()}
    return {"hours_compared": steps, "homes": homes, "largest_difference": largest}


def same_commit(lanes: Mapping[int, dict]) -> bool:
    """Whether every lane and the diagnostic run were run from one clean commit."""
    with open(DIAGNOSTIC_LOG, encoding="ascii") as f:
        header = json.loads(next(f))
    return header["clean_tree"] and {r["code_commit"] for r in lanes.values()} == {header["code_commit"]}


def spending_gate(cv3: float, cv5: float) -> dict:
    """PREREG.md, Spending gate. Read from unrounded numbers, and the number alone decides."""
    improvement = (cv3 - cv5) / cv3 * 100
    return {"lane_3_deciding_number": cv3, "lane_5_deciding_number": cv5, "improvement_percent": improvement,
            "lane_4_is_built_from_percent": LANE_4_FROM,
            "lane_4": "to be built" if improvement >= LANE_4_FROM else "not tested, for cost"}


def differences(now, before, at: str = "") -> list[str]:
    """Where two results differ, as paths. Keys that only one of them has count."""
    if isinstance(now, Mapping) and isinstance(before, Mapping):
        return [p for k in sorted(set(now) | set(before), key=str) for p in (
            differences(now[k], before[k], f"{at}/{k}") if k in now and k in before else [f"{at}/{k}"])]
    if isinstance(now, list) and isinstance(before, list) and len(now) == len(before):
        return [p for i, (a, b) in enumerate(zip(now, before)) for p in differences(a, b, f"{at}/{i}")]
    return [] if now == before and type(now) is type(before) else [at]


def not_repeated(lanes: Mapping[int, dict]) -> list[str]:
    """What part 2 does not repeat: lanes 1 and 2 as recorded, at the six decimals kept, and lane 3's tuning run, every
    number in its log exactly."""
    hashes = {"code_commit", "log_sha256"}
    recorded = json.loads(OUTPUT.read_text())["lanes"]
    wrong = [f"lane {lane}{p}" for lane in (1, 2) for p in differences(
        {k: v for k, v in json.loads(json.dumps(rounded(lanes[lane]))).items() if k not in hashes},
        {k: v for k, v in recorded[str(lane)].items() if k not in hashes})]
    tuning = json.loads(TUNING.read_text())
    kept = next(r for r in tuning["corrected_optimizer"]["runs"] if r["run"] == tuning["kept"]["run"])
    path = harness.RUNS / kept["log"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != kept["log_sha256"]:
        raise SystemExit(f"{path.name} is not the log that was recorded")
    then, now = harness.read_log(path), harness.read_log(FOLDER / "lane3_a.jsonl")
    for part in ("home_rows", "hour_rows"):
        rows = sum(a != b for a, b in zip(now[part], then[part]))
        wrong += [f"lane 3: {rows} {part} differ from {path.name}"] if rows else []
    return wrong + [f"lane 3 header: {k}" for k in ("settings", "equipment", "homes", "steps", "packages")
                    if now["header"][k] != then["header"][k]]


def main() -> int:
    lanes = {}
    for lane in LANES:
        lanes[lane] = lane_result(lane, lanes.get(1))
    if not same_commit(lanes):
        raise SystemExit("the lanes and the diagnostic run were not all run from the same clean commit")
    checks = lane_5_checks()
    # Lane 1 against itself, so that every lane has the same entries.
    lanes[1] = lane_result(1, lanes[1])
    wrong = not_repeated(lanes)
    if wrong:
        raise SystemExit("nothing written. Not repeated: " + ", ".join(wrong))
    gate = spending_gate(*(lanes[n]["score"]["tracking"]["deciding_number"] for n in (3, 5)))
    print("lanes 1 and 2 repeat part 1, and lane 3 its tuning run. Spending gate, unrounded:", gate)
    content = {"month": "January", "lanes": {str(k): v for k, v in lanes.items()}, "spending_gate": gate,
               "forecast_check": forecast_check()}
    content = rounded(content)
    content["lanes"]["5"]["copies_against_the_simulator"] = checks  # not rounded: the limit is at the sixth decimal
    OUTPUT.write_bytes((json.dumps(content, indent=2) + "\n").encode())
    print(f"wrote {OUTPUT.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
