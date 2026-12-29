"""What lane 4 may spend (PREREG.md, "Lane 4, design", Spending), enforced before every attempt.

    purse = Purse(path, maximum, price_in, price_out, stand_in=True)
    purse.begin("development", 1, "name of the run")
    purse.next_call()                      a scheduled call is due
    purse.propose(retry=False).fits        may this attempt be made?
    ticket = purse.attempt(1, retry=False)
    purse.settle(ticket, {"tokens_in": 900, "tokens_out": 60})
    purse.finish()                         the run is complete
    purse.close()

Money is kept as exact fractions of a dollar, so the cap is compared without rounding.

**The ledger** is the only memory of what has been charged. It lies with the run logs, outside the repository, and is
read and added up again every time a purse is opened. An attempt is written down at the maximum cost of one attempt
BEFORE it is made, and its real cost follows once the usage is known. So an attempt that was cut off, by a timeout or
by a crash of the run, stays charged at the maximum. Only one purse can hold a ledger at a time. A ledger that cannot be
read in full is refused, and nobody guesses what was in it.

**The reserve** is counted in attempts: two for every scheduled call of every measurement run that is not finished,
whether it was started or not. In the run being made, only what is still to come counts: the calls left, and the retry
of the call at hand until that call has succeeded.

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
    """What a proposed attempt was measured against, in dollars."""

    charged: Fraction
    maximum: Fraction
    reserve: Fraction  # for the measurement attempts still to come after the proposed one

    @property
    def fits(self) -> bool:
        return self.charged + self.maximum + self.reserve <= CAP


class Purse:
    def __init__(self, path: Path, maximum, price_in, price_out, *, stand_in: bool,
                 scheduled: Mapping[str, int] = SCHEDULED, today=None):
        """`maximum` is the most one attempt can cost. Prices are per million tokens. `scheduled` can only be changed
        for a stand in, whose made up months are short. `today` gives the date, for the tests."""
        self.path, self.stand_in, self.scheduled = Path(path), bool(stand_in), dict(scheduled)
        self.maximum, self.price_in, self.price_out = dollars(maximum), dollars(price_in), dollars(price_out)
        self.today = today or (lambda: min(datetime.date.today(),
                                           datetime.datetime.now(datetime.timezone.utc).date()))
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
        self.open_attempts: set[int] = set()
        self.names, self.finished, self.development_over = set(), set(), False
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
                event, name = line["event"], line["run"]
                if event == "run_started":
                    if name in started:
                        raise ValueError(f"run {name} was started twice")
                    started[name] = line["kind"], line["number"]
                elif event == "development_run_refused":
                    self.development_over = True
                elif event == "run_finished":
                    self.finished.add(started[name])
                elif event == "attempt" and name in started and line["id"] == len(self.costs) + 1:
                    self.costs[line["id"]] = dollars(line["charged"])
                    self.open_attempts.add(line["id"])
                elif event == "settled" and line["id"] in self.open_attempts:
                    self.costs[line["id"]] = dollars(line["charged"])
                    self.open_attempts.remove(line["id"])
                else:
                    raise ValueError(f"it has a line that does not belong there: {event}")
            if any(cost < 0 for cost in self.costs.values()):
                raise ValueError("it has a negative charge")
            self.names = set(started)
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
        if not self.stand_in and self.today() < FIRST_PAID_DAY:
            raise Refused(f"no paid call is made before {FIRST_PAID_DAY}")

    def begin(self, kind: str, number: int, name: str) -> None:
        """Open a run, or refuse it. A development run that does not fit ends development for good."""
        self.not_yet()
        if self.run is not None:
            raise Refused("this purse has a run already")
        if kind not in SCHEDULED or type(number) is not int or number < 1:
            raise Refused("a run is number 1 or higher of development, january or february")
        if name in self.names:
            raise Refused(f"the ledger has a run named {name} already")
        if kind in MEASUREMENTS or not self.stand_in:
            if number > (MEASUREMENT_RUNS if kind in MEASUREMENTS else DEVELOPMENT_RUNS):
                raise Refused(f"there is no {kind} run {number}")
            if (kind, number) in self.finished:
                raise Refused(f"{kind} run {number} has been made")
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
        self.names.add(name)
        self.write({"event": "run_started", "run": name, "kind": kind, "number": number})

    def next_call(self) -> None:
        if self.run is None or not self.calls_left:
            raise Refused("no scheduled call is left in this run")
        self.calls_left -= 1

    def propose(self, retry: bool) -> Check:
        """The check that comes before every attempt. A refusal is for the rest of the run."""
        check = Check(self.charged, self.maximum, self.reserve(retry_to_come=not retry))
        self.stopped = self.stopped or not check.fits
        return check

    def attempt(self, day: int, retry: bool) -> int:
        """Write an attempt down at its maximum cost, before it is made. Nothing is made without passing the check."""
        self.not_yet()
        if self.run is None or self.stopped or not self.propose(retry).fits:
            raise Refused("this attempt would break the cap or the reserve")
        ticket = len(self.costs) + 1
        self.write({"event": "attempt", "run": self.run, "id": ticket, "day": day, "retry": bool(retry),
                    "charged": str(self.maximum)})
        self.costs[ticket] = self.maximum
        self.open_attempts.add(ticket)
        return ticket

    def settle(self, ticket: int, usage) -> Fraction:
        """The real cost of an attempt from the usage its reply reports, or the maximum if it reports none."""
        counts = tokens(usage)
        if ticket not in self.open_attempts:
            raise Refused(f"attempt {ticket} is not open")
        cost = self.maximum if counts is None else (counts[0] * self.price_in + counts[1] * self.price_out) / 1_000_000
        self.write({"event": "settled", "run": self.run, "id": ticket, "tokens_in": counts and counts[0],
                    "tokens_out": counts and counts[1], "charged": str(cost)})
        self.open_attempts.remove(ticket)
        self.costs[ticket], self.reported[ticket] = cost, counts
        return cost

    def usage(self, ticket: int) -> tuple[int, int] | None:
        """The usage an attempt of this run was charged from. None if it was charged at the maximum."""
        return self.reported[ticket]

    def finish(self) -> None:
        """The run went through to its end. Its attempts leave the reserve for good."""
        self.write({"event": "run_finished", "run": self.run})
        self.finished.add((self.kind, self.number))
        self.run = self.kind = self.number = None
