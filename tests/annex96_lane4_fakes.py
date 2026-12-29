"""Made up hours, homes and callers for lane 4's tests. No simulator, no model and no network."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [p for p in (str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent))
                if p not in sys.path]

import harness  # noqa: E402
import lane3  # noqa: E402
import lane4_advisor as adv  # noqa: E402
import lane4_spending as sp  # noqa: E402
from annex96_hindsight_fakes import Thermostat  # noqa: E402
from test_annex96_lane3 import SIZE, observed  # noqa: E402

COSTS = {"maximum": "0.01", "price_in": 1, "price_out": 5}
THREE_DAYS = {**sp.SCHEDULED, "development": 3}
NAMES = ("resstock-amy2018-2021-release-1-112208", "resstock-amy2018-2021-release-1-4421")
FILES = ("lane4.py", "lane4_advisor.py", "lane4_input.py", "lane4_spending.py", "lane4_stand_in.py",
         "tools/run_lane4.py")


def patch_the_harness(monkeypatch):
    monkeypatch.setattr(harness, "installed_packages", lambda: {})
    monkeypatch.setattr(harness, "code_state", lambda: ("0" * 40, True))
    monkeypatch.setattr(harness, "build_thermostat", Thermostat)
    monkeypatch.setattr(harness.runner, "start", lambda *a, **k: (_ for _ in ()).throw(AssertionError("simulator")))
    monkeypatch.setattr(sp, "PAID", Path("no such folder") / "paid" / "ledger.jsonl")
    monkeypatch.setattr(sp.os, "fsync", lambda number: None)
    monkeypatch.delenv("HYPERBOLIC_ANTHROPIC_KEY", raising=False)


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


def purse(folder, **changes):
    return sp.Purse(Path(folder) / "ledger.jsonl", **{**COSTS, "stand_in": True, "scheduled": THREE_DAYS, **changes})


def advisor(folder, answers=(1,), usage=(1000, 100), limit=adv.TIME_LIMIT, kind="development", number=1, **changes):
    return adv.Advisor(adv.StandIn(answers, usage), adv.PLACEHOLDER, purse(folder, **changes), kind=kind,
                       number=number, limit=limit)
