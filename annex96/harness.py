"""Runs one lane through the simulator, enforces the rules every lane shares, and logs every hour (PREREG.md).

    result = run(controller, Path.home() / "annex96_runs" / "lane1_run1.jsonl")

This is the only code a lane needs to reach the simulator, and it always starts it with runner.start(). A controller
is an object with

    lane                 its number, 1 to 5
    settings             a dict of plain values, written to the log
    needs_thermostat     True to be shown the organizers' thermostat's request each hour
    start(info)          called once with a RunInfo
    act(shown)           called at steps 0 to N-2 with a Shown, returns a Decision
    finish(shown)        only if the controller has it: called at step N-1, where nothing is left to decide. Returns a
                         dict of what it checked over the run

It gets plain numbers, strings and dicts, copied fresh each hour, and never the environment or anything holding it.

Actions, as the simulator defines them at commit 28ab31e (citylearn/building.py, energy_model.py and citylearn.py):

  electrical_storage   fraction of the battery's rated capacity (kWh) to move in the hour. Positive charges, negative
                       discharges. action x capacity is energy at the battery's terminals in kWh, so it is also what
                       the battery adds to (or, negative, takes off) the home's net electricity. The declared limits
                       are plus and minus power / capacity, at most 1. The battery moves less than asked when it is
                       full or empty, or near full, where its own power curve cuts what it accepts and delivers.
                       Efficiency losses show up in the state of charge and not in the electricity.
  heating_device       fraction, 0 to 1, of the heat pump's nominal ELECTRIC power (kW) to use in the hour. So
                       action x nominal power is the heat pump's electricity in kWh. The heat it gives is that times
                       a COP that depends on the outdoor temperature. It is ignored (zero heating) when hvac_mode is
                       0 or 1, and in the first 14 steps, when the data file's heating is delivered whatever is asked.

The simulator moves its clock forward and then applies the actions, so an action chosen at step t lands in step t+1.

Observations are the 28 the dataset turns on, at the current step only. Energy is kWh in that hour. Two signs matter:
net_electricity_consumption is signed (negative is surplus), and solar_generation is shown as a positive number even
though the simulator stores it as a negative one. electrical_storage_electricity_consumption is positive for charging
and negative for discharging. heating_demand, cooling_demand and dhw_demand are heat, not electricity.
electrical_storage_soc is a fraction of rated capacity. Temperatures are C, irradiance W/m2. The columns ending in
_predicted_1, 2 and 3 are forecasts 6, 12 and 24 hours ahead.

The one exception to "never the environment" is the organizers' thermostat (PITemperatureController), which the
simulator builds from the environment. The harness holds it, so no controller touches it. When it is built it copies
the names and limits of the observations and actions, the length of the run and the homes' metadata (sizes and yearly
demand estimates). When it is asked for an action it reads four current observations of each home (indoor
temperature, both setpoints and the hour) and its own running sum of past errors, and nothing else. Its battery
schedule is thrown away. Only its heating request is used.

What the harness enforces:

  - the target of a day is shown from the last step of the day before, and no later target. The first day's is known
    at the start
  - the zero export envelope, after the controller and before the simulator: a home's battery may discharge at most
    the home's net load in the latest observation. This is a reading of a locked sentence in PREREG.md, the same for
    every lane: net load is the home's load less its solar, WITHOUT the battery's own part. Reason: the meter reading
    includes what the battery just did. After an hour of charging it is higher than what the home needs, and a limit
    taken from it would let the battery discharge into a surplus. After an hour of discharging it is lower, and the
    limit would stop a discharge the home can use
  - actions outside the limits above are cut to them, and an action that is not a finite number stops the run
  - step 0 has no action in any lane and is scored

A run writes two files: the log, which is the same bytes every time a deterministic lane is run, and beside it a timing
file with the optimizer's solve time each hour. Clock times differ from run to run, so they are kept out of the log.
What a controller's finish() returns goes to a third file, with the hash of the log it belongs to.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.metadata
import json
import math
import platform
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402

import runner  # noqa: E402
import scorer  # noqa: E402

REPO = HERE.parent
RUNS = Path.home() / "annex96_runs"
ENVIRONMENT = HERE / "environment.txt"
BATTERY, HEATING = "electrical_storage", "heating_device"
THERMOSTAT_KP, THERMOSTAT_KI = 0.01, 0.05  # lane 1, fixed by Amendment 1
WARM_UP_STEPS = 14  # heating actions that land in steps 1 to 14 have no effect
DIAGNOSTIC = "diagnostic_real_future"  # the one declared run that is not a lane (lane3_design.md, h)
HEAT_INPUT, INDOOR_INPUT = "heating_demand", "indoor_dry_bulb_temperature"  # what the network is told of a home's hour
LOG_FORMAT = 4  # 1 had solve_seconds in the log. 2 had no columns for the plan. 3 had none for its acceptance

HOME_COLUMNS = (
    "step", "day", "hour", "home", "indoor_c", "heating_setpoint_c", "outdoor_c", "battery_soc", "battery_kwh",
    "heat_pump_kwh", "solar_generation_kwh", "other_load_kwh", "net_kwh", "net_floored_kwh",
    "battery_action_requested", "battery_action_applied", "heating_action_requested", "heating_action_applied",
    "shown_thermostat_heating")
HOUR_COLUMNS = (
    "step", "day", "hour", "floored_kwh", "signed_kwh", "target_kwh", "target_days_shown",
    "solve_status", "ai_recommendation", "ai_accepted_change", "ai_fallback", "plan_past_limits_home_hours",
    "plan_past_limits_degree_hours", "plan_added_home_hours_outside_band", "homes_held_to_thermostat",
    "simplex_iterations", "battery_steps_accepted", "heating_steps_accepted", "joint_steps_accepted",
    "passes_accepting_nothing", "rejected_for_comfort", "rejected_for_tracking", "rejected_for_prices",
    "rejected_no_change", "joint_steps_beaten", "homes_held_by_margins", "homes_held_by_surprise")
EVENT_COLUMNS = HOUR_COLUMNS[7:]
TIMING_COLUMNS = ("step", "solve_seconds")
NOTES = (
    "Energy is kWh in the hour. An action in a row was chosen in that hour, from what that row shows, and lands in "
    "the next hour. Columns starting with obs_ are the observations the controller was shown. The last hour has no "
    "action and nothing was shown. battery_kwh is positive for charging. net_kwh is heat pump plus battery plus "
    "other load less solar. Columns starting with plan_ are what the optimizer predicted of its own plan over the "
    "hours ahead. They are not measured comfort, which comes from indoor_c alone. solve_status says whether the solver "
    "did its work, and the accepted and rejected columns say what was then done with its answers.")


@dataclass(frozen=True)
class RunInfo:
    """What a controller knows before the first hour."""

    homes: tuple
    steps: int
    equipment: Mapping[str, Mapping[str, float]]
    lane_5_information: Any = None  # a Lane5Information for lane 5, None for lanes 1 to 4


@dataclass(frozen=True)
class Shown:
    """What a controller knows at one step. Everything is about this step or earlier, except the forecasts."""

    step: int
    observations: Mapping[str, Mapping[str, float]]  # home to observation name to value
    targets: Mapping[int, float]  # day (1 is the first) to kWh an hour, released days only
    thermostat: Mapping[str, float] | None = None  # home to heating action, if the controller asked for it


@dataclass(frozen=True)
class Decision:
    """One hour's actions for every home, and anything the optimizer or the AI lane has to report."""

    battery: Mapping[str, float]
    heating: Mapping[str, float]
    events: Mapping[str, Any] = field(default_factory=dict)  # keys from EVENT_COLUMNS
    solve_seconds: float | None = None  # goes to the timing file


