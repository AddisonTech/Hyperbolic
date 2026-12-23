"""The optimizer lanes 3 and 5 share (lane3_design.md): one plan for all homes each hour, and its first hour is sent.

    planner = Planner(settings, law)
    planner.start(info)
    decision = planner.decide(shown, view)

The planner knows nothing about where a View comes from. Lane 3 fills it from its fitted models and its forecasts.
Everything else is here and the same for both: the plan, the limits, the heating floor and the fallback.

Arrays are homes by hours ahead, with any number of plans in front. Hour 0 in an array is the hour the action lands
in. Energy is kWh in the hour. A plan is heating and ONE signed battery number per home and hour, and it is only ever
judged after roll() has rebuilt it hour by hour with the home models and every limit.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

import numpy as np
from scipy import sparse
from scipy.optimize import linprog

from harness import WARM_UP_STEPS, Decision, battery_limit, day_of, envelope, net_load
from scorer import COMFORT_HIGH_C, COMFORT_LOW_C, HOURS

SETTINGS = ("margin_high", "margin_low", "surprise_c", "heat_price", "stored_value", "tomorrow_weight")

# Fixed, not tuned. The same in both lanes.
HORIZON = 24
PASSES = 2
STEPS = (1.0, 0.5, 0.25)
BREAKS = np.array([0.0, 0.025, 0.05, 0.1, 0.2, 0.4, 1.0])  # the last piece goes on past 1
PIECES = BREAKS[1:] + BREAKS[:-1]  # slope of the straight line that meets the square at both ends
WIDTHS = np.append(np.diff(BREAKS)[:-1], np.inf)
EPSILON = 0.05
BUFFER_C = 0.1
COMFORT_PRICE = 0.5
THROUGHPUT_PRICE = 0.001
ROOM_HOURS = 6
SLOPE_STEP = 0.05
MAX_ITERATIONS = 20_000
SCALE = 1000.0  # only to keep the program's costs well above the solver's tolerance
SMALL = 1e-9
OUTSIDE = 1e-6  # C. Less than this past a limit is rounding

MIN_GAIN = 1e-12  # a candidate has to lower J by more than this. On a tie the plan stays
COUNTS = ("battery_steps_accepted", "heating_steps_accepted", "joint_steps_accepted", "passes_accepting_nothing",
          "rejected_for_comfort", "rejected_for_tracking", "rejected_for_prices", "rejected_no_change",
          "joint_steps_beaten")

OK, SOLVER, ERROR, NOT_FINITE = "ok", "fallback: solver", "fallback: error", "fallback: not finite"


class SolveFailed(Exception):
    """The hour cannot be planned. Its text is the solve_status."""


def heating_floor(heating, asked, indoor_c):
    """A home below 20 C never gets less heating than its thermostat asks for. Works on numbers and on arrays."""
    return np.where(np.less(indoor_c, COMFORT_LOW_C), np.maximum(heating, asked), heating)


def visiting_order(changes: np.ndarray) -> np.ndarray:
    """The order in which homes' heating is tried, from how much each one's best step changes J when tried alone. The
    largest gain first. Equal ones stay in the order in which the harness lists the homes."""
    return np.argsort(changes, kind="stable")


@dataclass(frozen=True)
class Law:
    """The thermostat's request from its temperature error (setpoint less indoor) and its running sum of errors."""

    kp: float
    ki: float
    dead_band: float
    sum_limit: float

    def advance(self, total, error):
        """The new sum and the request."""
        near = np.abs(error) <= self.dead_band
        total = np.where(near, 0.0, np.maximum(np.minimum(total + error, self.sum_limit), -self.sum_limit))
        return total, np.where(near, 0.0, np.minimum(np.maximum(self.kp * error + self.ki * total, 0.0), 1.0))


