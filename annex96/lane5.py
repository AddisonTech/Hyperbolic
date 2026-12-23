"""Lane 5 (lane3_design.md, h): lane 3's optimizer, given the real future and copies of the simulator's own home models.

It is a perfect information and model benchmark. It is not a contestant. The optimizer, the frozen settings, the
thermostat's law, the heating floor and the fallback are lane 3's, and there is nothing here to tune. What differs is
the View: the real future in place of forecasts, the simulator's networks and batteries in place of fits, and error
sizes of zero, since the simulator's own models are not wrong.

Two sets of copies are kept apart:

  - the lasting ones, one Home a home. They start at step 0 and are moved forward once an hour, with the action that
    was taken. They are never read again from the simulator. Each hour, the last one included, they are compared with
    what the lane is shown, and a difference over TOLERANCE stops the run
  - the trial ones, copies of those copies. Every plan the optimizer tries runs on them

The information holds the whole run. The optimizer is handed only the hours inside its horizon.

Lane 5 does not run until lane5_proof.json says that the replay check has passed with the code as it is now
(tools/prove_lane5.py).
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np
import torch

from harness import HEAT_INPUT, INDOOR_INPUT, WARM_UP_STEPS, Decision, envelope
from lane3 import FROZEN, PARAMETERS
from mpc import HORIZON, Law, Planner, View

HERE = Path(__file__).resolve().parent
PROOF = HERE / "lane5_proof.json"
PROVEN_FILES = ("harness.py", "lane5.py")  # where the copies are made and where they are moved forward
TOLERANCE = 1e-6


def code_hash(files: Sequence[str] = PROVEN_FILES) -> str:
    """Of the files the replay proves, whatever line endings git gave them here."""
    return hashlib.sha256(b"".join((HERE / f).read_bytes().replace(b"\r\n", b"\n") for f in files)).hexdigest()


def replay_has_passed(path: Path = PROOF) -> bool:
    if not path.exists():
        return False
    replay = json.loads(path.read_text()).get("replay", {})
    return replay.get("passed") is True and replay.get("code_sha256") == code_hash()


class Home:
    """One home's lasting copies: its network, its heat pump and its battery, moved forward an hour at a time."""

    def __init__(self, models, indoor_at_start: float):
        self.network, self.heat_pump, self.battery = copy.deepcopy((models.network, models.heat_pump, models.battery))
        names = self.network.input_observation_names
        self.heat_at, self.indoor_at = names.index(HEAT_INPUT), names.index(INDOOR_INPUT)
        self.low, self.high = self.network.input_normalization_minimum, self.network.input_normalization_maximum
        self.indoor = float(indoor_at_start)

    @property
    def charge(self) -> float:
        return float(self.battery.soc[self.battery.time_step])

    def scaled(self, column: int, value) -> float:
        return (value - self.low[column]) / (self.high[column] - self.low[column])

    def advance(self, battery_action: float, heating_action: float, outdoor, inputs: np.ndarray, given_heat=None,
                given_indoor=None) -> None:
        """The hour an action lands in, in the simulator's own steps and precision (citylearn/building.py).

        outdoor and inputs are that hour's. given_heat is the heat delivered whatever is asked, in steps 1 to 14, and
        given_indoor is the data file's temperature, until the network has the hours it looks back on.
        """
        battery, pump, network = self.battery, self.heat_pump, self.network
        battery.next_time_step()
        battery.charge(min(battery_action * battery.capacity, math.inf))
        pump.next_time_step()
        heat = given_heat
        if heat is None:
            heat = np.float32(pump.get_max_output_power(outdoor, heating=True,
                                                        max_electric_power=heating_action * pump.nominal_power))
        given = min(heat, pump.get_max_output_power(outdoor, heating=True, max_electric_power=math.inf))
        pump.update_electricity_consumption(max(0.0, pump.get_input_power(given, outdoor, heating=True)))

        row = inputs.tolist()
        row[self.heat_at] = self.scaled(self.heat_at, heat)
        row[self.indoor_at] = None if given_indoor is None else self.scaled(self.indoor_at, given_indoor)
        window = [past[-network.lookback:] + [now] for past, now in zip(network._model_input, row)]
        network._model_input = window
        if window[self.heat_at][0] is None:
            self.indoor = float(given_indoor)
            return
        shown = np.array([past[:-1] if i == self.indoor_at else past[1:] for i, past in enumerate(window)], "float32")
        out, hidden = network(torch.tensor(shown.T)[None], tuple(h.data for h in network._hidden_state))
        network._hidden_state = tuple(h.detach() for h in hidden)
        window[self.indoor_at][-1] = out.item()
        low, high = self.low[self.indoor_at], self.high[self.indoor_at]
        self.indoor = (out * (high - low) + low).item()


