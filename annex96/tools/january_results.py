"""Writes january_results.json from the official January logs, and the forecast check (PREREG.md, Gate 5).

    python annex96/tools/january_results.py

Everything about a lane is worked out from its log alone. Holds calculated numbers only: no target values and no
rows of data. No simulation is run.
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

OUTPUT = HERE / "january_results.json"
LANES = (1, 2)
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
    paths = [harness.RUNS / f"lane{lane}_{x}.jsonl" for x in "ab"]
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


def main() -> int:
    lanes = {}
    for lane in LANES:
        lanes[lane] = lane_result(lane, lanes.get(1))
    if len({r["code_commit"] for r in lanes.values()}) != 1:
        raise SystemExit("the lanes were not run from the same commit")
    # Lane 1 against itself, so that both lanes have the same entries.
    lanes[1] = lane_result(1, lanes[1])
    content = {"month": "January", "lanes": {str(k): v for k, v in lanes.items()}, "forecast_check": forecast_check()}
    OUTPUT.write_bytes((json.dumps(rounded(content), indent=2) + "\n").encode())
    print(f"wrote {OUTPUT.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
