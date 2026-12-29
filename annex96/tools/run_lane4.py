"""Lane 4's offline checks with a stand in, which is no model (PREREG.md, "Lane 4, design"). None of them is a lane 4
run, and none of them costs anything.

    python annex96/tools/run_lane4.py replay
    python annex96/tools/run_lane4.py two_days
    python annex96/tools/run_lane4.py prove

replay    Reads lane 3's official January log and gives the input builder what that run was shown, as if it were a
          lane 4 run that used branch 1 every day. No simulator. Prints the size of each input block, and compares what
          the blocks say about each completed day with what the scorer gives from the same log.
two_days  Runs the simulator with its full January horizon and stops before step 48. A stand in answers branch 1. The
          1,248 rows have to be those of lane 3's official log. A check, not the registered proof.
prove     The registered proof: a whole January with a stand in that answers branch 1 has to give lane 3's official
          log, by the comparison the hindsight diagnostic's forced run used. It needs a clean tree.

Logs and the stand in's own ledger go to annex96_runs/lane4_stand_in in the home folder. The costs in it are simulated,
and the maximum cost of one attempt used here is made up. It is not lane 4's.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Mapping

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "tools")]

import harness  # noqa: E402
import hindsight as hs  # noqa: E402
import run_hindsight  # noqa: E402
import runner  # noqa: E402
import scorer  # noqa: E402
from lane3 import FROZEN, Lane3  # noqa: E402
from lane4 import decision_days, differs_from_the_planner, held_now, refuse_the_key, run  # noqa: E402
from lane4_advisor import PLACEHOLDER, Advisor, StandIn, advisor_log  # noqa: E402
from lane4_input import HISTORY_COLUMNS, HOME_COLUMNS, InputBuilder, digest  # noqa: E402
from lane4_spending import SCHEDULED, STAND_IN, Purse  # noqa: E402

SIMULATED = {"maximum": "0.01", "price_in": 1, "price_out": 5}  # made up, for the stand in's ledger only
LAST_STEP_OF_TWO_DAYS = 47


class Stopped(Exception):
    """The two days are over. Raised in place of the simulator's next step."""


# The replay

def shown_in(log: Mapping):
    """What the controller of a logged run was shown, step by step. Only the columns with observations, the released
    targets and the thermostat's request are used. The last step has none of them and is left out."""
    homes, steps = log["header"]["homes"], log["header"]["steps"]
    names = [c for c in log["header"]["home_columns"] if c.startswith("obs_")]
    for step in range(steps - 1):
        rows = log["home_rows"][step * len(homes):(step + 1) * len(homes)]
        yield harness.Shown(
            step, {r["home"]: {c[len("obs_"):]: r[c] for c in names if r[c] is not None} for r in rows},
            harness.released_targets(log["target_kwh"], step), {r["home"]: r["shown_thermostat_heating"] for r in rows})


def replay(log: Mapping, parameters: Mapping | None = None, last_step: int | None = None) -> dict:
    """The input blocks of a branch 1 run that was shown what the log says, by decision step. The planner takes in every
    hour and is not asked for a plan. Its held homes are compared with the log's in every hour that has them."""
    header = log["header"]
    info = harness.RunInfo(tuple(header["homes"]), header["steps"], header["equipment"])
    controller, builder, days = Lane3(parameters, **FROZEN), InputBuilder(info), decision_days(info.steps)
    controller.start(info)
    blocks, hours, wrong = {}, 0, []
    for shown in shown_in(log):
        if last_step is not None and shown.step > last_step:
            break
        builder.take(shown)
        view = controller.view(shown)
        held, events = held_now(controller.planner, view), log["hour_rows"][shown.step]
        if shown.step in days:
            blocks[shown.step] = builder.block(held)
            builder.chose(1)
        controller.planner.observe(shown, view)
        hours += events["homes_held_by_margins"] is not None
        wrong += [f"step {shown.step}: {n}" for n in differs_from_the_planner(held, events, len(info.homes))]
    return {"blocks": blocks, "hours_with_held_homes_compared": hours, "held_homes_that_differ": wrong}