@dataclass(frozen=True)
class HomeModels:
    """Deep copies of the simulator's own objects for one home, as they are after the reset."""

    network: Any  # the temperature network, with its running memory and its input window
    heat_pump: Any
    battery: Any


@dataclass(frozen=True)
class Lane5Information:
    """The real future and the simulator's own home models (lane3_design.md, h). Copies only. Homes in run order.

    It holds the whole run. Lane 5 hands its optimizer only the hours inside the horizon.
    """

    outdoor: np.ndarray  # steps, C
    sun: np.ndarray  # steps, direct, W/m2
    other: np.ndarray  # homes x steps, kWh: every load but the heat pump and the battery
    solar: np.ndarray  # homes x steps, kWh, positive
    setpoint: np.ndarray  # homes x steps, C
    target: np.ndarray  # steps, kWh
    warm_up_heat: np.ndarray  # homes x steps 0 to 14, the heat delivered whatever is asked, kWh of heat
    warm_up_electricity: np.ndarray  # homes x steps 0 to 14, kWh
    warm_up_indoor: np.ndarray  # homes x steps 0 to 13, C. From step 14 on the network says
    inputs: np.ndarray | None = None  # homes x steps x the network's inputs, scaled. Heat and indoor are left empty
    models: tuple | None = None  # one HomeModels a home. None in the diagnostic run


