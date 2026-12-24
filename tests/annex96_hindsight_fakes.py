"""What a process of the hindsight diagnostic starts in the tests: made up homes in place of the simulator. A process
imports this file by name, so everything a test replaces in the harness is replaced here as well."""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [p for p in (str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent))
                if p not in sys.path]

import annex96_lane5_fakes as fakes  # noqa: E402
import harness  # noqa: E402
from annex96_fakes import NAMES  # noqa: E402
from test_annex96_lane3 import parameters  # noqa: E402

DAYS = 3


class Thermostat:
    """Like the organizers': it holds the simulator, a random ID and a running sum of past errors."""

    def __init__(self, env):
        self.env, self.at, self._Environment__uid = env, NAMES.index("indoor_dry_bulb_temperature"), uuid.uuid4().hex
        self.metadata = [{"uid": uuid.uuid4().hex, "name": b.name} for b in env.buildings]

    def reset(self):
        self.sums = {}

    def predict(self, observations, deterministic=None):
        out = []
        for i, o in enumerate(observations):
            self.sums[i] = max(min(self.sums.get(i, 0.0) + 21.0 - o[self.at], 10.0), -10.0)
            out.append([0.11, min(max(0.1 * (21.0 - o[self.at]) + 0.05 * self.sums[i], 0.0), 1.0)])
        return out


def replace_in_the_harness():
    harness.installed_packages = lambda: {}
    harness.code_state = lambda: ("0" * 40, True)
    harness.build_thermostat = Thermostat


def make():
    """The homes and lane 3's parameters for them."""
    replace_in_the_harness()
    env = fakes.neighborhood(DAYS)
    for b in env.buildings:
        b._Environment__uid = uuid.uuid4().hex
    return env, parameters()