def against_the_scorer(blocks: Mapping[int, bytes], log: Mapping) -> dict:
    """What the blocks say about every completed day, against the scorer on the same log. It reads the blocks as they
    are written. Every difference is listed."""
    cv = harness.score(log)["tracking"]["daily_cv_rmse"]
    outside = hs.outside_to_date(log["run"].indoor_c)
    differ, days, home_days = [], 0, 0
    at = {n: i for i, n in enumerate(HISTORY_COLUMNS)}
    own = {n: i for i, n in enumerate(HOME_COLUMNS)}
    for step, block in blocks.items():
        said, done = json.loads(block), (step + 1) // scorer.HOURS
        if len(said["history"]) != done:
            differ.append(f"step {step}: {len(said['history'])} days in the history, not {done}")
        differ += [f"step {step}: CV-RMSE of day {d}: {line[at['cv_rmse_percent']]} and {cv[d - 1]}"
                   for d, line in enumerate(said["history"], 1) if line[at["cv_rmse_percent"]] != cv[d - 1]]
        if not done:
            continue
        days += 1
        in_the_day = 0
        for home, line in zip(log["header"]["homes"], said["homes"]):
            home_days += 1
            to_date = outside[home][done - 1]
            today = to_date - (outside[home][done - 2] if done > 1 else 0)
            in_the_day += today
            for what, expected in (("so_far", to_date), ("last_completed_day", today)):
                found = line[own[f"hours_below_20_c_{what}"]] + line[own[f"hours_above_24_c_{what}"]]
                if found != expected:
                    differ.append(f"day {done}, home {line[0]}, {what}: {found} and {expected}")
        latest = said["history"][-1]
        found = latest[at["home_hours_below_20_c"]] + latest[at["home_hours_above_24_c"]]
        if found != in_the_day:
            differ.append(f"day {done}, all homes: {found} and {in_the_day}")
    return {"completed_days": days, "home_days": home_days, "differences": differ}


def terminal_hour(log: Mapping) -> dict:
    """What the log has of the last hour. Nothing was shown there, so no input can hold it."""
    homes, row = len(log["header"]["homes"]), log["home_rows"][-1]
    observed = [c for c in log["header"]["home_columns"] if c.startswith("obs_")]
    last = log["home_rows"][-homes:]
    return {"step": row["step"], "homes_with_an_observation": sum(any(r[c] is not None for c in observed) for r in last),
            "last_observed_step": max(r["step"] for r in log["home_rows"]
                                      if r["obs_indoor_dry_bulb_temperature"] is not None)}


def numbers_in(value) -> set:
    """Every number and text in a decoded block, to look for a dataset home number."""
    if isinstance(value, dict):
        return set().union(set(value), *map(numbers_in, value.values()))
    if isinstance(value, list):
        return set().union(*map(numbers_in, value)) if value else set()
    return {value}


def replay_command() -> int:
    path, sha = run_hindsight.official(3)
    log = harness.read_log(path)
    found = replay(log)
    blocks = found["blocks"]
    print(f"{path.name}: the official log, {sha}")
    print(f"{len(blocks)} input blocks, bytes, by day:")
    for step, block in blocks.items():
        print(f"  day {decision_days(log['header']['steps'])[step]:2d} step {step:3d} {len(block):6d}  {digest(block)}")
    sizes = sorted(map(len, blocks.values()))
    print(f"smallest {sizes[0]}, median {statistics.median(sizes)}, largest {sizes[-1]} bytes")
    same = against_the_scorer(blocks, log)
    print(f"{same['completed_days']} completed days and {same['home_days']} home days compared with the scorer, "
          f"{len(same['differences'])} differences")
    print(f"held homes compared in {found['hours_with_held_homes_compared']} hours, "
          f"{len(found['held_homes_that_differ'])} differences")
    dataset = {h.rsplit("-", 1)[-1] for h in log["header"]["homes"]}
    dataset |= {int(n) for n in dataset}
    named = [s for s, b in blocks.items() if b"resstock" in b or numbers_in(json.loads(b)) & dataset]
    print(f"blocks with a dataset home number: {len(named)}")
    end = terminal_hour(log)
    print(f"terminal hour, step {end['step']}: {end['homes_with_an_observation']} homes with an observation. The last "
          f"observed step is {end['last_observed_step']}")
    wrong = same["differences"] + found["held_homes_that_differ"] + [f"step {s}: a dataset number" for s in named]
    wrong += [] if len(blocks) == SCHEDULED["development"] and same["completed_days"] == 30 else ["not 31 blocks"]
    print("\n".join(wrong) or "clean")
    return 1 if wrong else 0


# The runs with a stand in

def branch_1(ledger: Path = STAND_IN, scheduled: Mapping = SCHEDULED) -> Advisor:
    """The stand in that always answers branch 1, with its own ledger."""
    return Advisor(StandIn(), PLACEHOLDER, Purse(ledger, **SIMULATED, stand_in=True, scheduled=scheduled))


def decisions(path: Path) -> list[dict]:
    """The advisor's log beside an hourly log, without its first line."""
    with open(advisor_log(path), encoding="ascii") as file:
        next(file)
        return [json.loads(line) for line in file]


