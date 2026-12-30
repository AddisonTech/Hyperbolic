"""What lane 4 may spend (PREREG.md, "Lane 4, design", Spending, and "Amendment 2"), enforced before every attempt, and
which run may be made next.

    purse = Purse(path, maximum, price_in, price_out, stand_in=True)
    purse.begin("development", 1, "name of the run")
    purse.next_call()                      a scheduled call is due
    purse.propose(False, sent).fits        may this attempt be made? `sent` is the bytes of prompt and input block
    ticket = purse.attempt(1, False, sent)
    purse.settle(ticket, {"tokens_in": 900, "tokens_out": 60})
    purse.decisions_finished()             the last scheduled decision is made, and its record is on disk
    purse.complete(hourly, advisors)       the two logs are closed, checked and hashed, and the code is what it was
    purse.close()

Money is kept as exact fractions of a dollar, so the cap is compared without rounding.

**The ledger** is the only memory of what has been charged. It lies with the run logs, outside the repository, and is
read and added up again every time a purse is opened. An attempt is written down at the maximum cost of one attempt
BEFORE it is made, and its real cost follows once the usage is known. So an attempt that was cut off, by a timeout or
by a crash of the run, stays charged at the maximum. Only one purse can hold a ledger at a time. A ledger that cannot be
read in full is refused, and nobody guesses what was in it.

**The reserve** is counted in attempts: two for every scheduled call of every measurement run whose decisions are not
finished, whether it was started or not. In the run being made, only what is still to come counts: the calls left, and
the retry of the call at hand until that call has succeeded.

**A run has two marks.** "decisions_finished" comes with its last scheduled decision, and from then on its attempts are
out of the reserve. "run_complete" comes once its hourly log and its advisor's log are written and closed, and carries
their hashes. `states` tells the runs apart. The first ledger of the stand in has one mark in their place,
"run_finished", and still reads.

**A run that is cut off** leaves a line "run_interrupted" with the cause, its attempts, what they were charged and what
is left of its logs. If it could not write one itself, the command that deals with it later does, and the cause is then
"not recorded by the run".

  - Between the marks it is never started again. lane4_recovery.py can finish it without the model, once. Then it is
    recovered, or lost.
  - Before the first mark the same number is started again only after allow_restart(), with the same configuration. The
    permission is for that one interruption. A run that was stopped by hand gets none. What was spent stays spent.

These rules, and the order of the runs, hold for every measurement run and for every paid run. A development run of the
stand in is a check, and can be made as often as one likes.

**The order.** A paid development run needs every earlier one complete or recovered, so one that is lost, was stopped by
hand or cannot be started again ends development. A paid measurement run needs the whole first round.

**The first measurement run** closes paid development when it is started, whatever becomes of it: no development run
begins after that and none is started again. It also fixes the selected prompt, by its number and the SHA-256 of its
full text. Every later measurement run in either month has to have both, one that is started again included. A ledger
that breaks either rule cannot be read.

**The tripwire.** An attempt that is charged above the maximum, or reports more tokens in than the bytes that were
sent, trips the ledger: no attempt is made in any run and no run begins, until clear() records which entry of
PREREG.md reviewed it (lane4_entries.py). Clearing removes no charge and gets past no other check. The trip is not a
second record that a crash could keep from being written. The line that
settles the attempt is the record: it is written whole or the ledger cannot be read, and every reader works the trip
out of its numbers. It has the date, and what PREREG.md was at that moment.

A stand in has a ledger of its own with simulated costs. It can never open the paid one.
"""

from __future__ import annotations

import datetime
import json
import os
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Mapping

import harness
import lane4_entries as entries
from lane4_settings import INPUT_LIMIT
from runner import Refused

