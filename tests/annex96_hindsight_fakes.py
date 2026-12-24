"""What a process of the hindsight diagnostic starts in the tests: made up homes in place of the simulator. A process
imports this file by name, so everything a test replaces in the harness is replaced here as well."""

from __future__ import annotations

import json
import random
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [p for p in (str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent))
                if p not in sys.path]

import annex96_lane5_fakes as fakes  # noqa: E402
import harness  # noqa: E402
import numpy as np  # noqa: E402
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


class UnusedTank:
    """Like the simulator's stand-in for a device that a home does not have: it draws a seed from Python's random
    generator and its numbers from that seed, and nothing reads them."""

    def __init__(self):
        self.random_seed = random.randint(0, 100_000_000)
        self.efficiency = np.random.RandomState(self.random_seed).uniform(0.9, 0.98)


def start(notes=None):
    """In place of runner.start(). With a folder for notes it writes down whether the generator was as random.seed(0)
    leaves it when the building began, and which functions of the tool asked for it."""
    if notes is not None:
        asked, frame = [], sys._getframe(1)
        while frame:
            if Path(frame.f_code.co_filename).name == "run_hindsight.py":
                asked.append(frame.f_code.co_name)
            frame = frame.f_back
        seeded = random.getstate() == random.Random(0).getstate()
        (Path(notes) / f"{uuid.uuid4().hex}.json").write_text(json.dumps({"seeded": seeded, "asked": asked}))
    env, _ = make()
    for b in env.buildings:
        b.unused_tank = UnusedTank()
    return env


def make_unseeded():
    """Homes with devices that draw random values, built without the tool's january()."""
    replace_in_the_harness()
    return start(), parameters()


def make_by_january(notes=None):
    """The same homes, built through the tool's own january()."""
    import run_hindsight as tool

    replace_in_the_harness()
    tool.runner.start = lambda: start(notes)
    return tool.january()[0], parameters()