def periodic_encoder():
    """The simulator's own sine and cosine scaling of hour, day type and month."""
    from citylearn.preprocessing import PeriodicNormalization

    return PeriodicNormalization


def carried_out(device, demand: np.ndarray, outdoor: np.ndarray | None = None, **mode) -> tuple:
    """What a device gives and the electricity it takes for a fixed demand, hour by hour in the simulator's own steps
    and precision. From step 1 on it caps what is given at the device's power, and passes the capped number on."""
    fresh = copy.deepcopy(device)
    fresh.next_time_step()  # an hour in which it has not used anything yet
    given, used = demand.copy(), np.zeros_like(demand)
    for t, wanted in enumerate(demand):
        weather = () if outdoor is None else (outdoor[t],)
        if t:
            wanted = min(wanted, fresh.get_max_output_power(*weather, **mode, max_electric_power=np.inf))
        given[t], used[t] = wanted, max(0.0, fresh.get_input_power(wanted, *weather, **mode))
    return given, used


def network_inputs(building, series: Mapping[str, np.ndarray]) -> np.ndarray:
    """Steps x the network's inputs, scaled as the simulator scales them. Heat and indoor temperature come out empty:
    they depend on the actions."""
    network, steps = building.dynamics, len(series["hour"])
    values = {HEAT_INPUT: np.full(steps, np.nan), INDOOR_INPUT: np.full(steps, np.nan)}
    cyclic = building.get_periodic_observation_metadata()
    for name, of_hour in series.items():
        if name in cyclic:
            encoder = periodic_encoder()(max(cyclic[name]))
            values[f"{name}_sin"], values[f"{name}_cos"] = np.array([encoder * int(v) for v in of_hour], float).T
        else:
            values[name] = of_hour.astype(float)
    return np.column_stack([(values[n] - low) / (high - low) for n, low, high in zip(
        network.input_observation_names, network.input_normalization_minimum, network.input_normalization_maximum)])


