"""Runs the January hindsight diagnostic (PREREG.md, 2026-12-24). It is not a lane. january_hindsight.json: calculated
numbers only.

    python annex96/tools/run_hindsight.py prove A
    python annex96/tools/run_hindsight.py stage A
    python annex96/tools/run_hindsight.py fixed A
    python annex96/tools/run_hindsight.py prove B
    python annex96/tools/run_hindsight.py stage B
    python annex96/tools/run_hindsight.py fixed B

prove  Day 1 of every setting that tuning has run has to be day 1 of its tuning log. The stage checks this too.
       The forced run: lane 3's own setting is chosen every day while every other branch is run and thrown away. Its rows
       have to be those of lane 3's official log. Then the same branches again one after another, in processes that carry
       lane 3 from hour 0 and are handed nothing.
stage  Only after its proofs have passed with the code as it is now. Afterwards the chosen settings are run once from
       start to finish through the unchanged harness, and the rows have to be the same. Every choice is worked out a
       second time from the records on disk, and has to be the same.
fixed  The stage's other settings, each for the whole month and with the stage's code. For reference only. For stage B
       only if stage A fails and stage B passes. One that was made earlier is worked out again from its log.

Each command needs a clean tree, and its record has to be committed before the next one. Logs go to annex96_runs in the
home folder, under hindsight, with the commit in their names. Nothing is ever overwritten: a run that was broken off
leaves its log, and has to be moved away by hand before the same commit can make it again. A stage that does not count
is not run again with the same code. Stage B needs stage A to count with the same code.

A stage that counts is run again only after a code correction, starting with its proofs and with the reason written out:

    python annex96/tools/run_hindsight.py prove A --again "what was wrong and what was corrected"

The reason is saved. Everything the stage had is kept under "earlier" and marked as no longer counting. If it is stage
A, so is everything of stage B, and lane 4's list.

Seven processes each hold the state that carries over. A process copies it, runs one branch on the copy and throws the
copy away. Once a day's branch is chosen, every process follows it, and then has to hold the state that the branch ended
in.
"""

from __future__ import annotations

import argparse
import collections
import functools
import hashlib
import json
import multiprocessing
import platform
import random
import subprocess
import sys
import time
import traceback
from multiprocessing.connection import wait
from pathlib import Path
from typing import Callable, Mapping, Sequence

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "tools")]

import harness  # noqa: E402
import hindsight as hs  # noqa: E402
import runner  # noqa: E402
import scorer  # noqa: E402
from fingerprint import random_states  # noqa: E402
from lane3 import FROZEN, Lane3  # noqa: E402
from lane5 import code_hash  # noqa: E402

OUTPUT = HERE / "january_hindsight.json"
RESULTS, TUNING = HERE / "january_results.json", HERE / "lane3_tuning.json"
OFFICIAL, FOLDER = harness.RUNS / "part2", harness.RUNS / "hindsight"
CODE = ("harness.py", "hindsight.py", "lane3.py", "lane3_parameters.json", "mpc.py", "runner.py", "scorer.py",
        "tools/fingerprint.py", "tools/run_hindsight.py")
PROCESSES = 7
OWN_RUN = "this diagnostic"
SPAWN = multiprocessing.get_context("spawn")
OUT_IN_THE_FORCED_RUN = [22, 23]  # lane 3's own path under the comfort rule to date, from its official log
TUNED = {"A": [22, 53], "B": [21, 22, 23, 44, 53]}  # the tuning runs with a setting of the stage
MAY_DIFFER = {"lane", "run", "official", "code_commit", "clean_tree", "settings"}  # of a log's first line


class ProofFailed(Exception):
    """The stage does not count, and work stops. `details` go into the record with the reason."""

    def __init__(self, reason: str, **details):
        super().__init__(reason)
        self.details = details


def january():
    """The simulator on the January copies, and lane 3's own parameters. Everything here that builds it does so here.

    The simulator draws from Python's random generator while it is built: a seed, an efficiency and a loss for devices
    that no home has (three tanks of size 0) and for the other loads' device. No result depends on them, but they would
    differ from process to process, and the processes' states are compared in full. So the generator is seeded first.
    NumPy's and PyTorch's are left alone, since nothing in the state differs because of them."""
    random.seed(0)
    return runner.start(), None


@functools.lru_cache(maxsize=None)
def code_at(commit: str) -> str | None:
    """The code's hash as it was at a commit. None if one of the files was not there yet."""
    digest = hashlib.sha256()
    for name in CODE:
        shown = subprocess.run(["git", "-C", str(HERE), "show", f"{commit}:./{name}"], capture_output=True)
        if shown.returncode:
            return None
        digest.update(shown.stdout.replace(b"\r\n", b"\n"))
    return digest.hexdigest()


# The processes

