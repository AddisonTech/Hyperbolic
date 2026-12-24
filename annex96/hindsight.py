"""The January hindsight diagnostic (PREREG.md, 2026-12-24): how much room daily changes to lane 3's settings have.

It is not a lane, and nothing here can change lane 3. Each day every branch is lane 3 with one setting, run on a copy of
the same starting state. One is chosen once the day has been seen, and its state is where the next day starts. The
optimizer inside a branch is shown what lane 3 is shown and nothing else.

This file holds the branches, the choosing rule, the state that carries over and one day of one branch.
tools/run_hindsight.py runs the stages, the proofs and the fixed runs.

Days count from 1 and steps from 0. Day D's setting is used from step 24D-25, whose action lands in the day's first hour,
through step 24D-2. For day 1 that is steps 0 to 22. The state a day starts from is the simulator at step 24D-25 before
the controller has been shown that hour. So day D's surprise_c judges the last hour of day D-1.
"""

from __future__ import annotations

import copy
import hashlib
import itertools
import json
import math
import pickle
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

HERE = Path(__file__).resolve().parent
sys.path[:0] = [p for p in (str(HERE), str(HERE / "tools")) if p not in sys.path]

import harness  # noqa: E402
import numpy as np  # noqa: E402
import scorer  # noqa: E402
from fingerprint import BY_NAME, PLAIN, fingerprint, is_tensor, walk  # noqa: E402
from harness import BATTERY, HEATING, HOUR_COLUMNS, day_of  # noqa: E402
from lane3 import FROZEN, Lane3  # noqa: E402
from mpc import SETTINGS  # noqa: E402
from scorer import HOURS  # noqa: E402

LANE_3 = 11.439599024245714  # lane 3's deciding number on January, unrounded
PASS_BELOW = 10.867619073033428  # 5 percent below it. A stage that passes is under this
STAGES = {"A": (5.0,), "B": (5.0, 8.0, 3.0)}  # the values of surprise_c
VALUES = {"heat_price": (0.03, 0.01, 0.06), "stored_value": (0.0, 0.03, 0.08), "tomorrow_weight": (1.0, 0.5, 0.25)}
RANDOM_IDS = ("_Environment__uid", "'uid'")  # drawn anew in every process, on objects and in the thermostat's metadata
DECIDED = ("battery_action_requested", "battery_action_applied", "heating_action_requested", "heating_action_applied",
           "shown_thermostat_heating")  # a home's columns about the action sent in the hour. The others are measured
CHOSEN, LOST, OUT, ALL_OUT = "chosen", "lost_on_tracking", "out_under_the_comfort_rule", "every_branch_out"


# The branches and the rule that chooses between them

def branches(stage: str) -> list[dict]:
    """Every setting of a stage in the branch order. The first is lane 3's own."""
    return [{name: {**FROZEN, "surprise_c": surprise, **dict(zip(VALUES, values))}[name] for name in SETTINGS}
            for surprise in STAGES[stage] for values in itertools.product(*VALUES.values())]


def choose(records: Sequence[Mapping]) -> tuple[int, bool]:
    """The number of the branch chosen for a day, and whether every branch was out."""
    allowed = [r for r in records if not r["out"]]
    if allowed:
        return min(allowed, key=lambda r: (r["cv_rmse"], r["branch"]))["branch"], False
    return min(records, key=lambda r: (r["worst_extra_hours"], r["cv_rmse"], r["branch"]))["branch"], True


def fate_of_the_first(records: Sequence[Mapping], chosen: int, every_branch_out: bool) -> str:
    """What happened to lane 3's own setting on a day. Exactly one of four."""
    first = next(r for r in records if r["branch"] == 1)
    if chosen == 1:
        return CHOSEN
    return ALL_OUT if every_branch_out else OUT if first["out"] else LOST


def ties_without_tomorrow(settings: Sequence[Mapping], records: Sequence[Mapping]) -> bool:
    """Whether branches that differ only in tomorrow_weight tie exactly. They have to on the last day."""
    groups = {}
    for r in records:
        s = settings[r["branch"] - 1]
        groups.setdefault(tuple(s[n] for n in SETTINGS if n != "tomorrow_weight"), []).append(
            (r["cv_rmse"], r["extra_hours"]))
    return all(len(g) == len(VALUES["tomorrow_weight"]) and all(x == g[0] for x in g) for g in groups.values())


