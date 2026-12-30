"""Lane 4's advisor as the run sees it (PREREG.md, "Lane 4, design" and "Amendment 2"): one branch number a day.

It hands a separate caller process the prompt text, the input block and the fixed model settings, waits for at most the
time limit, checks the reply, retries once, falls back to branch 1, asks lane4_spending.py before every attempt and
writes everything into the advisor's own log. Only a branch number from 1 to 27 leaves it.

**It never starts a caller.** The run is started by lane4_launcher.py, and every attempt goes through the launcher's two
pipes (lane4_pipes.py). Nothing in the run knows how a caller is started or what is in its environment.

**What a caller is sent**, on its standard input: one line of JSON with the fixed model settings and the lengths of the
two parts that follow, then the prompt text in UTF-8, then the input block, byte for byte as it is logged and hashed.
It is told nothing else. **What it returns**, on its standard output: one JSON object with "reply", the text as it was
received or null, and "usage", {"tokens_in", "tokens_out"} or null. It may add OBSERVED, which are logged and change
nothing else: "stop_reason", why the provider says the answer ended, "http_status", and "failure", one word of
lane4_settings.FAILURES. Anything else it writes there counts as no reply. What it writes to its error output is thrown
away unread, so that nothing from there can reach a log.

The callers are lane4_caller.py, for the model, and lane4_stand_in.py, for the offline proofs.

**The advisor's log** lies beside the hourly log, as <name>.advisor.jsonl. After a first line about the run it has one
line for every attempt ("call" or "retry"), for every attempt that was refused, and for every scheduled decision,
called or not. All lines have the same fields, FIELDS, and one that does not apply is null. Each line is on the disk
before the run goes on, and the ledger's first mark comes after the last decision's line.

**When a run stops here.** decide() always gives a branch, with two exceptions, and both leave the run cut off before its
first mark. lane4_pipes.CannotGoOn: the rules of the time limit allow no further attempt. ModelNotReached: in
development only, the first scheduled call and its retry were both made and neither came back with a reply or with a
usage report that can be charged from. The attempts are logged first, and no decision is, since none was made.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

import harness
import lane4_prompts
import lane4_settings as settings
from lane4_input import BRANCHES, digest
from lane4_pipes import NO_START, CannotGoOn, Launcher
from lane4_spending import BY_HAND, CAP, MEASUREMENTS, NOT_REACHED, TIME, Purse, tokens
from runner import Refused

LANE = 4
STAND_IN_RUN = "not_a_lane_stand_in_advisor"  # what a run with the stand in is called in place of a lane's number
TIME_LIMIT = 120  # seconds, for each attempt
LONGEST_REASON = 200
FALLBACK = 1  # the branch with lane 3's frozen setting
JSON_SPACE = " \t\r\n"
CALL, RETRY, NOT_MADE, DECISION = "call", "retry", "refused", "decision"
BOTH_FAILED = "the call and its retry both failed"  # the grounds for a fallback, with refused_because()
NO_CALL = "no call was made: an attempt was refused earlier in this run"
TIMED_OUT, NO_REPLY, INVALID = "timed out", "no reply", "invalid"
OBSERVED = ("stop_reason", "http_status", "failure")
FIELDS = ("record", "run", "run_kind", "run_number", "day", "step", "prompt", "prompt_sha256", "input_block",
          "input_sha256", "reply", "valid", "problem", "why", "branch_used", "reason", "fallback", "tokens_in",
          "tokens_out", *OBSERVED, "bytes_sent", "charged_dollars", "left_under_the_cap_dollars",
          "reserve_dollars")


class ModelNotReached(RuntimeError):
    """A development run whose first scheduled call and its retry both came back with nothing."""


class CompletionFailed(RuntimeError):
    """The second mark is not written. The text says what is not as it was."""


def refused_because(retry: bool, why: str) -> str:
    return f"the {'retry' if retry else 'call'} was refused: {why}"


class InvalidReply(ValueError):
    """The text says which rule under Output the reply breaks."""


def check_reply(text: str) -> tuple[int, str]:
    """The branch and the reason of a valid reply. Everything PREREG.md lists under Output is refused."""
    def pairs(found):
        if len({k for k, _ in found}) != len(found):
            raise InvalidReply("a duplicate key")
        return dict(found)

    def constant(name):
        raise InvalidReply(f"{name} is not JSON")

    inside = text.strip(JSON_SPACE)
    if not inside.startswith("{"):
        raise InvalidReply("text outside the JSON object, or no JSON object")
    try:
        reply, end = json.JSONDecoder(object_pairs_hook=pairs, parse_constant=constant).raw_decode(inside)
    except InvalidReply:
        raise
    except (ValueError, RecursionError):
        raise InvalidReply("not a JSON object") from None
    if end != len(inside):
        raise InvalidReply("text outside the JSON object")
    missing, more = {"branch", "reason"} - set(reply), set(reply) - {"branch", "reason"}
    if missing:
        raise InvalidReply(f"a missing field: {', '.join(sorted(missing))}")
    if more:
        raise InvalidReply("an additional field")
    branch, reason = reply["branch"], reply["reason"]
    if type(branch) is not int or not 1 <= branch <= len(BRANCHES):
        raise InvalidReply(f"the branch is not a whole number from 1 to {len(BRANCHES)}")
    if not isinstance(reason, str):
        raise InvalidReply("the reason is not text")
    if not reason.strip():
        raise InvalidReply("an empty reason")
    if reason.splitlines() != [reason]:
        raise InvalidReply("a reason of more than one line")
    if len(reason) > LONGEST_REASON:
        raise InvalidReply(f"a reason of over {LONGEST_REASON} characters")
    return branch, reason


# The callers, as the run knows them

@dataclass(frozen=True)
class Prompt:
    number: int  # 1 to 5. 0 is the stand in's placeholder, which is none of the five
    text: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


PLACEHOLDER = Prompt(0, "A placeholder for the offline harness. It is none of the five prompts.")


@dataclass(frozen=True)
class StandIn:
    """The stand in. `answers` is what the launcher has it answer, attempt by attempt, and is only written down here:
    a branch number, or a name from lane4_stand_in.py. The last one is repeated from then on."""

    answers: Sequence = (1,)
    stand_in = True
    model_settings: Mapping[str, Any] = field(
        default_factory=lambda: {"model": "stand_in_not_a_model", "inference": {}})

    def described(self) -> dict:
        return {"stand_in": True, "stand_in_answers": list(self.answers)}


@dataclass(frozen=True)
class Model:
    """The language model, with the settings of every paid run."""

    stand_in = False
    model_settings: Mapping[str, Any] = field(default_factory=lambda: settings.MODEL_SETTINGS)

    def described(self) -> dict:
        return {"stand_in": False}


@dataclass(frozen=True)
class Answer:
    """What came back from one attempt."""

    reply: str | None = None
    usage: Any = None
    problem: str | None = None  # TIMED_OUT or NO_REPLY
    why: str | None = None
    stop_reason: str | None = None
    http_status: int | None = None
    failure: str | None = None  # one word of settings.FAILURES

    @property
    def nothing_came(self) -> bool:
        """Neither a reply, valid or not, nor a usage report that can be charged from."""
        return self.reply is None and tokens(self.usage) is None


def observed(said: Mapping) -> dict:
    """The three observations. Only what they can be is taken over, so no other text of a caller's gets into a log."""
    stop, status, failure = (said.get(name) for name in OBSERVED)
    known = failure is None or isinstance(failure, str) and failure in settings.FAILURES
    return {"stop_reason": stop if isinstance(stop, str) else None,
            "http_status": status if type(status) is int and 100 <= status <= 999 else None,
            "failure": failure if known else "other"}


