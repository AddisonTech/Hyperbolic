"""Finishes a lane 4 run that was cut off between its two marks, without the model (PREREG.md, "Amendment 2", A run that
is cut off).

    recover(purse, "name of the run")

Every decision of such a run is made and logged. So the month is run again through the unchanged harness with the same
code, and Recorded takes the advisor's place: it gives the branches that the original log says were used, fallbacks
included. It starts no caller, has no launcher and asks nobody.

**It counts only if every one of CHECKS passes:**

    prompt hash     the ledger, both logs and every record name the prompt that the code has under this number
    code version    the ledger and both logs name the commit and the clean tree that this is
    identity        the ledger, both logs and every record are of this run, with its settings
    one record      there is exactly one decision for every scheduled day, in order, with a branch that can be used, and
                    the attempts account for it, through the last day. See below
    input blocks    every input block built again has the logged hash
    surviving rows  every whole row that is left of the original hourly log is the recovered row, byte for byte

**What the log says of each reply** is compared with the reply itself, checked again by check_reply():

  - the reply is text or null. `valid` is true exactly when it is a valid text, and `branch_used` is then its branch and
    null otherwise
  - `problem` is null for a valid text and "invalid" for any other. Without a reply it is "no reply" or "timed out"
  - "timed out" and the message of the run's own time limit in `why` go together, and then there is no token count and
    none of the three observations. The time itself cannot be measured again

**What accounts for a decision**, with the replies checked in the same way:

  - the calls and retries in the advisor's log are the run's attempts in the ledger, one for one and in order, by day
    and by whether each was a call or a retry. A refusal is in the log only
  - each attempt has the day, the step and the input hash of its day's decision
  - a day goes as decide() goes: a call, a retry only after a call without a valid reply, and nothing more after a
    refusal, on that day or any later one
  - without a fallback the day's last attempt has a valid reply, and the decision has its branch. With one, no attempt
    of the day has a valid reply, the decision has branch 1, and the reason it gives is the one its day shows

A last line that breaks off is no row. It stays where it is, and the record says how long it is and what its hash is.

The original files are only read. What is written has names of its own, <run>.recovery_1.jsonl and so on, and the
recovered log names the original in its first line. The ledger and <run>.recovery_1.record.json keep the hashes and how
every check came out. A recovery that passes counts once. One that fails loses the run.

A recovery that says nothing about the run is neither. It is refused if the code is at another commit, the tree is not
clean, or the original logs are not what they were when the ledger wrote the interruption down. And it stops without a
result if that changes while it is made, or if it is itself cut off. Then the ledger has its beginning only, and the
command can be given again.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Mapping, Sequence

import harness
import lane4_prompts
from lane4 import Lane4, code_sha256, decision_days, refuse_the_key
from lane4_advisor import (BOTH_FAILED, CALL, DECISION, FALLBACK, FIELDS, INVALID, LANE, NO_CALL, NO_REPLY, NOT_MADE,
                           OBSERVED, PLACEHOLDER, RETRY, STAND_IN_RUN, TIME_LIMIT, TIMED_OUT, InvalidReply, Model,
                           Prompt, StandIn, advisor_log, check_reply, described, evidence, file_sha256,
                           no_answer_within, refused_because)
from lane4_input import BRANCHES, digest
from lane4_settings import OUTPUT_LIMIT_REACHED
from lane4_spending import BETWEEN, Purse
from runner import Refused

CHECKS = PROMPT, CODE_VERSION, IDENTITY, ONE_RECORD, INPUTS, ROWS = (
    "prompt hash", "code version", "identity", "one record", "input blocks", "surviving rows")


class CheckFailed(Exception):
    def __init__(self, check: str, why: str):
        super().__init__(why)
        self.check = check


def need(true, check: str, why: str) -> None:
    if not true:
        raise CheckFailed(check, why)


def lines_of(path: Path) -> tuple[list[bytes], bytes]:
    """The whole lines of a file, and what follows the last line end: nothing, or a line that breaks off."""
    *whole, rest = path.read_bytes().split(b"\n") if path.exists() else [b""]
    return whole, rest


def decoded(lines: Sequence[bytes], check: str, what: str) -> list[dict]:
    try:
        found = [json.loads(line) for line in lines]
    except ValueError:
        raise CheckFailed(check, f"{what} has a line that is not JSON") from None
    need(all(isinstance(line, dict) for line in found), check, f"{what} has a line that is no object")
    return found


def as_json(value):
    return json.loads(json.dumps(value))


def branch_of(record: Mapping) -> int | None:
    """The branch of an attempt's recorded reply, checked again, or None if it is not a valid one."""
    try:
        return check_reply(record["reply"])[0] if isinstance(record["reply"], str) else None
    except InvalidReply:
        return None