class Worker:
    """One process's share: the state that carries over, and branches run on copies of it."""

    def __init__(self, make: Callable, lane_1: Mapping[str, Sequence[int]]):
        self.state, self.lane_1 = hs.begin(*make()), lane_1
        self.look()

    def look(self) -> str:
        self.start = self.state.fingerprint(), random_states()
        return self.start[0]

    def facts(self) -> dict:
        env, controller = self.state.env, self.state.controller
        return {"steps": controller.steps, "homes": list(controller.homes), "equipment": controller.planner.equipment,
                "home_columns": hs.home_columns(env), "fingerprint": self.start[0]}

    def places(self) -> dict[str, str]:
        return self.state.places()

    def branch(self, day: int, number: int, settings: Mapping[str, float]) -> dict:
        began = time.perf_counter()
        state = self.state.copied()
        copied = time.perf_counter()
        out = hs.play(state, settings, day, self.lane_1)
        out["record"] = {"branch": number, **out["record"]}
        return {**out, "seconds": time.perf_counter() - began, "copy_seconds": copied - began}

    def unchanged(self) -> bool:
        """Whether the starting state and the random states are what they were before the day's branches."""
        return (self.state.fingerprint(), random_states()) == self.start

    def follow(self, actions, controller) -> str:
        hs.follow(self.state, actions, controller)
        return self.look()


def serve(pipe, make, lane_1) -> None:
    """A process that answers one request at a time."""
    try:
        worker = Worker(make, lane_1)
        pipe.send((True, worker.facts()))
        while True:
            what, arguments = pipe.recv()
            if what == "stop":
                return
            pipe.send((True, getattr(worker, what)(*arguments)))
    except EOFError:
        return
    except BaseException:  # the reason goes to the process that asked, which stops everything
        pipe.send((False, traceback.format_exc()))


def start_differences(facts: Sequence[Mapping], places: Sequence[Mapping]) -> dict:
    """Which facts, and which places in the state, are not the same in every process. All of them are given."""
    def differ(among):
        names = dict.fromkeys(name for one in among for name in one)
        return [n for n in names if any(n not in one or one[n] != among[0].get(n) for one in among)]

    return {"facts_that_differ": differ(facts), "places_that_differ": differ(places),
            "places_in_the_same_order": all(list(p) == list(places[0]) for p in places)}


class Team:
    """The processes. Which one runs a branch depends on which is free, and nothing in a result depends on that."""

    def __init__(self, make: Callable, lane_1: Mapping, processes: int = PROCESSES):
        self.pipes, self.processes = [], []
        for _ in range(processes):
            mine, theirs = SPAWN.Pipe()
            process = SPAWN.Process(target=serve, args=(theirs, make, lane_1), daemon=True)
            process.start()
            theirs.close()
            self.pipes.append(mine)
            self.processes.append(process)

    def __enter__(self) -> "Team":
        try:
            facts = [self.answer(p) for p in self.pipes]
            if any(f != facts[0] for f in facts):
                raise ProofFailed("the processes do not start from the same state",
                                  **start_differences(facts, self.everyone("places")))
        except BaseException:
            self.__exit__()
            raise
        self.facts = facts[0]
        return self

    def __exit__(self, *_) -> None:
        for pipe in self.pipes:
            pipe.close()
        for process in self.processes:
            process.terminate()
            process.join()

    @staticmethod
    def answer(pipe):
        try:
            fine, value = pipe.recv()
        except EOFError:
            raise RuntimeError("a process ended without an answer") from None
        if not fine:
            raise RuntimeError(f"a process stopped:\n{value}")
        return value

    def everyone(self, what: str, *arguments) -> list:
        for pipe in self.pipes:
            pipe.send((what, arguments))
        return [self.answer(p) for p in self.pipes]

    def play(self, day: int, settings: Sequence[Mapping]) -> list[dict]:
        """Every branch of a day, in the branch order. What comes back is not assumed to be complete."""
        left, free, busy, done = collections.deque(enumerate(settings, 1)), list(self.pipes), set(), []
        while left or busy:
            while left and free:
                number, own = left.popleft()
                pipe = free.pop()
                pipe.send(("branch", (day, number, own)))
                busy.add(pipe)
            for pipe in wait(list(busy)):
                done.append(self.answer(pipe))
                busy.remove(pipe)
                free.append(pipe)
        return sorted(done, key=lambda p: p["record"]["branch"])


# A month of days

def header_for(facts: Mapping, kind: str, stage: str) -> dict:
    """A log's first line, with the fields harness.run writes."""
    commit, clean = harness.code_state()
    return {"format": harness.LOG_FORMAT, "lane": hs.DailySettings.lane, "run": 1, "official": False,
            "code_commit": commit, "clean_tree": clean, "settings": {"kind": kind, "stage": stage},
            "simulator_commit": runner.SOURCE_COMMIT, "python": platform.python_version(),
            "packages": harness.installed_packages(), "packages_match_environment_txt": True, "steps": facts["steps"],
            "homes": facts["homes"], "equipment": facts["equipment"], "notes": harness.NOTES,
            "home_columns": facts["home_columns"], "hour_columns": list(harness.HOUR_COLUMNS)}