class Temperature:
    """The networks rolled along many plans at once, from the lasting copies' memory. A state is, for every plan and
    home, the scaled temperatures and heat the network looks back on, and the network's running memory."""

    def __init__(self, homes: Sequence[Home], networks: Sequence, now: int, inputs: np.ndarray, indoor: np.ndarray):
        """inputs: homes x hours ahead x the network's inputs. indoor: homes x hours ahead, used only in the hours
        before the network takes over."""
        first = homes[0]
        self.networks, self.now, self.given = networks, now, indoor
        self.heat_at, self.indoor_at, self.lookback = first.heat_at, first.indoor_at, first.network.lookback
        self.low, self.span = (np.array([[f(h, i) for h in homes] for i in (self.heat_at, self.indoor_at)], float)
                               for f in (lambda h, i: h.low[i], lambda h, i: h.high[i] - h.low[i]))
        past = np.array([h.network._model_input for h in homes], float).transpose(0, 2, 1)[:, -self.lookback:]
        self.rows = np.concatenate([past, inputs], 1)
        self.first = (past[:, :, self.indoor_at], past[:, 1:, self.heat_at],
                      [tuple(m.detach().clone() for m in h.network._hidden_state) for h in homes])

    def start(self):
        return self.first

    def step(self, state, k: int, delivered: np.ndarray):
        warm, heat, memory = state
        plans, homes = delivered.shape
        warm = np.broadcast_to(warm, (plans, homes, self.lookback))
        heat = np.broadcast_to(heat, (plans, homes, self.lookback - 1))
        heat = np.concatenate([heat, ((delivered - self.low[0]) / self.span[0])[:, :, None]], 2)
        if self.now + 1 + k < WARM_UP_STEPS:
            value = np.broadcast_to(self.given[:, k], (plans, homes))
            scaled = (value - self.low[1]) / self.span[1]
        else:
            seen = np.empty((homes, plans, self.lookback, self.rows.shape[2]), "float32")
            seen[:] = self.rows[:, None, k + 1:k + 1 + self.lookback]
            seen[..., self.heat_at], seen[..., self.indoor_at] = heat.swapaxes(0, 1), warm.swapaxes(0, 1)
            scaled, after = np.empty((plans, homes)), []
            with torch.no_grad():
                for i, network in enumerate(self.networks):
                    held = memory[i]
                    if held[0].shape[1] != plans:
                        held = tuple(m.expand(-1, plans, -1).contiguous() for m in held)
                    out, held = network(torch.from_numpy(seen[i]), held)
                    scaled[:, i] = out[:, 0].numpy()
                    after.append(held)
            memory, value = after, scaled * self.span[1] + self.low[1]
        return (np.concatenate([warm[:, :, 1:], scaled[:, :, None]], 2), heat[:, :, 1:], memory), value


class Battery:
    """The simulator's own batteries, asked about one hour at a time. A state is the charge as a fraction, the latest
    efficiency and the capacity left after wear, which are all the simulator's battery carries from hour to hour.

    The simulator takes the efficiency from what was asked, also when less could move. The optimizer sends what moved.
    So where a limit cut the energy, the hour is worked out again for what would be sent."""

    def __init__(self, homes: Sequence[Home], trials: Sequence):
        self.trials = trials
        self.carried = [np.array([getattr(h.battery, n)[-1] for h in homes], float)
                        for n in ("efficiency_history", "capacity_history")]

    def at(self, charge: np.ndarray):
        return charge, *(np.broadcast_to(v, np.shape(charge)) for v in self.carried)

    def step(self, state, asked: np.ndarray):
        shape, homes = asked.shape, len(self.trials)
        given = [np.broadcast_to(v, shape).reshape(-1, homes).T.tolist() for v in (*state, asked)]
        out = np.empty((4, homes, len(given[0][0])))
        for i, b in enumerate(self.trials):
            b.time_step = 1
            soc, balance, used = b.soc, b.energy_balance, b.electricity_consumption
            for j, (charge, efficiency, capacity, energy) in enumerate(zip(*(v[i] for v in given))):
                soc[0] = charge
                for _ in range(2):
                    used[1] = 0.0
                    b._efficiency_history, b._capacity_history = [efficiency], [capacity]
                    b.charge(energy)
                    if abs(energy - balance[1]) <= TOLERANCE:
                        break
                    energy = float(balance[1])
                out[:, i, j] = soc[1], b._efficiency_history[-1], b._capacity_history[-1], balance[1]
        charge, efficiency, capacity, moved = (v.T.reshape(shape) for v in out)
        return (charge, efficiency, capacity), charge, moved


