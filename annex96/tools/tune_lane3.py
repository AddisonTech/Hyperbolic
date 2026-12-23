"""Lane 3's tuning on January (lane3_design.md, g). The list of settings was written and committed first.

    python annex96/tools/tune_lane3.py --prove-run-1
    python annex96/tools/tune_lane3.py 2          the middle setting, first and alone
    python annex96/tools/tune_lane3.py 3-59

Runs 1 and 2 were made with the first optimizer and stay in lane3_tuning.json under runs, as they were. The optimizer
was then corrected after run 2 had been inspected (lane3_design.md, "Change made after inspecting run 2"). Settings 2
to 59 are run with the corrected one. Their records are under corrected_optimizer, with logs named
lane3_tuning_NN_corrected. That makes 60 runs in all.

Nothing is run before --prove-run-1 has shown, offline from run 1's log, that the corrected optimizer decides exactly
what run 1 did in every hour. Every run is recorded as it finishes, and a recorded run is never made again. The
setting kept is chosen as lane 2's was: the lowest January deciding number among the runs that meet the comfort
condition against lane 1. Run 1 and the corrected runs can be kept. The first run 2 can not.
"""

from __future__ import annotations

import argparse
import collections
import ctypes
import hashlib
import json
import subprocess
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
from mpc import COUNTS, OK, SETTINGS  # noqa: E402
from tune_lane2 import LANE_1, kept  # noqa: E402

TUNING = HERE / "lane3_tuning.json"
RUN_1_LOG = harness.RUNS / "lane3_tuning_01.jsonl"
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
    """The log of a run with the corrected optimizer. The first runs' logs have no _corrected in their names."""
    return harness.RUNS / f"lane3_tuning_{number:02d}_corrected.jsonl"


def optimizer_commit() -> str:
    """The last commit that changed anything lane 3 decides with."""
    files = ["annex96/" + name for name in ("mpc.py", "lane3.py", "lane3_parameters.json")]
    return subprocess.run(["git", "log", "-1", "--format=%H", "--", *files], cwd=HERE.parent, check=True,
                          capture_output=True, text=True).stdout.strip()


def decisions_that_differ(controller, log: dict) -> dict:
    """Shows a controller every hour of a log and compares what it asks for with what the log says was asked for.

    No simulator. Exact: the log's numbers read back as the same floats.
    """
    header, homes = log["header"], log["header"]["homes"]
    controller.start(harness.RunInfo(tuple(homes), header["steps"], header["equipment"]))
    out = {"decisions": 0, "different_battery": 0, "different_heating": 0, "not_solved": 0}
    for step in range(header["steps"] - 1):
        rows = log["home_rows"][step * len(homes):(step + 1) * len(homes)]
        decision = controller.act(harness.Shown(
            step, {r["home"]: {k[4:]: v for k, v in r.items() if k.startswith("obs_")} for r in rows},
            harness.released_targets(log["target_kwh"], step),
            {r["home"]: r["shown_thermostat_heating"] for r in rows}))
        out["decisions"] += 1
        out["different_battery"] += any(decision.battery[r["home"]] != r["battery_action_requested"] for r in rows)
        out["different_heating"] += any(decision.heating[r["home"]] != r["heating_action_requested"] for r in rows)
        out["not_solved"] += decision.events["solve_status"] != OK
    return out


def prove(way: tuple[str, dict]) -> tuple[str, dict]:
    name, settings = way
    return name, decisions_that_differ(Lane3(**settings), harness.read_log(RUN_1_LOG))


def proven(replay: dict | None) -> bool:
    return replay is not None and all(
        r["decisions"] == 743 and not (r["different_battery"] or r["different_heating"] or r["not_solved"])
        for r in (replay["as_recorded"], replay["with_the_switch"]))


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

    def total(name):  # an hour that fell back has no counts
        return sum(r[name] or 0 for r in hours)

    return {
        "solve_status": states, "fallback_hours": len(hours) - states.get(OK, 0),
        "hours_with_a_battery_request_cut": len(cut),
        "homes_held_to_thermostat_at_the_end": hours[-1]["homes_held_to_thermostat"],
        "homes_held_by_margins_from_the_start": hours[0]["homes_held_by_margins"],
        "homes_held_by_surprise_at_the_end": hours[-1]["homes_held_by_surprise"],
        "steps": {n: total(n) for n in COUNTS},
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
        "code_commit": result["code_commit"], "optimizer_commit": optimizer_commit(),
        "clean_tree": result["clean_tree"], "log": result["path"].name, "log_sha256": result["sha256"],
    }


