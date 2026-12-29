"""Lane 4's input block (PREREG.md, "Lane 4, design", Inputs): what the advisor is given at a decision step, as bytes.

    builder = InputBuilder(info)
    builder.take(shown)            # every step from 0 on, once
    block = builder.block(held)    # at a decision step
    builder.chose(branch)          # the branch that is used for the day

It is built from what the harness gives a controller and nothing else: the RunInfo, the Shown objects of this run up to
the decision step, and what this run itself did, which is the planner's held homes and the branches used. This file
opens no file and never sees the simulator, a log or another lane.

How the block is written. One JSON object in ASCII, with lines that end in LF, the last one included:

  - the fields in the order of CONTENTS, each starting on a line of its own
  - a table has its columns in the field before it, and each of its rows on a line of its own. So the history has one
    line for every completed day
  - no spaces outside text
  - numbers as Python writes them: a float is the shortest text that reads back as the same float, as in the hourly
    log. Nothing is rounded, and a number that is not finite is an error

The same inputs give the same bytes. The block's hash is the SHA-256 of exactly these bytes.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any, Mapping

from harness import day_of
from hindsight import branches
from lane3 import LEADS, OUTDOOR, SUN
from mpc import HORIZON
from scorer import COMFORT_HIGH_C, COMFORT_LOW_C, HOURS, cv_rmse

BRANCHES = tuple(branches("A"))  # branch n is BRANCHES[n - 1]
CHOSEN_BY_THE_ADVISOR = ("heat_price", "stored_value", "tomorrow_weight")
MEANINGS = {  # word for word from the table of tunable numbers in lane3_design.md, g
    "heat_price": "smallest gap worth moving heat for",
    "stored_value": "value of energy left at the horizon, as a gap",
    "tomorrow_weight": "weight of hours whose target is not released"}
SIZES = ("battery_kwh", "battery_kw", "heat_pump_kw", "solar_kw")
FORECAST_COLUMNS = ("hours_ahead", "outdoor_c", "direct_sun_w_per_m2")
HOME_COLUMNS = ("home", *SIZES, "battery_charge_fraction", "hours_below_20_c_so_far", "hours_above_24_c_so_far",
                "hours_below_20_c_last_completed_day", "hours_above_24_c_last_completed_day")
HISTORY_COLUMNS = (
    "outdoor_c_lowest", "outdoor_c_mean", "outdoor_c_highest", "target_kwh_per_hour", "homes_held_by_margins",
    "homes_held_by_surprise", "homes_free", "branch", "cv_rmse_percent", "home_hours_below_20_c",
    "home_hours_above_24_c", "homes_that_gained_hours_above_24_c")
CONTENTS = ("coming_day_target_kwh_per_hour", "forecast_columns", "forecasts", "homes_held_by_margins",
            "homes_held_by_surprise", "homes_free", "home_columns", "homes", "settings", "branch_columns", "branches",
            "history_columns", "history")
TABLES = ("forecasts", "homes", "branches", "history")


@dataclass(frozen=True)
class Held:
    """How many homes are held, counted as the planner's log columns count them. A home held by its margins and by a
    surprise counts under margins. A home whose model may not be used is not free, whatever else holds it."""

    by_margins: int
    by_surprise: int
    free: int


def digest(block: bytes) -> str:
    return hashlib.sha256(block).hexdigest()


def serialize(content: Mapping[str, Any]) -> bytes:
    """The one way a block is written. See the top of this file."""
    if tuple(content) != CONTENTS:
        raise ValueError("a block has exactly the registered contents, in their order")

    def text(value) -> str:
        return json.dumps(value, separators=(",", ":"), allow_nan=False)

    def field(name, value) -> str:
        if name in TABLES and value:
            return f"{text(name)}:[\n" + ",\n".join(text(row) for row in value) + "\n]"
        return f"{text(name)}:{text(value)}"

    return ("{\n" + ",\n".join(field(n, v) for n, v in content.items()) + "\n}\n").encode("ascii")


class InputBuilder:
    def __init__(self, info):
        self.names, self.steps = tuple(info.homes), info.steps
        self.sizes = [[float(info.equipment[h][s]) for s in SIZES] for h in self.names]
        days = info.steps // HOURS
        self.cold = [[0] * days for _ in self.names]  # home, then day: hours below 20 C
        self.hot = [[0] * days for _ in self.names]
        self.load, self.outdoor, self.charge = [], [], []
        self.targets: dict[int, float] = {}
        self.forecast: dict[int, tuple[int, float, float]] = {}  # hour to lead, outdoor, sun: the shortest lead issued
        self.decisions: list[list] = []  # one a day: the held homes and, once it is known, the branch
        self.now = -1

    def take(self, shown) -> None:
        """Take in one step. Each has to come once, in order."""
        if shown.step != self.now + 1:
            raise ValueError(f"the builder was given step {shown.step} after step {self.now}")
        self.now, day = shown.step, day_of(shown.step) - 1
        seen = [shown.observations[h] for h in self.names]
        for i, o in enumerate(seen):
            indoor = float(o["indoor_dry_bulb_temperature"])
            self.cold[i][day] += indoor < COMFORT_LOW_C
            self.hot[i][day] += indoor > COMFORT_HIGH_C
        self.load.append(math.fsum(max(float(o["net_electricity_consumption"]), 0.0) for o in seen))
        self.charge = [float(o["electrical_storage_soc"]) for o in seen]
        self.outdoor.append(float(seen[0][OUTDOOR]))  # the weather is the same in every home, and lane 3 reads it here
        self.targets = {int(d): float(v) for d, v in shown.targets.items()}
        for i, lead in enumerate(LEADS, 1):
            known = self.forecast.get(shown.step + lead)
            if known is None or lead < known[0]:
                self.forecast[shown.step + lead] = (lead, float(seen[0][f"{OUTDOOR}_predicted_{i}"]),
                                                    float(seen[0][f"{SUN}_predicted_{i}"]))

    def block(self, held: Held) -> bytes:
        """The input block for the day the next action lands in, from the steps taken so far."""
        coming = day_of(self.now + 1)
        if len(self.decisions) != coming - 1 or any(branch is None for _, branch in self.decisions):
            raise ValueError(f"day {coming} needs exactly one branch for every day before it")
        self.decisions.append([held, None])
        done, last = coming - 1, coming - 2  # completed days, and the index of the latest
        ahead = min(HORIZON, self.steps - 1 - self.now)
        return serialize({
            "coming_day_target_kwh_per_hour": self.targets[coming],
            "forecast_columns": FORECAST_COLUMNS,
            "forecasts": [[k, *self.forecast[self.now + k][1:]] for k in range(1, ahead + 1)
                          if self.now + k in self.forecast],
            "homes_held_by_margins": held.by_margins, "homes_held_by_surprise": held.by_surprise,
            "homes_free": held.free,
            "home_columns": HOME_COLUMNS,
            "homes": [[i + 1, *self.sizes[i], self.charge[i], sum(self.cold[i]), sum(self.hot[i]),
                       self.cold[i][last] if done else None, self.hot[i][last] if done else None]
                      for i in range(len(self.names))],
            "settings": MEANINGS,
            "branch_columns": ("branch", *CHOSEN_BY_THE_ADVISOR),
            "branches": [[n, *(b[s] for s in CHOSEN_BY_THE_ADVISOR)] for n, b in enumerate(BRANCHES, 1)],
            "history_columns": HISTORY_COLUMNS,
            "history": [self.line(d) for d in range(done)]})

    def chose(self, branch: int) -> None:
        """The branch that the day just decided is run with."""
        if not self.decisions or self.decisions[-1][1] is not None:
            raise ValueError("no day is waiting for its branch")
        self.decisions[-1][1] = branch

    def line(self, day: int) -> list:
        """One completed day, counted from 0, in the order of HISTORY_COLUMNS."""
        hours = slice(day * HOURS, (day + 1) * HOURS)
        outdoor, target = self.outdoor[hours], self.targets[day + 1]
        held, branch = self.decisions[day]
        return [min(outdoor), math.fsum(outdoor) / HOURS, max(outdoor), target, held.by_margins, held.by_surprise,
                held.free, branch, cv_rmse(self.load[hours], [target] * HOURS), sum(c[day] for c in self.cold),
                sum(h[day] for h in self.hot), [i for i, h in enumerate(self.hot, 1) if h[day]]]
