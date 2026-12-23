"""Lane 3 (lane3_design.md): MPC on models of the homes fitted to January run logs, and the forecasts shown.

This file never imports the simulator and never opens the schema, the model files or the data folder. Every parameter
is in lane3_parameters.json, fitted by tools/fit_lane3.py and frozen. What changes during a run is only what the run
has shown: past hours, and averages of them.

Each function takes series with hours in the second to last place and homes last, and looks at hours up to `now` only.
So the fitting tool runs the same code on whole logs. Hours ahead come last in what they return, as mpc.py wants them.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Mapping

import numpy as np

from harness import WARM_UP_STEPS, Decision, day_of
from mpc import HORIZON, Law, Planner, View
from scorer import HOURS

PARAMETERS = Path(__file__).resolve().parent / "lane3_parameters.json"
# Frozen after 60 January runs: setting 53 in lane3_tuning.json, run with the corrected optimizer.
FROZEN = {"margin_high": 0.5, "margin_low": 1.5, "surprise_c": 5.0, "heat_price": 0.03, "stored_value": 0.0,
          "tomorrow_weight": 1.0}
LEADS = (6, 12, 24)
OUTDOOR, SUN = "outdoor_dry_bulb_temperature", "direct_solar_irradiance"
OTHER_LOAD_DAYS, SOLAR_DAYS, ERROR_DAYS = 7, 10, 7
ERROR_SHARE = 0.5
LEAST_TARGET_SHARE = 0.25
LAGS = 3
FIRST_MODELLED_STEP = WARM_UP_STEPS + 1  # before it, indoor temperatures come from the data file


# What lies ahead, from what has been shown

def ahead(seen: np.ndarray, forecasts: Mapping[int, np.ndarray], now: int, hours: int) -> np.ndarray:
    """One weather series for the hours after `now`. Each hour takes the forecast with the shortest lead already
    issued. An hour nobody has forecast yet (first day only) is read off the line between its neighbors."""
    known = {now: seen[now]}
    for lead in sorted(LEADS, reverse=True):
        for issued in range(max(0, now - lead + 1), now + 1):
            known[issued + lead] = forecasts[lead][issued]
    at = sorted(known)
    return np.interp(np.arange(now + 1, now + 1 + hours), at, [known[k] for k in at])


def expected_other_load(other: np.ndarray, now: int, hours: int) -> np.ndarray:
    """The last 7 days at that hour, the hours on either side at half weight. First day: the hours so far."""
    out = []
    for hour in range(now + 1, now + 1 + hours):
        same = [hour - HOURS * d for d in range(1, OTHER_LOAD_DAYS + 1) if 0 <= hour - HOURS * d <= now]
        if not same:
            out.append(other[..., :now + 1, :].mean(-2))
            continue
        days = []
        for t in same:
            near = [(u, w) for u, w in ((t - 1, 1), (t, 2), (t + 1, 1)) if 0 <= u <= now]
            days.append(sum(w * other[..., u, :] for u, w in near) / sum(w for _, w in near))
        out.append(sum(days) / len(days))
    return np.stack(out, -1)


def expected_solar(solar: np.ndarray, sun: np.ndarray, sun_ahead: np.ndarray, solar_kw: np.ndarray, ratio: float,
                   now: int) -> np.ndarray:
    """What the panels made at that hour on the day, of the last 10, whose sun was closest to the forecast."""
    out = []
    for hour, forecast in enumerate(sun_ahead, now + 1):
        same = [hour - HOURS * d for d in range(1, SOLAR_DAYS + 1) if 0 <= hour - HOURS * d <= now]
        if same:
            out.append(solar[..., min(same, key=lambda t: abs(sun[t] - forecast)), :])
        else:
            out.append(np.broadcast_to(solar_kw * max(forecast, 0.0) / 1000 * ratio, solar[..., 0, :].shape))
    return np.stack(out, -1)


def expected_setpoint(setpoint: np.ndarray, now: int, hours: int) -> np.ndarray:
    """The same hour of the day before. First day: the current one."""
    return np.stack([setpoint[..., h - HOURS if h >= HOURS else now, :] for h in range(now + 1, now + 1 + hours)], -1)


def expected_targets(targets: Mapping[int, float], outdoor: np.ndarray, outdoor_ahead: np.ndarray, slope: float,
                     now: int) -> tuple[np.ndarray, np.ndarray]:
    """The target of each hour ahead, and whether it has been released.

    THE ONLY PLACE where anything is estimated from a target. Uses released targets and forecasts already issued.
    """
    landing = np.arange(now + 1, now + 1 + len(outdoor_ahead))
    day = landing // HOURS + 1
    released = np.array([d in targets for d in day])
    out = np.array([targets.get(d, math.nan) for d in day], float)
    if not released.all():
        today = targets[day_of(now)]
        later = ~released
        warmer = float(np.mean(outdoor_ahead[later] - outdoor[landing[later] - HOURS]))
        out[later] = max(today + slope * warmer, LEAST_TARGET_SHARE * today)
    return out, released


def expected_error(errors: np.ndarray, now: int, hours: int) -> np.ndarray:
    """v: half the mean one hour error at that hour of the day over the last 7 days. `errors` are actual less model."""
    out = []
    for hour in range(now + 1, now + 1 + hours):
        same = [hour - HOURS * d for d in range(1, ERROR_DAYS + 1) if FIRST_MODELLED_STEP <= hour - HOURS * d <= now]
        out.append(ERROR_SHARE * sum(errors[..., t, :] for t in same) / len(same) if same
                   else np.zeros(errors[..., 0, :].shape))
    return np.stack(out, -1)


# The homes

class Models:
    """The fitted parameters as arrays, in the order of `homes`."""

    def __init__(self, parameters: Mapping, homes):
        rows = [parameters["homes"][h] for h in homes]

        def table(name):
            return np.array([r[name] for r in rows], float)

        self.indoor, self.heat, self.outdoor, self.sun = (table(n) for n in ("indoor", "heat", "outdoor", "sun"))
        self.constant, self.cop = table("constant"), table("inverse_cop")
        self.standby, self.efficiency, self.power_limit = (
            table(n) for n in ("standby_loss", "efficiency_by_power", "power_by_charge"))
        self.error_high, self.error_low = table("error_high_c"), table("error_low_c")
        self.usable = np.array([bool(r["usable"]) for r in rows])

    def cop_at(self, outdoor: np.ndarray) -> np.ndarray:
        """H x hours: heat delivered per kWh of electricity."""
        return 1 / (self.cop[:, :1] + self.cop[:, 1:] * outdoor[None])

    def weather_part(self, outdoor: np.ndarray, sun: np.ndarray) -> np.ndarray:
        """H x hours, C. Each series starts two hours before the first hour returned. Sun in W/m2."""
        hours = len(outdoor) - (LAGS - 1)
        out = np.repeat(self.constant[:, None], hours, 1)
        for lag in range(LAGS):
            part = slice(LAGS - 1 - lag, LAGS - 1 - lag + hours)
            out = out + self.outdoor[:, lag, None] * outdoor[part] + self.sun[:, lag, None] * sun[part] / 1000
        return out

    def expected_now(self, indoor: np.ndarray, heat: np.ndarray, outdoor: np.ndarray, sun: np.ndarray,
                     now: int) -> np.ndarray:
        """The one hour prediction of hour `now` with that hour's own heat and weather, before `v`."""
        weather = self.weather_part(outdoor[now - LAGS + 1:now + 1], sun[now - LAGS + 1:now + 1])[:, 0]
        return weather + sum(self.indoor[:, i] * indoor[..., now - 1 - i, :] + self.heat[:, i] * heat[..., now - i, :]
                             for i in range(LAGS))