def lane_5_information(env, controller) -> Lane5Information | None:
    """The real future and copies of the home models for lane 5, and None for every lane from 1 to 4.

    The one declared diagnostic run gets the future without the models. Built after the reset, from the simulator's
    own arrays. Nothing in it is the simulator's: every array and object is a copy. It refuses a run that goes past
    January, and any series that is not exactly as long as the run.
    """
    if controller.lane not in (5, DIAGNOSTIC):
        return None
    buildings = env.buildings
    target = np.array(buildings[0].district_load_target.district_load_target, float)
    steps = len(target)
    runner.check_step(steps - 1)

    def series(name, values):
        values = np.array(values)  # a copy
        if values.shape != (steps,):
            raise runner.Refused(f"{name} has {values.size} hours and the run has {steps}")
        return values

    weather, rows = {}, []
    for b in buildings:
        data = b.energy_simulation
        of_home = {n: series(n, getattr(b.weather, n)) for n in (
            "outdoor_dry_bulb_temperature", "direct_solar_irradiance", "diffuse_solar_irradiance")}
        if any((of_home[n] != v).any() for n, v in weather.items()):
            raise RuntimeError(f"{b.name}: its weather is not the first home's")
        weather = of_home
        outdoor = weather["outdoor_dry_bulb_temperature"]
        own = {n: series(n, getattr(data, n)) for n in (
            "month", "day_type", "hour", "cooling_demand", "occupant_count", "hvac_mode", HEAT_INPUT, INDOOR_INPUT,
            "indoor_dry_bulb_temperature_heating_set_point", "non_shiftable_load", "dhw_demand")}
        if not np.isin(own["hvac_mode"], (2, 3)).all():
            raise RuntimeError(f"{b.name}: there are hours in which its heating is switched off")
        cold, cooling = carried_out(b.cooling_device, own["cooling_demand"], outdoor, heating=False)
        heat, heating = carried_out(b.heating_device, own[HEAT_INPUT][:WARM_UP_STEPS + 1], outdoor, heating=True)
        _, hot_water = carried_out(b.dhw_device, own["dhw_demand"])
        rows.append({
            "other": own["non_shiftable_load"].astype(float) + hot_water + cooling,
            "solar": -series("solar", b.pv.get_generation(data.solar_generation)[:steps] * -1).astype(float) + 0.0,
            "setpoint": own["indoor_dry_bulb_temperature_heating_set_point"].astype(float),
            "warm_up_heat": heat,
            "warm_up_electricity": heating,
            "warm_up_indoor": own[INDOOR_INPUT][:WARM_UP_STEPS],
            "inputs": network_inputs(b, {**weather, "cooling_demand": cold, **{n: own[n] for n in (
                "month", "day_type", "hour", "occupant_count")}}),
        })
    table = {name: np.stack([r[name] for r in rows]) for name in rows[0]}
    models = tuple(HomeModels(*copy.deepcopy((b.dynamics, b.heating_device, b.electrical_storage)))
                   for b in buildings)
    if controller.lane == DIAGNOSTIC:
        models = table["inputs"] = None
    return Lane5Information(outdoor=weather["outdoor_dry_bulb_temperature"], sun=weather["direct_solar_irradiance"],
                            target=target, models=models, **table)


def day_of(step: int) -> int:
    return step // scorer.HOURS + 1


def released_targets(target_kwh: Sequence[float], step: int) -> dict[int, float]:
    """The targets known at `step`: every day up to the one that step + 1 falls in."""
    if step + 1 >= len(target_kwh):
        raise ValueError(f"step {step} has no next hour in this run")
    return {day: float(target_kwh[(day - 1) * scorer.HOURS]) for day in range(1, day_of(step + 1) + 1)}


def battery_limit(equipment: Mapping[str, float]) -> float:
    """The largest battery action, either way: rated power over rated capacity, at most 1."""
    capacity = equipment["battery_kwh"]
    return min(equipment["battery_kw"] / capacity, 1.0) if capacity > 0 else 0.0


def net_load(observed: Mapping[str, float]) -> float:
    """A home's load less its solar in the latest observation, leaving out its battery. kWh, not below zero."""
    return max(observed["net_electricity_consumption"] - observed["electrical_storage_electricity_consumption"], 0.0)


def envelope(requested: float, observed: Mapping[str, float], equipment: Mapping[str, float]) -> float:
    """The battery action that is applied: within the battery's limits, and never discharging past the net load."""
    limit = battery_limit(equipment)
    if requested >= 0 or limit == 0:
        return min(max(requested, 0.0), limit)
    return -min(-requested, limit, net_load(observed) / equipment["battery_kwh"]) + 0.0  # + 0.0 turns -0.0 into 0.0


def checked(actions: Mapping[str, float], homes: Sequence[str], what: str) -> dict[str, float]:
    if set(actions) != set(homes):
        raise ValueError(f"{what}: the actions are not for exactly the {len(homes)} homes")
    out = {h: float(actions[h]) for h in homes}
    if not all(math.isfinite(v) for v in out.values()):
        raise ValueError(f"{what}: an action is not a finite number")
    return out