def check_what_is_said_of(record: Mapping, limit: float) -> None:
    """Whether what the log says of an attempt fits its recorded reply. `limit` is the run's own. See the top."""
    reply, problem, used, branch = record["reply"], record["problem"], record["branch_used"], branch_of(record)
    about = f"day {record['day']}, {record['record']}: "
    need(reply is None or isinstance(reply, str), ONE_RECORD, about + "the reply is neither text nor null")
    need(record["valid"] is (branch is not None), ONE_RECORD, about + "the log says otherwise whether the reply is valid")
    need(used is None if branch is None else type(used) is int and used == branch, ONE_RECORD,
         about + "the branch used is not the reply's")
    if reply is not None:
        need(problem == (None if branch is not None else INVALID), ONE_RECORD, about + "the problem is not the reply's")
        return
    need(problem in (NO_REPLY, TIMED_OUT), ONE_RECORD, about + "there is no reply, and the problem is another")
    need((problem == TIMED_OUT) == (record["why"] == no_answer_within(limit)), ONE_RECORD,
         about + "a timeout and its message are not there together")
    need(problem != TIMED_OUT or all(record[name] is None for name in ("tokens_in", "tokens_out", *OBSERVED)),
         ONE_RECORD, about + "something came back from an attempt that timed out")


def what_a_day_shows(before: Sequence[Mapping], refused: bool) -> tuple[int, str | None]:
    """The branch and the reason for a fallback that a day's decision has to have, from the records before it.
    `refused`: an attempt was refused on an earlier day."""
    kinds, made = [r["record"] for r in before], [r for r in before if r["record"] != NOT_MADE]
    branches = [branch_of(r) for r in made]
    need(not (refused and before), ONE_RECORD, "there is an attempt after a refusal")
    need(kinds in ([], [CALL], [CALL, RETRY], [NOT_MADE], [CALL, NOT_MADE]) and (kinds or refused), ONE_RECORD,
         "a day has other records than a call, a retry and a refusal can leave")
    need(len(kinds) < 2 or branches[0] is None, ONE_RECORD, "something follows a call that has a valid reply")
    if refused:
        return FALLBACK, NO_CALL
    if kinds[-1] == NOT_MADE:
        return FALLBACK, refused_because(len(kinds) == 2, before[-1]["why"])
    if branches[-1] is not None:
        return branches[-1], None
    need(kinds == [CALL, RETRY], ONE_RECORD, "a call without a valid reply has no retry and no refusal after it")
    return FALLBACK, BOTH_FAILED


def check_the_attempts(records: Sequence[Mapping], in_the_ledger: Sequence[tuple]) -> None:
    """Whether the attempts in the log are the ledger's, and account for every decision. See the top."""
    need(all(type(r[name]) is int for r in records for name in ("day", "step")), ONE_RECORD,
         "a record's day or step is not a whole number")
    made = [(r["day"], r["record"] == RETRY) for r in records if r["record"] in (CALL, RETRY)]
    need(made == list(in_the_ledger), ONE_RECORD, "the attempts in the log are not the run's attempts in the ledger")
    before, refused = [], False
    for record in records:
        if record["record"] != DECISION:
            before.append(record)
            continue
        day = f"day {record['day']}: "
        need(all(r["day"] == record["day"] for r in before), ONE_RECORD,
             day + "a record before its decision is of another day")
        need(all((r["step"], r["input_sha256"]) == (record["step"], record["input_sha256"]) for r in before
                 if r["record"] != NOT_MADE), ONE_RECORD, day + "an attempt has another step or input hash")
        branch, fallback = what_a_day_shows(before, refused)
        need(record["fallback"] == fallback, ONE_RECORD, day + "the attempts do not show this reason for a fallback")
        need(record["branch_used"] == branch, ONE_RECORD, day + "the decision has another branch than its attempts")
        refused, before = refused or any(r["record"] == NOT_MADE for r in before), []
    need(not before, ONE_RECORD, "there is a record after the last decision")