CAP = Fraction(75)
HIGHEST_MAXIMUM = Fraction(75, 664)  # the most that the maximum cost of one attempt can be set to
SCHEDULED = {"development": 31, "january": 31, "february": 28}  # calls in a run of each kind
MEASUREMENTS, MEASUREMENT_RUNS = ("january", "february"), 3
DEVELOPMENT_RUNS, FIRST_ROUND = 10, 5
ATTEMPTS_PER_CALL = 2
FIRST_PAID_DAY = datetime.date(2027, 1, 1)
PAID = harness.RUNS / "lane4" / "ledger.jsonl"
STAND_IN = harness.RUNS / "lane4_stand_in" / "ledger.jsonl"
STARTED, BETWEEN, COMPLETE = "started", "decisions finished, logs not complete", "complete"
RECOVERED, LOST = "recovered without the model", "lost, its recovery failed"
BY_HAND, TIME, NOT_REACHED, NOT_RECORDED = (  # why a run was cut off. Anything else is "error: " and its kind
    "stopped by hand", "stopped by the rules of the time limit", "stopped, the model was not reached",
    "not recorded by the run")
CLOSED = "a measurement run has been started, so no development run begins and none is started again"
FIXED = ("model", "inference", "time_limit_seconds", "input_limit_bytes", "all_prompts_sha256")  # by the first attempt
ONE_MARK = "finished, under the one mark used before there were two"


def dollars(value) -> Fraction:
    """An exact amount. A float is refused, since 75 / 664 as a float is not 75 / 664."""
    if isinstance(value, bool) or not isinstance(value, (int, str, Decimal, Fraction)):
        raise TypeError("give an amount of money as a fraction, a decimal, a whole number or text")
    return Fraction(value)


def selected(about: Mapping) -> tuple:
    """The prompt of a run's configuration: its number and the SHA-256 of its full text."""
    return about.get("prompt"), about.get("prompt_sha256")


def tokens(usage) -> tuple[int, int] | None:
    """The two token counts of a usage report, or None if there is no report that can be charged from."""
    if not isinstance(usage, Mapping) or set(usage) != {"tokens_in", "tokens_out"}:
        return None
    counts = usage["tokens_in"], usage["tokens_out"]
    return counts if all(type(n) is int and n >= 0 for n in counts) else None


def first_date() -> datetime.date:
    """The earlier of the date here and in UTC."""
    return min(datetime.date.today(), datetime.datetime.now(datetime.timezone.utc).date())


def not_before_2027(today: datetime.date) -> None:
    if today < FIRST_PAID_DAY:
        raise Refused(f"no paid call is made before {FIRST_PAID_DAY}")


def lock(file) -> None:
    """Held until the file is closed or the process ends, however it ends."""
    try:
        if os.name == "nt":
            import msvcrt

            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        file.close()
        raise Refused("another run holds the ledger") from None


@dataclass(frozen=True)
class Check:
    """What a proposed attempt was measured against. Money is in dollars."""

    charged: Fraction
    maximum: Fraction
    reserve: Fraction  # for the measurement attempts still to come after the proposed one
    sent: int = 0  # bytes of the prompt text and the input block
    tripped: tuple = ()  # the attempts that tripped the ledger

    @property
    def why(self) -> str | None:
        """Why the attempt may not be made, or None."""
        if self.tripped:
            return f"the ledger has tripped at attempt {', '.join(map(str, self.tripped))} and is not cleared"
        if self.sent > INPUT_LIMIT:
            return f"the prompt and the input block have {self.sent} bytes, over the limit of {INPUT_LIMIT}"
        if self.charged + self.maximum + self.reserve > CAP:
            return (f"it does not fit under the cap: charged {float(self.charged)} + maximum {float(self.maximum)} + "
                    f"reserve {float(self.reserve)} is over {float(CAP)} dollars")
        return None

    @property
    def fits(self) -> bool:
        return self.why is None