def not_as_expected(records: Sequence[Mapping], day: int, settings: Sequence[Mapping]) -> str | None:
    """What is wrong with a day's branches, unless each one is there exactly once, for that day and with its settings."""
    came = collections.Counter(r["branch"] for r in records)
    wrong = {"missing": [n for n in range(1, len(settings) + 1) if n not in came],
             "repeated": sorted(n for n, times in came.items() if times > 1),
             "unexpected": sorted(n for n in came if not 1 <= n <= len(settings))}
    wrong["of another day"] = [r["branch"] for r in records if r["day"] != day]
    wrong["with other settings"] = [r["branch"] for r in records if r["branch"] not in wrong["unexpected"]
                                    and r["settings"] != settings[r["branch"] - 1]]
    return ", ".join(f"{what} {numbers}" for what, numbers in wrong.items() if numbers) or None


def carry(team: Team, settings: Sequence[Mapping], path: Path, header: Mapping, forced: bool,
          tuned_days: Mapping = {}) -> list[dict]:
    """Every day's branches, the choice, and the chosen state carried on. Returns each day's records and choice.
    `tuned_days`: day 1 of the branches that tuning has run, from day_1_in_tuning().

    Three files: the carried run's log, every branch's record, and the seconds, which differ from run to run.
    """
    log = harness.Log(path, header)
    beside = harness.Log(path.with_suffix(".branches.jsonl"), {"log": path.name, "branches": list(settings)})
    timing = harness.Log(harness.timing_path(path), {"log": path.name, "columns": [
        "day", "branch", "seconds", "of which copying"]})
    days, last = [], header["steps"] // scorer.HOURS
    try:
        for day in range(1, last + 1):
            began = time.perf_counter()
            played = team.play(day, settings)
            records = [p["record"] for p in played]
            for p in played:
                beside.write(p["record"])
                timing.write([day, p["record"]["branch"], p["seconds"], p["copy_seconds"]])
            wrong = not_as_expected(records, day, settings)
            if wrong:
                raise ProofFailed(f"day {day}: branches {wrong}")
            if not all(team.everyone("unchanged")):
                raise ProofFailed(f"day {day}: the starting state or the random states changed")
            wrong = day_1_differences(played, tuned_days, header) if day == 1 else []
            if wrong:
                raise ProofFailed(f"day 1: {', '.join(wrong)}")
            by_rule, all_out = hs.choose(records)
            number = 1 if forced else by_rule
            if day == last and not hs.ties_without_tomorrow(settings, records):
                raise ProofFailed(f"day {day}: branches that differ only in tomorrow_weight do not tie")
            chosen = played[number - 1]
            log.file.write(chosen["rows"])
            days.append({"day": day, "chosen": number, "every_branch_out": all_out, "records": records})
            if day < last:
                held = team.everyone("follow", chosen["actions"], chosen["controller"])
                if any(h != chosen["record"]["end_fingerprint"] for h in held):
                    raise ProofFailed(f"day {day}: a process does not hold the state the chosen branch ended in")
            print(f"day {day:2d} branch {number:2d} {records[number - 1]['cv_rmse']:7.3f} "
                  f"{time.perf_counter() - began:5.0f} s", flush=True)
    finally:
        for file in (log, beside, timing):
            file.close()
    return days


def one_after_another(task: tuple) -> tuple[list[dict], bool]:
    """Some days' branches, run one after another in a process that carries lane 3 from hour 0 itself. Also whether
    every starting state was left as it was."""
    make, lane_1, settings, own_days = task
    worker, out, same = Worker(make, lane_1), [], True
    for day in range(1, max(own_days, default=0) + 1):
        if day in own_days:
            worker.look()
            out += [worker.branch(day, n, s)["record"] for n, s in enumerate(settings, 1)]
            same = same and worker.unchanged()
        hs.play(worker.state, settings[0], day, lane_1)
    return out, same


def again_in_turn(make, lane_1, settings, days: int, processes: int = PROCESSES) -> tuple[list[dict], bool]:
    tasks = [(make, lane_1, settings, range(first, days + 1, processes)) for first in range(1, processes + 1)]
    with SPAWN.Pool(processes) as pool:
        parts = pool.map(one_after_another, tasks, chunksize=1)
    return sorted((r for records, _ in parts for r in records),
                  key=lambda r: (r["day"], r["branch"])), all(same for _, same in parts)


# Day 1 against tuning

def in_tuning(settings: Sequence[Mapping]) -> list[tuple[int, int, Path]]:
    """The settings that lane 3's tuning has run: branch, tuning run and log. The log's hash and first line are
    checked."""
    out = []
    for r in json.loads(TUNING.read_text())["corrected_optimizer"]["runs"]:
        if r["settings"] in settings:
            number, path = settings.index(r["settings"]) + 1, harness.RUNS / r["log"]
            if hashlib.sha256(path.read_bytes()).hexdigest() != r["log_sha256"]:
                raise SystemExit(f"{path.name} is not the log that was recorded")
            log_of(path, number, r["settings"], r["run"])
            out.append((number, r["run"], path))
    return out


