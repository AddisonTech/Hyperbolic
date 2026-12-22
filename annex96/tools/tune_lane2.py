"""Lane 2's tuning on January (PREREG.md). The list of settings is written first and committed, then every one is run.

    python annex96/tools/tune_lane2.py --write-list
    python annex96/tools/tune_lane2.py

The list has 40 settings: the middle one, each number moved to its low and its high value alone (12), and 27 that
cover the combinations evenly (every low, middle and high value nine times, and every pair of values of any two
numbers three times). The setting kept is the one with the lowest January deciding number among those that meet the
comfort condition against lane 1. Everything is recorded in lane2_tuning.json, each run's log in annex96_runs.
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
from lane2 import SETTINGS, Lane2  # noqa: E402

TUNING = HERE / "lane2_tuning.json"
LANE_1 = HERE / "lane1_january.json"
MOST_RUNS = 40
WORKERS = 6
VALUES = {
    "gain": (0.7, 0.85, 1.0),
    "discharge_share": (0.25, 0.5, 1.0),
    "raise_margin_c": (0.5, 1.0, 2.0),
    "raise_max": (0.15, 0.3, 0.6),
    "ease_margin_c": (0.25, 0.5, 1.0),
    "ease_max": (0.25, 0.5, 1.0),
}


def settings_to_try() -> list[dict]:
    middle = (1,) * 6
    alone = [middle[:i] + (level,) + middle[i + 1:] for i in range(6) for level in (0, 2)]
    even = [(a, b, c, (a + b + c) % 3, (a + 2 * b) % 3, (b + 2 * c) % 3)
            for a in range(3) for b in range(3) for c in range(3)]
    return [{name: VALUES[name][level] for name, level in zip(SETTINGS, levels)} for levels in [middle, *alone, *even]]


def kept(runs: list[dict]) -> dict | None:
    """The run with the lowest deciding number among those that meet the comfort condition. The first, if tied."""
    passing = [r for r in runs if r["comfort_condition_met"]]
    return min(passing, key=lambda r: r["deciding_number"]) if passing else None


def one(number: int, settings: dict) -> dict:
    result = harness.run(Lane2(**settings), harness.RUNS / f"lane2_tuning_{number:02d}.jsonl")
    lane_1 = json.loads(LANE_1.read_text())["score"]["comfort"]["hours_outside"]
    condition = scorer.comfort_condition(result["score"]["comfort"]["hours_outside"], lane_1)
    return {
        "run": number, "settings": settings, "deciding_number": result["score"]["tracking"]["deciding_number"],
        "comfort_condition_met": condition["met"], "failing_homes": condition["failing_homes"],
        "largest_extra_hours_in_a_home": max(condition["extra_hours"].values()),
        "percent_outside": result["score"]["comfort"]["percent_outside"],
        "code_commit": result["code_commit"], "clean_tree": result["clean_tree"], "log_sha256": result["sha256"],
    }


def save(content: dict) -> None:
    TUNING.write_bytes((json.dumps(rounded(content), indent=2) + "\n").encode())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write-list", action="store_true")
    if parser.parse_args().write_list:
        if TUNING.exists():
            raise SystemExit("the list is written already")
        save({"settings_to_try": settings_to_try(), "runs": [], "kept": None})
        return 0
    content = json.loads(TUNING.read_text())
    todo = content["settings_to_try"]
    if content["runs"] or len(todo) > MOST_RUNS:
        raise SystemExit(f"{len(content['runs'])} runs recorded and {len(todo)} listed, at most {MOST_RUNS} allowed")
    if not harness.code_state()[1]:
        raise SystemExit("commit the list and the code first")
    with ProcessPoolExecutor(max_workers=WORKERS) as pool:
        content["runs"] = list(pool.map(one, range(1, len(todo) + 1), todo))
    content["kept"] = kept(content["runs"])
    save(content)
    for r in sorted(content["runs"], key=lambda r: r["deciding_number"]):
        print(f"{r['run']:2d} {r['deciding_number']:7.3f} comfort {'met ' if r['comfort_condition_met'] else 'FAIL'}"
              f" {r['largest_extra_hours_in_a_home']:4d} {r['percent_outside']:5.1f}% {list(r['settings'].values())}")
    print("kept:", content["kept"] and content["kept"]["run"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