class Purse:
    def __init__(self, path: Path, maximum, price_in, price_out, *, stand_in: bool,
                 scheduled: Mapping[str, int] = SCHEDULED, today=None):
        """`maximum` is the most one attempt can cost. Prices are per million tokens. `scheduled` can only be changed
        for a stand in, whose made up months are short. `today` gives the date, for the tests."""
        self.path, self.stand_in, self.scheduled = Path(path), bool(stand_in), dict(scheduled)
        self.maximum, self.price_in, self.price_out = dollars(maximum), dollars(price_in), dollars(price_out)
        self.today = today or first_date
        if not 0 < self.maximum <= HIGHEST_MAXIMUM:
            raise Refused("the maximum cost of one attempt has to be above 0 and at most 75 / 664 dollars")
        if min(self.price_in, self.price_out) < 0:
            raise Refused("a price is negative")
        if not self.stand_in and self.scheduled != SCHEDULED:
            raise Refused("the schedule is registered")
        where = self.path.resolve()
        if harness.REPO == where or harness.REPO in where.parents:
            raise Refused("the ledger stays outside the repository")
        if self.stand_in == (where == PAID.resolve()) or self.stand_in and PAID.resolve().parent in where.parents:
            raise Refused("a stand in has its own ledger, and a paid run has only the paid one")
        self.leave()
        self.calls_left, self.stopped, self.reported = 0, False, {}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.locked = open(self.path.with_suffix(".lock"), "a+b")
        lock(self.locked)
        try:
            self.add_up()
            self.file = open(self.path, "a", encoding="ascii", newline="\n")
            if self.empty:
                self.write(self.header())
        except BaseException:
            self.locked.close()
            raise

    # The ledger

    def header(self) -> dict:
        return {"ledger": "lane 4, stand in, simulated costs" if self.stand_in else "lane 4", "stand_in": self.stand_in,
                "maximum_per_attempt": str(self.maximum), "price_in_per_million": str(self.price_in),
                "price_out_per_million": str(self.price_out)}

    def write(self, line: Mapping) -> None:
        """Every line but the first has the date it was written on, the earlier of the date here and in UTC."""
        line = line if "ledger" in line or "date" in line else {**line, "date": str(self.today())}
        if line.get("run") in self.runs:
            self.runs[line["run"]]["day"] = line["date"]
        self.file.write(json.dumps(line, separators=(",", ":"), allow_nan=False) + "\n")
        self.file.flush()
        os.fsync(self.file.fileno())

    def add_up(self) -> None:
        """Everything known about earlier runs, from the ledger alone."""
        self.costs: dict[int, Fraction] = {}
        self.open_attempts: dict[int, int | None] = {}  # to the bytes that were sent, which older lines do not have
        self.states: dict[str, str] = {}  # every run by name: STARTED, BETWEEN, COMPLETE, RECOVERED, LOST or ONE_MARK
        self.runs: dict[str, dict] = {}  # every run by name: what is known of it beside its state
        self.latest: dict[tuple, str] = {}  # kind and number to the name of the last run that was started with them
        self.finished: dict[tuple, str] = {}  # kind and number of every run out of the reserve, to its name
        self.development_over, self.tripped, self.trip = False, [], {}
        self.selected: tuple | None = None  # prompt number and hash of the first measurement run that was started
        text = self.path.read_bytes().decode("ascii") if self.path.exists() else ""
        self.empty = not text
        if self.empty:
            return
        try:
            if not text.endswith("\n"):
                raise ValueError("its last line is not complete")
            first, *lines = [json.loads(line) for line in text.splitlines()]
            if first != self.header():
                raise ValueError("its first line has another maximum, other prices or another kind of run")
            for line in lines:
                event, name = line["event"], line.get("run")
                state, ticket, known = self.states.get(name), line.get("id"), self.runs.get(name, {})
                going_on = state == STARTED and not known["cut"]
                if known:
                    known["day"] = line.get("date", known["day"])
                if event == "trip_cleared" and self.tripped and line["attempts"] == self.tripped and (
                        line["tripped_on"] == self.trip["date"] <= line["entry"][:10]):
                    self.tripped, self.trip = [], {}
                elif event == "development_run_refused":
                    self.development_over = True
                elif event == "run_started" and not self.tripped:
                    if state:
                        raise ValueError(f"run {name} was started twice")
                    earlier = self.latest.get((line["kind"], line["number"]))
                    if self.registered(line["kind"]) and earlier and not (
                            self.states[earlier] == STARTED and self.runs[earlier]["allowed"]
                            and line["restarts"] == earlier):
                        raise ValueError(f"run {name} was started again without a permission")
                    why_not = self.after_the_first_measurement(line["kind"], line.get("about") or {})
                    if why_not:
                        raise ValueError(f"run {name}: {why_not}")
                    self.started(name, line)
                elif event in ("decisions_finished", "run_finished") and going_on:
                    self.finished[known["kind"], known["number"]] = name
                    self.states[name] = BETWEEN if event == "decisions_finished" else ONE_MARK
                elif event == "run_complete" and state == BETWEEN and not known["cut"] and all(
                        len(line[log]) == 64 for log in ("hourly_log_sha256", "advisor_log_sha256")):
                    self.states[name] = COMPLETE
                elif event == "run_interrupted" and state in (STARTED, BETWEEN) and not known["cut"] and line["cause"]:
                    known["cut"] = line
                elif event == "restart_allowed" and state == STARTED and known["cut"] and not known["allowed"] and (
                        known["cut"]["cause"] != BY_HAND and line["entry"]):
                    known["allowed"] = line["entry"]
                elif event == "recovery_started" and state == BETWEEN and known["cut"]:
                    known["recoveries"].append(line["recovery"])
                elif event in ("run_recovered", "recovery_failed") and state == BETWEEN and known["recoveries"] and (
                        line["recovery"] == known["recoveries"][-1]):
                    self.states[name] = RECOVERED if event == "run_recovered" else LOST
                elif event == "attempt" and going_on and not self.tripped and ticket == len(self.costs) + 1:
                    self.costs[ticket], self.open_attempts[ticket] = dollars(line["charged"]), line.get("bytes")
                    known["attempts"].append(ticket)
                    known["made"].append((line["day"], line["retry"]))
                elif event == "settled" and ticket in self.open_attempts:
                    self.costs[ticket] = dollars(line["charged"])
                    if self.trips(self.costs[ticket], line["tokens_in"], self.open_attempts.pop(ticket)):
                        self.tripped.append(ticket)
                        self.trip = {name: line.get(name) for name in ("date", "prereg_bytes", "prereg_sha256")}
                else:
                    raise ValueError(f"it has a line that does not belong there: {event}")
            if any(cost < 0 for cost in self.costs.values()):
                raise ValueError("it has a negative charge")
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise Refused(f"the ledger {self.path.name} cannot be read: {error}") from error

    def close(self) -> None:
        self.file.close()
        self.locked.close()

    @property
    def charged(self) -> Fraction:
        return sum(self.costs.values(), Fraction(0))

    @property
    def left(self) -> Fraction:
        """What is left under the cap."""
        return CAP - self.charged

    # The tripwire

    def trips(self, cost: Fraction, tokens_in: int | None, sent: int | None) -> list[str]:
        """What about a settled attempt trips the ledger."""
        return [why for why, true in (
            ("charged above the maximum", cost > self.maximum),
            ("more tokens in than bytes sent", None not in (tokens_in, sent) and tokens_in > sent)) if true]

    def clear(self, entry: str) -> list[int]:
        """Let attempts be made again after a trip. `entry` is the heading of the entry in PREREG.md that reviewed it.
        What is looked at in the entry, and what is not, is said in lane4_entries.py. Nothing but the separate command
        for it calls this."""
        if self.run is not None or not self.tripped:
            raise Refused("there is no trip to clear, or a run is going on")
        if not self.trip.get("date"):
            raise Refused("the ledger does not say when it tripped, so no entry can be told to be later")
        found = entries.for_a_trip(entry, self.trip, self.trip["date"], self.tripped)
        cleared = list(self.tripped)
        self.write({"event": "trip_cleared", "attempts": cleared, "tripped_on": self.trip["date"],
                    "entry": found.heading, "entry_sha256": found.sha256})
        self.tripped, self.trip = [], {}
        return cleared

    # The rules

    def attempts_to_come(self, retry_to_come: bool) -> int:
        """Measurement attempts after the one at hand, each scheduled call counted twice."""
        own = self.kind, self.number
        others = sum(ATTEMPTS_PER_CALL * self.scheduled[kind] for kind in MEASUREMENTS
                     for number in range(1, MEASUREMENT_RUNS + 1)
                     if (kind, number) not in self.finished and (kind, number) != own)
        if self.kind not in MEASUREMENTS or self.stopped:
            return others
        return others + ATTEMPTS_PER_CALL * self.calls_left + bool(retry_to_come)

    def reserve(self, retry_to_come: bool = False) -> Fraction:
        return self.attempts_to_come(retry_to_come) * self.maximum

    def not_yet(self) -> None:
        if not self.stand_in:
            not_before_2027(self.today())

    def registered(self, kind: str) -> bool:
        """Whether the rules about order, cut off runs and restarts hold for runs of this kind. See the top."""
        return kind in MEASUREMENTS or not self.stand_in

    def leave(self) -> None:
        """No run is going on."""
        self.run = self.kind = self.number = None

    def started(self, name: str, line: Mapping) -> None:
        """Take a run in that has just been started, or was once."""
        self.states[name], self.latest[line["kind"], line["number"]] = STARTED, name
        self.runs[name] = {
            "kind": line["kind"], "number": line["number"], "about": line.get("about") or {}, "day": line.get("date"),
            "since": {n: line.get(n) for n in ("prereg_bytes", "prereg_sha256")}, "attempts": [],
            "made": [],  # the day of every attempt, and whether it was a retry
            "cut": None, "allowed": None, "recoveries": []}
        if line["kind"] in MEASUREMENTS and self.selected is None:
            self.selected = selected(line.get("about") or {})

    def after_the_first_measurement(self, kind: str, about: Mapping) -> str | None:
        """Why the first measurement run that was started rules this run out, or None. See the top."""
        if kind not in MEASUREMENTS:
            if self.selected is not None and self.registered(kind):
                return CLOSED
            return None
        if self.selected is not None and selected(about) != self.selected:
            return (f"the first measurement run had prompt {self.selected[0]}, and every later one has the same number "
                    "and the same SHA-256 of its text")
        return None

    def settled(self, number: int) -> bool:
        """Whether a development run is complete or recovered."""
        return self.states.get(self.latest.get(("development", number))) in (COMPLETE, RECOVERED)

    def may_be_started_again(self, kind: str, number: int, about: Mapping) -> str | None:
        """The name of the run that this one starts again, or None if it is the first with its number."""
        earlier = self.latest.get((kind, number))
        if earlier is None or not self.registered(kind):
            return None
        known = self.runs[earlier]
        if not known["allowed"]:
            raise Refused(f"{kind} run {number} was cut off before its first mark. It is started again only after the "
                          "command that says which entry of PREREG.md gives the cause")
        may_differ = {"code_commit"} | ({"code_sha256"} if known["cut"]["cause"] == NOT_REACHED else set())
        differ = sorted(k for k in {*about, *known["about"]} - may_differ if about.get(k) != known["about"].get(k))
        if differ:
            raise Refused(f"a run is started again with the same configuration, and these differ: {', '.join(differ)}")
        return earlier

    def check_the_order(self, kind: str, number: int) -> None:
        if kind == "development":
            for n in range(1, number):
                if not self.settled(n):
                    state = self.states.get(self.latest.get((kind, n)), "not made")
                    raise Refused(f"development runs are made in the registered order, and run {n} is not complete or "
                                  f"recovered. Its state: {state}")
        elif not all(map(self.settled, range(1, FIRST_ROUND + 1))):
            raise Refused("there is no measurement run without a complete first round of development")

    def check_what_is_fixed(self, about: Mapping) -> None:
        """The model, its settings, the prompts and the limits are those of the first run that made an attempt."""
        first = next((run["about"] for run in self.runs.values() if run["attempts"]), None)
        differ = [name for name in FIXED if first is not None and about.get(name) != first.get(name)]
        if differ:
            raise Refused(f"fixed since the first paid attempt, and different now: {', '.join(differ)}")

    def begin(self, kind: str, number: int, name: str, about: Mapping | None = None) -> None:
        """Open a run, or refuse it. A development run that does not fit ends development for good. `about` is the
        run's configuration, which a run that is started again has to have too."""
        about = dict(about or {})
        self.not_yet()
        if self.run is not None:
            raise Refused("this purse has a run already")
        if kind not in SCHEDULED or type(number) is not int or number < 1:
            raise Refused("a run is number 1 or higher of development, january or february")
        if self.tripped:
            raise Refused(f"the ledger has tripped at attempt {', '.join(map(str, self.tripped))} and is not cleared")
        if name in self.states:
            raise Refused(f"the ledger has a run named {name} already")
        if kind in MEASUREMENTS or not self.stand_in:
            if number > (MEASUREMENT_RUNS if kind in MEASUREMENTS else DEVELOPMENT_RUNS):
                raise Refused(f"there is no {kind} run {number}")
            if (kind, number) in self.finished:
                state = self.states[self.finished[kind, number]]
                raise Refused(f"{kind} run {number} has been made, and is not started again. Its state: {state}")
        why_not = self.after_the_first_measurement(kind, about)
        if why_not:
            raise Refused(why_not)
        restarts = self.may_be_started_again(kind, number, about)
        if not self.stand_in:
            self.check_the_order(kind, number)
            self.check_what_is_fixed(about)
        if kind == "development":
            worst = ATTEMPTS_PER_CALL * self.scheduled[kind] * self.maximum
            if self.development_over:
                raise Refused("an earlier development run was refused, so no later one is made")
            if self.charged + worst + self.reserve() > CAP:
                self.development_over = True
                self.write({"event": "development_run_refused", "run": name, "number": number})
                raise Refused("the worst case of this development run does not fit with the reserve")
        self.run, self.kind, self.number, self.calls_left = name, kind, number, self.scheduled[kind]
        self.stopped = False
        line = {"event": "run_started", "run": name, "kind": kind, "number": number, "restarts": restarts,
                "about": about, **entries.as_it_is_now()}
        self.started(name, line)
        self.write(line)

    def next_call(self) -> None:
        if self.run is None or not self.calls_left:
            raise Refused("no scheduled call is left in this run")
        self.calls_left -= 1

    def propose(self, retry: bool, sent: int) -> Check:
        """The check that comes before every attempt. A refusal is for the rest of the run. `sent` is the bytes of the
        prompt text and the input block together."""
        check = Check(self.charged, self.maximum, self.reserve(retry_to_come=not retry), sent, tuple(self.tripped))
        self.stopped = self.stopped or not check.fits
        return check

    def attempt(self, day: int, retry: bool, sent: int) -> int:
        """Write an attempt down at its maximum cost, before it is made. Nothing is made without passing the check."""
        self.not_yet()
        if self.run is None or self.stopped or not self.propose(retry, sent).fits:
            raise Refused("this attempt would break the cap or the reserve, or is refused for another reason")
        ticket = len(self.costs) + 1
        self.write({"event": "attempt", "run": self.run, "id": ticket, "day": day, "retry": bool(retry),
                    "bytes": sent, "charged": str(self.maximum)})
        self.costs[ticket] = self.maximum
        self.open_attempts[ticket] = sent
        self.runs[self.run]["attempts"].append(ticket)
        self.runs[self.run]["made"].append((day, bool(retry)))
        return ticket

    def settle(self, ticket: int, usage) -> Fraction:
        """The real cost of an attempt from the usage its reply reports, or the maximum if it reports none. If it trips
        the ledger, that holds here before the line is written, and for every later reader once it is."""
        counts = tokens(usage)
        if ticket not in self.open_attempts:
            raise Refused(f"attempt {ticket} is not open")
        cost = self.maximum if counts is None else (counts[0] * self.price_in + counts[1] * self.price_out) / 1_000_000
        trips = self.trips(cost, counts and counts[0], self.open_attempts.pop(ticket))
        if trips:
            self.tripped.append(ticket)
            self.trip = {"date": str(self.today()), **entries.as_it_is_now()}
        self.write({"event": "settled", "run": self.run, "id": ticket, "tokens_in": counts and counts[0],
                    "tokens_out": counts and counts[1], "charged": str(cost),
                    **({"tripped": trips, **self.trip} if trips else {})})
        self.costs[ticket], self.reported[ticket] = cost, counts
        return cost

    def usage(self, ticket: int) -> tuple[int, int] | None:
        """The usage an attempt of this run was charged from. None if it was charged at the maximum."""
        return self.reported[ticket]

    def decisions_finished(self) -> None:
        """The first mark: the last scheduled decision is made. The run's attempts leave the reserve for good."""
        if self.run is None or self.calls_left or self.states[self.run] != STARTED:
            raise Refused("this run has no last scheduled decision to mark")
        self.write({"event": "decisions_finished", "run": self.run})
        self.finished[self.kind, self.number], self.states[self.run] = self.run, BETWEEN

    def complete(self, hourly_log_sha256: str, advisor_log_sha256: str, code_commit: str | None = None) -> None:
        """The second mark: both logs are closed, checked and hashed, and the code is still what it was."""
        if self.run is None or self.states[self.run] != BETWEEN:
            raise Refused("this run's decisions are not finished")
        self.write({"event": "run_complete", "run": self.run, "hourly_log_sha256": hourly_log_sha256,
                    "advisor_log_sha256": advisor_log_sha256, "code_commit": code_commit})
        self.states[self.run] = COMPLETE
        self.leave()

    # A run that is cut off

    def interrupted(self, cause: str, evidence: Mapping) -> None:
        """The run going on ends here, before its second mark. `evidence` says what is left of its logs."""
        if self.run is not None:
            self.cut_off(self.run, cause, evidence, entries.as_it_is_now())
            self.leave()

    def cut_off(self, name: str, cause: str, evidence: Mapping, since: Mapping) -> None:
        known = self.runs[name]
        line = {"event": "run_interrupted", "run": name, "cause": cause, "state": self.states[name],
                "attempts": list(known["attempts"]),
                "charged": str(sum((self.costs[n] for n in known["attempts"]), Fraction(0))), "evidence": dict(evidence),
                "last_known_day": known["day"] if cause == NOT_RECORDED else str(self.today()), **since}
        known["cut"] = line
        self.write(line)

    def dealt_with(self, name: str, state: str) -> dict:
        """What is known of a run that was cut off in this state, for the two commands."""
        if self.run is not None or name not in self.runs:
            raise Refused(f"the ledger has no run named {name}, or a run is going on")
        if self.runs[name]["kind"] == "february":
            raise Refused("February has a session of its own, and this command is not for it")
        if self.states[name] != state:
            raise Refused(f"this command is not for the run {name}. Its state: {self.states[name]}")
        return self.runs[name]

    def not_recorded(self, name: str, evidence: Mapping) -> None:
        """Write down a cut off run's interruption if it could not do so itself. What PREREG.md was is known only from
        the run's start."""
        if not self.runs[name]["cut"]:
            self.cut_off(name, NOT_RECORDED, evidence, self.runs[name]["since"])

    def allow_restart(self, name: str, heading: str, evidence: Mapping) -> str:
        """Let the same numbered run be started once more, after an interruption before its first mark. `heading` is
        that of the entry in PREREG.md that gives the cause. Returns the cause."""
        known = self.dealt_with(name, STARTED)
        if not self.registered(known["kind"]):
            raise Refused("a development run of the stand in needs no permission")
        if known["kind"] == "development" and self.selected is not None:
            raise Refused(CLOSED)
        if self.latest[known["kind"], known["number"]] != name or known["allowed"]:
            raise Refused("this interruption has its permission already")
        cut = known["cut"] or {"cause": NOT_RECORDED, "last_known_day": known["day"], **known["since"]}
        if cut["cause"] == BY_HAND:
            raise Refused("a run that was stopped by hand is not started again")
        found = entries.for_a_restart(heading, cut, cut["last_known_day"], name, cut["cause"] == NOT_REACHED)
        self.not_recorded(name, evidence)
        self.write({"event": "restart_allowed", "run": name, "cause": found.said[entries.CAUSE],
                    "entry": found.heading, "entry_sha256": found.sha256})
        known["allowed"] = found.heading
        return found.said[entries.CAUSE]

    def recovery_started(self, name: str, evidence: Mapping) -> str:
        """Open a recovery of a run that was cut off between its marks. Returns the name of what it writes."""
        known = self.dealt_with(name, BETWEEN)
        self.not_recorded(name, evidence)
        recovery = f"{name}.recovery_{len(known['recoveries']) + 1}"
        self.write({"event": "recovery_started", "run": name, "recovery": recovery})
        known["recoveries"].append(recovery)
        return recovery

    def recovery_ended(self, name: str, passed: bool, found: Mapping) -> None:
        """The run counts, or it is lost."""
        recovery = self.dealt_with(name, BETWEEN)["recoveries"][-1]
        self.write({"event": "run_recovered" if passed else "recovery_failed", "run": name, "recovery": recovery,
                    **found})
        self.states[name] = RECOVERED if passed else LOST