def first_day(path: Path) -> dict:
    """A log's day 1: the rows of the first 23 decisions as they are, and what was measured in hour 24. The action sent
    in hour 24 belongs to day 2 and is left out."""
    first, rows = split(path)
    header, lines = json.loads(first), rows.splitlines(keepends=True)
    homes = len(header["homes"])
    block, before = homes + 1, (homes + 1) * (scorer.HOURS - 1)
    columns = [header["home_columns"]] * homes + [header["hour_columns"]]
    return {"columns": [header["home_columns"], header["hour_columns"]], "rows": b"".join(lines[:before]).decode(),
            "hour_24": [{c: v for c, v in zip(names, json.loads(line)) if c not in hs.DECIDED + harness.EVENT_COLUMNS}
                        for names, line in zip(columns, lines[before:before + block])]}


def day_1_in_tuning(stage: str, settings: Sequence[Mapping]) -> dict[int, tuple[int, dict]]:
    """By branch: the tuning run with its setting, and that run's day 1."""
    found = in_tuning(settings)
    if sorted(run for _, run, _ in found) != TUNED[stage]:
        raise SystemExit(f"stage {stage} should share its settings with tuning runs {TUNED[stage]}")
    return {number: (run, first_day(path)) for number, run, path in found}


def day_1_differences(played: Sequence[Mapping], tuned_days: Mapping, header: Mapping) -> list[str]:
    """Where a branch's day 1 is not exactly that of the tuning run with its setting."""
    wrong = []
    for number, (run, day) in tuned_days.items():
        own = played[number - 1]
        same = {"the columns": [header["home_columns"], header["hour_columns"]] == day["columns"],
                "the first 23 decisions": own["rows"] == day["rows"], "hour 24": own["hour_24"] == day["hour_24"]}
        wrong += [f"branch {number} differs from tuning run {run} in {what}" for what, fine in same.items() if not fine]
    return wrong


# What is compared

def split(path: Path) -> tuple[bytes, bytes]:
    """A log's first line and everything after it."""
    first, rows = path.read_bytes().split(b"\n", 1)
    return first + b"\n", rows


def against_the_official_log(path: Path, official: Path, digest: str) -> dict:
    """The new rows, hashed under the official log's first line, and the fields of the two first lines that should
    agree."""
    (mine, rows), (theirs, _) = split(path), split(official)
    own, its = json.loads(mine), json.loads(theirs)
    differ = sorted(k for k in set(own) | set(its) if k not in MAY_DIFFER and own.get(k) != its.get(k))
    found = hashlib.sha256(theirs + rows).hexdigest()
    return {"sha256_under_the_official_first_line": found, "official_sha256": digest, "fields_that_differ": differ,
            "passed": found == digest and not differ and its["settings"] == {**FROZEN, "batteries_only": False}}


def month(path: Path, lane_1: Mapping[str, Sequence[int]]) -> dict:
    """What a whole run's log says, worked out from the log alone. Unrounded."""
    log = harness.read_log(path)
    score = harness.score(log)
    outside = hs.outside_to_date(log["run"].indoor_c)
    days = [hs.comfort_to_date(outside, lane_1, d) for d in range(1, score["scored_days"] + 1)]
    return {"deciding_number": score["tracking"]["deciding_number"], "daily_cv_rmse": score["tracking"]["daily_cv_rmse"],
            "comfort_condition_met": days[-1]["met"], "worst_extra_hours": max(days[-1]["extra_hours"].values()),
            "extra_hours_by_day": [d["extra_hours"] for d in days],
            "days_out_under_the_comfort_rule": [n for n, d in enumerate(days, 1) if not d["met"]]}


def as_recorded(found: Mapping, days: Sequence[Mapping]) -> bool:
    """Whether the carried log gives the numbers the choices were made by, exactly."""
    chosen = [d["records"][d["chosen"] - 1] for d in days]
    return (found["daily_cv_rmse"] == [r["cv_rmse"] for r in chosen]
            and found["extra_hours_by_day"] == [r["extra_hours"] for r in chosen])


def rows_by_day(path: Path) -> dict[int, bytes]:
    """A log's rows, split into the parts that each day's setting wrote."""
    first, rows = split(path)
    header, lines = json.loads(first), rows.splitlines(keepends=True)
    block, last = len(header["homes"]) + 1, header["steps"] // scorer.HOURS
    ends = [block * (scorer.HOURS * day - 1) for day in range(1, last)] + [len(lines)]
    return {day: b"".join(lines[start:end]) for day, (start, end) in enumerate(zip([0, *ends], ends), 1)}