def counts_of(records: Sequence[Mapping]) -> dict:
    """What the run would have reported about its attempts, from the original advisor's log once it is checked. Valid
    and invalid replies are counted from the texts, and the others from what is said where there is none."""
    made = [r for r in records if r["record"] in (CALL, RETRY)]
    decisions = [r for r in records if r["record"] == DECISION]
    called = {r["day"] for r in made}
    return {
        "scheduled_decisions": len(decisions), "calls": sum(r["record"] == CALL for r in made),
        "retries": sum(r["record"] == RETRY for r in made), "valid_replies": sum(branch_of(r) is not None for r in made),
        "invalid_replies": sum(r["reply"] is not None and branch_of(r) is None for r in made),
        **{name: sum(r["reply"] is None and r["problem"] == problem for r in made) for name, problem in (
            ("missing_replies", NO_REPLY), ("timeouts", TIMED_OUT))},
        "refused_attempts": sum(r["record"] == NOT_MADE for r in records),
        "decisions_without_a_call": sum(r["day"] not in called for r in decisions),
        "fallbacks": sum(r["fallback"] is not None for r in decisions),
        "attempts_charged_at_the_maximum": sum(r["tokens_in"] is None for r in made),
        "attempts_at_the_output_limit": sum(r["stop_reason"] == OUTPUT_LIMIT_REACHED for r in made)}


class Recorded:
    """In the advisor's place: the decisions that were logged, as long as every input block is the logged one."""

    launcher = SimpleNamespace(check=lambda: None)  # there is none, so it cannot be gone

    def __init__(self, name: str, lane, configuration: Mapping):
        self.name, self.lane, self.configuration = name, lane, configuration
        self.decisions, self.reported = [], {}

    def described(self) -> dict:
        return {**self.configuration, "recovered_from": self.name}

    def decide(self, day: int, step: int, block: bytes) -> int:
        record = self.decisions.pop(0)
        need(digest(block) == record["input_sha256"], INPUTS, f"day {day}: the input block built again has another hash")
        return record["branch_used"]

    def finish(self) -> dict:
        return self.reported


class Original:
    """What is left of a run that was cut off. It is only read."""

    def __init__(self, purse: Purse, name: str):
        self.name, self.path, self.known = name, purse.path.parent / f"{name}.jsonl", purse.runs[name]
        self.stand_in, self.scheduled = purse.stand_in, purse.scheduled[self.known["kind"]]
        self.charged = sum(purse.costs[n] for n in self.known["attempts"])
        self.files = evidence(self.path)
        self.hourly, self.hourly_rest = lines_of(self.path)
        self.advisors, self.advisors_rest = lines_of(advisor_log(self.path))

    def left(self) -> dict:
        """What the record says about it."""
        return {"files": self.files, "whole_hourly_rows": max(len(self.hourly) - 1, 0), "lines_that_break_off": {
            what: {"bytes": len(rest), "sha256": hashlib.sha256(rest).hexdigest()}
            for what, rest in (("hourly", self.hourly_rest), ("advisor", self.advisors_rest)) if rest}}

    def check(self, commit: str, parameters: Mapping | None) -> Lane4:
        """Every check that needs no simulator. Returns the controller for the recovery."""
        need(bool(self.hourly and self.advisors), IDENTITY, "a log is not there, or its first line is not whole")
        header, = decoded(self.hourly[:1], IDENTITY, "the hourly log")
        first, *self.records = decoded(self.advisors, ONE_RECORD, "the advisor's log")
        about, settings, number = self.known["about"], header.get("settings", {}), self.known["number"]
        limit = TIME_LIMIT
        if self.stand_in:
            caller, prompt = StandIn(tuple(settings.get("stand_in_answers", ()))), PLACEHOLDER
            limit = about.get("time_limit_seconds")
        else:
            caller, prompt = Model(), Prompt(about.get("prompt"), lane4_prompts.full_text(about.get("prompt")))
        named = [about.get("prompt_sha256"), settings.get("prompt_sha256"),
                 *(r.get("prompt_sha256") for r in (first, *self.records))]
        need(set(named) == {prompt.sha256}, PROMPT, "the prompt's hash is not the same everywhere")
        versions = [about.get("code_commit"), *(h.get("code_commit") for h in (header, first))]
        need(set(versions) == {commit} and header.get("clean_tree") is first.get("clean_tree") is True
             and about.get("code_sha256") == code_sha256(), CODE_VERSION, "the run was not made with this code")

        lane = STAND_IN_RUN if self.stand_in else LANE
        own = as_json(described(caller, prompt, self.known["kind"], number, limit))
        advisor = Recorded(self.name, lane, own)
        controller = Lane4(advisor, parameters)
        expected = {k: v for k, v in as_json(controller.settings).items() if k != "recovered_from"}
        of_the_run = {"run": self.name, "run_kind": self.known["kind"], "run_number": number, "prompt": prompt.number}
        need(settings == expected and (header.get("lane"), header.get("run")) == (lane, number), IDENTITY,
             "the hourly log's first line is not this run's")
        need(first.get("log") == self.path.name and first.get("lane") == lane
             and all(first.get(k) == v and about.get(k) == v for k, v in own.items()), IDENTITY,
             "the advisor's log or the ledger has another configuration")
        need(all(set(r) == set(FIELDS) for r in self.records), ONE_RECORD, "a record has other fields")
        need(all(r.get(k) == v for r in self.records for k, v in of_the_run.items()), IDENTITY,
             "the advisor's log has a record of another run")

        advisor.decisions = [r for r in self.records if r.get("record") == DECISION]
        days = [(day, step) for step, day in decision_days(header["steps"]).items()]
        need([(r["day"], r["step"]) for r in advisor.decisions] == days and len(days) == self.scheduled, ONE_RECORD,
             "there is not exactly one decision for every scheduled day, in order")
        need(all(type(r["branch_used"]) is int and 1 <= r["branch_used"] <= len(BRANCHES)
                 and (r["fallback"] is None or r["branch_used"] == FALLBACK) for r in advisor.decisions), ONE_RECORD,
             "a decision has no branch that can be used")
        for record in self.records:
            if record["record"] in (CALL, RETRY):
                check_what_is_said_of(record, limit)
        check_the_attempts(self.records, self.known["made"])
        advisor.reported = {
            "recovered_from": self.name, "advisor_log": advisor_log(self.path).name,
            "advisor_log_sha256": self.files[advisor_log(self.path).name]["sha256"], **counts_of(self.records),
            "charged_in_this_run_dollars": float(self.charged), "costs_are_simulated": self.stand_in}
        self.header = header
        return controller

    def compare(self, path: Path) -> None:
        """The recovered hourly log against what is left of the original one."""
        first, *rows = lines_of(path)[0]
        mine = json.loads(first)
        differ = sorted(k for k in {*mine, *self.header} - {"settings"} if mine.get(k) != self.header.get(k))
        need(not differ, IDENTITY, f"the recovered log's first line differs in: {', '.join(differ)}")
        left = self.hourly[1:]
        wrong = [n for n, (a, b) in enumerate(zip(left, rows), 1) if a != b]
        need(len(left) <= len(rows) and not wrong, ROWS,
             f"{len(left)} whole rows are left and {len(rows)} were recovered. The first that differs: {wrong[:1]}")


