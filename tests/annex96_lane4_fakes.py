"""Made up hours, homes and callers for lane 4's tests. No simulator, no model and no network."""

from __future__ import annotations

import datetime
import os
import socket
import sys
import threading
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [p for p in (str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent))
                if p not in sys.path]

import harness  # noqa: E402
import lane3  # noqa: E402
import lane4_advisor as adv  # noqa: E402
import lane4_entries as entries  # noqa: E402
import lane4_launcher  # noqa: E402
import lane4_pipes  # noqa: E402
import lane4_prompts  # noqa: E402
import lane4_spending as sp  # noqa: E402
from annex96_hindsight_fakes import Thermostat  # noqa: E402
from test_annex96_lane3 import SIZE, observed  # noqa: E402

COSTS = {"maximum": "0.01", "price_in": 1, "price_out": 5}
THREE_DAYS = {**sp.SCHEDULED, "development": 3}
NAMES = ("resstock-amy2018-2021-release-1-112208", "resstock-amy2018-2021-release-1-4421")
CALLER = "lane4_caller.py"
FILES = ("lane4.py", "lane4_advisor.py", CALLER, "lane4_entries.py", "lane4_input.py", "lane4_launcher.py",
         "lane4_pipes.py", "lane4_prompts.py", "lane4_recovery.py", "lane4_settings.py", "lane4_size.py",
         "lane4_spending.py", "lane4_stand_in.py", "tools/run_lane4.py")
READ_WITH_GIT = entries.published  # patch_the_harness puts something else in its place
OPEN = []  # the launchers of the tests so far


def refuse_a_connection(*args, **kwargs):
    pytest.fail("something tried to reach a network address")  # not an Exception, so no caller can swallow it


def patch_the_harness(monkeypatch):
    monkeypatch.setattr(harness, "installed_packages", lambda: {})
    monkeypatch.setattr(harness, "code_state", lambda: ("0" * 40, True))
    monkeypatch.setattr(harness, "build_thermostat", Thermostat)
    monkeypatch.setattr(harness.runner, "start", lambda *a, **k: (_ for _ in ()).throw(AssertionError("simulator")))
    monkeypatch.setattr(sp, "PAID", Path("no such folder") / "paid" / "ledger.jsonl")
    monkeypatch.setattr(sp.os, "fsync", lambda number: None)
    monkeypatch.setattr(entries, "published", lambda: pytest.fail("a test looked at the real repository's origin/main"))
    monkeypatch.delenv("HYPERBOLIC_ANTHROPIC_KEY", raising=False)
    for name in ("connect", "connect_ex", "sendto"):
        monkeypatch.setattr(socket.socket, name, refuse_a_connection)
    for name in ("create_connection", "getaddrinfo", "gethostbyname"):
        monkeypatch.setattr(socket, name, refuse_a_connection)
    while OPEN:
        OPEN.pop().close()


def information(homes=NAMES, days=3):
    return harness.RunInfo(tuple(homes), days * 24, {h: {**SIZE, "battery_kwh": 10.0 + i} for i, h in enumerate(homes)})