def choices_again(path: Path, reported: Sequence[Mapping], settings: Sequence[Mapping]) -> dict:
    """A second look at every choice, from the branch records and the carried log as they are on disk. It shares no
    code with choose() and does not use what the records say about being out, only each home's hours.

    First the records have to be exactly the stage's branches, every day. If they are not, no choice is looked at."""
    with open(path.with_suffix(".branches.jsonl"), encoding="ascii") as file:
        first = json.loads(next(file))
        records = [json.loads(line) for line in file]
    carried, mismatches, tied_days = rows_by_day(path), [], []
    if first != {"log": path.name, "branches": list(settings)}:
        mismatches.append("the first line of the branch records is not the stage's")
    if [d["day"] for d in reported] != sorted(carried) or {r["day"] for r in records} != set(carried):
        mismatches.append("the days are not the same")
    for day in sorted(carried):
        wrong = not_as_expected([r for r in records if r["day"] == day], day, settings)
        if wrong:
            mismatches.append(f"day {day}: branches {wrong}")
    if mismatches:
        return {"days": len(reported), "days_with_a_tie": [], "mismatches": mismatches}
    for told in reported:
        day = told["day"]
        today = {r["branch"]: r for r in records if r["day"] == day}
        over = {n: max(r["extra_hours"].values()) for n, r in today.items()}
        out = [n for n in sorted(today) if over[n] > scorer.COMFORT_ALLOWANCE_HOURS]
        left, rule_4 = [n for n in sorted(today) if n not in out], len(out) == len(today)
        if rule_4:
            fewest = min(over.values())
            left = [n for n in sorted(today) if over[n] == fewest]
        lowest = min(today[n]["cv_rmse"] for n in left)
        tied = [n for n in left if today[n]["cv_rmse"] == lowest]
        if len(tied) > 1:
            tied_days.append(day)
        looked_at = {
            "the branch chosen": (told["chosen"], tied[0]), "its CV-RMSE": (told["cv_rmse"], lowest),
            "rule 4": (told["rule_4_used"], rule_4), "the branches out": (told["branches_out"], out),
            "every CV-RMSE": (told["cv_rmse_by_branch"], [today[n]["cv_rmse"] for n in sorted(today)]),
            "out in the records": ([n for n in sorted(today) if today[n]["out"]], out),
            "the rows carried on": (hashlib.sha256(carried[day]).hexdigest(), today[tied[0]]["rows_sha256"])}
        mismatches += [f"day {day}: {what}" for what, (one, other) in looked_at.items() if one != other]
    return {"days": len(reported), "days_with_a_tie": tied_days, "mismatches": mismatches}


def stage_result(found: Mapping, days: Sequence[Mapping], lane_3: Sequence[float]) -> dict:
    """Everything PREREG.md says is reported about a stage."""
    each, fates, picked = [], collections.Counter(), collections.Counter()
    for d, before in zip(days, lane_3):
        records, chosen = d["records"], d["records"][d["chosen"] - 1]
        first = records[0]
        fate = hs.fate_of_the_first(records, d["chosen"], d["every_branch_out"])
        fates[fate] += 1
        picked[d["chosen"]] += 1
        each.append({
            "day": d["day"], "chosen": d["chosen"], "cv_rmse": chosen["cv_rmse"], "lane_3_cv_rmse": before,
            "worst_home": chosen["worst_home"], "worst_home_extra_hours": chosen["worst_extra_hours"],
            "homes_held_by_margins": chosen["homes_held_by_margins"],
            "homes_held_by_surprise": chosen["homes_held_by_surprise"], "rule_4_used": d["every_branch_out"],
            "setting_53": fate,
            **({"setting_53_had_the_lower_cv_rmse": first["cv_rmse"] < chosen["cv_rmse"]} if first["out"] else {}),
            "solve_status": chosen["solve_status"], "cv_rmse_by_branch": [r["cv_rmse"] for r in records],
            "branches_out": [r["branch"] for r in records if r["out"]]})
    number = found["deciding_number"]
    return {
        "deciding_number": number, "has_to_be_below": hs.PASS_BELOW, "change_in_percent": (number / hs.LANE_3 - 1) * 100,
        "comfort_condition_met": found["comfort_condition_met"],
        "worst_home_extra_hours": found["worst_extra_hours"],
        "passes": hs.passes(number, found["comfort_condition_met"]),
        "days_better_than_lane_3": sum(a < b for a, b in zip(found["daily_cv_rmse"], lane_3)),
        "days_each_branch_was_chosen": {str(n): picked[n] for n in sorted(picked)},
        "days_rule_4_was_used": sum(d["every_branch_out"] for d in days),
        "setting_53_days": {k: fates[k] for k in (hs.CHOSEN, hs.LOST, hs.OUT, hs.ALL_OUT)}, "days": each}


def best_fixed(runs: Sequence[Mapping]) -> dict:
    """The best fixed setting twice: by the month's comfort condition, and never out under the rule to date."""
    def best(among):
        return min(among, key=lambda r: (r["deciding_number"], r["branch"]))["branch"] if among else None

    return {"by_the_monthly_condition": best([r for r in runs if r["comfort_condition_met"]]),
            "never_out_to_date": best([r for r in runs if not r["days_out_under_the_comfort_rule"]])}


