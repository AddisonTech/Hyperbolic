"""Scorer for the Annex 96 exercise, as defined in PREREG.md under Zero export, Scoring and Comfort.

Plain Python on hourly lists. It does not import the simulator, so its tests run anywhere.

Each home's net electricity is floored at zero before the homes are added up. The deciding number is the mean of
the daily CV-RMSE values. Every hour is scored, the first one included, although no action can reach it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import median
from typing import Mapping, Sequence

HOURS = 24
JANUARY_DAYS = 31
HOMES = 25
COMFORT_LOW_C = 20.0
COMFORT_HIGH_C = 24.0
COMFORT_ALLOWANCE_HOURS = 7

Series = Sequence[float]


@dataclass(frozen=True)
class Run:
    """One lane's month: home name to hourly values, all with the same homes and hours."""

    net_kwh: Mapping[str, Series]  # signed net electricity
    indoor_c: Mapping[str, Series]
    battery_kwh: Mapping[str, Series]  # electricity at the battery: charge positive, discharge negative
    heat_pump_kwh: Mapping[str, Series]
    battery_soc: Mapping[str, Series]  # state of charge, 0 to 1


def check_shape(run: Run, target_kwh: Series, days: int, homes: int) -> None:
    """Exactly the expected homes, whole days and finite numbers, or an error."""
    hours = days * HOURS
    names = set(run.net_kwh)
    if len(names) != homes:
        raise ValueError(f"{len(names)} homes, expected {homes}")
    for label, table in vars(run).items():
        if set(table) != names:
            raise ValueError(f"{label}: homes differ from net_kwh")
        for home, values in table.items():
            if len(values) != hours:
                raise ValueError(f"{label} {home}: {len(values)} hours, expected {hours}")
            if not all(math.isfinite(v) for v in values):
                raise ValueError(f"{label} {home}: a value is missing or not finite")
    if len(target_kwh) != hours:
        raise ValueError(f"target: {len(target_kwh)} hours, expected {hours}")
    for day, values in enumerate(by_day(target_kwh), 1):
        if not all(math.isfinite(v) and v > 0 for v in values) or len(set(values)) != 1:
            raise ValueError(f"target: day {day} is not one positive value held all day")


def by_day(values: Series) -> list[list[float]]:
    return [list(values[i:i + HOURS]) for i in range(0, len(values), HOURS)]


def neighborhood(net_kwh: Mapping[str, Series], floor: bool = True) -> list[float]:
    """Hourly neighborhood load. Each home is floored at zero first, so no home's surplus helps another."""
    return [math.fsum(max(v, 0.0) if floor else v for v in hour) for hour in zip(*net_kwh.values())]


def nmbe(y: Series, ref: Series) -> float:
    """mean(y - y_ref) / mean(y_ref) x 100"""
    return math.fsum(a - b for a, b in zip(y, ref)) / math.fsum(ref) * 100


def cv_rmse(y: Series, ref: Series) -> float:
    """sqrt(mean((y - y_ref)^2)) / mean(y_ref) x 100"""
    n = len(ref)
    return math.sqrt(math.fsum((a - b) ** 2 for a, b in zip(y, ref)) / n) / (math.fsum(ref) / n) * 100


def tracking(load: Series, target_kwh: Series) -> dict:
    days = list(zip(by_day(load), by_day(target_kwh)))
    cv = [cv_rmse(y, ref) for y, ref in days]
    worst = max(range(len(cv)), key=cv.__getitem__)
    return {
        "deciding_number": math.fsum(cv) / len(cv),
        "median_cv_rmse": median(cv),
        "worst_cv_rmse": cv[worst],
        "worst_day": worst + 1,
        "daily_cv_rmse": cv,
        "daily_nmbe": [nmbe(y, ref) for y, ref in days],
    }


def comfort(indoor_c: Mapping[str, Series]) -> dict:
    """Hours per home outside 20 to 24 C (the limits themselves are inside), and the share of all home hours."""
    hours = {home: sum(1 for t in values if t < COMFORT_LOW_C or t > COMFORT_HIGH_C)
             for home, values in indoor_c.items()}
    total = sum(len(v) for v in indoor_c.values())
    return {"hours_outside": hours, "percent_outside": sum(hours.values()) / total * 100}


