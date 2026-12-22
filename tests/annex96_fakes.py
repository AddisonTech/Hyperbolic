"""A tiny stand in for the exercise's simulator: two or more homes, simple physics, the same names the harness reads.

As in the real one, step() moves the clock and then applies the actions.
"""

from __future__ import annotations

import math
from types import SimpleNamespace

NAMES = ["hour", "outdoor_dry_bulb_temperature", "outdoor_dry_bulb_temperature_predicted_1",
         "direct_solar_irradiance", "direct_solar_irradiance_predicted_1", "indoor_dry_bulb_temperature",
         "indoor_dry_bulb_temperature_heating_set_point", "solar_generation", "electrical_storage_soc",
         "net_electricity_consumption", "electrical_storage_electricity_consumption",
         "heating_electricity_consumption", "non_shiftable_load", "dhw_electricity_consumption",
         "cooling_electricity_consumption"]


class FakeHome:
    def __init__(self, name, steps, load=1.0, solar_peak=0.0, indoor=19.0, battery_kwh=10.0, battery_kw=2.5,
                 heat_pump_kw=4.0, soc=0.0):
        self.name, self.steps, self.solar_peak = name, steps, solar_peak
        zeros = [0.0] * steps
        self.load = [load + 0.25 * (t % 3) for t in range(steps)]
        self.solar_generation = [-solar_peak * max(0.0, math.sin((t % 24 - 6) / 12 * math.pi)) for t in range(steps)]
        self.indoor = [indoor] * steps
        self.net_electricity_consumption, self.battery, self.heat = list(zeros), list(zeros), list(zeros)
        self.non_shiftable_load_electricity_consumption = self.load
        self.dhw_electricity_consumption = self.cooling_electricity_consumption = zeros
        self.electrical_storage = SimpleNamespace(capacity=battery_kwh, nominal_power=battery_kw,
                                                  depth_of_discharge=1.0, soc=[soc] * steps)
        self.heating_device = SimpleNamespace(nominal_power=heat_pump_kw)
        self.pv = SimpleNamespace(nominal_power=solar_peak)
        self.weather = SimpleNamespace(outdoor_dry_bulb_temperature=[-5.0 + t % 24 / 4 for t in range(steps)])
        self.energy_simulation = SimpleNamespace(indoor_dry_bulb_temperature=self.indoor,
                                                 indoor_dry_bulb_temperature_heating_set_point=[20.0] * steps)
        self.district_load_target = None
        self.land(0, 0.0, 0.0)

    electrical_storage_electricity_consumption = property(lambda self: self.battery)
    heating_electricity_consumption = property(lambda self: self.heat)
    indoor_dry_bulb_temperature = property(lambda self: self.indoor)
    indoor_dry_bulb_temperature_heating_set_point = property(
        lambda self: self.energy_simulation.indoor_dry_bulb_temperature_heating_set_point)

    def land(self, t, battery, heating):
        store = self.electrical_storage
        if t:
            held = store.soc[t - 1] * store.capacity
            moved = max(min(battery * store.capacity, store.capacity - held, store.nominal_power),
                        -held, -store.nominal_power)
            store.soc[t] = (held + moved) / store.capacity
            self.battery[t], self.heat[t] = moved, heating * self.heating_device.nominal_power
            self.indoor[t] = self.indoor[t - 1] + 0.3 * self.heat[t] - 0.25
        self.net_electricity_consumption[t] = (self.load[t] + self.battery[t] + self.heat[t]
                                               + self.solar_generation[t])

    def observe(self, t):
        outdoor = self.weather.outdoor_dry_bulb_temperature
        return [t % 24 + 1, outdoor[t], outdoor[min(t + 6, self.steps - 1)], 0.0, 0.0, self.indoor[t], 20.0,
                -self.solar_generation[t], self.electrical_storage.soc[t], self.net_electricity_consumption[t],
                self.battery[t], self.heat[t], self.load[t], 0.0, 0.0]


class FakeEnv:
    """Targets are 10 kWh an hour on day 1, 20 on day 2 and so on, so a value names its day."""

    def __init__(self, homes=None, days=2, target=None):
        steps = days * 24
        self.buildings = homes or [FakeHome("a", steps), FakeHome("b", steps, load=2.0, solar_peak=6.0, soc=0.5)]
        target = target or [10.0 * (t // 24 + 1) for t in range(steps)]
        for b in self.buildings:
            b.district_load_target = SimpleNamespace(district_load_target=target)
        self.steps, self.time_step, self.landed = steps, 0, []
        self.observation_names = [NAMES for _ in self.buildings]
        self.action_names = [["electrical_storage", "heating_device"] for _ in self.buildings]

    def observations(self):
        return [b.observe(self.time_step) for b in self.buildings]

    def reset(self):
        return self.observations(), {}

    def step(self, actions):
        self.time_step += 1
        assert self.time_step < self.steps, "the fake was stepped past its last hour"
        self.landed.append(actions)
        for b, (battery, heating) in zip(self.buildings, actions):
            b.land(self.time_step, battery, heating)
        return self.observations(), None, self.time_step == self.steps - 1, False, {}


class FakeThermostat:
    """Full heating in proportion to how far a home is below its setpoint."""

    def __init__(self, env):
        self.at = NAMES.index("indoor_dry_bulb_temperature")

    def reset(self):
        pass

    def predict(self, observations, deterministic=None):
        return [[0.11, min(max((20.0 - o[self.at]) / 4, 0.0), 1.0)] for o in observations]