# The record

def kept(content: Mapping, stage: str, what: str, value: Mapping) -> dict:
    """The content with a stage's new record. One that it replaces is kept under "earlier"."""
    stages = dict(content.get("stages", {}))
    own = dict(stages.get(stage, {"branches": hs.branches(stage)}))
    if what in own:
        own["earlier"] = [*own.get("earlier", []), {what: own[what]}]
    return {**content, "stages": {**stages, stage: {**own, what: value}}}


def save(content: Mapping) -> None:
    """Written beside the file and moved over it. Nothing in it is rounded, since later commands compare what they read
    from it. Numbers are rounded only where they are printed."""
    beside = OUTPUT.with_suffix(".tmp")
    beside.write_bytes((json.dumps(content, indent=2, allow_nan=False) + "\n").encode())
    beside.replace(OUTPUT)


def set_aside(content: Mapping, stage: str, reason: str, origin: Mapping) -> dict:
    """The content once a stage that counted is to be run again: nothing is deleted, and nothing that depended on it
    counts any more. That is all the stage had and, for stage A, all that stage B had. Lane 4's list needs both."""
    why = {"reason": reason, "stage_run_again": stage, **origin}
    stages = dict(content["stages"])
    for name in ("A", "B") if stage == "A" else ("B",):
        if name not in stages:
            continue
        own, moved = dict(stages[name]), []
        for what in ("proofs", "result", "fixed"):
            if what in own:
                moved.append({what: own.pop(what), "no_longer_counts": why})
        stages[name] = {**own, "earlier": [*own.get("earlier", []), *moved]}
    out = {**content, "stages": stages, "run_again": [*content.get("run_again", []), why]}
    if "lane_4_list" in out:
        out["earlier_lane_4_lists"] = [*out.get("earlier_lane_4_lists", []),
                                       {"lane_4_list": out.pop("lane_4_list"), "no_longer_counts": why}]
    return out


def allowed(content: Mapping, what: str, stage: str, code: str, again: str | None = None) -> None:
    """Stops unless this may be run now. `again`: the reason given for running a stage that counts again."""
    stages = content.get("stages", {})
    a, own = stages.get("A", {}).get("result", {}), stages.get(stage, {})
    result = own.get("result", {})
    if again is not None:
        if what != "prove":
            raise SystemExit("--again goes with prove. The stage follows once its proofs have passed")
        if not again.strip():
            raise SystemExit("--again needs a written reason")
        if not result.get("counts"):
            raise SystemExit(f"stage {stage} has no result that counts, so there is nothing to run again")
        if result.get("code_sha256") == code:
            raise SystemExit(f"stage {stage} is run again only after a code correction, and the code is the same")
    elif what in ("prove", "stage") and result.get("counts"):
        raise SystemExit(f"stage {stage} has been run. After a code correction: prove {stage} --again \"the reason\"")
    if what == "stage" and result and result.get("code_sha256") == code:
        raise SystemExit(f"stage {stage} did not count with this code")
    if stage == "B" and not a.get("counts"):
        raise SystemExit("stage A comes first, and has to count")
    if stage == "B" and a.get("code_sha256") != code:
        raise SystemExit("stage A was run with other code. Stage B needs both to be run with the same")
    if what == "stage" and not (own.get("proofs", {}).get("passed") is True
                                and own["proofs"].get("code_sha256") == code):
        raise SystemExit(f"stage {stage} does not run before its proofs have passed with this code")
    if what == "fixed" and not result.get("counts"):
        raise SystemExit(f"the fixed runs of stage {stage} come after the stage")
    if what == "fixed" and result.get("code_sha256") != code:
        raise SystemExit(f"stage {stage} was run with other code. Its fixed runs have to use the same")
    if what == "fixed" and stage == "B" and (a["passes"] or not result["passes"]):
        raise SystemExit("stage B's fixed runs are only made if stage A fails and stage B passes")
    if what == "fixed" and "fixed" in own:
        raise SystemExit(f"the fixed runs of stage {stage} have been made")
    if what == "fixed" and stage == "B" and "fixed" not in stages["A"]:
        raise SystemExit("the fixed runs of stage A come first")


