"""Lane 1 (PREREG.md, Amendment 1): the organizers' thermostat, battery idle."""

from __future__ import annotations

from harness import THERMOSTAT_KI, THERMOSTAT_KP, Decision


class Lane1:
    lane = 1
    needs_thermostat = True
    settings = {"thermostat": "PITemperatureController", "kp": THERMOSTAT_KP, "ki": THERMOSTAT_KI,
                "other_settings": "default", "battery": "idle"}

    def start(self, info) -> None:
        self.homes = info.homes

    def act(self, shown) -> Decision:
        return Decision(battery={h: 0.0 for h in self.homes}, heating=dict(shown.thermostat))