def comfort_condition(hours_outside: Mapping[str, int], lane_1: Mapping[str, int]) -> dict:
    """Met only if no home has more than 7 hours outside the band beyond what it has under lane 1."""
    if set(hours_outside) != set(lane_1):
        raise ValueError("homes differ from lane 1")
    extra = {home: hours_outside[home] - lane_1[home] for home in hours_outside}
    failing = sorted(home for home, n in extra.items() if n > COMFORT_ALLOWANCE_HOURS)
    return {"met": not failing, "extra_hours": extra, "failing_homes": failing}


def surplus(net_kwh: Mapping[str, Series], battery_kwh: Mapping[str, Series]) -> dict:
    """Energy below zero net, split by cause: battery up to that hour's discharge, solar for the rest.

    One home hour can have both causes, so the two hour counts can add up to more than the total.
    """
    out = {"home_hours": 0, "battery_home_hours": 0, "solar_home_hours": 0}
    battery_part, solar_part = [], []
    for home, values in net_kwh.items():
        for net, battery in zip(values, battery_kwh[home]):
            if net >= 0:
                continue
            from_battery = min(-net, max(-battery, 0.0))
            from_solar = -net - from_battery
            out["home_hours"] += 1
            out["battery_home_hours"] += from_battery > 0
            out["solar_home_hours"] += from_solar > 0
            battery_part.append(from_battery)
            solar_part.append(from_solar)
    out["battery_kwh"] = math.fsum(battery_part)
    out["solar_kwh"] = math.fsum(solar_part)
    out["kwh"] = math.fsum(battery_part + solar_part)
    return out


def load_shape(load: Series) -> dict:
    """Peak, daily peak to valley ratio, daily load factor and daily ramping.

    Ramping follows the README: the 24 changes that end in the day, so a day's first change is from the evening
    before. The month's first hour has nothing before it, which leaves the first day 23 changes.
    """
    days = by_day(load)
    peak = max(range(len(load)), key=load.__getitem__)
    ratios = [max(d) / min(d) if min(d) > 0 else None for d in days]
    factors = [math.fsum(d) / len(d) / max(d) if max(d) > 0 else None for d in days]
    changes = [0.0] + [abs(b - a) for a, b in zip(load, load[1:])]
    ramping = [math.fsum(d) for d in by_day(changes)]
    return {
        "peak_kw": load[peak],
        "peak_day": peak // HOURS + 1,
        "peak_hour": peak % HOURS + 1,  # 1 to 24, as in the dataset
        "daily_peak_to_valley": ratios,
        "undefined_peak_to_valley_days": sum(r is None for r in ratios),
        "daily_load_factor": factors,
        "daily_ramping_kw": ramping,
        "total_ramping_kw": math.fsum(ramping),
    }


def shares(kwh: Mapping[str, Series]) -> dict[str, float | None]:
    """Each home's part of the summed absolute energy, in percent. None for every home when nothing moved."""
    activity = {home: math.fsum(abs(v) for v in values) for home, values in kwh.items()}
    total = math.fsum(activity.values())
    return {home: a / total * 100 if total > 0 else None for home, a in activity.items()}


def score(run: Run, target_kwh: Series, lane_1_energy_kwh: float | None = None, days: int = JANUARY_DAYS,
          homes: int = HOMES) -> dict:
    """Every reported number for one run. `lane_1_energy_kwh` is lane 1's energy_kwh from this same function."""
    check_shape(run, target_kwh, days, homes)
    load = neighborhood(run.net_kwh)
    energy = math.fsum(load)
    return {
        "scored_hours": len(load),
        "scored_days": days,
        "homes": homes,
        "tracking": tracking(load, target_kwh),
        "comfort": comfort(run.indoor_c),
        "surplus": surplus(run.net_kwh, run.battery_kwh),
        "load_shape": load_shape(load),
        "energy_kwh": energy,
        "energy_change_percent": None if lane_1_energy_kwh is None else (energy / lane_1_energy_kwh - 1) * 100,
        "battery_share_percent": shares(run.battery_kwh),
        "heat_pump_share_percent": shares(run.heat_pump_kwh),
        "battery_soc_start": {home: v[0] for home, v in run.battery_soc.items()},
        "battery_soc_end": {home: v[-1] for home, v in run.battery_soc.items()},
    }