def official(lane: int) -> tuple[Path, str]:
    """A lane's official January log, checked against january_results.json."""
    path = OFFICIAL / f"lane{lane}_a.jsonl"
    digest = json.loads(RESULTS.read_text())["lanes"][str(lane)]["log_sha256"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit(f"{path.name} is not the official log")
    return path, digest


# The commands

def prove(stage: str, name: str, lane_1: Mapping, make: Callable = january, processes: int = PROCESSES,
          out_days: Sequence[int] = tuple(OUT_IN_THE_FORCED_RUN)) -> dict:
    """The forced run, then the same branches again one after another. It stops at the first proof that fails.

    If that is one of the checks made during the forced run, only its reason is recorded. If it is one of the checks on
    the finished forced run, all of those are recorded, and the branches are not run again."""
    settings, (reference, digest), path = hs.branches(stage), official(3), FOLDER / f"{name}_forced.jsonl"
    tuned_days = day_1_in_tuning(stage, settings)
    try:
        with Team(make, lane_1, processes) as team:
            header = header_for(team.facts, "forced", stage)
            days = carry(team, settings, path, header, True, tuned_days)
    except ProofFailed as failure:
        return {"passed": False, "stopped": str(failure), **failure.details}
    same = against_the_official_log(path, reference, digest)
    out = [d["day"] for d in days if d["records"][0]["out"]]
    found = {"log": path.name, "day_1_the_same_as_in_tuning_runs": sorted(run for run, _ in tuned_days.values()),
             "starting_states_unchanged": True, "chosen_state_held_by_every_process": True,
             "ties_on_the_last_day": True, "official_log": same,
             "numbers_as_recorded": as_recorded(month(path, lane_1), days),
             "setting_53_out_on_days": out, "it_should_be_out_on_days": list(out_days)}
    if not (same["passed"] and out == list(out_days) and found["numbers_as_recorded"]):
        return {**found, "passed": False}
    repeated, untouched = again_in_turn(make, lane_1, settings, len(days), processes)
    wrong = sum(a != b for a, b in zip(repeated, (r for d in days for r in d["records"])))
    complete = len(repeated) == len(days) * len(settings)
    return {**found, "one_after_another": {"branch_days": len(repeated), "different": wrong,
                                              "starting_states_unchanged": untouched},
            "passed": complete and untouched and not wrong}


def run_stage(stage: str, name: str, lane_1: Mapping, make: Callable = january,
              processes: int = PROCESSES) -> dict:
    settings, path = hs.branches(stage), FOLDER / f"{name}.jsonl"
    tuned_days = day_1_in_tuning(stage, settings)
    try:
        with Team(make, lane_1, processes) as team:
            days = carry(team, settings, path, header_for(team.facts, "stage", stage), False, tuned_days)
    except ProofFailed as failure:
        return {"counts": False, "stopped": str(failure), **failure.details}
    env, parameters = make()
    numbers = [d["chosen"] for d in days]
    straight = harness.run(hs.DailySettings([settings[n - 1] for n in numbers], numbers, parameters),
                           FOLDER / f"{name}_straight.jsonl", start=lambda: env)
    found = month(path, lane_1)
    result = stage_result(found, days, month(official(3)[0], lane_1)["daily_cv_rmse"])
    again = choices_again(path, result["days"], settings)
    proofs = {"day_1_the_same_as_in_tuning": True, "starting_states_unchanged": True, "chosen_state_held_by_every_process": True,
              "ties_on_the_last_day": True, "straight_through_rows_are_the_same": split(straight["path"])[1] == split(path)[1],
              "numbers_as_recorded": as_recorded(found, days),
              "choices_the_same_when_worked_out_again": not again["mismatches"]}
    logs = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (
        path, path.with_suffix(".branches.jsonl"), straight["path"])}
    if not all(proofs.values()):
        return {"counts": False, "proofs": proofs, "choices_again": again, "log_sha256": logs}
    return {"counts": True, "proofs": proofs, "choices_again": again, "log_sha256": logs, **result}


def one_fixed(task: tuple) -> dict:
    """One setting for the whole month. Its record is kept beside its log, so the tree stays clean until all are made
    and a finished one is not made again. Such a record only says which log it was: the numbers come from the log."""
    number, settings, path, lane_1, make = task
    beside = path.with_suffix(".record.json")
    if beside.exists():
        return checked_again(json.loads(beside.read_text()), number, settings, path, lane_1)
    env, parameters = make()
    harness.run(hs.FixedSetting(parameters, **settings), path, run_number=number, start=lambda: env)
    record = fixed_record(number, settings, path, lane_1)
    beside.write_text(json.dumps(record, allow_nan=False))
    return record


def checked_again(record: Mapping, number: int, settings: Mapping, path: Path, lane_1: Mapping) -> dict:
    """The record of a fixed run made earlier, worked out again from its log. Stops if the two differ in anything."""
    if hashlib.sha256(path.read_bytes()).hexdigest() != record["log_sha256"]:
        raise RuntimeError(f"{path.name} is not the log that was recorded")
    found = fixed_record(number, settings, path, lane_1)
    differ = sorted(k for k in {*found, *record} if k not in found or k not in record or found[k] != record[k])
    if differ:
        raise RuntimeError(f"{path.name}: the record does not match the log in {', '.join(differ)}")
    return found


def log_of(path: Path, number: int, settings: Mapping, tuning_run: int | None) -> dict:
    """A log's first line. The log has to be of the branch's setting. One made here also has the branch number in it."""
    header = json.loads(split(path)[0])
    own = {"lane": hs.FixedSetting.lane, "run": number} if tuning_run is None else {"lane": Lane3.lane}
    expected = {**own, "settings": {**settings, "batteries_only": False}, "clean_tree": True}
    wrong = [k for k, v in expected.items() if header.get(k) != v]
    if wrong:
        raise RuntimeError(f"{path.name} is not a log of branch {number}: {', '.join(wrong)}")
    return header