def installed_packages(listing: Path = ENVIRONMENT) -> dict[str, str]:
    """Every installed package. Refused unless they are exactly the ones in environment.txt."""
    def key(name):
        return re.sub(r"[-_.]+", "-", name).lower()

    want = dict(line.split("==") for line in listing.read_text().split())
    have = {key(d.metadata["Name"]): d.version for d in importlib.metadata.distributions()}
    tools = {"pip", "setuptools", "wheel"}  # what pip freeze leaves out
    wrong = sorted(n for n, v in want.items() if have.get(key(n)) != v)
    extra = sorted(set(have) - {key(n) for n in want} - tools)
    if wrong or extra:
        raise runner.Refused(f"the packages differ from environment.txt: wrong {wrong}, not listed {extra}")
    return want


def code_state(repo: Path = REPO) -> tuple[str, bool]:
    """The commit the code is at, and whether the tree is clean (untracked files count)."""
    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout
    return git("rev-parse", "HEAD").strip(), not git("status", "--porcelain").strip()


def build_thermostat(env):
    """The organizers' thermostat with lane 1's gains, made as in tools/lane1_check.py. See the top of this file."""
    from citylearn.agents.rbc import PITemperatureController

    return PITemperatureController(env, kp=THERMOSTAT_KP, ki=THERMOSTAT_KI)


def read_equipment(building) -> dict[str, float]:
    battery = building.electrical_storage
    return {
        "battery_kwh": float(battery.capacity),
        "battery_kw": float(battery.nominal_power),
        "battery_depth_of_discharge": float(battery.depth_of_discharge),
        "battery_charge_at_start": float(battery.soc[0]),
        "heat_pump_kw": float(building.heating_device.nominal_power),
        "solar_kw": float(building.pv.nominal_power),
    }


def home_state(building, now: int) -> dict[str, float]:
    """One home's hour as the simulator has it, once the actions that land in it have been applied."""
    simulation = building.energy_simulation
    net = float(building.net_electricity_consumption[now])
    out = {
        "indoor_c": float(simulation.indoor_dry_bulb_temperature[now]),
        "heating_setpoint_c": float(simulation.indoor_dry_bulb_temperature_heating_set_point[now]),
        "outdoor_c": float(building.weather.outdoor_dry_bulb_temperature[now]),
        "battery_soc": float(building.electrical_storage.soc[now]),
        "battery_kwh": float(building.electrical_storage_electricity_consumption[now]),
        "heat_pump_kwh": float(building.heating_electricity_consumption[now]),
        "solar_generation_kwh": -float(building.solar_generation[now]) + 0.0,
        "other_load_kwh": (float(building.non_shiftable_load_electricity_consumption[now])
                           + float(building.dhw_electricity_consumption[now])
                           + float(building.cooling_electricity_consumption[now])),
        "net_kwh": net,
        "net_floored_kwh": max(net, 0.0),
    }
    parts = out["heat_pump_kwh"] + out["battery_kwh"] + out["other_load_kwh"] - out["solar_generation_kwh"]
    if abs(parts - net) > 1e-3:
        raise RuntimeError(f"{building.name}, step {now}: the parts add up to {parts} and the net is {net}")
    return out


def live_run(env) -> dict:
    """What the score needs, read from the simulator's own series after the last hour and not from the log."""
    def table(get):
        return {b.name: [float(v) for v in get(b)] for b in env.buildings}

    return {
        "run": scorer.Run(
            net_kwh=table(lambda b: b.net_electricity_consumption),
            indoor_c=table(lambda b: b.indoor_dry_bulb_temperature),
            battery_kwh=table(lambda b: b.electrical_storage_electricity_consumption),
            heat_pump_kwh=table(lambda b: b.heating_electricity_consumption),
            battery_soc=table(lambda b: b.electrical_storage.soc),
        ),
        "setpoint_c": table(lambda b: b.indoor_dry_bulb_temperature_heating_set_point),
        "target_kwh": [float(v) for v in env.buildings[0].district_load_target.district_load_target],
    }


def timing_path(path: Path) -> Path:
    """The timing file beside a log: lane3_a.jsonl has lane3_a.timing.jsonl."""
    return path.with_suffix(".timing" + path.suffix)


def check_path(path: Path) -> Path:
    """What a controller checked over its run, beside the log: lane5_a.jsonl has lane5_a.check.json."""
    return path.with_suffix(".check.json")