class Temperature:
    """The indoor temperature equation, rolled on its own output. A state is the last three temperatures and the last
    two hours of heat."""

    def __init__(self, models: Models, indoor: np.ndarray, heat: np.ndarray, fixed: np.ndarray, now: int):
        """`fixed` is everything but temperature and heat, homes x hours ahead (with runs in front if there are)."""
        def last(series, back):
            return series[..., max(now - back, 0), :]

        self.models, self.fixed = models, fixed
        self.first = tuple(last(indoor, i) for i in range(LAGS)), tuple(last(heat, i) for i in range(LAGS - 1))

    def start(self):
        return self.first

    def step(self, state, k: int, delivered: np.ndarray):
        warm, heat = state
        heat = (delivered, *heat)
        m = self.models
        value = self.fixed[..., k] + sum(m.indoor[:, i] * warm[i] + m.heat[:, i] * heat[i] for i in range(LAGS))
        return ((value, *warm[:-1]), heat[:-1]), value


def on_grid(table: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Each home's curve, given at even points from 0 to 1, at x (... x homes)."""
    last = table.shape[1] - 1
    place = np.clip(x, 0, 1) * last
    left = np.minimum(place.astype(int), last - 1)
    home = np.broadcast_to(np.arange(table.shape[0]), left.shape)
    return table[home, left] + (table[home, left + 1] - table[home, left]) * (place - left)


class Battery:
    """Standby loss, then charge or discharge within the power curve, the room and the lowest charge. A state is the
    charge as a fraction."""

    def __init__(self, models: Models, capacity: np.ndarray, power: np.ndarray, lowest: np.ndarray):
        self.models, self.capacity, self.power, self.lowest = models, capacity, power, lowest

    def at(self, charge: np.ndarray) -> np.ndarray:
        return charge

    def step(self, charge: np.ndarray, asked: np.ndarray):
        m, capacity = self.models, np.where(self.capacity > 0, self.capacity, 1)
        kept = charge * (1 - m.standby)
        most = on_grid(m.power_limit, kept) * self.power
        size = np.minimum(np.abs(asked), most)
        efficiency = on_grid(m.efficiency, size / np.where(self.power > 0, self.power, 1))
        put = np.minimum(size, np.maximum(1 - kept, 0) * capacity)
        taken = np.minimum(size, np.maximum(charge - self.lowest, 0) * capacity * efficiency)
        moved = np.where(self.capacity > 0, np.where(asked >= 0, put, -taken), 0.0)
        charge = kept + np.where(moved >= 0, moved * efficiency, moved / efficiency) / capacity
        return charge, charge, moved


# The lane

class Lane3:
    lane = 3
    needs_thermostat = True

    def __init__(self, parameters: Mapping | None = None, batteries_only: bool = False, **settings: float):
        self.parameters = parameters if parameters is not None else json.loads(PARAMETERS.read_text())
        self.planner = Planner(settings, Law(**self.parameters["thermostat"]), batteries_only)
        self.settings = {**self.planner.settings, "batteries_only": self.planner.batteries_only}

    def start(self, info) -> None:
        self.homes, self.steps = info.homes, info.steps
        self.planner.start(info)
        self.models = Models(self.parameters, info.homes)

        def size(name):
            return np.array([info.equipment[h][name] for h in info.homes], float)

        self.solar_kw = size("solar_kw")
        self.battery = Battery(self.models, size("battery_kwh"), size("battery_kw"),
                               1 - size("battery_depth_of_discharge"))
        shape = (info.steps, len(info.homes))
        self.indoor, self.heat, self.other, self.solar, self.setpoint, self.errors = (np.zeros(shape) for _ in range(6))
        self.outdoor, self.sun = np.zeros(info.steps), np.zeros(info.steps)
        self.forecasts = {n: {lead: np.zeros(info.steps) for lead in LEADS} for n in (OUTDOOR, SUN)}

    def act(self, shown) -> Decision:
        return self.planner.decide(shown, self.view(shown))

    def remember(self, shown) -> np.ndarray:
        """Store this hour. Returns each home's temperature less what the model expected of it, `v` included."""
        now, seen = shown.step, [shown.observations[h] for h in self.homes]

        def column(*names):
            return np.array([sum(o[n] for n in names) for o in seen])

        self.indoor[now], self.heat[now] = column("indoor_dry_bulb_temperature"), column("heating_demand")
        self.other[now] = column("non_shiftable_load", "dhw_electricity_consumption", "cooling_electricity_consumption")
        self.solar[now] = column("solar_generation")
        self.setpoint[now] = column("indoor_dry_bulb_temperature_heating_set_point")
        self.heating_electricity = column("heating_electricity_consumption")
        self.outdoor[now], self.sun[now] = seen[0][OUTDOOR], seen[0][SUN]
        for name, by_lead in self.forecasts.items():
            for i, lead in enumerate(LEADS, 1):
                by_lead[lead][now] = seen[0][f"{name}_predicted_{i}"]
        if now < FIRST_MODELLED_STEP:
            return np.zeros(len(self.homes))
        corrected = expected_error(self.errors, now - 1, 1)[:, 0]
        self.errors[now] = self.indoor[now] - self.models.expected_now(self.indoor, self.heat, self.outdoor, self.sun,
                                                                       now)
        return self.errors[now] - corrected

    def view(self, shown) -> View:
        miss, now, m = self.remember(shown), shown.step, self.models
        hours = min(HORIZON, self.steps - 1 - now)
        outdoor = ahead(self.outdoor, self.forecasts[OUTDOOR], now, hours)
        sun = ahead(self.sun, self.forecasts[SUN], now, hours)
        target, released = expected_targets(shown.targets, self.outdoor, outdoor, self.parameters["target_slope"], now)
        before = [max(now - 1, 0), now]
        fixed = (m.weather_part(np.append(self.outdoor[before], outdoor), np.append(self.sun[before], sun))
                 + expected_error(self.errors, now, hours))
        return View(
            other=expected_other_load(self.other, now, hours),
            solar=expected_solar(self.solar, self.sun, sun, self.solar_kw, self.parameters["solar_ratio"], now),
            setpoint=expected_setpoint(self.setpoint, now, hours), target=target, released=released,
            cop=m.cop_at(outdoor), warm_up_heat=np.repeat(self.heating_electricity[:, None], hours, 1),
            error_high=m.error_high, error_low=m.error_low, miss=miss, usable=m.usable,
            temperature=Temperature(m, self.indoor, self.heat, fixed, now), battery=self.battery)