@dataclass(frozen=True)
class View:
    """Everything a lane tells the planner at one step. K hours ahead, H homes.

    temperature has start() giving a state, and step(state, k, heat delivered) giving the next state and temperatures.
    battery has step(state, kWh asked) giving the next state, the charge as a fraction, and the kWh that really moved,
    and at(charge) giving a state. Neither may change anything outside the state it returns.
    """

    other: np.ndarray  # H x K, kWh
    solar: np.ndarray  # H x K, kWh, positive
    setpoint: np.ndarray  # H x K, C
    target: np.ndarray  # K, kWh
    released: np.ndarray  # K, whether that hour's target has been released
    cop: np.ndarray  # H x K, heat per electricity
    warm_up_heat: np.ndarray  # H x K, kWh. Used only in the hours whose heating is not the controller's
    error_high: np.ndarray  # H x 24, C. How far above the prediction the temperature may come out
    error_low: np.ndarray  # H x 24, C
    miss: np.ndarray  # H, C. This hour's temperature less what the model expected of it
    usable: np.ndarray  # H, whether the home's model may be used to move heating
    temperature: Any
    battery: Any


@dataclass(frozen=True)
class Path:
    """What a plan turns into. Plans x homes x hours."""

    wanted: np.ndarray  # the battery energy the plan asked for. With heat, all it takes to rebuild the same path
    heat: np.ndarray
    battery: np.ndarray  # what moves, signed. Charging is positive
    charge: np.ndarray  # fraction, at the end of the hour
    indoor: np.ndarray
    request: np.ndarray  # the thermostat's request, 0 to 1
    net: np.ndarray
    load: np.ndarray  # plans x hours: the floored neighborhood load

    def pick(self, i: int) -> "Path":
        return Path(**{k: v[i:i + 1] for k, v in vars(self).items()})


