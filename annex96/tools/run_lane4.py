"""Lane 4's runs and checks (PREREG.md, "Lane 4, design" and "Amendment 2"). What asks a caller for anything is started
by the launcher:

    python annex96/lane4_launcher.py two_days
    python annex96/lane4_launcher.py prove
    python annex96/lane4_launcher.py paid KIND RUN PROMPT

The rest asks nobody and is started here:

    python annex96/tools/run_lane4.py replay
    python annex96/tools/run_lane4.py prompts
    python annex96/tools/run_lane4.py input_size
    python annex96/tools/run_lane4.py clear_trip "HEADING OF THE ENTRY IN PREREG.md" [--stand_in]
    python annex96/tools/run_lane4.py allow_restart RUN "HEADING OF THE ENTRY IN PREREG.md" [--stand_in]
    python annex96/tools/run_lane4.py recover RUN [--stand_in]

The first two and replay are offline checks with a stand in, which is no model, or with nobody. None of them is a lane 4
run, and none of them costs anything.

replay    Reads lane 3's official January log and gives the input builder what that run was shown, as if it were a
          lane 4 run that used branch 1 every day. No simulator. Prints the size of each input block, and compares what
          the blocks say about each completed day with what the scorer gives from the same log.
two_days  Runs the simulator with its full January horizon and stops before step 48. A stand in answers branch 1. The
          1,248 rows have to be those of lane 3's official log. A check, not the registered proof.
prove     The registered proof: a whole January with a stand in that answers branch 1 has to give lane 3's official
          log, by the comparison the hindsight diagnostic's forced run used. It needs a clean tree.

paid      A lane 4 run with the model. KIND is development or january, RUN its number and PROMPT 1 to 5. In development
          the run number settles the prompt: runs 1 to 5 are prompts 1 to 5, and so are runs 6 to 10. It needs a clean
          tree, all five prompt texts and a date from 2027-01-01 on. January needs the selected prompt too. February is
          scored in a session of its own and is refused here. The ledger refuses a run that is out of order or was cut
          off (lane4_spending.py). Logs and the ledger go to annex96_runs/lane4.
prompts   Prints the hashes of the shared part, of each guidance and of each full text, or which texts are missing.
input_size
          Works out how large an input block can get, from made up numbers (lane4_size.py). It says which figure is a
          shown upper bound and which is only the largest case tried.

The next three are the only things that change what the ledger allows. RUN is a run's name in the ledger. A heading is
given without its ###, and what its entry has to say is in lane4_entries.py, with what the code cannot verify and a
person has to. With --stand_in it is the stand in's ledger. None of them asks a caller for anything, and none is for a
February run.

clear_trip
          Lets attempts be made again after the ledger has tripped, once an entry of PREREG.md has reviewed the trip.
          Nothing that was charged is taken back.
allow_restart
          Lets the same numbered run be started once more after it was cut off before its first mark, once an entry gives
          the cause. It starts nothing.
recover   Finishes a run that was cut off between its two marks from its logged decisions (lane4_recovery.py). One try:
          if a check fails the run is lost.

The stand in's logs and its own ledger go to annex96_runs/lane4_stand_in in the home folder. The costs in it are
simulated, and the maximum cost of one attempt used there is made up. It is not lane 4's.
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
import lane4_prompts  # noqa: E402
import lane4_recovery  # noqa: E402
import lane4_settings as settings  # noqa: E402
import lane4_size  # noqa: E402
import lane4_spending  # noqa: E402
import run_hindsight  # noqa: E402
import runner  # noqa: E402
import scorer  # noqa: E402
from lane3 import FROZEN, Lane3  # noqa: E402
from lane4 import decision_days, differs_from_the_planner, held_now, refuse_the_key, run  # noqa: E402
from lane4_advisor import PLACEHOLDER, Advisor, Model, Prompt, StandIn, advisor_log, evidence  # noqa: E402
from lane4_input import HISTORY_COLUMNS, HOME_COLUMNS, InputBuilder, digest  # noqa: E402
from lane4_pipes import Launcher, inherited  # noqa: E402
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

def branch_1(launcher: Launcher, ledger: Path = STAND_IN, scheduled: Mapping = SCHEDULED) -> Advisor:
    """The stand in that always answers branch 1, with its own ledger."""
    return Advisor(StandIn(), PLACEHOLDER, Purse(ledger, **SIMULATED, stand_in=True, scheduled=scheduled), launcher)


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


def two_days_command(launcher: Launcher) -> int:
    reference, _ = run_hindsight.official(3)
    log = harness.read_log(reference)
    count = (LAST_STEP_OF_TWO_DAYS + 1) * (len(log["header"]["homes"]) + 1)
    path = STAND_IN.parent / f"two_days_{time.strftime('%Y%m%d_%H%M%S')}.jsonl"
    advisor = branch_1(launcher)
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


def prove(name: str, launcher: Launcher, start=None, parameters: Mapping | None = None, folder: Path = STAND_IN.parent,
          scheduled: Mapping = SCHEDULED) -> dict:
    """The registered proof. What counts as the same is run_hindsight.against_the_official_log(), as it is."""
    reference, sha = run_hindsight.official(3)
    advisor = branch_1(launcher, folder / STAND_IN.name, scheduled)
    try:
        made = run(advisor, folder / f"{name}.jsonl", parameters=parameters, start=start)
    finally:
        advisor.purse.close()
    same = run_hindsight.against_the_official_log(made["path"], reference, sha)
    wrong = not_branch_1_every_time(decisions(made["path"]), list(decision_days(len(made["target_kwh"]))))
    return {"passed": same["passed"] and not wrong, "official_log": same, "advisor_log": wrong,
            "log": made["path"].name, "code_commit": made["code_commit"], "clean_tree": made["clean_tree"],
            "checks": made["checks"]}


def prove_command(launcher: Launcher) -> int:
    commit, clean = harness.code_state()
    if not clean:
        raise SystemExit("commit first")
    found = prove(f"proof_{commit[:7]}", launcher)
    if harness.code_state() != (commit, True):
        found = {**found, "passed": False, "stopped": "the code or the tree changed while it ran"}
    print(json.dumps(found, indent=2))
    return 0 if found["passed"] else 1


# The runs with the model

def check_the_run(kind: str, number: int, prompt: int) -> None:
    """Refuse what is not a registered run of this command."""
    if kind == "february":
        raise runner.Refused("February is scored in a session of its own, which this command is not")
    most = {"development": lane4_spending.DEVELOPMENT_RUNS, "january": lane4_spending.MEASUREMENT_RUNS}
    if kind not in most or not 1 <= number <= most[kind] or prompt not in lane4_prompts.NAMES:
        raise runner.Refused(f"there is no {kind} run {number} with prompt {prompt}")
    if kind == "development" and prompt != (number - 1) % len(lane4_prompts.NAMES) + 1:
        raise runner.Refused(f"development run {number} is registered with another prompt than {prompt}")


def paid(launcher: Launcher, kind: str, number: int, prompt: int, start=None, parameters: Mapping | None = None) -> dict:
    """One paid run. Everything that can refuse it comes before the ledger is opened."""
    lane4_spending.not_before_2027(lane4_spending.first_date())
    check_the_run(kind, number, prompt)
    text = lane4_prompts.full_text(prompt)
    if kind in lane4_spending.MEASUREMENTS:
        lane4_prompts.check_selected(prompt, lane4_prompts.sha256(text))
    commit, clean = harness.code_state()
    if not clean:
        raise runner.Refused("a paid run needs a clean tree")
    harness.installed_packages()  # it refuses other packages. The harness looks too, but only once the run has begun
    name = f"{kind}_{number}_prompt_{prompt}_{commit[:7]}_{time.strftime('%Y%m%d_%H%M%S')}"
    purse = Purse(lane4_spending.PAID, settings.MAXIMUM, settings.PRICE_IN, settings.PRICE_OUT, stand_in=False)
    try:
        advisor = Advisor(Model(), Prompt(prompt, text), purse, launcher, kind=kind, number=number)
        return run(advisor, lane4_spending.PAID.parent / f"{name}.jsonl", run_number=number,
                   official=kind != "development", start=start, parameters=parameters)
    finally:
        purse.close()


def paid_command(launcher: Launcher, kind: str, number: int, prompt: int) -> int:
    made = paid(launcher, kind, number, prompt)
    print(json.dumps({"code_commit": made["code_commit"], "clean_tree": made["clean_tree"], "checks": made["checks"]},
                     indent=2))
    return 0


def prompts_command() -> int:
    if lane4_prompts.missing():
        print("missing: " + ", ".join(lane4_prompts.missing()))
        return 1
    print(json.dumps(lane4_prompts.hashes(), indent=2))
    return 0


def with_the_ledger(stand_in: bool, do, scheduled: Mapping = SCHEDULED):
    """For the separate, deliberate commands. It opens no ledger that is not there."""
    path = STAND_IN if stand_in else lane4_spending.PAID
    if not path.exists():
        raise runner.Refused("there is no such ledger")
    money = SIMULATED if stand_in else {
        "maximum": settings.MAXIMUM, "price_in": settings.PRICE_IN, "price_out": settings.PRICE_OUT}
    purse = Purse(path, **money, stand_in=stand_in, scheduled=scheduled)
    try:
        return do(purse)
    finally:
        purse.close()


def clear_trip_command(entry: str, stand_in: bool) -> int:
    print(f"cleared: attempts {with_the_ledger(stand_in, lambda purse: purse.clear(entry))}, reviewed in: {entry}")
    return 0


def allow_restart_command(name: str, entry: str, stand_in: bool) -> int:
    cause = with_the_ledger(stand_in, lambda purse: purse.allow_restart(
        name, entry, evidence(purse.path.parent / f"{name}.jsonl")))
    print(f"{name} can be started again once, under the same number. The cause, from {entry}: {cause}")
    return 0


def recover_command(name: str, stand_in: bool) -> int:
    found = with_the_ledger(stand_in, lambda purse: lane4_recovery.recover(purse, name))
    print(json.dumps(found, indent=2))
    return 0 if found["passed"] else 1


def input_size_command() -> int:
    print(json.dumps(lane4_size.report(), indent=2))
    return 0


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="what", required=True)
    commands.add_parser("replay").set_defaults(go=lambda a: replay_command())
    commands.add_parser("prompts").set_defaults(go=lambda a: prompts_command())
    commands.add_parser("input_size").set_defaults(go=lambda a: input_size_command())
    for name, words, go in (
            ("clear_trip", ("entry",), lambda a: clear_trip_command(a.entry, a.stand_in)),
            ("allow_restart", ("name", "entry"), lambda a: allow_restart_command(a.name, a.entry, a.stand_in)),
            ("recover", ("name",), lambda a: recover_command(a.name, a.stand_in))):
        command = commands.add_parser(name)
        for word in words:
            command.add_argument(word)
        command.add_argument("--stand_in", action="store_true")
        command.set_defaults(go=go)
    asking = {"two_days": lambda a, launcher: two_days_command(launcher),
              "prove": lambda a, launcher: prove_command(launcher),
              "paid": lambda a, launcher: paid_command(launcher, a.kind, a.run, a.prompt)}
    for name, go in asking.items():
        command = commands.add_parser(name)
        command.add_argument("--pipes", nargs=2, type=int, help=argparse.SUPPRESS)  # given by the launcher
        command.set_defaults(asks=go)
        if name == "paid":
            command.add_argument("kind", choices=tuple(SCHEDULED))
            command.add_argument("run", type=int)
            command.add_argument("prompt", type=int)
    refuse_the_key()
    chosen = parser.parse_args(arguments)
    if "go" in chosen:
        return chosen.go(chosen)
    if not chosen.pipes:
        raise SystemExit(f"start it with: python annex96/lane4_launcher.py {chosen.what}")
    replies, requests = chosen.pipes
    return chosen.asks(chosen, Launcher(inherited(replies, False), inherited(requests, True)))


if __name__ == "__main__":
    sys.exit(main())