def fixed_record(number: int, settings: Mapping, path: Path, lane_1: Mapping, tuning_run: int | None = None) -> dict:
    """What is recorded of a whole month with one setting, from its log alone."""
    header, found = log_of(path, number, settings, tuning_run), month(path, lane_1)
    return {"branch": number, "settings": dict(settings),
            "made_for": OWN_RUN if tuning_run is None else f"tuning run {tuning_run}", "log": path.name,
            "log_sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "code_commit": header["code_commit"],
            "code_sha256": code_at(header["code_commit"]),
            **{k: found[k] for k in ("deciding_number", "comfort_condition_met", "worst_extra_hours",
                                     "days_out_under_the_comfort_rule")}}


def run_in_tuning(settings: Sequence[Mapping], lane_1: Mapping) -> list[dict]:
    """The settings of a stage that lane 3's tuning has run already, from their logs."""
    return [fixed_record(number, settings[number - 1], path, lane_1, run) for number, run, path in in_tuning(settings)]


def fixed(stage: str, commit: str, code: str, lane_1: Mapping, content: Mapping, make: Callable = january,
          processes: int = PROCESSES) -> dict:
    """Every setting of the stage for the whole month, those already made included. The ones made here have to be made
    with `code`, the stage's own."""
    settings = hs.branches(stage)
    runs = run_in_tuning(settings, lane_1)
    if stage == "B":  # stage A's settings are the first of stage B's
        tuned = {r["branch"]: r for r in runs}
        for r in content["stages"]["A"]["fixed"]["runs"]:
            number = r["branch"]
            if number not in tuned:
                runs.append(checked_again(r, number, settings[number - 1], FOLDER / r["log"], lane_1))
            elif r != tuned[number]:
                raise RuntimeError(f"branch {number}: stage A's record does not match the tuning log")
    tasks = [(n, s, FOLDER / f"fixed_{n:02d}_{commit}.jsonl", lane_1, make) for n, s in enumerate(settings, 1)
             if n not in {r["branch"] for r in runs}]
    with SPAWN.Pool(processes, maxtasksperchild=1) as pool:
        for r in pool.imap_unordered(one_fixed, tasks, chunksize=1):
            runs.append(r)
            print(f"{r['branch']:2d} {r['deciding_number']:7.3f} {r['comfort_condition_met']}", flush=True)
    runs = sorted(runs, key=lambda r: r["branch"])
    if [r["branch"] for r in runs] != list(range(1, len(settings) + 1)):
        raise RuntimeError("a fixed run is missing or was made twice")
    other = [r["branch"] for r in runs if r["made_for"] == OWN_RUN and r["code_sha256"] != code]
    if other:
        raise RuntimeError(f"fixed runs made with other code than the stage: {other}")
    return kept(content, stage, "fixed", {"runs": runs, "best": best_fixed(runs)})


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("what", choices=("prove", "stage", "fixed"))
    parser.add_argument("stage", choices=tuple(hs.STAGES))
    parser.add_argument("--again", metavar="REASON", help="run a stage that counts again, after a code correction")
    args = parser.parse_args(arguments)
    commit, clean = harness.code_state()
    if not clean:
        raise SystemExit("commit first")
    content = json.loads(OUTPUT.read_text()) if OUTPUT.exists() else {}
    code = code_hash(CODE)
    allowed(content, args.what, args.stage, code, args.again)
    lane_1 = hs.outside_to_date(harness.read_log(official(1)[0])["run"].indoor_c)
    if month(official(3)[0], lane_1)["deciding_number"] != hs.LANE_3:
        raise SystemExit("lane 3's official log does not give its recorded deciding number")
    origin, name = {"code_commit": commit, "code_sha256": code}, f"stage_{args.stage.lower()}_{commit[:7]}"
    if args.what == "fixed":
        save(fixed(args.stage, commit[:7], code, lane_1, content))
        return 0
    if args.what == "prove":
        found, good, where = prove(args.stage, name, lane_1), "passed", "proofs"
    else:
        found, good, where = run_stage(args.stage, name, lane_1), "counts", "result"
    if harness.code_state()[1] is not True or code_hash(CODE) != code:
        found = {good: False, "stopped": "the code or the tree changed while it ran"}
    if args.again is not None:
        content = set_aside(content, args.stage, args.again.strip(), origin)
    content = kept(content, args.stage, where, {**found, **origin})
    results = {s: content["stages"].get(s, {}).get("result", {}) for s in hs.STAGES}
    if all(r.get("counts") for r in results.values()):
        content["lane_4_list"] = hs.lane_4_list(*(results[s]["passes"] for s in "AB"))
    save(content)
    print(json.dumps({k: v for k, v in found.items() if k != "days"}, indent=1), flush=True)
    return 0 if found[good] else 1


if __name__ == "__main__":
    sys.exit(main())