def recover(purse: Purse, name: str, start=None, parameters: Mapping | None = None) -> dict:
    """The one recovery of a run. Returns what the record says."""
    refuse_the_key()
    known, (commit, clean) = purse.dealt_with(name, BETWEEN), harness.code_state()
    if not clean or commit != known["about"].get("code_commit"):
        raise Refused(f"a run is recovered with its own code: a clean tree at commit {known['about'].get('code_commit')}")
    original = Original(purse, name)
    if (known["cut"] or {}).get("evidence", original.files) != original.files:
        raise Refused("the original logs are not what they were when the run was cut off")
    recovery = purse.recovery_started(name, original.files)
    path = original.path.with_name(f"{recovery}.jsonl")
    checks, failed = dict.fromkeys(CHECKS), None
    try:
        controller = original.check(commit, parameters)
        checks.update(dict.fromkeys((PROMPT, CODE_VERSION, IDENTITY, ONE_RECORD), True))
        harness.run(controller, path, run_number=known["number"], official=original.header["official"], start=start)
        need(not controller.advisor.decisions, INPUTS, "a logged decision was not used")
        checks[INPUTS] = True
        original.compare(path)
        checks[ROWS] = True
    except CheckFailed as error:
        checks[error.check], failed = False, f"{error.check}: {error}"
    if evidence(original.path) != original.files:
        raise RuntimeError("the original logs changed while the run was recovered")
    if harness.code_state() != (commit, True):
        raise RuntimeError("the code or the tree changed while the run was recovered")
    found = {"checks": checks, "failed": failed, "original": original.left(),
             "recovered": {p.name: file_sha256(p) for p in (path, harness.check_path(path)) if p.exists()},
             "code_commit": commit}
    passed = failed is None and all(checks.values())
    record = path.with_suffix(".record.json")
    with open(record, "x", encoding="ascii", newline="\n") as file:
        file.write(json.dumps({"run": name, "recovery": recovery, "passed": passed, **found}, indent=2) + "\n")
    purse.recovery_ended(name, passed, {**found, "record": {record.name: file_sha256(record)}})
    return {"run": name, "recovery": recovery, "passed": passed, **found}