def outside_to_date(indoor_c: Mapping[str, Sequence[float]]) -> dict[str, list[int]]:
    """Each home's hours outside the band from hour 0 through the end of each day."""
    return {home: [scorer.comfort({home: values[:end]})["hours_outside"][home]
                   for end in range(HOURS, len(values) + 1, HOURS)] for home, values in indoor_c.items()}


def comfort_to_date(outside: Mapping[str, Sequence[int]], lane_1: Mapping[str, Sequence[int]], day: int) -> dict:
    """The scorer's comfort condition, on the hours up to the end of a day."""
    return scorer.comfort_condition({h: v[day - 1] for h, v in outside.items()},
                                    {h: v[day - 1] for h, v in lane_1.items()})


def passes(deciding_number: float, comfort_met: bool) -> bool:
    return deciding_number < PASS_BELOW and comfort_met


def lane_4_list(a_passes: bool, b_passes: bool) -> list[str]:
    """The rule written down before stage A was run. It decides this list and nothing else."""
    return [*VALUES, *(["surprise_c"] if b_passes and not a_passes else [])]


# What carries over

def fingerprint_without_ids(*roots) -> str:
    """tools/fingerprint.py's hash, less the random IDs, so that two processes can be compared. That file is left as
    it is, since lane 5's proofs were made with it."""
    digest = hashlib.sha256()
    for path, value, before in walk(*roots):
        if path[-1] in RANDOM_IDS and isinstance(value, PLAIN):
            continue
        digest.update(f"{path[-1]}|{type(value).__qualname__}|".encode())
        if before is not None:
            digest.update(f"again {before}".encode())
        elif isinstance(value, np.ndarray) or is_tensor(value):
            array = value if isinstance(value, np.ndarray) else value.detach().numpy()
            digest.update(f"{array.dtype}{array.shape}".encode())
            digest.update(repr(array.tolist()).encode() if array.dtype.hasobject else array.tobytes())
        elif isinstance(value, BY_NAME):
            digest.update(str(getattr(value, "__qualname__", None) or getattr(value, "__name__", value)).encode())
        elif isinstance(value, PLAIN):
            digest.update(repr(value).encode())
    return digest.hexdigest()


def places_without_ids(**roots) -> dict[str, str]:
    """What fingerprint_without_ids() hashes, by where it is, so that two states that differ can be compared place by
    place. The same random IDs are left out and nothing else."""
    out, met = {}, []  # met: where each thing that can be met again was first
    for path, value, before in walk(*roots.values()):
        if path[-1] in RANDOM_IDS and isinstance(value, PLAIN):
            continue
        place = list(roots)[path[0]] + "".join(
            f".{p}" if isinstance(p, str) and p.isidentifier() else f"[{p}]" for p in path[1:])
        by_value = isinstance(value, PLAIN) or isinstance(value, BY_NAME)
        if before is not None:
            out[place] = f"the same as {met[before]}"
            continue
        if not by_value:
            met.append(place)
        out[place] = (fingerprint(value) if by_value or isinstance(value, np.ndarray) or is_tensor(value)
                      else type(value).__qualname__)
    return out


@dataclass
class State:
    """Everything a day starts from. The thermostat holds a reference to the simulator, so they are copied as one."""

    env: Any
    thermostat: Any
    controller: Lane3
    raw: list  # what the simulator last returned, not yet shown to the controller

    def parts(self) -> tuple:
        return self.env, self.thermostat, self.controller, self.raw

    def copied(self) -> "State":
        """The networks' memory is given as plain numbers, which is all the simulator takes from it."""
        memory = [m for b in self.env.buildings for m in b.dynamics._hidden_state or ()]
        return State(*copy.deepcopy(self.parts(), {id(m): m.detach().clone() for m in memory}))

    def fingerprint(self) -> str:
        return fingerprint_without_ids(*self.parts())

    def places(self) -> dict[str, str]:
        return places_without_ids(simulator=self.env, thermostat=self.thermostat, controller=self.controller,
                                  shown=self.raw)


