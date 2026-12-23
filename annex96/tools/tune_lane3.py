"""Lane 3's tuning on January (lane3_design.md, g). The list of settings is written and committed first.

    python annex96/tools/tune_lane3.py --write-list
    python annex96/tools/tune_lane3.py 1          batteries only, first and alone
    python annex96/tools/tune_lane3.py 2          the middle setting, alone: the timed run
    python annex96/tools/tune_lane3.py 3-59

Run 1 has to give lane 1's temperatures and heating in every home and hour, or nothing else is run. Every run is
recorded as it finishes, and a recorded run is never made again. The setting kept is chosen as lane 2's was: the
lowest January deciding number among the runs that meet the comfort condition against lane 1.
"""

from __future__ import annotations

import argparse
import collections
import ctypes
import json
import sys
from ctypes import wintypes
from multiprocessing import Pool
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "tools")]

import harness  # noqa: E402
import scorer  # noqa: E402
from january_checks import rounded  # noqa: E402
from lane3 import Lane3  # noqa: E402
from mpc import OK, SETTINGS  # noqa: E402
from tune_lane2 import LANE_1, LANE_1_LOG, differs_from_lane_1, kept  # noqa: E402

TUNING = HERE / "lane3_tuning.json"
MOST_RUNS = 60
WORKERS = 7
VALUES = {
    "margin_high": (0.5, 1.0, 1.5),
    "margin_low": (0.5, 1.0, 1.5),
    "surprise_c": (3.0, 5.0, 8.0),
    "heat_price": (0.01, 0.03, 0.06),
    "stored_value": (0.0, 0.03, 0.08),
    "tomorrow_weight": (0.25, 0.5, 1.0),
}
NO_HEATING = {"margin_high": 100.0, "margin_low": 100.0}
# The first six three level columns of the standard array of 18 runs, as levels 0 to 2. The last column's levels are
# relabeled, which keeps the balance, because with the usual labels two rows repeat settings listed before them.
EIGHTEEN = ("000002", "011110", "022221", "100111", "111222", "122000", "201020", "212101", "220212", "002210",
            "010021", "021102", "101201", "112012", "120120", "202122", "210200", "221011")


def settings_to_try() -> list[dict]:
    middle = (1,) * 6
    alone = [middle[:i] + (level,) + middle[i + 1:] for i in range(6) for level in (0, 2)]
    even = [(a, b, c, (a + b + c) % 3, (a + 2 * b) % 3, (b + 2 * c) % 3)
            for a in range(3) for b in range(3) for c in range(3)]
    levels = list(dict.fromkeys([middle, *alone, *even, *(tuple(map(int, row)) for row in EIGHTEEN)]))
    settings = [{name: VALUES[name][level] for name, level in zip(SETTINGS, row)} for row in levels]
    return [{**settings[0], **NO_HEATING}, *settings]


def log_path(number: int) -> Path:
    return harness.RUNS / f"lane3_tuning_{number:02d}.jsonl"


