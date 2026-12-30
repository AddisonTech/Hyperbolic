"""What lane 4 may spend (PREREG.md, "Lane 4, design", Spending), enforced before every attempt.

    purse = Purse(path, maximum, price_in, price_out, stand_in=True)
    purse.begin("development", 1, "name of the run")
    purse.next_call()                      a scheduled call is due
    purse.propose(False, sent).fits        may this attempt be made? `sent` is the bytes of prompt and input block
    ticket = purse.attempt(1, False, sent)
    purse.settle(ticket, {"tokens_in": 900, "tokens_out": 60})
    purse.decisions_finished()             the last scheduled decision is made
    purse.complete(hourly, advisors)       the two logs are written, closed and hashed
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
their hashes. A run with only the first was interrupted in between. Like a complete one it is never started again, and
`states` tells the two apart. The first ledger of the stand in has one mark in their place, "run_finished", and still
reads.

**The tripwire.** An attempt that is charged above the maximum, or reports more tokens in than the bytes that were
sent, trips the ledger: no attempt is made in any run and no run begins, until clear() records which entry of
PREREG.md reviewed it. The trip is not a second record that a crash could keep from being written. The line that
settles the attempt is the record: it is written whole or the ledger cannot be read, and every reader works the trip
out of its numbers.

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
from lane4_settings import INPUT_LIMIT
from runner import Refused

CAP = Fraction(75)
HIGHEST_MAXIMUM = Fraction(75, 664)  # the most that the maximum cost of one attempt can be set to
SCHEDULED = {"development": 31, "january": 31, "february": 28}  # calls in a run of each kind
MEASUREMENTS, MEASUREMENT_RUNS = ("january", "february"), 3
DEVELOPMENT_RUNS = 10
ATTEMPTS_PER_CALL = 2
FIRST_PAID_DAY = datetime.date(2027, 1, 1)
PAID = harness.RUNS / "lane4" / "ledger.jsonl"
STAND_IN = harness.RUNS / "lane4_stand_in" / "ledger.jsonl"
STARTED, BETWEEN, COMPLETE = "started", "decisions finished, logs not complete", "complete"
ONE_MARK = "finished, under the one mark used before there were two"


def dollars(value) -> Fraction:
    """An exact amount. A float is refused, since 75 / 664 as a float is not 75 / 664."""
    if isinstance(value, bool) or not isinstance(value, (int, str, Decimal, Fraction)):
        raise TypeError("give an amount of money as a fraction, a decimal, a whole number or text")
    return Fraction(value)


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
        self.run = self.kind = self.number = None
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
        self.file.write(json.dumps(line, separators=(",", ":"), allow_nan=False) + "\n")
        self.file.flush()
        os.fsync(self.file.fileno())

    def add_up(self) -> None:
        """Everything known about earlier runs, from the ledger alone."""
        self.costs: dict[int, Fraction] = {}
        self.open_attempts: dict[int, int | None] = {}  # to the bytes that were sent, which older lines do not have
        self.states: dict[str, str] = {}  # every run by name: STARTED, BETWEEN, COMPLETE or ONE_MARK
        self.finished: dict[tuple, str] = {}  # kind and number of every run out of the reserve, to its name
        self.development_over, self.tripped = False, []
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
            started = {}
            for line in lines:
                event, name = line["event"], line.get("run")
                state, ticket = self.states.get(name), line.get("id")
                if event == "trip_cleared" and self.tripped and line["attempts"] == self.tripped and line["entry"]:
                    self.tripped = []
                elif event == "development_run_refused":
                    self.development_over = True
                elif event == "run_started" and not self.tripped:
                    if state:
                        raise ValueError(f"run {name} was started twice")
                    started[name], self.states[name] = (line["kind"], line["number"]), STARTED
                elif event in ("decisions_finished", "run_finished") and state == STARTED:
                    self.finished[started[name]] = name
                    self.states[name] = BETWEEN if event == "decisions_finished" else ONE_MARK
                elif event == "run_complete" and state == BETWEEN and all(
                        len(line[log]) == 64 for log in ("hourly_log_sha256", "advisor_log_sha256")):
                    self.states[name] = COMPLETE
                elif event == "attempt" and state == STARTED and not self.tripped and ticket == len(self.costs) + 1:
                    self.costs[ticket], self.open_attempts[ticket] = dollars(line["charged"]), line.get("bytes")
                elif event == "settled" and ticket in self.open_attempts:
                    self.costs[ticket] = dollars(line["charged"])
                    if self.trips(self.costs[ticket], line["tokens_in"], self.open_attempts.pop(ticket)):
                        self.tripped.append(ticket)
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
        Nothing but the separate command for it calls this."""
        if self.run is not None or not self.tripped:
            raise Refused("there is no trip to clear, or a run is going on")
        if not entry or entry not in headings():
            raise Refused("PREREG.md has no entry with this heading")
        cleared = list(self.tripped)
        self.write({"event": "trip_cleared", "attempts": cleared, "entry": entry})
        self.tripped = []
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

    def begin(self, kind: str, number: int, name: str) -> None:
        """Open a run, or refuse it. A development run that does not fit ends development for good."""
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
        self.states[name] = STARTED
        self.write({"event": "run_started", "run": name, "kind": kind, "number": number})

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
        self.write({"event": "settled", "run": self.run, "id": ticket, "tokens_in": counts and counts[0],
                    "tokens_out": counts and counts[1], "charged": str(cost), **({"tripped": trips} if trips else {})})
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

    def complete(self, hourly_log_sha256: str, advisor_log_sha256: str) -> None:
        """The second mark: both logs are written, closed and hashed."""
        if self.run is None or self.states[self.run] != BETWEEN:
            raise Refused("this run's decisions are not finished")
        self.write({"event": "run_complete", "run": self.run, "hourly_log_sha256": hourly_log_sha256,
                    "advisor_log_sha256": advisor_log_sha256})
        self.states[self.run] = COMPLETE
        self.run = self.kind = self.number = None


def headings() -> set[str]:
    """The headings of the dated entries in PREREG.md."""
    text = (Path(__file__).resolve().parent / "PREREG.md").read_text(encoding="utf-8")
    return {line[4:].strip() for line in text.splitlines() if line.startswith("### 20")}
