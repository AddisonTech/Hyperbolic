"""Lane 4 (PREREG.md, "Lane 4, design"): lane 3 with an advisor that picks one of 27 registered settings a day.

    result = run(Advisor(StandIn(), PLACEHOLDER, purse, launcher), path)

Lane3 and the planner are used as they are. The advisor is asked at step 0 and at every step whose action lands in the
first hour of a new day, and its branch sets heat_price, stored_value and tomorrow_weight for that day. The other
settings stay lane 3's, and nothing here ever commands a home.

One hour goes through once, in this order:

  1. the input builder takes in what is shown
  2. Lane3.view() stores the hour and works out what lies ahead. It reads no setting
  3. at a decision step only: held_now() works out which homes are held, the advisor is asked, the settings are set
  4. Planner.decide() takes in the hour, once, and plans

The planner adds surprise holds in the first half of step 4 and works out margin holds in the second, so before step 4
its own fields are an hour old. held_now() is the planner's rule applied to the view that step 4 is about to be given.
It reads and changes nothing. What the planner then logs for the hour has to be the same counts, or the run stops.

A run is started by lane4_launcher.py, and stops at its next hour if the launcher is gone. It is marked complete in the
ledger only here, in run(), once the harness has written, closed and hashed the hourly log. However else it ends, the
ledger is told why, unless this process is ended without a word.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Mapping

import harness
import hindsight as hs
import numpy as np
from lane3 import FROZEN, Lane3
from lane4_advisor import Advisor
from lane4_input import BRANCHES, CHOSEN_BY_THE_ADVISOR, Held, InputBuilder
from mpc import BUFFER_C, ROOM_HOURS
from runner import Refused
from scorer import COMFORT_HIGH_C, COMFORT_LOW_C, HOURS

KEY = "HYPERBOLIC_ANTHROPIC_KEY"
CODE = ("harness.py", "hindsight.py", "lane3.py", "lane3_parameters.json", "lane4.py", "lane4_advisor.py",
        "lane4_caller.py", "lane4_entries.py", "lane4_input.py", "lane4_launcher.py", "lane4_pipes.py",
        "lane4_prompts.py", "lane4_recovery.py", "lane4_settings.py", "lane4_size.py", "lane4_spending.py",
        "lane4_stand_in.py", "lane5.py", "mpc.py", "runner.py", "scorer.py", "tools/fingerprint.py",
        "tools/run_hindsight.py", "tools/run_lane4.py")


def code_sha256() -> str:
    """Of every file a run is made with, whatever line ends git gave them here. The commit alone cannot say whether the
    code is the same, since an entry in PREREG.md changes the commit too."""
    return hashlib.sha256(b"".join((harness.HERE / f).read_bytes().replace(b"\r\n", b"\n") for f in CODE)).hexdigest()


def refuse_the_key(environment: Mapping[str, str] | None = None) -> None:
    """Stops if the key is in the run's environment. Only names are looked at. `KEY in os.environ` would read the
    value, so the names are listed instead."""
    if any(name.upper() == KEY for name in list(os.environ if environment is None else environment)):
        raise Refused(f"{KEY} is in this run's environment. Start the run without it")


def decision_days(steps: int) -> dict[int, int]:
    """Decision step to the day it decides: the first step of each day's own part of a run, as in the hindsight
    diagnostic."""
    return {hs.decision_steps(day)[0]: day for day in range(1, steps // HOURS + 1)}


def held_now(planner, view) -> Held:
    """The homes that are held once the hour in `view` has been judged, by the planner's own rules in observe() and
    plan() and with its constants, without changing anything in it."""
    s = planner.settings
    surprised = planner.surprised | (view.miss > s["surprise_c"])
    margin_high = np.maximum(s["margin_high"] * view.error_high, BUFFER_C)
    margin_low = np.maximum(s["margin_low"] * view.error_low, BUFFER_C)
    room = COMFORT_HIGH_C - COMFORT_LOW_C - margin_high[:, ROOM_HOURS - 1] - margin_low[:, ROOM_HOURS - 1]
    by_margins = room <= 0
    held = by_margins | surprised | ~view.usable | planner.batteries_only
    return Held(int(by_margins.sum()), int((surprised & ~by_margins).sum()), int((~held).sum()))


def differs_from_the_planner(held: Held, events: Mapping, homes: int) -> list[str]:
    """The planner's own counts for the hour that are not the ones the advisor was given. An hour in which the solver
    failed has none to compare."""
    own = {"homes_held_by_margins": held.by_margins, "homes_held_by_surprise": held.by_surprise,
           "homes_held_to_thermostat": homes - held.free}
    return [name for name, count in own.items() if events.get(name) is not None and events[name] != count]


class Lane4(Lane3):
    def __init__(self, advisor: Advisor, parameters: Mapping | None = None):
        refuse_the_key()
        super().__init__(parameters, **FROZEN)
        self.advisor, self.lane = advisor, advisor.lane
        self.settings = {**{k: v for k, v in self.settings.items() if k not in CHOSEN_BY_THE_ADVISOR},
                         **advisor.described()}

    def start(self, info) -> None:
        refuse_the_key()
        super().start(info)
        self.builder, self.days = InputBuilder(info), decision_days(info.steps)

    def act(self, shown) -> harness.Decision:
        self.advisor.launcher.check()
        self.builder.take(shown)
        view, held = self.view(shown), None
        if shown.step in self.days:
            held = held_now(self.planner, view)
            branch = self.advisor.decide(self.days[shown.step], shown.step, self.builder.block(held))
            self.choose(branch)
        decision = self.planner.decide(shown, view)
        wrong = differs_from_the_planner(held, decision.events, len(self.homes)) if held else []
        if wrong:
            raise RuntimeError(f"step {shown.step}: the advisor was given other counts than the planner's: {wrong}")
        return decision

    def choose(self, branch: int) -> None:
        """Use a branch from the next plan on. This is the only way anything of the advisor's reaches the planner."""
        if type(branch) is not int or not 1 <= branch <= len(BRANCHES):
            raise ValueError(f"there is no branch {branch!r}")
        settings = BRANCHES[branch - 1]
        if any(settings[k] != v for k, v in FROZEN.items() if k not in CHOSEN_BY_THE_ADVISOR):
            raise RuntimeError("a branch would change a setting that is not the advisor's")
        self.builder.chose(branch)
        hs.use(self, settings)

    def finish(self, shown) -> dict:
        """The last step: nothing is left to decide, and neither the builder nor the planner takes it in."""
        self.advisor.launcher.check()
        return self.advisor.finish()


def run(advisor: Advisor, path: Path, *, run_number: int = 1, official: bool = False,
        parameters: Mapping | None = None, start=None) -> dict:
    """One run through the unchanged harness, with the advisor's log beside the hourly log."""
    refuse_the_key()
    if official and advisor.caller.stand_in:
        raise Refused("a run with a stand in is never official")
    controller = Lane4(advisor, parameters)
    try:
        advisor.begin(path, code_sha256())
        result = harness.run(controller, path, run_number=run_number, official=official, start=start)
        advisor.complete(result["path"], result["sha256"])
        return result
    except BaseException as error:  # Ctrl+C too
        advisor.interrupted(error)
        raise
    finally:
        advisor.close()