def save(content: dict) -> None:
    """Written beside the file and moved over it, so a stop in the middle loses nothing."""
    beside = TUNING.with_suffix(".tmp")
    beside.write_bytes((json.dumps(rounded(content), indent=2) + "\n").encode())
    beside.replace(TUNING)


def allowed(content: dict, numbers: list[int], optimizer: str) -> None:
    """Stops unless these runs may be made now."""
    listed, corrected = content["settings_to_try"], content.get("corrected_optimizer")
    if listed != settings_to_try():
        raise SystemExit("the list is not the one this tool writes")
    if not numbers or not set(numbers) <= set(range(2, len(listed) + 1)):
        raise SystemExit(f"the corrected optimizer runs settings 2 to {len(listed)}")
    if corrected is None or not proven(corrected["run_1_replay"]):
        raise SystemExit("run 1 has to be proven first, with no difference")
    if corrected["run_1_replay"]["optimizer_commit"] != optimizer:
        raise SystemExit("the optimizer has changed since run 1 was proven")
    done = {r["run"] for r in corrected["runs"]}
    if set(numbers) & done:
        raise SystemExit(f"recorded already: {sorted(set(numbers) & done)}")
    if numbers != [2] and 2 not in done:
        raise SystemExit("the middle setting comes first and alone")
    if len(content["runs"]) + len(done) + len(numbers) > MOST_RUNS:
        raise SystemExit(f"at most {MOST_RUNS} runs in all")


def can_be_kept(content: dict) -> list[dict]:
    """Run 1 and the corrected runs. The first run 2 was made with an optimizer that is no longer used."""
    return [r for r in content["runs"] if r["run"] == 1] + content["corrected_optimizer"]["runs"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("runs", nargs="?", default="", help="a number, or a first and a last one: 3-59")
    parser.add_argument("--prove-run-1", action="store_true")
    args = parser.parse_args()
    content = json.loads(TUNING.read_text())
    if not harness.code_state()[1]:
        raise SystemExit("commit the code first")
    if args.prove_run_1:
        if content.get("corrected_optimizer", {"runs": []})["runs"]:
            raise SystemExit("runs have been made since")
        if hashlib.sha256(RUN_1_LOG.read_bytes()).hexdigest() != content["runs"][0]["log_sha256"]:
            raise SystemExit("run 1's log is not the one recorded")
        middle = {**content["settings_to_try"][1], "batteries_only": True}
        with Pool(2) as pool:
            found = dict(pool.map(prove, [("as_recorded", content["settings_to_try"][0]), ("with_the_switch", middle)]))
        replay = {"optimizer_commit": optimizer_commit(), "log_sha256": content["runs"][0]["log_sha256"], **found}
        content["corrected_optimizer"] = {"run_1_replay": replay, "runs": []}
        save(content)
        print(json.dumps(replay, indent=1))
        return 0 if proven(replay) else 1
    ends = [int(x) for x in args.runs.split("-") if x]
    numbers = list(range(ends[0], ends[-1] + 1)) if ends else []
    allowed(content, numbers, optimizer_commit())
    corrected = content["corrected_optimizer"]
    # A new process for each run, so that its peak memory is its own.
    tasks = [(n, content["settings_to_try"][n - 1]) for n in numbers]
    with Pool(min(WORKERS, len(tasks)), maxtasksperchild=1) as pool:
        for r in pool.imap_unordered(one, tasks, chunksize=1):
            corrected["runs"] = sorted([*corrected["runs"], r], key=lambda r: r["run"])
            save(content)
            met = "met " if r["comfort_condition_met"] else "FAIL"
            print(f"{r['run']:2d} {r['deciding_number']:7.3f} comfort {met}"
                  f" {r['largest_extra_hours_in_a_home']:4d} {r['percent_outside']:5.1f}% {r['seconds']:6.0f} s "
                  f"{r['peak_memory_mb'] or 0:5.0f} MB {r['solve_status']}", flush=True)
    if len(corrected["runs"]) == len(content["settings_to_try"]) - 1:
        content["kept"] = kept(can_be_kept(content))
        save(content)
    return 0


if __name__ == "__main__":
    sys.exit(main())