class Lane5:
    lane = 5
    needs_thermostat = True

    def __init__(self, parameters: Mapping | None = None, batteries_only: bool = False, **settings: float):
        """The settings are lane 3's frozen ones. Only tests on made up homes give others."""
        parameters = parameters if parameters is not None else json.loads(PARAMETERS.read_text())
        self.planner = Planner(settings or FROZEN, Law(**parameters["thermostat"]), batteries_only)
        self.settings = {**self.planner.settings, "batteries_only": self.planner.batteries_only}

    def start(self, info) -> None:
        if not replay_has_passed():
            raise RuntimeError("lane 5 does not run before the replay check has passed with this code")
        self.begin(info)

    def begin(self, info) -> None:
        """Everything but the check that the replay has passed. The replay itself starts here."""
        future = self.future = info.lane_5_information
        if future is None or future.models is None:
            raise ValueError("lane 5 was not given its information")
        self.names, self.steps, self.equipment = info.homes, info.steps, info.equipment
        if len({tuple(m.network.input_observation_names) for m in future.models}) != 1:
            raise ValueError("the homes' networks do not take the same inputs")
        self.planner.start(info)
        self.homes = [Home(m, t) for m, t in zip(future.models, future.warm_up_indoor[:, 0])]
        self.trials = copy.deepcopy([(h.network, h.battery) for h in self.homes])
        self.now, self.hours_compared, self.largest_difference = 0, 0, {"indoor_c": 0.0, "battery_soc": 0.0}

    def act(self, shown) -> Decision:
        if shown.step:
            self.advance(*self.taken)
        self.compare(shown)
        decision = self.planner.decide(shown, self.view(shown.step))
        self.taken = ({h: envelope(decision.battery[h], shown.observations[h], self.equipment[h]) for h in self.names},
                      {h: min(max(decision.heating[h], 0.0), 1.0) for h in self.names})
        return decision

    def finish(self, shown) -> dict:
        """The last hour, in which the last action has landed and nothing is left to decide. Returns what the copies
        were compared with over the run and by how much they were off."""
        self.advance(*self.taken)
        self.compare(shown)
        return {"hours_compared": self.hours_compared, "homes": len(self.names),
                "largest_difference": dict(self.largest_difference), "tolerance": TOLERANCE}

    def advance(self, battery: Mapping[str, float], heating: Mapping[str, float]) -> None:
        """Move the lasting copies into the next hour with the actions that were taken."""
        self.now += 1
        t, f = self.now, self.future
        for i, (name, home) in enumerate(zip(self.names, self.homes)):
            home.advance(battery[name], heating[name], f.outdoor[t], f.inputs[i, t],
                         f.warm_up_heat[i, t] if t <= WARM_UP_STEPS else None,
                         f.warm_up_indoor[i, t] if t < WARM_UP_STEPS else None)

    def compare(self, shown) -> None:
        """The lasting copies against what is shown. They are never corrected: too large a difference ends the run."""
        if shown.step != self.now:
            raise RuntimeError(f"lane 5's copies are at step {self.now} and the run is at {shown.step}")
        for name, home in zip(self.names, self.homes):
            seen = shown.observations[name]
            for what, own, real in (("indoor_c", home.indoor, seen["indoor_dry_bulb_temperature"]),
                                    ("battery_soc", home.charge, seen["electrical_storage_soc"])):
                gap = abs(own - real)
                self.largest_difference[what] = max(self.largest_difference[what], gap)
                if not gap <= TOLERANCE:
                    raise RuntimeError(f"step {self.now}, {name}: lane 5's {what} is off by {gap}")
        self.hours_compared += 1

    def view(self, now: int) -> View:
        """The hours inside the horizon, copied out, and nothing past them."""
        f, homes, hours = self.future, len(self.names), min(HORIZON, self.steps - 1 - now)
        ahead = slice(now + 1, now + 1 + hours)

        def warm_up(table):  # empty once the warm up is over
            out = np.zeros((homes, hours))
            left = table[:, ahead]
            out[:, :left.shape[1]] = left
            return out

        networks, batteries = zip(*self.trials)
        return View(
            other=f.other[:, ahead].copy(), solar=f.solar[:, ahead].copy(), setpoint=f.setpoint[:, ahead].copy(),
            target=f.target[ahead].copy(), released=np.ones(hours, bool),
            cop=np.stack([h.heat_pump.get_cop(f.outdoor[ahead], heating=True) for h in self.homes]).astype(float),
            warm_up_heat=warm_up(f.warm_up_electricity),
            error_high=np.zeros((homes, HORIZON)), error_low=np.zeros((homes, HORIZON)),
            miss=np.zeros(homes), usable=np.ones(homes, bool),
            temperature=Temperature(self.homes, networks, now, f.inputs[:, ahead].copy(), warm_up(f.warm_up_indoor)),
            battery=Battery(self.homes, batteries))