class Log:
    """One JSON value a line: the header, then each hour's homes in order and the neighborhood.

    Numbers are written as Python writes a float, the shortest text that reads back as the same float, so nothing is
    lost and the same run gives the same bytes. An existing file is never overwritten.
    """

    def __init__(self, path: Path, header: dict):
        if REPO == path.resolve() or REPO in path.resolve().parents:
            raise runner.Refused(f"{path.name}: run logs stay outside the repository")
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = open(path, "x", encoding="ascii", newline="\n")
        self.write(header)

    def write(self, value) -> None:
        self.file.write(json.dumps(value, separators=(",", ":"), allow_nan=False) + "\n")

    def close(self) -> None:
        self.file.close()


def run(controller, path: Path, *, run_number: int = 1, official: bool = False, start=None) -> dict:
    """One run, logged to `path`. Returns the live score, the raw series it came from and the log's hash."""
    began = time.perf_counter()
    commit, clean = code_state()
    if official and not clean:
        raise runner.Refused("an official run needs a clean tree")
    packages = installed_packages()
    env = (start or runner.start)()
    if "torch" in sys.modules:
        sys.modules["torch"].set_num_threads(1)
    thermostat = build_thermostat(env) if controller.needs_thermostat else None
    raw, _ = env.reset()
    if thermostat is not None:
        thermostat.reset()

    buildings = env.buildings
    homes = tuple(b.name for b in buildings)
    names = [list(n) for n in env.observation_names]
    action_names = [list(a) for a in env.action_names]
    if any(sorted(a) != sorted((BATTERY, HEATING)) for a in action_names):
        raise RuntimeError(f"unexpected actions: {action_names}")
    observed_names = sorted(set().union(*names))
    equipment = {b.name: read_equipment(b) for b in buildings}
    target = [float(v) for v in buildings[0].district_load_target.district_load_target]
    steps = len(target)
    home_columns = HOME_COLUMNS + tuple("obs_" + n for n in observed_names)
    log = Log(path, {
        "format": LOG_FORMAT, "lane": controller.lane, "run": run_number, "official": official, "code_commit": commit,
        "clean_tree": clean, "settings": dict(controller.settings), "simulator_commit": runner.SOURCE_COMMIT,
        "python": platform.python_version(), "packages": packages, "packages_match_environment_txt": True,
        "steps": steps, "homes": list(homes), "equipment": equipment, "notes": NOTES,
        "home_columns": list(home_columns), "hour_columns": list(HOUR_COLUMNS)})
    timing = Log(timing_path(path), {"log": path.name, "columns": list(TIMING_COLUMNS)})
    controller.start(RunInfo(homes, steps, {h: dict(e) for h, e in equipment.items()},
                             lane_5_information(env, controller)))
    checks = None
    try:
        for now in range(steps):
            if env.time_step != now:
                raise RuntimeError(f"the simulator is at step {env.time_step}, expected {now}")
            state = {b.name: home_state(b, now) for b in buildings}
            row = {h: {**state[h], "step": now, "day": day_of(now), "hour": now % scorer.HOURS + 1, "home": h}
                   for h in homes}
            events, solve_seconds, days_shown = {}, None, f"1-{day_of(min(now + 1, steps - 1))}"
            seen = {h: {n: float(v) for n, v in zip(names[i], raw[i])} for i, h in enumerate(homes)}
            if now == steps - 1 and hasattr(controller, "finish"):
                checks = controller.finish(Shown(now, {h: dict(o) for h, o in seen.items()}, {}))  # no next target
            if now < steps - 1:
                asked = None
                if thermostat is not None:
                    heat = thermostat.predict(raw, deterministic=True)
                    asked = {h: float(heat[i][action_names[i].index(HEATING)]) for i, h in enumerate(homes)}
                decision = controller.act(Shown(now, {h: dict(o) for h, o in seen.items()},
                                                released_targets(target, now), None if asked is None else dict(asked)))
                battery = checked(decision.battery, homes, "battery")
                heating = checked(decision.heating, homes, "heating")
                events, solve_seconds = dict(decision.events), decision.solve_seconds
                if set(events) - set(EVENT_COLUMNS):
                    raise ValueError(f"unknown events: {sorted(set(events) - set(EVENT_COLUMNS))}")
                actions = []
                for i, h in enumerate(homes):
                    applied = {BATTERY: envelope(battery[h], seen[h], equipment[h]),
                               HEATING: min(max(heating[h], 0.0), 1.0)}
                    actions.append([applied[a] for a in action_names[i]])
                    row[h].update({"battery_action_requested": battery[h], "battery_action_applied": applied[BATTERY],
                                   "heating_action_requested": heating[h], "heating_action_applied": applied[HEATING],
                                   "shown_thermostat_heating": None if asked is None else asked[h],
                                   **{"obs_" + n: v for n, v in seen[h].items()}})
            for h in homes:
                log.write([row[h].get(c) for c in home_columns])
            hour = {"step": now, "day": day_of(now), "hour": now % scorer.HOURS + 1,
                    "floored_kwh": math.fsum(state[h]["net_floored_kwh"] for h in homes),
                    "signed_kwh": math.fsum(state[h]["net_kwh"] for h in homes),
                    "target_kwh": target[now], "target_days_shown": days_shown, **events}
            log.write([hour.get(c) for c in HOUR_COLUMNS])
            timing.write([now, solve_seconds])
            if now < steps - 1:
                raw, _, _, _, _ = env.step(actions)
    finally:
        log.close()
        timing.close()
    live = live_run(env)
    result = {"path": path, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "code_commit": commit,
              "clean_tree": clean, "equipment": equipment, **live, "score": score(live)}
    if official and score(read_log(path)) != result["score"]:
        raise RuntimeError(f"{path.name}: the score rebuilt from the log is not the live score")
    if checks is not None:
        result["checks"] = {"log": path.name, "log_sha256": result["sha256"], **checks}
        with open(check_path(path), "x", encoding="ascii", newline="\n") as f:
            f.write(json.dumps(result["checks"], indent=2, allow_nan=False) + "\n")
    return {**result, "seconds": time.perf_counter() - began}