def hours(homes=NAMES, days=3, change=None):
    """What a run of made up hours shows, step by step. `change` gets each step's number, observations and targets, and
    may change them."""
    out = []
    for step in range(days * 24 - 1):
        seen = {}
        for i, h in enumerate(homes):
            o = observed(indoor=21.0 + i + (step % 24) / 10, load=2.0 + step % 5, soc=0.5, outdoor=-5.0 + step % 24 / 4)
            for n, base in ((lane3.OUTDOOR, -100.0), (lane3.SUN, 1000.0)):
                for k, lead in enumerate(lane3.LEADS, 1):  # a forecast says for which hour it is and when it was made
                    o[f"{n}_predicted_{k}"] = base + step + lead + lead / 100
            seen[h] = o
        targets = harness.released_targets([10.0 * (t // 24 + 1) for t in range(days * 24)], step)
        if change:
            change(step, seen, targets)
        out.append(harness.Shown(step, seen, targets, {h: 0.0 for h in homes}))
    return out


TODAY = "2027-01-05"  # in the ledgers of the tests, whatever day it is


def purse(folder, **changes):
    return sp.Purse(Path(folder) / "ledger.jsonl", **{
        **COSTS, "stand_in": True, "scheduled": THREE_DAYS, "today": lambda: datetime.date.fromisoformat(TODAY), **changes})


def launcher(answers=(1,), usage=(1000, 100), command=None, environment=None):
    """The launcher's own code in a thread of the test's process, at the other end of two real pipes. The callers it
    starts are processes. By default they are the stand in."""
    replies_out, replies_in = os.pipe()
    requests_out, requests_in = os.pipe()
    callers = lane4_launcher.Callers(
        command or lane4_launcher.stand_in(answers, usage),
        lane4_launcher.callers_environment() if environment is None else environment,
        open(replies_in, "wb", buffering=0))
    threading.Thread(target=lane4_launcher.serve, args=(open(requests_out, "rb", buffering=0), callers),
                     daemon=True).start()
    own = lane4_pipes.Launcher(open(replies_out, "rb", buffering=0), open(requests_in, "wb", buffering=0))
    own.callers = callers
    OPEN.append(own)
    return own


def advisor(folder, answers=(1,), usage=(1000, 100), limit=adv.TIME_LIMIT, kind="development", number=1, command=None,
            **changes):
    return adv.Advisor(adv.StandIn(answers), adv.PLACEHOLDER, purse(folder, **changes),
                       launcher(answers, usage, command), kind=kind, number=number, limit=limit)


def already_charged(folder, amount, **changes):
    """A ledger with an earlier run that was cut off, whose one attempt is charged at this much."""
    own = purse(folder, **changes)
    own.begin("development", 1, "earlier")
    own.write({"event": "attempt", "run": "earlier", "id": 1, "day": 1, "retry": False, "charged": str(amount)})
    own.close()


def charge_by_hand(own, amount):
    """A charge that no attempt within the limits could bring about once a run has begun. The check at the start of a
    run and the tripwire come before it. The check before every attempt has to hold by itself as well."""
    own.costs[len(own.costs) + 1] = Fraction(amount)


def paid_purse(day=TODAY):
    """The paid ledger's own rules. Its place has to be in the test's folder already."""
    assert "annex96_runs" not in str(sp.PAID)
    return sp.Purse(sp.PAID, "0.01", 1, 5, stand_in=False, today=lambda: datetime.date.fromisoformat(day))


class Record:
    """A made up PREREG.md in the test's folder, which entries can be added to."""

    def __init__(self, monkeypatch, folder):
        self.path = Path(folder) / "PREREG.md"
        self.path.write_bytes(b"# A made up record\n")
        self.pushed = None  # what origin/main is recorded to have, or None: everything that is in the file by now
        monkeypatch.setattr(entries, "PREREG", self.path)
        monkeypatch.setattr(entries, "published",
                            lambda: self.path.read_bytes() if self.pushed is None else self.pushed)

    def add(self, heading, **said):
        """An entry with a line for everything that is said. Underscores in a name stand for spaces."""
        lines = [f"- **{name.replace('_', ' ')}:** {text}" for name, text in said.items() if text is not None]
        with open(self.path, "ab") as file:
            file.write("\n".join(["", f"### {heading}", "", *lines, ""]).encode("utf-8"))
        return heading

    def trip(self, heading="2027-01-05: The trip was reviewed", **changes):
        return self.add(heading, **{"Tripped_attempts": "1", "Finding": "made up", "Reason_to_go_on": "made up",
                                    **changes})

    def crash(self, run, heading="2027-01-05: A run was cut off", **changes):
        return self.add(heading, **{"Run_cut_off": f"`{run}`", "Cause": "loss of power", "What_happened": "made up",
                                    **changes})

    def fault(self, run, heading="2027-01-05: The model was not reached", **changes):
        return self.add(heading, **{"Run_cut_off": run, "Cause": "fault in the infrastructure", "Fault": "made up",
                                    "Corrected_by": "made up", **changes})


def write_prompts(monkeypatch):
    """Made up texts in place of the five prompts, which nobody has written."""
    monkeypatch.setattr(lane4_prompts, "SHARED", "A made up shared part. \u00e9\n")
    monkeypatch.setattr(lane4_prompts, "GUIDANCE", {n: f"Made up guidance {n}." for n in range(1, 6)})
