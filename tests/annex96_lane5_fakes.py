"""Made up homes that carry hidden state like the exercise's: a small network with a memory and an input window, a
battery whose efficiency and wear follow it from hour to hour, and a heat pump with a COP. No simulator."""

from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import torch

from annex96_fakes import NAMES, FakeEnv, FakeHome

LOOKBACK = 13
INPUTS = ["month_sin", "month_cos", "day_type_sin", "day_type_cos", "hour_sin", "hour_cos", "cooling_demand",
          "heating_demand", "direct_solar_irradiance", "diffuse_solar_irradiance", "outdoor_dry_bulb_temperature",
          "occupant_count", "indoor_dry_bulb_temperature"]
LOW = [-1.0] * 6 + [0.0, 0.0, 0.0, 0.0, -20.0, 0.0, 0.0]
HIGH = [1.0] * 6 + [10.0, 12.0, 800.0, 300.0, 30.0, 3.0, 40.0]
MORE_NAMES = ["heating_demand"] + [f"{n}_predicted_{i}" for n in ("outdoor_dry_bulb_temperature",
                                                                 "direct_solar_irradiance") for i in (2, 3)]


class Encoder:
    def __init__(self, x_max):
        self.x_max = x_max

    def __mul__(self, x):
        return np.array([math.sin(2 * math.pi * x / self.x_max), math.cos(2 * math.pi * x / self.x_max)])


class Network(torch.nn.Module):
    def __init__(self, seed):
        super().__init__()
        self.input_observation_names, self.lookback = list(INPUTS), LOOKBACK
        self.input_normalization_minimum, self.input_normalization_maximum = list(LOW), list(HIGH)
        self.lstm, self.linear = torch.nn.LSTM(len(INPUTS), 4, 2, batch_first=True), torch.nn.Linear(4, 1)
        made = torch.Generator().manual_seed(seed)
        with torch.no_grad():
            for p in self.parameters():
                p.copy_(0.3 * torch.randn(p.shape, generator=made))
            self.linear.bias.fill_(0.52)
        self._hidden_state = (torch.zeros(2, 1, 4), torch.zeros(2, 1, 4))
        self._model_input = [[None] * (LOOKBACK + 1) for _ in INPUTS]

    def forward(self, x, h):
        out, h = self.lstm(x, h)
        return self.linear(out[:, -1]), h


class Clocked:
    time_step = 0

    def next_time_step(self):
        self.time_step += 1


class Battery(Clocked):
    def __init__(self, steps, capacity=10.0, nominal_power=2.5, soc=0.0):
        self.capacity, self.nominal_power, self.depth_of_discharge = capacity, nominal_power, 0.9
        self.soc, self.energy_balance, self.electricity_consumption = (np.zeros(steps, "float32") for _ in range(3))
        self.soc[0] = soc
        self._efficiency_history, self._capacity_history = [0.9], [capacity]

    efficiency_history = property(lambda self: self._efficiency_history)
    capacity_history = property(lambda self: self._capacity_history)

    def charge(self, energy):
        before = self.soc[self.time_step - 1] * self.capacity * 0.999
        most = self.nominal_power * min(1.0, 1.4 - self.soc[self.time_step - 1])
        asked = min(abs(energy), most)  # the efficiency follows what was asked, as in the simulator
        if energy >= 0:
            energy = min(energy, most, max(self._capacity_history[-1] - before, 0))
        else:  # limited by the efficiency of the hour before, as in the simulator
            energy = max(energy, -most, -max(before - 1.0, 0) * self._efficiency_history[-1])
        efficiency = 0.95 - 0.1 * asked / self.nominal_power
        self._efficiency_history.append(efficiency)
        after = before + (energy * efficiency if energy >= 0 else energy / efficiency)
        self.soc[self.time_step], self.energy_balance[self.time_step] = after / self.capacity, energy
        self.electricity_consumption[self.time_step] += self.energy_balance[self.time_step]
        self._capacity_history.append(self._capacity_history[-1] - 1e-4 * abs(energy))


class HeatPump(Clocked):
    def __init__(self, steps, nominal_power=4.0):
        self.nominal_power, self.electricity_consumption = nominal_power, np.zeros(steps, "float32")

    def get_cop(self, outdoor, heating):
        return 3.0 + 0.05 * np.array(outdoor)

    def get_max_output_power(self, outdoor, heating, max_electric_power):
        return min(max_electric_power, self.nominal_power) * self.get_cop(outdoor, heating)

    def get_input_power(self, output, outdoor, heating):
        return output / self.get_cop(outdoor, heating)

    def update_electricity_consumption(self, used):
        self.electricity_consumption[self.time_step] += used


class Plain(Clocked):
    """A device with one efficiency and a highest power, for cooling and hot water."""

    def __init__(self, efficiency, nominal_power):
        self.efficiency, self.nominal_power = efficiency, nominal_power

    def get_max_output_power(self, *weather, max_electric_power, **mode):
        return min(max_electric_power, self.nominal_power) * self.efficiency

    def get_input_power(self, output, *weather, **mode):
        return output / self.efficiency