def begin(env, parameters: Mapping | None = None) -> State:
    """The state before step 0, set up as harness.run does. It is a copy already, so that a state that was copied and
    one that was carried are built alike and their fingerprints can be compared."""
    if "torch" in sys.modules:
        sys.modules["torch"].set_num_threads(1)
    thermostat = harness.build_thermostat(env)
    raw, _ = env.reset()
    thermostat.reset()
    if any(sorted(a) != sorted((BATTERY, HEATING)) for a in env.action_names):
        raise RuntimeError(f"unexpected actions: {env.action_names}")
    controller = Lane3(parameters, **FROZEN)
    controller.start(harness.RunInfo(tuple(b.name for b in env.buildings), len(target_of(env)),
                                     {b.name: harness.read_equipment(b) for b in env.buildings}))
    return State(env, thermostat, controller, raw).copied()


def target_of(env) -> list[float]:
    return [float(v) for v in env.buildings[0].district_load_target.district_load_target]


def home_columns(env) -> list[str]:
    return [*harness.HOME_COLUMNS, *("obs_" + n for n in sorted(set().union(*env.observation_names)))]


def use(controller: Lane3, settings: Mapping[str, float]) -> None:
    """Change the settings the optimizer reads from its next decision on. Nothing else in the controller changes."""
    if set(settings) != set(SETTINGS):
        raise ValueError(f"a branch needs exactly these settings: {', '.join(SETTINGS)}")
    controller.planner.settings = {k: float(settings[k]) for k in SETTINGS}


def decision_steps(day: int) -> range:
    """The steps at which a day's setting decides."""
    return range(max(HOURS * (day - 1) - 1, 0), HOURS * day - 1)


# One day of one branch

