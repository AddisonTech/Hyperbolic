"""Lane 2 (PREREG.md): hand written rules, no optimizer.

Each hour, for the hour the action lands in:

  1. Heating starts from what the organizers' thermostat asks for, with lane 1's gains and this run's temperatures.
  2. Each home's net load is estimated as its other load, plus that heating, less its solar:
       other load   the average at that hour of the day over the last 7 days. On the first day, the latest hour's
       solar        what the home's panels made at that hour on the day, of the last 10, whose direct sunshine was
                    closest to the forecast for the coming hour. That forecast was shown 5 hours ago, 6 hours ahead.
                    On the first day, the latest hour's
     The estimate for the neighborhood is their sum, each home floored at zero. The gap is the target less that.
  3. Below the target: batteries charge, shared by the room each has left. If a gap remains, heating is added in homes
     below the top of the comfort band by a margin. A home whose indoor temperature has risen by more than a set
     number of degrees in one hour gets no added heat for the rest of the run.
  4. Above the target: batteries discharge, shared by the energy each holds, and never past the home's net load in the
     latest hour or in the estimate. If a gap remains, heating is eased in homes inside the comfort band and above
     its bottom by a margin.
  5. A home below 20 C never gets less heating than its thermostat asks for.

A home in surplus counts as zero until its surplus is used up, so sharing goes in rounds: each round hands out the gap
that is left, and homes that are at their limit drop out. The windows of 7 and 10 days are fixed and were not tuned.

The rule about jumps was added after a first round of 40 January runs, in which every setting left some homes above
24 C for too many hours. It took the place of a sixth number, the largest share of the thermostat's request that easing
takes away, now fixed at a half. It looks only at the temperatures the home has shown in this run, and names no home.

The six tunable numbers, all in SETTINGS:

  gain             share of the gap that is acted on
  discharge_share  largest share of the energy a battery holds that is used in one hour
  raise_margin_c   heating is added only below 24 C less this
  raise_max        most heating added, as a share of the heat pump's rated power
  ease_margin_c    heating is eased only above 20 C plus this
  jump_c           a rise in one hour above this ends added heating in that home. C
"""

from __future__ import annotations

import math
from typing import Mapping, Sequence

from harness import WARM_UP_STEPS, Decision, battery_limit, day_of, net_load
from scorer import COMFORT_HIGH_C, COMFORT_LOW_C, HOURS

SETTINGS = ("gain", "discharge_share", "raise_margin_c", "raise_max", "ease_margin_c", "jump_c")
EASE_MAX = 0.5
# Frozen after 60 January runs: run 53 in lane2_tuning.json.
FROZEN = {"gain": 0.85, "discharge_share": 0.5, "raise_margin_c": 1.0, "raise_max": 0.6, "ease_margin_c": 0.5,
          "jump_c": 10.0}
OTHER_LOAD_DAYS = 7
SOLAR_DAYS = 10
FORECAST_LEAD = 6
SUN, SUN_FORECAST = "direct_solar_irradiance", "direct_solar_irradiance_predicted_1"
ROUNDS = 25


def floored(value: float) -> float:
    return max(value, 0.0)


def share(amount: float, net: Mapping[str, float], weight: Mapping[str, float], cap: Mapping[str, float],
          sign: int) -> tuple[dict[str, float], float]:
    """Energy per home (not negative) that moves the floored neighborhood load by `amount`, up (sign 1) or down (-1).

    Shared by weight, no home past its cap. Returns the shares and the part of `amount` that could not be placed.
    """
    given = {h: 0.0 for h in net}
    left = amount
    for _ in range(ROUNDS):
        open_homes = [h for h in net if weight[h] > 0 and cap[h] - given[h] > 1e-9]
        total = math.fsum(weight[h] for h in open_homes)
        if left <= 0.01 or not open_homes:
            break
        for h in open_homes:
            given[h] = min(given[h] + left * weight[h] / total, cap[h])
        moved = math.fsum(abs(floored(net[h] + sign * given[h]) - floored(net[h])) for h in net)
        left = amount - moved
    return given, max(left, 0.0)


def other_load(observed: Mapping[str, float]) -> float:
    return (observed["non_shiftable_load"] + observed["dhw_electricity_consumption"]
            + observed["cooling_electricity_consumption"])