class Planner:
    def __init__(self, settings: Mapping[str, float], law: Law, batteries_only: bool = False):
        """batteries_only: every home is held to its thermostat, whatever the margins and the error sizes are."""
        if set(settings) != set(SETTINGS):
            raise ValueError(f"the optimizer needs exactly these settings: {', '.join(SETTINGS)}")
        self.settings, self.law = {k: float(settings[k]) for k in SETTINGS}, law
        self.batteries_only = bool(batteries_only)

    def start(self, info) -> None:
        self.homes, self.steps, self.equipment = info.homes, info.steps, info.equipment

        def size(name):
            return np.array([info.equipment[h][name] for h in info.homes], float)

        self.kw, self.capacity = size("heat_pump_kw"), size("battery_kwh")
        self.power = np.array([battery_limit(info.equipment[h]) for h in info.homes]) * self.capacity
        self.lowest = 1 - size("battery_depth_of_discharge")
        self.total = np.zeros(len(info.homes))
        self.surprised = np.zeros(len(info.homes), bool)
        self.today: list[float] = []
        self.previous: tuple[np.ndarray, np.ndarray] | None = None

    # The hour

    def decide(self, shown, view: View) -> Decision:
        began = time.perf_counter()
        self.observe(shown, view)
        try:
            battery, heating, events = self.plan(shown, view)
        except SolveFailed as failure:
            self.previous = None
            battery, heating = {h: 0.0 for h in self.homes}, dict(shown.thermostat)
            events = {"solve_status": str(failure)}
        return Decision(battery, heating, events, time.perf_counter() - began)

    def observe(self, shown, view: View) -> None:
        """Take in this hour: the thermostat's sum, the day's gaps so far, and any surprise."""
        seen = [shown.observations[h] for h in self.homes]
        self.indoor = np.array([o["indoor_dry_bulb_temperature"] for o in seen])
        self.charge = np.array([o["electrical_storage_soc"] for o in seen])
        self.spare = np.array([net_load(o) for o in seen])  # the most the harness lets each battery discharge
        self.asked = np.array([shown.thermostat[h] for h in self.homes])
        setpoint = np.array([o["indoor_dry_bulb_temperature_heating_set_point"] for o in seen])
        self.total, _ = self.law.advance(self.total, setpoint - self.indoor)
        self.now = shown.step
        if shown.step % HOURS == 0:
            self.today = []
        target = shown.targets[day_of(shown.step)]
        if not target > 0:
            raise ValueError(f"the target of day {day_of(shown.step)} is not positive")
        self.today.append((sum(max(o["net_electricity_consumption"], 0.0) for o in seen) - target) / target)
        self.surprised |= view.miss > self.settings["surprise_c"]

    def plan(self, shown, view: View) -> tuple[dict, dict, dict]:
        s, hours = self.settings, len(view.target)
        if not (view.target > 0).all():
            raise ValueError("a target ahead is not positive")
        self.landing = np.arange(shown.step + 1, shown.step + 1 + hours)
        self.free_hour = self.landing > WARM_UP_STEPS
        self.day = self.landing // HOURS
        self.weight = np.where(view.released, 1.0, s["tomorrow_weight"])
        margin_high = np.maximum(s["margin_high"] * view.error_high, BUFFER_C)
        margin_low = np.maximum(s["margin_low"] * view.error_low, BUFFER_C)
        room = COMFORT_HIGH_C - COMFORT_LOW_C - margin_high[:, ROOM_HOURS - 1] - margin_low[:, ROOM_HOURS - 1]
        self.by_margins = room <= 0
        self.held = self.by_margins | self.surprised | ~view.usable | self.batteries_only

        idle = np.zeros((1, len(self.homes), hours))
        reference = self.roll(view, idle, idle, follow=True)  # the thermostat path, batteries idle
        self.reference_heat, self.reference_indoor = reference.heat[0], reference.indoor[0]
        self.low = np.minimum(COMFORT_LOW_C + margin_low[:, :hours], self.reference_indoor)
        self.high = np.maximum(COMFORT_HIGH_C - margin_high[:, :hours], self.reference_indoor)
        slope = self.day_slopes(view, reference.load[0])
        self.price = slope * 2 / (HOURS * view.target)  # what closing 1 kWh is worth per unit of relative gap

        current, best = reference, self.value(view, reference)[0]
        if self.previous is not None:
            heat, battery = self.previous
            moved_on = self.roll(view, np.append(heat[:, 1:], self.reference_heat[:, -1:], 1)[None, :, :hours],
                                 np.append(battery[:, 1:], idle[0, :, :1], 1)[None, :, :hours])
            worth = self.value(view, moved_on)[0]
            if worth < best:
                current, best = moved_on, worth
        self.iterations, self.counts = 0, dict.fromkeys(COUNTS, 0)
        battery_lines = self.battery_lines(view)
        for _ in range(PASSES):
            heat, battery = self.improve(view, current, battery_lines)
            current, best = self.accept(view, current, best, heat, battery)
        if not all(np.isfinite(v).all() for v in vars(current).values()):
            raise SolveFailed(NOT_FINITE)
        self.previous = current.heat[0], current.battery[0]
        return self.send(shown, current)

    def send(self, shown, path: Path) -> tuple[dict, dict, dict]:
        heating = np.clip(path.heat[0, :, 0] / np.where(self.kw > 0, self.kw, 1), 0, 1)
        heating = heating_floor(heating, self.asked, self.indoor)
        moved = path.battery[0, :, 0] / np.where(self.capacity > 0, self.capacity, 1)
        thermostat = self.held if self.free_hour[0] else np.ones(len(self.homes), bool)
        indoor, limits = path.indoor[0], (self.low - path.indoor[0], path.indoor[0] - self.high)
        past = np.maximum(np.maximum(*limits), 0)
        past = np.where(past > OUTSIDE, past, 0)

        def outside(t):
            return (t < COMFORT_LOW_C) | (t > COMFORT_HIGH_C)

        events = {"solve_status": OK, "plan_past_limits_home_hours": int((past > 0).sum()),
                  "plan_past_limits_degree_hours": float(past.sum()),
                  "plan_added_home_hours_outside_band": int((outside(indoor) & ~outside(self.reference_indoor)).sum()),
                  "homes_held_to_thermostat": int(self.held.sum()), "simplex_iterations": self.iterations,
                  **self.counts, "homes_held_by_margins": int(self.by_margins.sum()),
                  "homes_held_by_surprise": int((self.surprised & ~self.by_margins).sum())}
        return ({h: envelope(float(moved[i]), shown.observations[h], self.equipment[h])
                 for i, h in enumerate(self.homes)},
                {h: shown.thermostat[h] if thermostat[i] else float(heating[i]) for i, h in enumerate(self.homes)},
                events)

    # Which part of a program's answer becomes the plan

    def accept(self, view: View, plan: Path, worth: float, heat: np.ndarray,
               battery: np.ndarray) -> tuple[Path, float]:
        """Move the plan toward the program's heating and batteries, by the steps that lower J: batteries on their own,
        then heating one home at a time, then both together from where the pass began."""
        steps = np.array(STEPS)[:, None, None]
        first, first_worth, before = plan, worth, sum(self.counts[k] for k in COUNTS[:3])

        tries = self.roll(view, np.repeat(plan.heat, len(STEPS), 0), plan.battery + steps * (battery - plan.battery))
        plan, worth = self.better(view, plan, worth, tries, "battery_steps_accepted")

        free = np.flatnonzero(~self.held)
        if free.size:
            tries = self.roll(view, plan.heat + steps * (heat - plan.heat), np.repeat(plan.wanted, len(STEPS), 0))
            alone = np.array([self.value(view, self.exchange(plan, tries, h)).min() - worth for h in free])
            for h in free[visiting_order(alone)]:
                plan, worth = self.better(view, plan, worth, self.exchange(plan, tries, h), "heating_steps_accepted")

        tries = self.roll(view, first.heat + steps * (heat - first.heat),
                          first.battery + steps * (battery - first.battery))
        plan, worth = self.better(view, plan, worth, tries, "joint_steps_accepted", first_worth)
        self.counts["passes_accepting_nothing"] += sum(self.counts[k] for k in COUNTS[:3]) == before
        return plan, worth

    @staticmethod
    def exchange(plan: Path, tries: Path, home: int) -> Path:
        """The plan with one home taken from each of `tries`. The rebuild treats every home separately and only the
        load adds them up, so this is what rebuilding the mixed plan gives."""
        parts = {k: np.repeat(v, tries.load.shape[0], 0) for k, v in vars(plan).items() if k != "load"}
        for k, v in parts.items():
            v[:, home] = getattr(tries, k)[:, home]
        return Path(**parts, load=np.maximum(parts["net"], 0).sum(1))

    def better(self, view: View, plan: Path, worth: float, tries: Path, kind: str,
               first_worth: float = -np.inf) -> tuple[Path, float]:
        """The best of `tries` if its J is lower than the plan's, and otherwise the plan. Counts what happened."""
        worths = self.value(view, tries)
        if not np.isfinite(worths).all():
            raise SolveFailed(NOT_FINITE)
        i = int(np.argmin(worths))  # the first, so the longest step, on a tie
        if worths[i] < worth - MIN_GAIN:
            self.counts[kind] += 1
            return tries.pick(i), worths[i]
        if worths[i] < first_worth - MIN_GAIN:
            self.counts["joint_steps_beaten"] += 1
        else:
            self.counts[self.reason(view, plan, tries.pick(i))] += 1
        return plan, worth

    def reason(self, view: View, plan: Path, refused: Path) -> str:
        """The part of J that got worse by the most."""
        old, new = self.terms(view, plan), self.terms(view, refused)
        tracking, moved, used, stored, comfort = (float(b[0] - a[0]) for a, b in zip(old, new))
        worse = {"rejected_for_comfort": comfort, "rejected_for_tracking": tracking,
                 "rejected_for_prices": moved + used - stored}
        most = max(worse, key=worse.__getitem__)
        return most if worse[most] > MIN_GAIN else "rejected_no_change"

    # Turning a plan into what would happen

    def roll(self, view: View, heat: np.ndarray, battery: np.ndarray, follow: bool = False) -> Path:
        """Rebuild plans hour by hour: limits, floor, thermostat, temperatures, battery charge and electricity.

        Homes held to the thermostat follow it whatever the plan says, and with `follow` every home does.
        """
        plans, homes, hours = heat.shape
        out = {k: np.empty((plans, homes, hours)) for k in ("heat", "battery", "charge", "indoor", "request")}
        thermal, store = view.temperature.start(), view.battery.at(np.broadcast_to(self.charge, (plans, homes)))
        indoor, total = np.broadcast_to(self.indoor, (plans, homes)), np.broadcast_to(self.total, (plans, homes))
        request, spare = np.broadcast_to(self.asked, (plans, homes)), np.broadcast_to(self.spare, (plans, homes))
        for k in range(hours):
            if k:
                total, request = self.law.advance(total, view.setpoint[:, k - 1] - indoor)
            asked = request * self.kw
            if not self.free_hour[k]:
                used = np.broadcast_to(view.warm_up_heat[:, k], (plans, homes))
            elif follow:
                used = asked
            else:
                used = heating_floor(np.clip(heat[:, :, k], 0, self.kw), asked, indoor)
                used = np.where(self.held, asked, used)
            thermal, indoor = view.temperature.step(thermal, k, used * view.cop[:, k])
            need = np.maximum(view.other[:, k] + used - view.solar[:, k], 0)
            wanted = np.clip(battery[:, :, k], -np.minimum(np.minimum(self.power, spare), need), self.power)
            store, charge, moved = view.battery.step(store, wanted)
            spare = need
            for name, value in (("heat", used), ("battery", moved), ("charge", charge), ("indoor", indoor),
                                ("request", request)):
                out[name][:, :, k] = value
        net = view.other + out["heat"] + out["battery"] - view.solar
        return Path(np.broadcast_to(battery, (plans, homes, hours)), **out, net=net, load=np.maximum(net, 0).sum(1))

    # The objective

    def counted_days(self, view: View, load: np.ndarray):
        """For each day in the horizon: which hours ahead are in it, its weight, its counted hours and the mean of the
        squared gaps over them. Hours past in this run count as observed, and hours past the horizon do not count."""
        gap = (load - view.target) / view.target
        for day in np.unique(self.day):
            inside = self.day == day
            past = self.today if self.now // HOURS == day else []
            count = len(past) + int(inside.sum())
            yield (inside, self.weight[inside][0], count,
                   (sum(x * x for x in past) + (gap[..., inside] ** 2).sum(-1)) / count)

    def day_slopes(self, view: View, load: np.ndarray) -> np.ndarray:
        """g of each hour's day, at one plan's load."""
        out = np.empty(len(view.target))
        for inside, _, _, mean in self.counted_days(view, load):
            out[inside] = 0.5 / np.sqrt(mean + EPSILON ** 2)
        return out

    def value(self, view: View, path: Path) -> np.ndarray:
        """J of each rebuilt plan. Everything in it comes from the path, nothing from a linear program."""
        tracking, moved, used, stored, comfort = self.terms(view, path)
        return tracking + moved + used - stored + comfort

    def terms(self, view: View, path: Path) -> tuple[np.ndarray, ...]:
        """The parts of J: tracking, the price of moved heat and of throughput, stored energy (taken off), comfort."""
        tracking = sum(w * count / HOURS * np.sqrt(mean + EPSILON ** 2)
                       for _, w, count, mean in self.counted_days(view, path.load))
        past = np.maximum(np.maximum(self.low - path.indoor, path.indoor - self.high), 0)
        past = np.where(past > OUTSIDE, past, 0)
        moved = np.abs(path.heat - self.reference_heat).sum(1) @ (self.price * self.settings["heat_price"])
        used = np.abs(path.battery).sum(1) @ (self.price * THROUGHPUT_PRICE)
        stored = (path.charge[:, :, -1] @ self.capacity) * self.price[-1] * self.settings["stored_value"]
        return tracking, moved, used, stored, COMFORT_PRICE * past.sum((1, 2))

    # The linear programs

    def temperature_slopes(self, view: View, heat: np.ndarray) -> np.ndarray:
        """H x K x K: how much 1 kWh of electricity for heating in hour j moves the temperature in hour k. C."""
        homes, hours = heat.shape
        change = np.where(heat <= (1 - SLOPE_STEP) * self.kw[:, None], 1.0, -1.0) * SLOPE_STEP * self.kw[:, None]
        plans = np.repeat(heat[None], hours + 1, 0)
        for j in range(hours):
            plans[j + 1, :, j] += change[:, j]
        state, indoor = view.temperature.start(), np.empty((hours + 1, homes, hours))
        for k in range(hours):
            state, indoor[:, :, k] = view.temperature.step(state, k, plans[:, :, k] * view.cop[:, k])
        safe = np.where(change == 0, 1, change)  # no change where there is no heat pump, and so no slope
        return np.tril((indoor[1:] - indoor[0]).transpose(1, 2, 0) / safe[:, None, :])

    def battery_lines(self, view: View) -> dict[str, np.ndarray]:
        """What the program needs of each battery, by asking the battery model: standby, and power at a charge."""
        homes = len(self.homes)

        def most(charge):  # discharging is limited by the same curve as charging, and a full battery has no room
            return -view.battery.step(view.battery.at(np.full((1, homes), charge)), -self.power[None])[2][0]

        _, kept, _ = view.battery.step(view.battery.at(np.full((1, homes), 0.5)), np.zeros((1, homes)))
        return {"kept": kept[0] / 0.5, "middle": most(0.5), "upper": most(0.8), "full": most(1.0)}

    def battery_slopes(self, view: View, battery: np.ndarray, kept: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """H x K: kWh stored per kWh charged, and kWh taken from the store per kWh discharged, at the planned power."""
        power = np.abs(battery)
        power = np.where(power > 0.05 * self.power[:, None], power, 0.5 * self.power[:, None]).T  # hours x homes
        out = []
        for sign in (1, -1):
            _, charge, moved = view.battery.step(view.battery.at(np.full(power.shape, 0.5)), sign * power)
            stored = (charge - 0.5 * kept) * self.capacity
            out.append(np.where(moved != 0, stored / np.where(moved != 0, moved, 1), 1).T)
        return out[0], out[1]

    def improve(self, view: View, current: Path, lines: Mapping[str, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
        """Two linear programs around the current plan. Returns heating and the signed battery energy, H x K."""
        program = Program(self, view, current, lines)
        mixed = program.mixed
        first = self.solve(program, drawing=~mixed & program.can_draw, loose=mixed)
        second = self.solve(program, drawing=(program.net(first) >= 0) & program.can_draw,
                            loose=np.zeros_like(mixed))
        charge, discharge, up, down = (second[i * program.n:(i + 1) * program.n].reshape(program.shape)
                                       for i in range(4))
        return self.reference_heat + up - down, charge - discharge

    def solve(self, program: "Program", drawing: np.ndarray, loose: np.ndarray) -> np.ndarray:
        arguments = program.build(drawing, loose)
        try:
            answer = linprog(**arguments, method="highs-ds", options={"maxiter": MAX_ITERATIONS, "presolve": True})
        except (ValueError, ArithmeticError, np.linalg.LinAlgError) as error:
            raise SolveFailed(ERROR) from error
        if answer.status != 0 or answer.x is None:
            raise SolveFailed(SOLVER)
        if not np.isfinite(answer.x).all():
            raise SolveFailed(NOT_FINITE)
        self.iterations += int(answer.nit)
        return answer.x


class Rows:
    """Rows of a sparse matrix, added a block at a time."""

    def __init__(self):
        self.row, self.column, self.value, self.right, self.count = [], [], [], [], 0

    def add(self, right: np.ndarray, *terms: tuple[np.ndarray, Any]) -> None:
        """One row for each entry of `right`. A term is a column for each row (or rows x any) and its number."""
        right = np.asarray(right, float).ravel()
        rows = np.arange(self.count, self.count + right.size)
        for columns, values in terms:
            columns = np.asarray(columns).reshape(right.size, -1)
            self.row.append(np.repeat(rows, columns.shape[1]))
            self.column.append(columns.ravel())
            self.value.append(np.broadcast_to(np.asarray(values, float).reshape(-1, columns.shape[1])
                                              if np.ndim(values) else values, columns.shape).ravel())
        self.right.append(right)
        self.count += right.size

    def matrix(self, columns: int):
        return sparse.csr_matrix((np.concatenate(self.value), (np.concatenate(self.row), np.concatenate(self.column))),
                                 (self.count, columns)), np.concatenate(self.right)


class Program:
    """The linear program around one plan. Heating is the thermostat path's plus `up` less `down`.

    Per home and hour: charge, discharge, up, down, stored energy, floored load, C below and C above the limits. Per
    hour: the relative gap above and below the target, cut into the pieces of BREAKS.
    """

    def __init__(self, planner: Planner, view: View, current: Path, lines: Mapping[str, np.ndarray]):
        p = self.planner = planner
        self.view, self.lines = view, lines
        self.shape = homes, hours = view.other.shape
        self.n = homes * hours
        self.columns = 8 * self.n + 2 * hours * len(PIECES)
        self.id = np.arange(self.n).reshape(self.shape)
        heat, indoor, request = current.heat[0], current.indoor[0], current.request[0]
        self.base = view.other + p.reference_heat - view.solar  # net load on the thermostat path, without the battery

        moves = ~p.held[:, None] & p.free_hour[None]
        kw = np.broadcast_to(p.kw[:, None], self.shape)
        before = np.column_stack([p.indoor, indoor[:, :-1]])
        least = np.where(before < COMFORT_LOW_C, request * kw, 0.0) - p.reference_heat
        self.up_low = np.where(moves, np.maximum(least, 0), 0)
        self.up_high = np.where(moves, np.maximum(kw - p.reference_heat, self.up_low), 0)
        self.down_high = np.where(moves, np.maximum(-np.maximum(least, -p.reference_heat), 0), 0)
        self.movable = ~p.held & p.free_hour.any()

        need = view.other + heat - view.solar  # at the current plan
        may = need > SMALL
        self.after = np.column_stack([np.zeros(homes, bool), may[:, :-1]]) & may  # may discharge, hours 1 on
        near_full = lines["full"] + (lines["upper"] - lines["full"]) * np.clip((1 - p.charge) / 0.2, 0, None)
        power = np.repeat(np.minimum(p.power, lines["middle"])[:, None], hours, 1)
        power[:, 0] = np.minimum(power[:, 0], near_full)
        self.charge_high = np.maximum(power, 0)
        self.discharge_high = np.where(self.after, self.charge_high, 0)
        self.discharge_high[:, 0] = np.where(may[:, 0], np.minimum(self.charge_high[:, 0], p.spare), 0)
        self.may = may

        self.lowest_net = self.base + self.up_low - self.down_high
        self.highest_net = self.base + self.up_high + self.charge_high
        self.can_draw = self.highest_net > 0
        self.mixed = (self.lowest_net < 0) & self.can_draw
        self.store_in, self.store_out = p.battery_slopes(view, current.battery[0], lines["kept"])
        self.slopes = p.temperature_slopes(view, heat)
        self.indoor_at_reference = indoor + np.einsum("hkj,hj->hk", self.slopes, p.reference_heat - heat)
        self.day_slope = p.day_slopes(view, current.load[0])

    def net(self, x: np.ndarray) -> np.ndarray:
        c, d, up, down = (x[i * self.n:(i + 1) * self.n].reshape(self.shape) for i in range(4))
        return self.base + c - d + up - down

    def build(self, drawing: np.ndarray, loose: np.ndarray) -> dict:
        """`drawing`: homes and hours whose floored load is their net load. `loose`: anywhere up to the straight line
        between the lowest and highest net load. The rest are held in surplus, at zero."""
        p, view, (homes, hours), n = self.planner, self.view, self.shape, self.n
        c, d, up, down, e, load, cold, hot = (self.id + i * n for i in range(8))
        equal, below = Rows(), Rows()

        kept = np.broadcast_to(self.lines["kept"][:, None], self.shape)
        equal.add((self.lines["kept"] * p.charge * p.capacity),
                  (e[:, 0], 1), (c[:, 0], -self.store_in[:, 0]), (d[:, 0], self.store_out[:, 0]))
        if hours > 1:
            equal.add(np.zeros(n - homes), (e[:, 1:].ravel(), 1), (e[:, :-1].ravel(), -kept[:, 1:].ravel()),
                      (c[:, 1:].ravel(), -self.store_in[:, 1:].ravel()),
                      (d[:, 1:].ravel(), self.store_out[:, 1:].ravel()))
        if drawing.any():
            equal.add(self.base[drawing], (load[drawing], 1), (c[drawing], -1), (d[drawing], 1), (up[drawing], -1),
                      (down[drawing], 1))
        pieces = 8 * n + np.arange(2 * hours * len(PIECES)).reshape(hours, 2, len(PIECES))
        equal.add(view.target, (load.T, 1), (pieces[:, 0], np.repeat(-view.target, len(PIECES))),
                  (pieces[:, 1], np.repeat(view.target, len(PIECES))))

        if loose.any():
            share = self.highest_net[loose] / (self.highest_net[loose] - self.lowest_net[loose])
            below.add(-self.base[loose], (load[loose], -1), (c[loose], 1), (d[loose], -1), (up[loose], 1),
                      (down[loose], -1))
            below.add(share * (self.base[loose] - self.lowest_net[loose]), (load[loose], 1), (c[loose], -share),
                      (d[loose], share), (up[loose], -share), (down[loose], share))
        surplus = ~drawing & ~loose
        if surplus.any():
            below.add(-self.base[surplus], (c[surplus], 1), (d[surplus], -1), (up[surplus], 1), (down[surplus], -1))
        own = ~drawing & self.may  # discharge within the hour's own need. Where a home draws, its load says so already
        if own.any():
            below.add(self.base[own], (d[own], 1), (up[own], -1), (down[own], 1))
        if hours > 1:
            later = self.after[:, 1:]
            if later.any():  # and within the need of the hour before, which is what the harness will see
                below.add(self.base[:, :-1][later], (d[:, 1:][later], 1), (up[:, :-1][later], -1),
                          (down[:, :-1][later], 1))
            fall = (self.lines["upper"] - self.lines["full"]) / 0.2
            safe = np.where(p.capacity > 0, p.capacity, 1)
            rate = np.repeat((fall / safe)[:, None], hours - 1, 1)
            below.add(np.repeat((self.lines["full"] + fall)[:, None], hours - 1, 1), (c[:, 1:].ravel(), 1),
                      (d[:, 1:].ravel(), 1), (e[:, :-1].ravel(), rate.ravel()))
        for h in np.flatnonzero(self.movable):
            k, j = np.tril_indices(hours)
            slope = np.zeros((hours, hours))
            slope[k, j] = self.slopes[h][k, j]
            across = np.repeat(np.arange(hours)[None], hours, 0)
            below.add(p.high[h] - self.indoor_at_reference[h], (up[h][across], slope), (down[h][across], -slope),
                      (hot[h], -1))
            below.add(self.indoor_at_reference[h] - p.low[h], (up[h][across], -slope), (down[h][across], slope),
                      (cold[h], -1))

        low, high, cost = np.zeros(self.columns), np.full(self.columns, np.inf), np.zeros(self.columns)
        high[c], high[d] = self.charge_high, self.discharge_high
        low[up], high[up], high[down] = self.up_low, self.up_high, self.down_high
        left = p.charge[:, None] * self.lines["kept"][:, None] ** np.arange(1, hours + 1)
        low[e] = np.maximum(np.minimum(p.lowest[:, None], left) * p.capacity[:, None] - SMALL, 0)
        high[e] = p.capacity[:, None]
        high[load] = np.where(surplus, 0, np.inf)
        high[pieces] = WIDTHS
        cost[pieces] = (self.day_slope * p.weight / HOURS)[:, None, None] * PIECES
        cost[up] = cost[down] = p.price * p.settings["heat_price"]
        cost[c] = cost[d] = p.price * THROUGHPUT_PRICE
        cost[e[:, -1]] = -p.price[-1] * p.settings["stored_value"]
        cost[cold] = cost[hot] = COMFORT_PRICE
        a_eq, b_eq = equal.matrix(self.columns)
        a_ub, b_ub = below.matrix(self.columns) if below.count else (None, None)
        a_eq.eliminate_zeros()
        if a_ub is not None:
            a_ub.eliminate_zeros()
        return {"c": cost * SCALE, "A_ub": a_ub, "b_ub": b_ub, "A_eq": a_eq, "b_eq": b_eq,
                "bounds": np.column_stack([low, high])}