def not_branch_1_every_time(records: list[dict], steps: list[int]) -> list[str]:
    """What is wrong with an advisor's log, unless each scheduled step has one good call and one decision for branch
    1, and what arrived at the caller is what was logged."""
    wrong = []
    if [(r["record"], r["step"]) for r in records] != [(kind, s) for s in steps for kind in ("call", "decision")]:
        wrong.append("not exactly one call and one decision at each scheduled step")
    if any(r["branch_used"] != 1 or r["fallback"] for r in records):
        wrong.append("a decision that is not the stand in's branch 1")
    if any(r["reason"] != f"stand in, prompt {r['prompt_sha256']} input {r['input_sha256']}"
           or digest(r["input_block"].encode("ascii")) != r["input_sha256"] for r in records):
        wrong.append("the caller was sent other bytes than the logged ones")
    return wrong


def stop_after(env, last: int):
    """The same simulator, which stops the run in place of going on from step `last`. Its horizon is not touched."""
    go = env.step

    def step(actions):
        if env.time_step >= last:
            raise Stopped
        return go(actions)

    env.step = step
    return env


def first_days(advisor: Advisor, path: Path, last: int, start, parameters: Mapping | None = None) -> Path:
    """A run that ends once the rows of step `last` have been written."""
    try:
        run(advisor, path, parameters=parameters, start=lambda: stop_after(start(), last))
    except Stopped:
        return path
    raise RuntimeError("the run was not stopped")


def rows_that_differ(path: Path, reference: Path, count: int) -> dict:
    """The first `count` rows of two logs, whole and byte for byte. The first line of each is left out."""
    mine, its = (run_hindsight.split(p)[1].splitlines(keepends=True) for p in (path, reference))
    return {"rows": len(mine), "expected": count,
            "different": [n for n, (a, b) in enumerate(zip(mine, its[:count]), 1) if a != b]}


def two_days_command() -> int:
    reference, _ = run_hindsight.official(3)
    log = harness.read_log(reference)
    count = (LAST_STEP_OF_TWO_DAYS + 1) * (len(log["header"]["homes"]) + 1)
    path = STAND_IN.parent / f"two_days_{time.strftime('%Y%m%d_%H%M%S')}.jsonl"
    advisor = branch_1()
    try:
        first_days(advisor, path, LAST_STEP_OF_TWO_DAYS, runner.start)
    finally:
        advisor.purse.close()
    found, records = rows_that_differ(path, reference, count), decisions(path)
    steps = [s for s in decision_days(log["header"]["steps"]) if s <= LAST_STEP_OF_TWO_DAYS]
    wrong = not_branch_1_every_time(records, steps)
    header = json.loads(run_hindsight.split(path)[0])
    if found["rows"] != count or found["different"]:
        wrong.append(f"rows: {found}")
    if header["steps"] != log["header"]["steps"] or header["official"] or header["lane"] == 4:
        wrong.append("the first line")
    replayed = replay(log, last_step=LAST_STEP_OF_TWO_DAYS)["blocks"]
    same = [r["input_block"].encode("ascii") == replayed[r["step"]] for r in records if r["record"] == "decision"]
    if not all(same):
        wrong.append("an input block that is not the replay's")
    print(f"{path.name}: lane {header['lane']}, steps in the horizon {header['steps']}")
    print(f"{found['rows']} rows compared with {reference.name}, {len(found['different'])} different")
    print(f"decisions at steps {steps}, {sum(same)} of {len(same)} input blocks are the replay's bytes")
    print("\n".join(wrong) or "clean")
    return 1 if wrong else 0


def prove(name: str, start=None, parameters: Mapping | None = None, folder: Path = STAND_IN.parent,
          scheduled: Mapping = SCHEDULED) -> dict:
    """The registered proof. What counts as the same is run_hindsight.against_the_official_log(), as it is."""
    reference, sha = run_hindsight.official(3)
    advisor = branch_1(folder / STAND_IN.name, scheduled)
    try:
        made = run(advisor, folder / f"{name}.jsonl", parameters=parameters, start=start)
    finally:
        advisor.purse.close()
    same = run_hindsight.against_the_official_log(made["path"], reference, sha)
    wrong = not_branch_1_every_time(decisions(made["path"]), list(decision_days(len(made["target_kwh"]))))
    return {"passed": same["passed"] and not wrong, "official_log": same, "advisor_log": wrong,
            "log": made["path"].name, "code_commit": made["code_commit"], "clean_tree": made["clean_tree"],
            "checks": made["checks"]}


def prove_command() -> int:
    commit, clean = harness.code_state()
    if not clean:
        raise SystemExit("commit first")
    found = prove(f"proof_{commit[:7]}")
    if harness.code_state() != (commit, True):
        found = {**found, "passed": False, "stopped": "the code or the tree changed while it ran"}
    print(json.dumps(found, indent=2))
    return 0 if found["passed"] else 1


def main(arguments: list[str] | None = None) -> int:
    commands = {"replay": replay_command, "two_days": two_days_command, "prove": prove_command}
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("what", choices=tuple(commands))
    refuse_the_key()
    return commands[parser.parse_args(arguments).what]()


if __name__ == "__main__":
    sys.exit(main())