def score(series: Mapping[str, Any], lane_1_energy_kwh: float | None = None) -> dict:
    """The scorer's full output for the series in a live run or a log."""
    r = series["run"]
    return scorer.score(r, series["target_kwh"], lane_1_energy_kwh, days=len(series["target_kwh"]) // scorer.HOURS,
                        homes=len(r.net_kwh))


def read_log(path: Path) -> dict:
    """The header, every row, and the same series a live run gives, from the log file alone."""
    with open(path, encoding="ascii") as f:
        header = json.loads(next(f))
        lines = [json.loads(line) for line in f]
    homes, steps = header["homes"], header["steps"]
    block = len(homes) + 1
    if len(lines) != steps * block:
        raise ValueError(f"{path.name}: {len(lines)} rows, expected {steps * block}")
    home_rows = [dict(zip(header["home_columns"], r)) for i, r in enumerate(lines) if i % block < len(homes)]
    hour_rows = [dict(zip(header["hour_columns"], r)) for r in lines[len(homes)::block]]
    for n, r in enumerate(home_rows):
        if (r["step"], r["home"]) != (n // len(homes), homes[n % len(homes)]):
            raise ValueError(f"{path.name}: home row {n + 1} is out of order")
    if [r["step"] for r in hour_rows] != list(range(steps)):
        raise ValueError(f"{path.name}: the neighborhood rows are out of order")

    def table(column):
        return {h: [r[column] for r in home_rows[i::len(homes)]] for i, h in enumerate(homes)}

    return {
        "header": header, "home_rows": home_rows, "hour_rows": hour_rows,
        "run": scorer.Run(net_kwh=table("net_kwh"), indoor_c=table("indoor_c"), battery_kwh=table("battery_kwh"),
                          heat_pump_kwh=table("heat_pump_kwh"), battery_soc=table("battery_soc")),
        "setpoint_c": table("heating_setpoint_c"),
        "target_kwh": [r["target_kwh"] for r in hour_rows],
    }


def score_from_log(path: Path, lane_1_energy_kwh: float | None = None) -> dict:
    """The full score, rebuilt from the log file alone."""
    return score(read_log(path), lane_1_energy_kwh)