def peak_memory_mb() -> float | None:
    """The most memory this process has had in use. Windows only."""
    if sys.platform != "win32":
        return None

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in (
                "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]

    counters = Counters(cb=ctypes.sizeof(Counters))
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    if not kernel.K32GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        raise OSError(ctypes.get_last_error(), "no memory figures")
    return counters.PeakWorkingSetSize / 2 ** 20


def plan_numbers(log: dict) -> dict:
    """What the optimizer reported, and what the harness had to change. Predictions, not measured comfort."""
    hours = [r for r in log["hour_rows"] if r["solve_status"] is not None]
    cut = {r["step"] for r in log["home_rows"] if r["battery_action_requested"] != r["battery_action_applied"]}
    states = dict(collections.Counter(r["solve_status"] for r in hours))

    def total(name):
        return sum(r[name] or 0 for r in hours)

    return {
        "solve_status": states, "fallback_hours": len(hours) - states.get(OK, 0),
        "hours_with_a_battery_request_cut": len(cut),
        "homes_held_to_thermostat_at_the_end": hours[-1]["homes_held_to_thermostat"],
        "simplex_iterations_most_in_an_hour": max(r["simplex_iterations"] or 0 for r in hours),
        "predicted": {n: total(n) for n in ("plan_past_limits_home_hours", "plan_past_limits_degree_hours",
                                            "plan_added_home_hours_outside_band")},
    }


def one(task: tuple[int, dict]) -> dict:
    number, settings = task
    result = harness.run(Lane3(**settings), log_path(number))
    lane_1 = json.loads(LANE_1.read_text())["score"]["comfort"]["hours_outside"]
    condition = scorer.comfort_condition(result["score"]["comfort"]["hours_outside"], lane_1)
    return {
        "run": number, "settings": settings, "deciding_number": result["score"]["tracking"]["deciding_number"],
        "comfort_condition_met": condition["met"], "failing_homes": condition["failing_homes"],
        "largest_extra_hours_in_a_home": max(condition["extra_hours"].values()),
        "percent_outside": result["score"]["comfort"]["percent_outside"],
        **plan_numbers(harness.read_log(result["path"])),
        "seconds": result["seconds"], "peak_memory_mb": peak_memory_mb(),
        "code_commit": result["code_commit"], "clean_tree": result["clean_tree"], "log_sha256": result["sha256"],
    }


def save(content: dict) -> None:
    """Written beside the file and moved over it, so a stop in the middle loses nothing."""
    beside = TUNING.with_suffix(".tmp")
    beside.write_bytes((json.dumps(rounded(content), indent=2) + "\n").encode())
    beside.replace(TUNING)


def allowed(content: dict, numbers: list[int]) -> None:
    """Stops unless these runs may be made now."""
    listed, done = content["settings_to_try"], {r["run"] for r in content["runs"]}
    if listed != settings_to_try() or len(listed) > MOST_RUNS:
        raise SystemExit("the list is not the one this tool writes")
    if not numbers or not set(numbers) <= set(range(1, len(listed) + 1)):
        raise SystemExit(f"runs are numbered 1 to {len(listed)}")
    if set(numbers) & done:
        raise SystemExit(f"recorded already: {sorted(set(numbers) & done)}")
    if numbers != [1] and content["batteries_only_differs_from_lane_1"] != []:
        raise SystemExit("batteries only comes first and alone, and has to be exactly lane 1")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("runs", nargs="?", default="", help="a number, or a first and a last one: 3-59")
    parser.add_argument("--write-list", action="store_true")
    args = parser.parse_args()
    if args.write_list:
        if TUNING.exists():
            raise SystemExit("the list is written already")
        save({"settings_to_try": settings_to_try(), "batteries_only_differs_from_lane_1": None, "runs": [],
              "kept": None})
        return 0
    content = json.loads(TUNING.read_text())
    ends = [int(x) for x in args.runs.split("-") if x]
    numbers = list(range(ends[0], ends[-1] + 1)) if ends else []
    allowed(content, numbers)
    if not harness.code_state()[1]:
        raise SystemExit("commit the list and the code first")
    # A new process for each run, so that its peak memory is its own.
    tasks = [(n, content["settings_to_try"][n - 1]) for n in numbers]
    with Pool(min(WORKERS, len(tasks)), maxtasksperchild=1) as pool:
        for r in pool.imap_unordered(one, tasks, chunksize=1):
            content["runs"] = sorted([*content["runs"], r], key=lambda r: r["run"])
            if r["run"] == 1:
                content["batteries_only_differs_from_lane_1"] = differs_from_lane_1(
                    harness.read_log(log_path(1)), harness.read_log(LANE_1_LOG))
            save(content)
            met = "met " if r["comfort_condition_met"] else "FAIL"
            print(f"{r['run']:2d} {r['deciding_number']:7.3f} comfort {met}"
                  f" {r['largest_extra_hours_in_a_home']:4d} {r['percent_outside']:5.1f}% {r['seconds']:6.0f} s "
                  f"{r['peak_memory_mb'] or 0:5.0f} MB {r['solve_status']}", flush=True)
    if content["batteries_only_differs_from_lane_1"]:
        raise SystemExit(f"batteries only is not lane 1 in {content['batteries_only_differs_from_lane_1']}")
    if len(content["runs"]) == len(content["settings_to_try"]):
        content["kept"] = kept(content["runs"])
        save(content)
    return 0


if __name__ == "__main__":
    sys.exit(main())
