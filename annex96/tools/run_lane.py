"""Runs a lane on January through the harness, twice at the same time, and checks that the logs are the same bytes.

    python annex96/tools/run_lane.py 1 --name lane1_proof
    python annex96/tools/run_lane.py 5 --name lane5 --folder part2 --official
    python annex96/tools/run_lane.py diagnostic --folder part2_diagnostic

Logs go to annex96_runs in the home folder, or a folder in it, as <name>_a.jsonl and <name>_b.jsonl. Both are the same
run: a run number is only for a lane that differs from run to run. Lane 1 is also compared with lane1_january.json. An
official run needs a clean tree.

The diagnostic run (lane3_design.md, h) is not a lane. It is made once, is never official, and its log is named
diagnostic_real_future.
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
import lane2  # noqa: E402
import lane3  # noqa: E402
from diagnostic import RealFuture  # noqa: E402
from lane1 import Lane1  # noqa: E402
from lane5 import Lane5  # noqa: E402

DIAGNOSTIC = "diagnostic"


def controller(lane: int | str):
    """A lane as it is frozen. Nothing about it can be set from here."""
    made = {1: Lane1, 2: lambda: lane2.Lane2(**lane2.FROZEN), 3: lambda: lane3.Lane3(**lane3.FROZEN), 5: Lane5,
            DIAGNOSTIC: lambda: RealFuture(**lane3.FROZEN)}
    if lane not in made:
        raise SystemExit(f"lane {lane} is not built")
    return made[lane]()


def one(lane: int | str, name: str, official: bool, folder: str = "") -> dict:
    result = harness.run(controller(lane), harness.RUNS / folder / f"{name}.jsonl", official=official)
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
    parser.add_argument("lane", type=lambda text: text if text == DIAGNOSTIC else int(text))
    parser.add_argument("--name")
    parser.add_argument("--folder", default="", help="a folder in annex96_runs")
    parser.add_argument("--official", action="store_true")
    args = parser.parse_args()
    if args.lane == DIAGNOSTIC:
        if args.official or args.name:
            raise SystemExit("the diagnostic run is never official and has its own name")
        if not harness.code_state()[1]:
            raise SystemExit("commit the code first")
        r = one(DIAGNOSTIC, harness.DIAGNOSTIC, False, args.folder)
        print(f"{harness.DIAGNOSTIC}, not a lane, at {r['code_commit'][:7]}: log {r['sha256']}, deciding number "
              f"{r['score']['tracking']['deciding_number']:.6f}, seconds {r['seconds']:.1f}")
        return 0
    if not args.name:
        raise SystemExit("a lane's run needs a name")
    with ProcessPoolExecutor(max_workers=2) as pool:
        a, b = [f.result() for f in [pool.submit(one, args.lane, f"{args.name}_{x}", args.official, args.folder)
                                    for x in "ab"]]
    same = a["path"].read_bytes() == b["path"].read_bytes()
    print(f"lane {args.lane} at {a['code_commit'][:7]}, clean tree {a['clean_tree']}, official {args.official}")
    print(f"log {a['sha256']}, repeat {'identical' if same else 'DIFFERENT'}")
    print(f"deciding number {a['score']['tracking']['deciding_number']:.6f}, "
          f"seconds {a['seconds']:.1f} and {b['seconds']:.1f}")
    for r in (a, b):
        if "checks" in r:
            print(f"{r['checks']['log']}: {r['checks']['hours_compared']} hours compared with the simulator, "
                  f"largest difference {r['checks']['largest_difference']}")
    wrong = [] if same else ["the two logs"]
    if args.lane == 1:
        wrong += lane_1_differences(a)
        print("differs from lane1_january.json:", ", ".join(wrong) or "nothing")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
