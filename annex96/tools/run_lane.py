"""Runs a lane on January through the harness, twice at the same time, and checks that the logs are the same bytes.

    python annex96/tools/run_lane.py 1 --name lane1_proof
    python annex96/tools/run_lane.py 1 --name lane1 --official

Logs go to annex96_runs in the home folder, as <name>_a.jsonl and <name>_b.jsonl. Both are the same run: a run
number is only for a lane that differs from run to run. Lane 1 is also compared with lane1_january.json. An official
run needs a clean tree.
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
import lane1_check  # noqa: E402
import scorer  # noqa: E402
from january_checks import against_target, rounded  # noqa: E402
from lane1 import Lane1  # noqa: E402
from lane2 import FROZEN, Lane2  # noqa: E402


def controller(lane: int):
    if lane == 1:
        return Lane1()
    if lane == 2:
        return Lane2(**FROZEN)
    raise SystemExit(f"lane {lane} is not built")


def one(lane: int, name: str, official: bool) -> dict:
    result = harness.run(controller(lane), harness.RUNS / f"{name}.jsonl", official=official)
    if harness.score_from_log(result["path"]) != result["score"]:
        raise RuntimeError(f"{name}: the score rebuilt from the log is not the live score")
    return result


def lane_1_differences(result: dict) -> list[str]:
    """What differs from lane1_january.json, at its six decimals. Empty when lane 1 came out the same."""
    recorded = json.loads((HERE / "lane1_january.json").read_text())
    net, target = result["run"].net_kwh, result["target_kwh"]
    comfort = lane1_check.comfort_numbers(result["run"].indoor_c, result["setpoint_c"])
    now = {
        "score": result["score"],
        "floored": against_target(scorer.neighborhood(net), target),
        "signed": against_target(scorer.neighborhood(net, floor=False), target),
        "comfort": comfort,
        "nonbinding_comfort_condition": lane1_check.nonbinding(comfort["hours_outside"],
                                                               result["score"]["scored_hours"]),
    }
    return [k for k, v in now.items() if json.loads(json.dumps(rounded(v))) != recorded[k]]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("lane", type=int)
    parser.add_argument("--name", required=True)
    parser.add_argument("--official", action="store_true")
    args = parser.parse_args()
    with ProcessPoolExecutor(max_workers=2) as pool:
        a, b = [f.result() for f in [pool.submit(one, args.lane, f"{args.name}_{x}", args.official) for x in "ab"]]
    same = a["path"].read_bytes() == b["path"].read_bytes()
    print(f"lane {args.lane} at {a['code_commit'][:7]}, clean tree {a['clean_tree']}, official {args.official}")
    print(f"log {a['sha256']}, repeat {'identical' if same else 'DIFFERENT'}")
    print(f"deciding number {a['score']['tracking']['deciding_number']:.6f}, "
          f"seconds {a['seconds']:.1f} and {b['seconds']:.1f}")
    wrong = [] if same else ["the two logs"]
    if args.lane == 1:
        wrong += lane_1_differences(a)
        print("differs from lane1_january.json:", ", ".join(wrong) or "nothing")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