def request(prompt: Prompt, block: bytes, model_settings: Mapping[str, Any]) -> bytes:
    """Exactly what a caller is sent. See the top of this file."""
    text = prompt.text.encode("utf-8")
    first = {"model_settings": dict(model_settings), "prompt_bytes": len(text), "input_bytes": len(block)}
    return json.dumps(first, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n" + text + block


def no_answer_within(limit: float) -> str:
    """What the log says of an attempt that was given up at the time limit. The recovery compares with it."""
    return f"no answer within {limit:g} seconds"


def ask(launcher: Launcher, sent: bytes, limit: float) -> Answer:
    """One attempt, made by one caller that the launcher starts. It is given up when the limit is reached. CannotGoOn
    if no other attempt may follow."""
    came = launcher.attempt(sent, limit)
    if came is None:
        return Answer(problem=TIMED_OUT, why=no_answer_within(limit))
    if came.kind == NO_START:
        return Answer(problem=NO_REPLY, why=f"the caller did not start: {came.content.decode('ascii')}")
    try:
        said = json.loads(came.content)
        if not {"reply", "usage"} <= set(said) <= {"reply", "usage", *OBSERVED} or not isinstance(
                said["reply"], (str, type(None))):
            raise ValueError
    except (ValueError, TypeError, RecursionError):
        return Answer(problem=NO_REPLY, why=f"the caller returned nothing that can be read, exit {came.exit_code}")
    about = {"usage": said["usage"], **observed(said)}
    if said["reply"] is None:
        return Answer(problem=NO_REPLY, why="the caller has no reply", **about)
    return Answer(said["reply"], **about)


# The advisor

class Advisor:
    def __init__(self, caller, prompt: Prompt, purse: Purse, launcher: Launcher, *, kind: str = "development",
                 number: int = 1, limit: float = TIME_LIMIT):
        """`limit` can only be changed for the stand in."""
        if caller.stand_in is not purse.stand_in:
            raise Refused("a stand in is paid from its own ledger, and a model from the paid one")
        if caller.stand_in is not True:
            if limit != TIME_LIMIT or prompt.text != lane4_prompts.full_text(prompt.number):
                raise Refused("lane 4 has a limit of 120 seconds and one of the five prompts")
            if caller.model_settings != settings.MODEL_SETTINGS or (purse.maximum, purse.price_in, purse.price_out) != (
                    settings.MAXIMUM, settings.PRICE_IN, settings.PRICE_OUT):
                raise Refused("a paid run has the settings and the prices of lane4_settings.py")
            if kind in MEASUREMENTS:
                lane4_prompts.check_selected(prompt.number, prompt.sha256)
        self.caller, self.prompt, self.purse, self.launcher, self.limit = caller, prompt, purse, launcher, limit
        self.kind, self.number = kind, number
        self.lane = STAND_IN_RUN if caller.stand_in else LANE
        self.log = None

    def described(self) -> dict:
        """What goes into the settings field of the hourly log's first line."""
        return described(self.caller, self.prompt, self.kind, self.number, self.limit)

    def begin(self, path: Path, code_sha256: str | None = None) -> None:
        """Open the run in the ledger, which can refuse it, and the advisor's log. `path` is the hourly log."""
        self.name = Path(path).stem
        beside = advisor_log(path)
        if beside.exists() or Path(path).exists():
            raise Refused(f"{Path(path).name}: there is a log with this name already")
        self.path, self.code = Path(path), harness.code_state()
        prompts = {} if self.caller.stand_in else {"all_prompts_sha256": lane4_prompts.all_sha256()}
        self.purse.begin(self.kind, self.number, self.name, {
            **self.described(), **prompts, "input_limit_bytes": settings.INPUT_LIMIT, "code_commit": self.code[0],
            "code_sha256": code_sha256})
        self.log = harness.Log(beside, {
            "log": Path(path).name, "lane": self.lane, **self.described(), "code_commit": self.code[0],
            "clean_tree": self.code[1], "ledger": self.purse.path.name,
            "costs_are_simulated": self.purse.stand_in, "cap_dollars": float(CAP),
            "input_limit_bytes": settings.INPUT_LIMIT,
            "maximum_per_attempt_dollars": float(self.purse.maximum),
            "price_in_per_million_dollars": float(self.purse.price_in),
            "price_out_per_million_dollars": float(self.purse.price_out), "fields": list(FIELDS)})
        self.keep()
        self.stopped = False
        self.counts = dict.fromkeys(("scheduled_decisions", "calls", "retries", "valid_replies", "invalid_replies",
                                     "missing_replies", "timeouts", "refused_attempts", "decisions_without_a_call",
                                     "fallbacks", "attempts_charged_at_the_maximum",
                                     "attempts_at_the_output_limit"), 0)
        self.charged_before = self.purse.charged

    def keep(self) -> None:
        """What was written into the log is on the disk when this returns."""
        self.log.file.flush()
        os.fsync(self.log.file.fileno())

    def record(self, record: str, reserve, **values) -> None:
        line = {"record": record, "run": self.name, "run_kind": self.kind, "run_number": self.number,
                "prompt": self.prompt.number, "prompt_sha256": self.prompt.sha256,
                "left_under_the_cap_dollars": float(self.purse.left), "reserve_dollars": float(reserve), **values}
        if set(line) - set(FIELDS):
            raise ValueError(f"unknown fields: {sorted(set(line) - set(FIELDS))}")
        self.log.write({name: line.get(name) for name in FIELDS})
        self.keep()

    def decide(self, day: int, step: int, block: bytes) -> int:
        """The branch for a day. Every scheduled decision comes here once, whether a call can be made or not. It gives
        none if the run has to stop here. See the top."""
        about = {"day": day, "step": step, "input_block": block.decode("ascii"), "input_sha256": digest(block)}
        size = len(self.prompt.text.encode("utf-8")) + len(block)
        count = self.counts
        count["scheduled_decisions"] += 1
        self.purse.next_call()
        branch = reason = fallback = None
        came_back_with_nothing = 0
        if self.stopped:
            count["decisions_without_a_call"] += 1
            fallback = NO_CALL
        for retry in () if self.stopped else (False, True):
            check = self.purse.propose(retry, size)
            if not check.fits:
                self.stopped = True
                count["refused_attempts"] += 1
                count["decisions_without_a_call"] += not retry
                fallback = refused_because(retry, check.why)
                self.record(NOT_MADE, check.reserve, why=check.why, **about)
                break
            branch, reason, nothing_came = self.attempt(day, retry, about, size)
            came_back_with_nothing += nothing_came
            if branch is not None:
                break
        else:
            fallback = fallback or BOTH_FAILED
        if self.kind == "development" and count["scheduled_decisions"] == 1 and came_back_with_nothing == 2:
            raise ModelNotReached("the first call and its retry both came back with no reply and no usage report")
        count["fallbacks"] += fallback is not None
        used = FALLBACK if branch is None else branch
        self.record(DECISION, self.purse.reserve(), branch_used=used, reason=reason, fallback=fallback, **about)
        if not self.purse.calls_left:
            self.purse.decisions_finished()
        return used

    def attempt(self, day: int, retry: bool, about: Mapping, size: int) -> tuple[int | None, str | None, bool]:
        """One attempt: written into the ledger, made, charged, checked and logged. The branch and the reason of a
        valid reply, and whether nothing came at all. If no attempt may follow it is logged like any other first."""
        count = self.counts
        sent = request(self.prompt, about["input_block"].encode("ascii"), self.caller.model_settings)
        self.launcher.check()
        ticket = self.purse.attempt(day, retry, size)
        count["retries" if retry else "calls"] += 1
        cannot_go_on = None
        try:
            answer = ask(self.launcher, sent, self.limit)
        except CannotGoOn as error:
            cannot_go_on, answer = error, Answer(problem=TIMED_OUT, why=str(error))
        cost, usage = self.purse.settle(ticket, answer.usage), self.purse.usage(ticket)
        count["attempts_charged_at_the_maximum"] += usage is None
        count["attempts_at_the_output_limit"] += answer.stop_reason == settings.OUTPUT_LIMIT_REACHED
        branch = reason = None
        problem, why = answer.problem, answer.why
        if problem is None:
            try:
                branch, reason = check_reply(answer.reply)
            except InvalidReply as error:
                problem, why = INVALID, str(error)
        count[{None: "valid_replies", INVALID: "invalid_replies", NO_REPLY: "missing_replies",
               TIMED_OUT: "timeouts"}[problem]] += 1
        self.record(RETRY if retry else CALL, self.purse.reserve(retry_to_come=problem is not None and not retry),
                    reply=answer.reply, valid=problem is None, problem=problem, why=why, branch_used=branch,
                    reason=reason, tokens_in=usage and usage[0], tokens_out=usage and usage[1],
                    **{name: getattr(answer, name) for name in OBSERVED}, bytes_sent=size,
                    charged_dollars=float(cost), **about)
        if cannot_go_on:
            raise cannot_go_on
        return branch, reason, answer.nothing_came

    def finish(self) -> dict:
        """The run has reached its last step, and nothing more is written into the advisor's log. What is reported
        about the run."""
        self.close()
        path = Path(self.log.file.name)
        self.log_sha256 = file_sha256(path)
        return {"advisor_log": path.name, "advisor_log_sha256": self.log_sha256,
                **self.counts, "charged_in_this_run_dollars": float(self.purse.charged - self.charged_before),
                "costs_are_simulated": self.purse.stand_in, "ledger_tripped": bool(self.purse.tripped)}

    def complete(self, path: Path, sha256: str) -> None:
        """The hourly log at `path` is written and closed too. Before the run is marked both files are read again, and
        the code has to be at the commit the logs name, with a clean tree. CompletionFailed says what is different."""
        found, code = (file_sha256(path), file_sha256(advisor_log(path))), harness.code_state()
        wrong = [f"the {name} is not what it was when it was closed" for name, one, other in zip(
            ("hourly log", "advisor's log"), found, (sha256, self.log_sha256)) if one != other]
        if code[0] != self.code[0]:
            wrong.append(f"the code is at commit {code[0]}, and the run was started at {self.code[0]}")
        wrong += [f"the tree {when} not clean" for when, clean in (
            ("was", self.code[1]), ("is", code[1])) if not clean]
        if wrong:
            raise CompletionFailed("; ".join(wrong))
        self.purse.complete(*found, code[0])

    def interrupted(self, error: BaseException) -> None:
        """The run ends before its second mark. The ledger keeps why, and what is left of the logs. Nothing happens if
        the ledger refused the run in the first place, or has it complete."""
        self.close()
        if self.purse.run is None:
            return
        cause = next((why for kind, why in ((KeyboardInterrupt, BY_HAND), (CannotGoOn, TIME),
                                           (ModelNotReached, NOT_REACHED)) if isinstance(error, kind)),
                     f"error: {type(error).__name__}")
        cause += f": {error}" if isinstance(error, CompletionFailed) else ""
        self.purse.interrupted(cause, evidence(self.path))

    def close(self) -> None:
        if self.log is not None:
            self.log.close()


def described(caller, prompt: Prompt, kind: str, number: int, limit: float) -> dict:
    """A run's configuration as its logs and the ledger have it."""
    model = caller.model_settings
    parts = {} if caller.stand_in else lane4_prompts.part_hashes(prompt.number)
    return {"model": model["model"], "inference": dict(model["inference"]), "prompt": prompt.number,
            "prompt_sha256": prompt.sha256, **parts, "time_limit_seconds": limit, "run_kind": kind,
            "run_number": number, **caller.described()}


def evidence(path: Path) -> dict:
    """What is on the disk of a run's logs: each file's bytes and SHA-256, or null for one that is not there."""
    return {p.name: {"bytes": p.stat().st_size, "sha256": file_sha256(p)} if p.exists() else None
            for p in (Path(path), advisor_log(path))}


def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def advisor_log(path: Path) -> Path:
    """The advisor's log beside an hourly log: a.jsonl has a.advisor.jsonl."""
    return Path(path).with_suffix(".advisor" + Path(path).suffix)
