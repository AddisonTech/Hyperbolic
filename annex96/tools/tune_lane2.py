"""Lane 2's tuning on January (PREREG.md). A list of settings is written first and committed, then every one is run.

    python annex96/tools/tune_lane2.py --write-list
    python annex96/tools/tune_lane2.py

The first list had 40 settings: the middle one, each number moved to its low and its high value alone (12), and 27 that
cover the combinations evenly (every low, middle and high value nine times, and every pair of values of any two
numbers three times). None met the comfort condition. Its settings, runs and result stay in lane2_tuning.json as they
were, and lane 2 no longer takes one of its numbers, so it cannot be run again.

The second list, under second_list, has 20: batteries only (no heating added, and a margin that leaves nothing to
ease), every pair of four jump limits and three raise_max values (12), and 7 that move the other numbers. Batteries
only is run first and alone. Its temperatures and heating have to be lane 1's in every home and hour, or nothing else
is run. Heating is all that reaches the homes' temperatures, so any difference would be a fault.

The setting kept is the one with the lowest January deciding number among all runs that meet the comfort condition
against lane 1. Each run's log is in annex96_runs.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "tools")]

import harness  # noqa: E402
import scorer  # noqa: E402
from january_checks import rounded  # noqa: E402
from lane2 import EASE_MAX, SETTINGS, Lane2  # noqa: E402

TUNING = HERE / "lane2_tuning.json"
LANE_1 = HERE / "lane1_january.json"
LANE_1_LOG = harness.RUNS / "lane1_proof_a.jsonl"
MOST_RUNS = 60
WORKERS = 7
VALUES = {
    "gain": (0.7, 0.85, 1.0),
    "discharge_share": (0.25, 0.5, 1.0),
    "raise_margin_c": (0.5, 1.0, 2.0),
    "raise_max": (0.15, 0.3, 0.6),
    "ease_margin_c": (0.25, 0.5, 1.0),
    "ease_max": (0.25, 0.5, 1.0),
}
BATTERIES_ONLY = (0.85, 0.5, 1.0, 0.0, 4.0, 5.0)
SECOND = [
    BATTERIES_ONLY,
    *[(0.85, 0.5, 1.0, raise_max, 0.5, jump) for jump in (4.0, 5.0, 7.0, 10.0) for raise_max in (0.15, 0.3, 0.6)],
    (1.0, 0.5, 1.0, 0.3, 0.5, 5.0),
    (1.0, 0.5, 1.0, 0.6, 0.5, 5.0),
    (1.0, 1.0, 1.0, 0.6, 0.25, 4.0),
    (0.85, 1.0, 1.0, 0.3, 0.5, 5.0),
    (0.85, 0.5, 2.0, 0.3, 0.5, 5.0),
    (0.85, 0.5, 2.0, 0.15, 0.5, 5.0),
    (0.85, 0.5, 1.0, 0.3, 0.25, 5.0),
]


def settings_to_try() -> list[dict]:
    middle = (1,) * 6
    alone = [middle[:i] + (level,) + middle[i + 1:] for i in range(6) for level in (0, 2)]
    even = [(a, b, c, (a + b + c) % 3, (a + 2 * b) % 3, (b + 2 * c) % 3)
            for a in range(3) for b in range(3) for c in range(3)]
    return [{name: VALUES[name][level] for name, level in zip(VALUES, levels)} for levels in [middle, *alone, *even]]


def second_list() -> list[dict]:
    return [dict(zip(SETTINGS, values)) for values in SECOND]


def kept(runs: list[dict]) -> dict | None:
    """The run with the lowest deciding number among those that meet the comfort condition. The first, if tied."""
    passing = [r for r in runs if r["comfort_condition_met"]]
    return min(passing, key=lambda r: r["deciding_number"]) if passing else None


def log_path(number: int) -> Path:
    return harness.RUNS / f"lane2_tuning_{number:02d}.jsonl"


def one(number: int, settings: dict) -> dict:
    result = harness.run(Lane2(**settings), log_path(number))
    lane_1 = json.loads(LANE_1.read_text())["score"]["comfort"]["hours_outside"]
    condition = scorer.comfort_condition(result["score"]["comfort"]["hours_outside"], lane_1)
    return {
        "run": number, "settings": settings, "deciding_number": result["score"]["tracking"]["deciding_number"],
        "comfort_condition_met": condition["met"], "failing_homes": condition["failing_homes"],
        "largest_extra_hours_in_a_home": max(condition["extra_hours"].values()),
        "percent_outside": result["score"]["comfort"]["percent_outside"],
        "code_commit": result["code_commit"], "clean_tree": result["clean_tree"], "log_sha256": result["sha256"],
    }


def differs_from_lane_1(log: dict, lane_1: dict) -> list[str]:
    """The heating and temperature columns that are not exactly lane 1's in every home and hour."""
    return [c for c in ("indoor_c", "heating_action_applied", "heat_pump_kwh")
            if [r[c] for r in log["home_rows"]] != [r[c] for r in lane_1["home_rows"]]]


def save(content: dict) -> None:
    TUNING.write_bytes((json.dumps(rounded(content), indent=2) + "\n").encode())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write-list", action="store_true")
    write_list = parser.parse_args().write_list
    content = json.loads(TUNING.read_text())
    if write_list:
        if "second_list" in content:
            raise SystemExit("the list is written already")
        content["second_list"] = {"fixed": {"ease_max": EASE_MAX}, "settings_to_try": second_list(),
                                  "batteries_only_differs_from_lane_1": None, "runs": [], "kept": None}
        save(content)
        return 0
    first, second = content["runs"], content["second_list"]
    todo = second["settings_to_try"]
    if second["runs"] or len(first) + len(todo) > MOST_RUNS:
        raise SystemExit(f"{len(first)} and {len(second['runs'])} runs recorded, {len(todo)} listed, "
                         f"at most {MOST_RUNS} allowed")
    if not harness.code_state()[1]:
        raise SystemExit("commit the list and the code first")
    numbers = range(len(first) + 1, len(first) + len(todo) + 1)
    second["runs"] = [one(numbers[0], todo[0])]
    wrong = differs_from_lane_1(harness.read_log(log_path(numbers[0])), harness.read_log(LANE_1_LOG))
    second["batteries_only_differs_from_lane_1"] = wrong
    if wrong:
        save(content)
        raise SystemExit(f"batteries only is not lane 1 in {', '.join(wrong)}. Nothing else was run")
    print("batteries only: heating and temperatures are exactly lane 1's in every home and hour", flush=True)
    with ProcessPoolExecutor(max_workers=WORKERS) as pool:
        second["runs"] += pool.map(one, numbers[1:], todo[1:])
    second["kept"] = kept(first + second["runs"])
    save(content)
    for r in sorted(second["runs"], key=lambda r: r["deciding_number"]):
        print(f"{r['run']:2d} {r['deciding_number']:7.3f} comfort {'met ' if r['comfort_condition_met'] else 'FAIL'}"
              f" {r['largest_extra_hours_in_a_home']:4d} {r['percent_outside']:5.1f}% {list(r['settings'].values())}")
    print("kept:", second["kept"] and second["kept"]["run"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
