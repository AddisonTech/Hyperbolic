"""The four runs that show lane 3's models large and long changes in heating (lane3_design.md, i).

    python annex96/tools/identify_lane3.py --write-list
    python annex96/tools/identify_lane3.py

The list is written and committed first. Each home follows its thermostat, changed at random in blocks of hours, and
its battery is moved at random. The heating floor and the envelope apply. These runs are used to fit and to check
models. No setting is chosen from them and they are not scored here. A recorded run is never made again.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "tools")]

import harness  # noqa: E402
from mpc import heating_floor  # noqa: E402

LIST = HERE / "lane3_identification.json"
RULES = {"heating_block_hours": [1, 6], "battery_block_hours": [1, 4], "share_of_heating_blocks_left_alone": 0.5}
RUNS = [{"name": f"lane3_identification_{seed}", "heating": heating, "seed": seed, "log_sha256": None}
        for seed, heating in ((1, "add"), (2, "add"), (3, "cut"), (4, "either"))]


def blocks(rng: np.random.Generator, steps: int, longest: int, draw) -> list:
    """`steps` values that hold for 1 to `longest` hours at a time."""
    out = []
    while len(out) < steps:
        out += [draw()] * int(rng.integers(1, longest + 1))
    return out[:steps]


class Identification:
    """Not a lane. `heating`: add (a random part of the power left), cut (the request times a random share) or
    either."""

    lane = "identification"
    needs_thermostat = True

    def __init__(self, heating: str, seed: int):
        self.heating, self.seed = heating, seed
        self.settings = {"heating": heating, "seed": seed, **RULES}

    def start(self, info) -> None:
        self.info, self.changes, self.moves = info, {}, {}
        for i, home in enumerate(info.homes):  # every home has a sequence of its own
            rng = np.random.default_rng([self.seed, i])

            def change():
                kind = self.heating if self.heating != "either" else ("add", "cut")[int(rng.integers(2))]
                alone = rng.random() < RULES["share_of_heating_blocks_left_alone"]
                share = float(rng.random())
                return ("add", 0.0) if alone else (kind, share)

            limit = harness.battery_limit(info.equipment[home])
            self.changes[home] = blocks(rng, info.steps, RULES["heating_block_hours"][1], change)
            self.moves[home] = blocks(rng, info.steps, RULES["battery_block_hours"][1],
                                      lambda: float(rng.uniform(-limit, limit)))

    def act(self, shown) -> harness.Decision:
        battery, heating = {}, {}
        for home, seen in shown.observations.items():
            asked, (kind, share) = shown.thermostat[home], self.changes[home][shown.step]
            wanted = asked + share * (1 - asked) if kind == "add" else asked * share
            heating[home] = float(heating_floor(wanted, asked, seen["indoor_dry_bulb_temperature"]))
            battery[home] = harness.envelope(self.moves[home][shown.step], seen, self.info.equipment[home])
        return harness.Decision(battery, heating)


def one(entry: dict) -> str:
    controller = Identification(entry["heating"], entry["seed"])
    return harness.run(controller, harness.RUNS / f"{entry['name']}.jsonl")["sha256"]


def save(content: dict) -> None:
    LIST.write_bytes((json.dumps(content, indent=2) + "\n").encode())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--write-list", action="store_true")
    if parser.parse_args().write_list:
        if LIST.exists():
            raise SystemExit("the list is written already")
        save({"rules": RULES, "code_commit": None, "runs": RUNS})
        return 0
    content = json.loads(LIST.read_text())
    if content["rules"] != RULES or any(r["log_sha256"] for r in content["runs"]):
        raise SystemExit("the rules have changed, or the runs are recorded already")
    commit, clean = harness.code_state()
    if not clean:
        raise SystemExit("commit the list and the code first")
    with ProcessPoolExecutor(max_workers=len(RUNS)) as pool:
        for entry, sha256 in zip(content["runs"], pool.map(one, content["runs"])):
            entry["log_sha256"] = sha256
    content["code_commit"] = commit
    save(content)
    print("\n".join(f"{r['name']} {r['log_sha256']}" for r in content["runs"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