def expected_other_load(past: Sequence[Mapping[str, float]]) -> float:
    """One home's other load in the next hour. `past` is every hour shown so far, the latest last."""
    same_hour = past[-HOURS::-HOURS][:OTHER_LOAD_DAYS] if len(past) >= HOURS else past[-1:]
    return math.fsum(other_load(o) for o in same_hour) / len(same_hour)


def expected_solar(past: Sequence[Mapping[str, float]]) -> float:
    """One home's solar in the next hour, from the past day at that hour with the most similar sunshine."""
    if len(past) < HOURS:
        return past[-1]["solar_generation"]
    forecast = past[-FORECAST_LEAD][SUN_FORECAST]
    same_hour = past[-HOURS::-HOURS][:SOLAR_DAYS]
    return min(same_hour, key=lambda o: abs(o[SUN] - forecast))["solar_generation"]


class Lane2:
    lane = 2
    needs_thermostat = True

    def __init__(self, **settings: float):
        if set(settings) != set(SETTINGS):
            raise ValueError(f"lane 2 needs exactly these settings: {', '.join(SETTINGS)}")
        self.settings = {k: float(settings[k]) for k in SETTINGS}

    def start(self, info) -> None:
        self.homes, self.equipment = info.homes, info.equipment
        self.past = {h: [] for h in info.homes}
        self.jumped = set()

    def act(self, shown) -> Decision:
        s, homes, size = self.settings, self.homes, self.equipment
        now, asked = shown.observations, shown.thermostat
        indoor = {h: now[h]["indoor_dry_bulb_temperature"] for h in homes}
        for h in homes:
            if self.past[h] and indoor[h] - self.past[h][-1]["indoor_dry_bulb_temperature"] > s["jump_c"]:
                self.jumped.add(h)
            self.past[h].append(now[h])
        controllable = shown.step + 1 > WARM_UP_STEPS  # before that the heating is not ours to change
        kw = {h: size[h]["heat_pump_kw"] for h in homes}
        heat = {h: asked[h] * kw[h] if controllable else now[h]["heating_electricity_consumption"] for h in homes}
        net = {h: expected_other_load(self.past[h]) + heat[h] - expected_solar(self.past[h]) for h in homes}
        gap = shown.targets[day_of(shown.step + 1)] - math.fsum(floored(v) for v in net.values())

        sign = 1 if gap > 0 else -1
        amount = s["gain"] * abs(gap)
        held = {h: floored(now[h]["electrical_storage_soc"] - (1 - size[h]["battery_depth_of_discharge"]))
                * size[h]["battery_kwh"] for h in homes}
        room = {h: floored(1 - now[h]["electrical_storage_soc"]) * size[h]["battery_kwh"] for h in homes}
        power = {h: battery_limit(size[h]) * size[h]["battery_kwh"] for h in homes}
        if gap > 0:
            battery, left = share(amount, net, room, {h: min(power[h], room[h]) for h in homes}, sign)
        else:
            most = {h: min(power[h], s["discharge_share"] * held[h], net_load(now[h]), floored(net[h]))
                    for h in homes}
            battery, left = share(amount, net, held, most, sign)
        net = {h: net[h] + sign * battery[h] for h in homes}

        change = {h: 0.0 for h in homes}
        if controllable and left > 0:
            if gap > 0:
                spare = {h: min(s["raise_max"], floored(1 - asked[h])) * kw[h]
                         if indoor[h] < COMFORT_HIGH_C - s["raise_margin_c"] and h not in self.jumped else 0.0
                         for h in homes}
            else:
                spare = {h: EASE_MAX * asked[h] * kw[h]
                         if COMFORT_LOW_C + s["ease_margin_c"] < indoor[h] <= COMFORT_HIGH_C else 0.0 for h in homes}
            change, _ = share(left, net, spare, spare, sign)
        heating = {}
        for h in homes:
            heating[h] = asked[h] + sign * change[h] / kw[h] if change[h] > 0 else asked[h]
            if indoor[h] < COMFORT_LOW_C:
                heating[h] = max(heating[h], asked[h])
        return Decision({h: sign * battery[h] / size[h]["battery_kwh"] if battery[h] > 0 else 0.0 for h in homes},
                        heating)
