"""The proofs lane 5 has to pass before it is run (lane3_design.md, h). lane5_proof.json: calculated numbers only.

    python annex96/tools/prove_lane5.py replay
    python annex96/tools/prove_lane5.py stretch
    python annex96/tools/prove_lane5.py diagnostic

replay   Lane 5's copies start at the first hour and are fed the actions recorded in the official logs of lanes 1 and
         2. They are carried forward on their own state alone. Every home's indoor temperature and charge has to come
         out within 0.000001 in all 744 hours. The simulator is started for its models and is never stepped. The
         network weights are also compared with the model files, whose hashes runner.py has checked.
stretch  The first hours of a real lane 5 run, twice at the same time, logged outside the official folder. Each hour
         it compares the copies with the simulator, takes fingerprints of the live simulator, the lasting copies and
         the random states before and after the optimizer tries its plans, and times the decision.
diagnostic  The first hours of the declared diagnostic run, twice at the same time, to see that it runs. Not lane 5 and
         not a result: no score is worked out, and all it says is how many decisions solved and whether the logs agree.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "tools")]

import harness  # noqa: E402
import lane5  # noqa: E402
import runner  # noqa: E402
from diagnostic import RealFuture  # noqa: E402
from fingerprint import fingerprint, random_states, shared  # noqa: E402
from lane3 import FROZEN  # noqa: E402
from tune_lane3 import peak_memory_mb  # noqa: E402

RESULTS = HERE / "january_results.json"
STRETCH_HOURS = 40  # the first 14 are easier: the networks have not taken over
FOLDER = harness.RUNS / "lane5_proof"
CHECKED = ("indoor_c", "battery_soc")  # what has to agree. The others are reported beside them


# The replay

def replay(log: dict, env, parameters=None) -> dict:
    """Feeds a log's applied actions to lane 5's copies, from the first hour to the last."""
    header, names = log["header"], log["header"]["homes"]
    env.reset()
    controller = lane5.Lane5(parameters)
    equipment = {b.name: harness.read_equipment(b) for b in env.buildings}
    if [b.name for b in env.buildings] != names or equipment != header["equipment"]:
        raise RuntimeError("the simulator's homes are not the log's")
    controller.begin(harness.RunInfo(tuple(names), header["steps"], equipment,
                                     harness.lane_5_information(env, controller)))
    untouched, future = fingerprint(env), controller.future
    largest, by_home = {}, {what: dict.fromkeys(names, 0.0) for what in CHECKED}

    def compare(what, home, own, recorded):
        gap = abs(float(own) - recorded)
        largest[what] = max(largest.get(what, 0.0), gap if math.isfinite(gap) else math.inf)
        if what in by_home:
            by_home[what][home] = max(by_home[what][home], gap)

    for step in range(header["steps"]):
        rows = log["home_rows"][step * len(names):(step + 1) * len(names)]
        if step:
            controller.advance({r["home"]: r["battery_action_applied"] for r in before},
                               {r["home"]: r["heating_action_applied"] for r in before})
        for i, (r, own) in enumerate(zip(rows, controller.homes)):
            compare("indoor_c", r["home"], own.indoor, r["indoor_c"])
            compare("battery_soc", r["home"], own.charge, r["battery_soc"])
            if step:
                compare("heat_pump_kwh", r["home"], own.heat_pump.electricity_consumption[step], r["heat_pump_kwh"])
                compare("battery_kwh", r["home"], own.battery.electricity_consumption[step], r["battery_kwh"])
            compare("other_load_kwh", r["home"], future.other[i, step], r["other_load_kwh"])
            compare("solar_generation_kwh", r["home"], future.solar[i, step], r["solar_generation_kwh"])
            compare("heating_setpoint_c", r["home"], future.setpoint[i, step], r["heating_setpoint_c"])
            compare("outdoor_c", r["home"], future.outdoor[step], r["outdoor_c"])
        before = rows
    return {"hours": header["steps"], "homes": len(names), "largest_difference": largest,
            "worst_home": {what: max(v.values()) for what, v in by_home.items()},
            "simulator_untouched": fingerprint(env) == untouched}


def replay_passes(found: dict, hours: int = 744, homes: int = 25) -> bool:
    return (found["hours"], found["homes"]) == (hours, homes) and found["simulator_untouched"] and all(
        found["largest_difference"][what] <= lane5.TOLERANCE for what in CHECKED)


def weights_differ(env) -> int:
    """How many tensors in lane 5's networks are not those in the January model files, or not the simulator's class."""
    import torch
    from citylearn.dynamics import LSTMDynamics

    different = 0
    for b, m in zip(env.buildings, harness.lane_5_information(env, lane5.Lane5()).models):
        name = Path(b.dynamics.filepath).name
        stored = torch.load(runner.JANUARY / name)
        stored = stored.get("model_state_dict", stored)  # the files hold it either way
        own = m.network.state_dict()
        different += type(m.network) is not LSTMDynamics or set(own) != set(stored)
        different += sum(not torch.equal(own[k], stored[k]) for k in stored)
    return different


def replay_lane(lane: int) -> dict:
    path = harness.RUNS / f"lane{lane}_a.jsonl"
    recorded = json.loads(RESULTS.read_text())["lanes"][str(lane)]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != recorded["log_sha256"]:
        raise SystemExit(f"{path.name} is not the log january_results.json was made from")
    env = runner.start()
    import torch

    torch.set_num_threads(1)
    found = replay(harness.read_log(path), env)
    return {"log": path.name, "log_sha256": digest, **found, "weights_that_differ": weights_differ(env)}


# The stretch

class Enough(Exception):
    pass


def stretch(name: str) -> dict:
    """The first hours of a lane 5 run, watched."""
    held, hours = {}, []
    lane = lane5.Lane5()

    def start():
        held["env"] = runner.start()
        return held["env"]

    decide, send, act, planned = lane.planner.decide, lane.planner.send, lane.act, {}

    def sent(shown, path):
        planned["next"] = path.indoor[0, :, 0].copy(), path.charge[0, :, 0].copy()
        return send(shown, path)

    def watched_decide(shown, view):
        watched = held["env"], lane.homes
        before = [fingerprint(w) for w in watched] + [random_states()]
        began = time.perf_counter()
        out = decide(shown, view)
        planned["seconds"] = time.perf_counter() - began
        after = [fingerprint(w) for w in watched] + [random_states()]
        planned["same"], planned["watching"] = [a == b for a, b in zip(before, after)], time.perf_counter() - began
        return out

    def watched_act(shown):
        if shown.step == STRETCH_HOURS:
            lane.advance(*lane.taken)
            lane.compare(shown)
            raise Enough
        outside, last = fingerprint(held["env"]), planned.pop("next", None)
        began = time.perf_counter()
        out = act(shown)
        whole = time.perf_counter() - began
        rows = [shown.observations[h] for h in lane.names]
        real = (np.array([r["indoor_dry_bulb_temperature"] for r in rows]),
                np.array([r["electrical_storage_soc"] for r in rows]))
        hours.append({
            "step": shown.step, "decision_seconds": planned["seconds"],
            "other_seconds": whole - planned["watching"], "status": out.events["solve_status"],
            "simulator_unchanged": planned["same"][0] and fingerprint(held["env"]) == outside,
            "lasting_copies_unchanged": planned["same"][1], "random_states_unchanged": planned["same"][2],
            "plan_off_by": None if last is None else [float(np.abs(a - b).max()) for a, b in zip(last, real)]})
        return out

    lane.planner.decide, lane.planner.send, lane.act = watched_decide, sent, watched_act
    path = FOLDER / f"{name}.jsonl"
    try:
        harness.run(lane, path, start=start)
    except Enough:
        pass
    if len(hours) != STRETCH_HOURS:
        raise RuntimeError(f"{len(hours)} decisions were made")
    return {"hours": hours, "largest_difference": lane.largest_difference, "peak_memory_mb": peak_memory_mb(),
            "log_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "copies_share_nothing_with_the_simulator": not shared((lane.homes, lane.trials, lane.future), held["env"]),
            "trials_share_nothing_with_the_lasting_copies": not shared(lane.trials, lane.homes)}


def diagnostic_hours(name: str) -> dict:
    """The first hours of the diagnostic run. harness.run is left before it gets to a score."""
    controller, solved = RealFuture(**FROZEN), []
    act = controller.act

    def counted(shown):
        if shown.step == STRETCH_HOURS:
            raise Enough
        out = act(shown)
        solved.append(out.events["solve_status"] == "ok")
        return out

    controller.act = counted
    path = harness.RUNS / "diagnostic_dry" / f"{name}.jsonl"
    try:
        harness.run(controller, path)
    except Enough:
        pass
    return {"solved": solved, "log_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def in_the_stretch(found: list[dict]) -> dict:
    """Both copies of the stretch, summed up. The times are of the hours in which the networks are in use."""
    hours = [h for f in found for h in f["hours"]]
    later = [h["decision_seconds"] + h["other_seconds"] for h in hours if h["step"] >= harness.WARM_UP_STEPS]
    plans = [h["plan_off_by"] for h in hours if h["plan_off_by"]]
    out = {
        "decisions": STRETCH_HOURS, "at_the_same_time": len(found),
        "identical_logs": len({f["log_sha256"] for f in found}) == 1,
        "largest_difference": {k: max(f["largest_difference"][k] for f in found) for k in CHECKED},
        "decisions_solved": sum(h["status"] == "ok" for h in found[0]["hours"]),
        **{k: all(h[k] for h in hours) for k in ("simulator_unchanged", "lasting_copies_unchanged",
                                                 "random_states_unchanged")},
        **{k: all(f[k] for f in found) for k in ("copies_share_nothing_with_the_simulator",
                                                 "trials_share_nothing_with_the_lasting_copies")},
        "trial_plans_first_hour_off_by": {k: max(p[i] for p in plans) for i, k in enumerate(CHECKED)},
        "timed_decisions_each": len(later) // len(found),
        "seconds_a_decision": {"mean": sum(later) / len(later), "most": max(later)},
        "january_estimate_minutes": sum(later) / len(later) * 743 / 60,
        "peak_memory_mb": max(f["peak_memory_mb"] or 0 for f in found),
    }
    out["passed"] = all(v for v in out.values() if isinstance(v, bool)) and all(
        v <= lane5.TOLERANCE for v in out["largest_difference"].values())
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("proof", choices=("replay", "stretch", "diagnostic"))
    proof = parser.parse_args().proof
    commit, clean = harness.code_state()
    if not clean:
        raise SystemExit("commit the code first")
    content = json.loads(lane5.PROOF.read_text()) if lane5.PROOF.exists() else {}
    with ProcessPoolExecutor(max_workers=2) as pool:
        if proof == "replay":
            lanes = dict(zip(("1", "2"), pool.map(replay_lane, (1, 2))))
            found = {"passed": all(replay_passes(v) and v["weights_that_differ"] == 0 for v in lanes.values()),
                     "lanes": lanes}
        elif proof == "diagnostic":
            runs = list(pool.map(diagnostic_hours, [f"dry_{commit[:7]}_{x}" for x in "ab"]))
            found = {"decisions": STRETCH_HOURS, "at_the_same_time": 2,
                     "decisions_solved": min(sum(r["solved"]) for r in runs),
                     "identical_logs": len({r["log_sha256"] for r in runs}) == 1}
            found["passed"] = found["identical_logs"] and found["decisions_solved"] == STRETCH_HOURS
        else:
            found = in_the_stretch(list(pool.map(stretch, [f"stretch_{commit[:7]}_{x}" for x in "ab"])))
    content[proof] = {**found, "tolerance": lane5.TOLERANCE, "code_commit": commit, "code_sha256": lane5.code_hash()}
    lane5.PROOF.write_bytes((json.dumps(content, indent=2) + "\n").encode())
    print(json.dumps(content[proof], indent=1))
    return 0 if found["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