def play(state: State, settings: Mapping[str, float], day: int, lane_1: Mapping[str, Sequence[int]]) -> dict:
    """Runs a day on `state` itself and leaves it where the next day starts.

    The rows are made as harness.run makes them. That they are the same is proven on the official log of lane 3.
    """
    env, thermostat, controller = state.env, state.thermostat, state.controller
    use(controller, settings)
    buildings, action_names = env.buildings, env.action_names
    homes, target, columns = [b.name for b in buildings], target_of(env), home_columns(env)
    equipment, last = controller.planner.equipment, len(target) - 1
    lines, taken, load, statuses, cut = [], [], {}, {}, 0

    def write(value):
        lines.append(json.dumps(value, separators=(",", ":"), allow_nan=False) + "\n")

    def hour_so_far(now):
        if env.time_step != now:
            raise RuntimeError(f"the simulator is at step {env.time_step}, expected {now}")
        homes_now = {b.name: harness.home_state(b, now) for b in buildings}
        load[now] = math.fsum(homes_now[h]["net_floored_kwh"] for h in homes)
        row = {h: {**homes_now[h], "step": now, "day": day_of(now), "hour": now % HOURS + 1, "home": h} for h in homes}
        return row, {"step": now, "day": day_of(now), "hour": now % HOURS + 1, "floored_kwh": load[now],
                     "signed_kwh": math.fsum(homes_now[h]["net_kwh"] for h in homes), "target_kwh": target[now],
                     "target_days_shown": f"1-{day_of(min(now + 1, last))}"}

    def shown_now():
        return {h: {n: float(v) for n, v in zip(env.observation_names[i], state.raw[i])} for i, h in enumerate(homes)}

    def finished(row, hour):
        for h in homes:
            write([row[h].get(c) for c in columns])
        write([hour.get(c) for c in HOUR_COLUMNS])

    for now in decision_steps(day):
        row, hour = hour_so_far(now)
        seen = shown_now()
        heat = thermostat.predict(state.raw, deterministic=True)
        asked = {h: float(heat[i][action_names[i].index(HEATING)]) for i, h in enumerate(homes)}
        decision = controller.act(harness.Shown(now, {h: dict(o) for h, o in seen.items()},
                                                harness.released_targets(target, now), dict(asked)))
        battery = harness.checked(decision.battery, homes, "battery")
        heating = harness.checked(decision.heating, homes, "heating")
        actions = []
        for i, h in enumerate(homes):
            applied = {BATTERY: harness.envelope(battery[h], seen[h], equipment[h]),
                       HEATING: min(max(heating[h], 0.0), 1.0)}
            cut += applied[BATTERY] != battery[h]
            actions.append([applied[a] for a in action_names[i]])
            row[h].update({"battery_action_requested": battery[h], "battery_action_applied": applied[BATTERY],
                           "heating_action_requested": heating[h], "heating_action_applied": applied[HEATING],
                           "shown_thermostat_heating": asked[h], **{"obs_" + n: v for n, v in seen[h].items()}})
        finished(row, {**hour, **decision.events})
        status = decision.events["solve_status"]
        statuses[status] = statuses.get(status, 0) + 1
        taken.append(actions)
        state.raw = env.step(actions)[0]

    end = HOURS * day - 1
    row, hour = hour_so_far(end)
    hour_24 = None
    if day == 1:  # what the day's last action led to. The row itself is finished by day 2, with day 2's action
        seen = shown_now()
        full = {h: {**row[h], **{"obs_" + n: v for n, v in seen[h].items()}} for h in homes}
        hour_24 = [*({c: full[h].get(c) for c in columns if c not in DECIDED} for h in homes),
                   {c: v for c, v in hour.items() if c not in harness.EVENT_COLUMNS}]
    if end == last:  # nothing is left to decide. On other days the next day's setting finishes this row
        finished(row, hour)
    day_hours = range(end + 1 - HOURS, end + 1)
    comfort = scorer.comfort_condition(
        scorer.comfort({b.name: [float(v) for v in b.indoor_dry_bulb_temperature[:end + 1]]
                        for b in buildings})["hours_outside"], {h: v[day - 1] for h, v in lane_1.items()})
    extra = comfort["extra_hours"]
    planner, rows = controller.planner, "".join(lines)
    return {
        "record": {
            "day": day, "settings": dict(planner.settings), "cv_rmse": scorer.cv_rmse([load[t] for t in day_hours], [target[t] for t in day_hours]),
            "out": not comfort["met"], "worst_extra_hours": max(extra.values()),
            "worst_home": max(extra, key=extra.__getitem__), "extra_hours": extra,
            "homes_held_by_margins": int(planner.by_margins.sum()),
            "homes_held_by_surprise": int((planner.surprised & ~planner.by_margins).sum()),
            "solve_status": statuses, "battery_requests_cut": cut,
            "rows_sha256": hashlib.sha256(rows.encode("ascii")).hexdigest(), "end_fingerprint": state.fingerprint()},
        "rows": rows, "hour_24": hour_24, "actions": taken, "controller": pickle.dumps(controller)}


def follow(state: State, actions: Sequence, controller: bytes) -> None:
    """Bring a state through a day that was played elsewhere: the simulator and the thermostat by the day's recorded
    actions, and the controller as it was at the end of it."""
    for hour in actions:
        state.thermostat.predict(state.raw, deterministic=True)
        state.raw = state.env.step(hour)[0]
    state.controller = pickle.loads(controller)


# Whole months through the unchanged harness

class DailySettings(Lane3):
    """Lane 3 with a setting for each day, from start to finish and with nothing copied. It has to give the rows of the
    stage whose choices it is told."""

    lane = "diagnostic_daily_settings"

    def __init__(self, schedule: Sequence[Mapping[str, float]], numbers: Sequence[int], parameters=None):
        super().__init__(parameters, **schedule[0])
        self.schedule, self.settings = schedule, {"branch_by_day": list(numbers)}

    def act(self, shown):
        use(self, self.schedule[day_of(shown.step + 1) - 1])  # the day the action lands in
        return super().act(shown)


class FixedSetting(Lane3):
    """One setting for the whole month. For reference only: it is not lane 3 and can never become its setting."""

    lane = "diagnostic_fixed_setting"