class Home(FakeHome):
    """The physics is written out here a second time, apart from lane5.py."""

    def __init__(self, name, steps, seed=0, solar_peak=0.0, load=1.0, soc=0.0):
        self.pump, self.store = HeatPump(steps), Battery(steps, soc=soc)
        super().__init__(name, steps, load=load, solar_peak=solar_peak, soc=soc)
        hours = np.arange(steps)
        self.electrical_storage, self.heating_device = self.store, self.pump
        self.dynamics = Network(seed)
        self.pv = SimpleNamespace(nominal_power=solar_peak, get_generation=lambda per_kw: per_kw * solar_peak)
        self.dhw_device, self.cooling_device = Plain(0.8, 5.0), Plain(4.0, 0.5)
        sun = np.maximum(np.sin((hours % 24 - 6) / 12 * np.pi), 0)
        self.weather = SimpleNamespace(
            outdoor_dry_bulb_temperature=(-5.0 + hours % 24 / 4).astype("float32"),
            direct_solar_irradiance=(500 * sun).astype("float32"),
            diffuse_solar_irradiance=(100 * sun).astype("float32"))
        self.energy_simulation = SimpleNamespace(
            month=np.ones(steps, int), day_type=hours // 24 % 7 + 1, hour=hours % 24 + 1,
            cooling_demand=np.where(hours % 7 == 3, 3.0, 0.0).astype("float32"), occupant_count=(hours % 3).astype("float32"),
            hvac_mode=np.full(steps, 3), heating_demand=(2 + hours % 4).astype("float32"),
            indoor_dry_bulb_temperature=(20.5 + hours % 5 / 10).astype("float32"),
            indoor_dry_bulb_temperature_heating_set_point=np.full(steps, 21.0, "float32"),
            non_shiftable_load=np.array(self.load, "float32"), dhw_demand=np.zeros(steps, "float32"),
            solar_generation=sun.astype("float32"))
        # The unit gives at most 2 of the 3 asked for, for 0.5 of electricity. The network is told 2.
        self.cold = np.minimum(self.energy_simulation.cooling_demand, 2.0)
        self.cooling_electricity_consumption = self.cold / 4
        self.solar_generation = -sun.astype("float32") * solar_peak
        self.indoor = self.energy_simulation.indoor_dry_bulb_temperature
        self.heat = self.pump.electricity_consumption
        self.battery = self.store.electricity_consumption
        self.heat[0] = self.energy_simulation.heating_demand[0] / self.pump.get_cop(-5.0, True)
        self.net_electricity_consumption = np.zeros(steps, "float32")
        self.meter(0)

    @staticmethod
    def get_periodic_observation_metadata():
        return {"hour": range(1, 25), "day_type": range(1, 8), "month": range(1, 13)}

    def meter(self, t):
        self.net_electricity_consumption[t] = (self.load[t] + self.battery[t] + self.heat[t]
                                               + self.solar_generation[t] + self.cooling_electricity_consumption[t])

    def land(self, t, battery, heating):
        if not t:
            return
        data, network = self.energy_simulation, self.dynamics
        self.store.next_time_step()
        self.store.charge(battery * self.store.capacity)
        self.pump.next_time_step()
        outdoor = self.weather.outdoor_dry_bulb_temperature[t]
        if t > 14:
            data.heating_demand[t] = heating * self.pump.nominal_power * self.pump.get_cop(outdoor, True)
        self.pump.electricity_consumption[t] = data.heating_demand[t] / self.pump.get_cop(outdoor, True)
        turns = [f(2 * math.pi * v / top) for v, top in ((1, 12), (data.day_type[t], 7), (data.hour[t], 24))
                 for f in (math.sin, math.cos)]
        row = [*turns, self.cold[t], data.heating_demand[t], self.weather.direct_solar_irradiance[t],
               self.weather.diffuse_solar_irradiance[t], outdoor, data.occupant_count[t], self.indoor[t]]
        network._model_input = [w[1:] + [(v - low) / (high - low)] for w, v, low, high in
                                zip(network._model_input, row, LOW, HIGH)]
        if t >= 14:
            window = [w[:-1] if i == len(INPUTS) - 1 else w[1:] for i, w in enumerate(network._model_input)]
            x = torch.tensor(np.array(window, "float32").T)[None]
            out, network._hidden_state = network(x, tuple(h.data for h in network._hidden_state))
            network._model_input[-1][-1] = out.item()
            self.indoor[t] = (out * 40.0 + 0.0).item()
        self.meter(t)

    def observe(self, t):
        outdoor, sun = self.weather.outdoor_dry_bulb_temperature, self.weather.direct_solar_irradiance

        def later(series, lead):
            return series[min(t + lead, self.steps - 1)]

        return [t % 24 + 1, outdoor[t], later(outdoor, 6), sun[t], later(sun, 6), self.indoor[t],
                self.energy_simulation.indoor_dry_bulb_temperature_heating_set_point[t], -self.solar_generation[t],
                self.store.soc[t], self.net_electricity_consumption[t], self.battery[t], self.heat[t], self.load[t],
                0.0, self.cooling_electricity_consumption[t], self.energy_simulation.heating_demand[t], later(outdoor, 12), later(outdoor, 24),
                later(sun, 12), later(sun, 24)]


def neighborhood(days=2):
    """Two homes, one with solar and a half full battery. Targets sit among the loads so that there is work to do."""
    steps = days * 24
    env = FakeEnv([Home("a", steps, seed=1), Home("b", steps, seed=2, load=2.0, solar_peak=6.0, soc=0.5)], days,
                  target=[5.0 + t // 24 for t in range(steps)])
    env.observation_names = [NAMES + MORE_NAMES for _ in env.buildings]
    return env
