"""Lane 4's advisor as the run sees it (PREREG.md, "Lane 4, design"): one branch number a day, whatever happens.

It hands a separate caller process the prompt text, the input block and the fixed model settings, waits for at most the
time limit, checks the reply, retries once, falls back to branch 1, asks lane4_spending.py before every attempt and
writes everything into the advisor's own log. Only a branch number from 1 to 27 leaves it.

**What a caller is sent**, on its standard input: one line of JSON with the fixed model settings and the lengths of the
two parts that follow, then the prompt text in UTF-8, then the input block, byte for byte as it is logged and hashed.
It is told nothing else. **What it returns**, on its standard output: one JSON object with "reply", the text as it was
received or null, and "usage", {"tokens_in", "tokens_out"} or null. Anything else it writes there counts as no reply.
What it writes to its error output is thrown away unread, so that nothing from there can reach a log.

The only caller there is so far is the stand in, lane4_stand_in.py.

**The advisor's log** lies beside the hourly log, as <name>.advisor.jsonl. After a first line about the run it has one
line for every attempt ("call" or "retry"), for every attempt that was refused, and for every scheduled decision,
called or not. All lines have the same fields, FIELDS, and one that does not apply is null.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

import harness
from lane4_input import BRANCHES, digest
from lane4_spending import CAP, Purse
from runner import Refused

HERE = Path(__file__).resolve().parent
LANE = 4
STAND_IN_RUN = "not_a_lane_stand_in_advisor"  # what a run with the stand in is called in place of a lane's number
TIME_LIMIT = 120  # seconds, for each attempt
LONGEST_REASON = 200
FALLBACK = 1  # the branch with lane 3's frozen setting
JSON_SPACE = " \t\r\n"
NEEDED_BY_THE_SYSTEM = ("SYSTEMROOT",)  # without it Python does not start on Windows
CALL, RETRY, NOT_MADE, DECISION = "call", "retry", "refused", "decision"
TIMED_OUT, NO_REPLY, INVALID = "timed out", "no reply", "invalid"
FIELDS = ("record", "run", "run_kind", "run_number", "day", "step", "prompt", "prompt_sha256", "input_block",
          "input_sha256", "reply", "valid", "problem", "why", "branch_used", "reason", "fallback", "tokens_in",
          "tokens_out", "charged_dollars", "left_under_the_cap_dollars", "reserve_dollars")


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


# The caller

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
    """The stand in caller. `answers` are given attempt by attempt, and the last one is repeated from then on: a branch
    number, or a name from lane4_stand_in.py. `usage` is the made up usage it reports, or None."""

    answers: Sequence = (1,)
    usage: tuple[int, int] | None = (1000, 100)
    stand_in = True
    model_settings: Mapping[str, Any] = field(
        default_factory=lambda: {"model": "stand_in_not_a_model", "inference": {}})

    def command(self, attempt: int) -> list[str]:
        """How the process for an attempt is started. Attempts count from 0 over the run."""
        answer = self.answers[min(attempt, len(self.answers) - 1)]
        return [sys.executable, "-I", "-S", "-B", str(HERE / "lane4_stand_in.py"), str(answer),
                *(("none", "none") if self.usage is None else map(str, self.usage))]

    def described(self) -> dict:
        return {"stand_in": True, "stand_in_answers": list(self.answers)}


@dataclass(frozen=True)
class Answer:
    """What came back from one attempt."""

    reply: str | None = None
    usage: Any = None
    problem: str | None = None  # TIMED_OUT or NO_REPLY
    why: str | None = None


def request(prompt: Prompt, block: bytes, model_settings: Mapping[str, Any]) -> bytes:
    """Exactly what a caller is sent. See the top of this file."""
    text = prompt.text.encode("utf-8")
    first = {"model_settings": dict(model_settings), "prompt_bytes": len(text), "input_bytes": len(block)}
    return json.dumps(first, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n" + text + block


def callers_environment() -> dict[str, str]:
    """What a caller is started with: the system's own needs. Nothing else of the run's environment is passed on."""
    return {name: os.environ[name] for name in NEEDED_BY_THE_SYSTEM if name in list(os.environ)}


def ask(command: Sequence[str], sent: bytes, limit: float) -> Answer:
    """One attempt in one process, which is ended when the limit is reached."""
    try:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   env=callers_environment(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as error:
        return Answer(problem=NO_REPLY, why=f"the caller did not start: {type(error).__name__}")
    try:
        out, _ = process.communicate(sent, timeout=limit)
    except subprocess.TimeoutExpired:
        process.kill()
        try:
            process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            pass  # something still holds its output. The process itself is gone
        return Answer(problem=TIMED_OUT, why=f"no answer within {limit:g} seconds")
    except BaseException:
        process.kill()
        raise
    try:
        came = json.loads(out)
        if set(came) != {"reply", "usage"} or not isinstance(came["reply"], (str, type(None))):
            raise ValueError
    except (ValueError, TypeError, RecursionError):
        return Answer(problem=NO_REPLY, why=f"the caller returned nothing that can be read, exit {process.returncode}")
    if came["reply"] is None:
        return Answer(None, came["usage"], NO_REPLY, "the caller has no reply")
    return Answer(came["reply"], came["usage"])


# The advisor

class Advisor:
    def __init__(self, caller, prompt: Prompt, purse: Purse, *, kind: str = "development", number: int = 1,
                 limit: float = TIME_LIMIT):
        """`limit` can only be changed for the stand in."""
        if caller.stand_in is not True and (limit != TIME_LIMIT or prompt.number not in range(1, 6)):
            raise Refused("lane 4 has a limit of 120 seconds and one of the five prompts")
        if caller.stand_in is not purse.stand_in:
            raise Refused("a stand in is paid from its own ledger, and a model from the paid one")
        self.caller, self.prompt, self.purse, self.limit = caller, prompt, purse, limit
        self.kind, self.number = kind, number
        self.lane = STAND_IN_RUN if caller.stand_in else LANE
        self.log = None

    def described(self) -> dict:
        """What goes into the settings field of the hourly log's first line."""
        model = self.caller.model_settings
        return {"model": model["model"], "inference": dict(model["inference"]), "prompt": self.prompt.number,
                "prompt_sha256": self.prompt.sha256, "time_limit_seconds": self.limit,
                "run_kind": self.kind, "run_number": self.number, **self.caller.described()}

    def begin(self, path: Path) -> None:
        """Open the run in the ledger, which can refuse it, and the advisor's log. `path` is the hourly log."""
        self.name = Path(path).stem
        beside = advisor_log(path)
        if beside.exists() or Path(path).exists():
            raise Refused(f"{Path(path).name}: there is a log with this name already")
        self.purse.begin(self.kind, self.number, self.name)
        self.log = harness.Log(beside, {
            "log": Path(path).name, "lane": self.lane, **self.described(), "ledger": self.purse.path.name,
            "costs_are_simulated": self.purse.stand_in, "cap_dollars": float(CAP),
            "maximum_per_attempt_dollars": float(self.purse.maximum),
            "price_in_per_million_dollars": float(self.purse.price_in),
            "price_out_per_million_dollars": float(self.purse.price_out), "fields": list(FIELDS)})
        self.log.file.flush()
        self.attempts, self.stopped = 0, False
        self.counts = dict.fromkeys(("scheduled_decisions", "calls", "retries", "valid_replies", "invalid_replies",
                                     "missing_replies", "timeouts", "refused_attempts", "decisions_without_a_call",
                                     "fallbacks", "attempts_charged_at_the_maximum"), 0)
        self.charged_before = self.purse.charged

    def record(self, record: str, reserve, **values) -> None:
        line = {"record": record, "run": self.name, "run_kind": self.kind, "run_number": self.number,
                "prompt": self.prompt.number, "prompt_sha256": self.prompt.sha256,
                "left_under_the_cap_dollars": float(self.purse.left), "reserve_dollars": float(reserve), **values}
        if set(line) - set(FIELDS):
            raise ValueError(f"unknown fields: {sorted(set(line) - set(FIELDS))}")
        self.log.write({name: line.get(name) for name in FIELDS})
        self.log.file.flush()

    def decide(self, day: int, step: int, block: bytes) -> int:
        """The branch for a day. Every scheduled decision comes here once, whether a call can be made or not."""
        about = {"day": day, "step": step, "input_block": block.decode("ascii"), "input_sha256": digest(block)}
        count = self.counts
        count["scheduled_decisions"] += 1
        self.purse.next_call()
        branch = reason = fallback = None
        if self.stopped:
            count["decisions_without_a_call"] += 1
            fallback = "no call was made: an attempt was refused earlier in this run"
        for retry in () if self.stopped else (False, True):
            check = self.purse.propose(retry)
            if not check.fits:
                self.stopped = True
                count["refused_attempts"] += 1
                count["decisions_without_a_call"] += not retry
                fallback = f"the {'retry' if retry else 'call'} was refused: it does not fit under the cap"
                self.record(NOT_MADE, check.reserve, why=(
                    f"charged {float(check.charged)} + maximum {float(check.maximum)} + reserve "
                    f"{float(check.reserve)} is over {float(CAP)} dollars"), **about)
                break
            branch, reason = self.attempt(day, retry, about)
            if branch is not None:
                break
        else:
            fallback = fallback or "the call and its retry both failed"
        count["fallbacks"] += fallback is not None
        used = FALLBACK if branch is None else branch
        self.record(DECISION, self.purse.reserve(), branch_used=used, reason=reason, fallback=fallback, **about)
        return used

    def attempt(self, day: int, retry: bool, about: Mapping) -> tuple[int | None, str | None]:
        """One attempt: written into the ledger, made, charged, checked and logged."""
        count = self.counts
        ticket = self.purse.attempt(day, retry)
        count["retries" if retry else "calls"] += 1
        command, self.attempts = self.caller.command(self.attempts), self.attempts + 1
        sent = request(self.prompt, about["input_block"].encode("ascii"), self.caller.model_settings)
        answer = ask(command, sent, self.limit)
        cost, usage = self.purse.settle(ticket, answer.usage), self.purse.usage(ticket)
        count["attempts_charged_at_the_maximum"] += usage is None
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
                    charged_dollars=float(cost), **about)
        return branch, reason

    def finish(self) -> dict:
        """The run went through to its end. What is reported about it."""
        self.purse.finish()
        self.close()
        path = Path(self.log.file.name)
        return {"advisor_log": path.name, "advisor_log_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                **self.counts, "charged_in_this_run_dollars": float(self.purse.charged - self.charged_before),
                "costs_are_simulated": self.purse.stand_in}

    def close(self) -> None:
        if self.log is not None:
            self.log.close()


def advisor_log(path: Path) -> Path:
    """The advisor's log beside an hourly log: a.jsonl has a.advisor.jsonl."""
    return Path(path).with_suffix(".advisor" + Path(path).suffix)
