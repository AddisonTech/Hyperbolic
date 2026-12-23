"""The proofs lane 5 has to pass before it is run (lane3_design.md, h). lane5_proof.json: calculated numbers only.

    python annex96/tools/prove_lane5.py replay
    python annex96/tools/prove_lane5.py stretch
    python annex96/tools/prove_lane5.py diagnostic

Several can be named at once. They then run one after the other from the same commit, up to the first that fails, and
the records are written when the last one is done, since writing them changes the tree.

replay   Lane 5's copies start at the first hour and are fed the actions recorded in the official logs of lanes 1 and
         2 of Gate 5, first part, whose hashes are written down in this file. They are carried forward on their own
         state alone. Every home's indoor temperature and charge has to come out within 0.000001 in all 744 hours.
         The simulator is started for its models and is never stepped. The network weights are also compared with the
         model files, whose hashes runner.py has checked.
stretch  The first hours of a real lane 5 run, twice at the same time, logged outside the official folder. Each hour
         it compares the copies with the simulator, takes fingerprints of the live simulator, the lasting copies and
         the random states before and after the optimizer tries its plans, and times the decision. The plan each
         decision sent is compared with the hour it was sent for, the last decision's included. Afterwards every
         plan that was tried is carried out on a copy of the simulator, brought to the hour of the decision by the
         logged actions: the thermostat path, the candidates and the plans that measure slopes. The temperatures and
         charges the optimizer was told have to be the simulator's exactly, all 24 hours ahead. And where a candidate
         heats as the thermostat path does, its temperatures have to be that path's exactly.
         The plans that measure slopes have no battery path, so only their temperatures are compared. Battery
         electricity is put into 32 bits first, as the simulator keeps it. What that rounding takes away is reported
         beside it and decides nothing. No other difference is rounded in this file.
diagnostic  The first hours of the declared diagnostic run, twice at the same time, to see that it runs. Not lane 5 and
         not a result: no score is worked out, and all it says is how many decisions solved and whether the logs agree.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "tools")]

import harness  # noqa: E402
import lane5  # noqa: E402
import mpc  # noqa: E402
import runner  # noqa: E402
from diagnostic import RealFuture  # noqa: E402
from fingerprint import fingerprint, random_states, shared  # noqa: E402
from lane3 import FROZEN  # noqa: E402
from tune_lane3 import peak_memory_mb  # noqa: E402

# The logs the replay is fed, as january_results.json recorded them in commit 258f770 (Gate 5, first part). They are
# written out because that file has held the runs of the second part since.
PART_1_LOGS = {1: "9c72695ec7c17b0768670d217625eead29a01a8da01302cd8228d66f216844e9",
               2: "fea834c013015e08eec8338305f72f9dfd716a951480724f8dc2a58af28fa1c4"}
STRETCH_HOURS = 40  # the first 14 are easier: the networks have not taken over
FOLDER = harness.RUNS / "lane5_proof"
AHEAD = (1, 6, 12, 24)  # hours ahead that are reported one by one. All of them are compared
WORKERS = 10
CHECKED = ("indoor_c", "battery_soc")  # what has to agree. The others are reported beside them
IN_PLANS = (*CHECKED, "battery_kwh")  # what has to agree in a trial plan
UNROUNDED = "battery_kwh_not_rounded"  # the plan's battery electricity in 64 bits against the simulator's 32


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
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != PART_1_LOGS[lane]:
        raise SystemExit(f"{path.name} is not the log of Gate 5, first part")
    env = runner.start()
    import torch

    torch.set_num_threads(1)
    found = replay(harness.read_log(path), env)
    return {"log": path.name, "log_sha256": digest, **found, "weights_that_differ": weights_differ(env)}


# The stretch

class Enough(Exception):
    pass


class Tried:
    """Every plan the optimizer tries in a decision: what it would send, and what it was told would happen."""

    def __init__(self, planner):
        self.planner, self.plans = planner, []
        self.kw, self.kwh = (lambda: planner.kw[:, None]), (lambda: planner.capacity[:, None])
        self.off_the_path, self.on_the_path = 0.0, 0
        roll, slopes = planner.roll, planner.temperature_slopes

        def watched_roll(view, heat, battery, follow=False):
            path = roll(view, heat, battery, follow)
            if follow:
                self.path = path
            same = np.cumprod(path.heat == self.path.heat, -1).astype(bool)  # up to and with this hour
            gaps = np.abs(path.indoor - self.path.indoor)[same]
            self.on_the_path += 0 if follow else gaps.size
            self.off_the_path = max(self.off_the_path, float(gaps.max(initial=0.0)))
            self.add("thermostat path" if follow else "candidate", path.heat, path.battery, path.indoor, path.charge)
            return path

        def watched_slopes(view, heat):
            told, inner = [], view.temperature

            class Heard:
                start = staticmethod(inner.start)

                @staticmethod
                def step(state, k, delivered):
                    state, indoor = inner.step(state, k, delivered)
                    told.append(indoor)
                    return state, indoor

            out = slopes(replace(view, temperature=Heard), heat)
            # The plans it tries, as mpc.py makes them.
            change = np.where(heat <= (1 - mpc.SLOPE_STEP) * self.kw(), 1.0, -1.0) * mpc.SLOPE_STEP * self.kw()
            plans = np.repeat(heat[None], heat.shape[1] + 1, 0)
            for j in range(heat.shape[1]):
                plans[j + 1, :, j] += change[:, j]
            self.add("slope", plans, np.zeros_like(plans), np.stack(told, 2), None)
            return out

        planner.roll, planner.temperature_slopes = watched_roll, watched_slopes

    def add(self, kind, heat, battery, indoor, charge):
        def share(energy, size):
            return np.divide(energy, size, out=np.zeros_like(energy), where=np.broadcast_to(size > 0, energy.shape))

        self.plans += [(kind, share(h, self.kw()), share(b, self.kwh()), t.copy(),
                        None if charge is None else charge[i].copy(), b.copy())
                       for i, (h, b, t) in enumerate(zip(heat, battery, indoor))]


def carried_out(env, heating: np.ndarray, battery: np.ndarray) -> tuple[np.ndarray, ...]:
    """What the simulator itself makes of a plan, on a copy: temperature, charge and battery electricity, homes x
    hours. The copy's network memory is given as plain numbers, which is all the simulator takes from it."""
    memory = [m for b in env.buildings for m in b.dynamics._hidden_state or ()]
    env = copy.deepcopy(env, {id(m): m.detach().clone() for m in memory})
    first, hours = env.time_step + 1, heating.shape[1]
    for k in range(hours):
        env.step([[(heating if a == harness.HEATING else battery)[i, k] for a in names]
                  for i, names in enumerate(env.action_names)])
    return tuple(np.array([get(b)[first:first + hours] for b in env.buildings], float) for get in (
        lambda b: b.energy_simulation.indoor_dry_bulb_temperature, lambda b: b.electrical_storage.soc,
        lambda b: b.electrical_storage_electricity_consumption))


def against_the_simulator(job: tuple) -> dict:
    """The plans tried in some decisions, each against carried_out. The largest difference for every hour ahead."""
    path, decisions = job
    env = runner.start()
    import torch

    torch.set_num_threads(1)
    env.reset()
    with open(path, encoding="ascii") as f:
        header = json.loads(next(f))
        columns, homes = header["home_columns"], len(header["homes"])
        rows = [dict(zip(columns, r)) for i, r in enumerate(map(json.loads, f)) if i % (homes + 1) < homes]
    out = {"plans": {}, "compared": dict.fromkeys((*IN_PLANS, UNROUNDED), 0),
           **{k: np.zeros(mpc.HORIZON) for k in (*IN_PLANS, UNROUNDED)}}
    for step in range(max(decisions) + 1):
        for kind, heating, battery, indoor, charge, energy in decisions.get(step, ()):
            real = carried_out(env, heating, battery)
            out["plans"][kind] = out["plans"].get(kind, 0) + 1
            told = (indoor, charge, *((None, None) if charge is None else (energy.astype("float32"), energy)))
            for what, mine, its in zip((*IN_PLANS, UNROUNDED), told, (*real, real[-1])):
                if mine is not None:
                    if not np.isfinite(mine).all() or mine.shape != its.shape:
                        raise RuntimeError(f"step {step}: {what} of a plan is not a number for every hour")
                    out[what] = np.maximum(out[what], np.abs(mine - its).max(0))
                    out["compared"][what] += 1
        now = rows[step * homes:(step + 1) * homes]
        env.step([[r["heating_action_applied" if a == harness.HEATING else "battery_action_applied"] for a in names]
                  for r, names in zip(now, env.action_names)])
    return out


def trial_plans(path: Path, plans: list) -> dict:
    """All the plans of the stretch, shared among processes by decision."""
    jobs = [(path, {step: plans[step] for step in range(i, len(plans), WORKERS)}) for i in range(WORKERS)]
    with ProcessPoolExecutor(max_workers=WORKERS) as pool:
        return put_together(list(pool.map(against_the_simulator, jobs)))


def put_together(found: list[dict]) -> dict:
    """The shares of the plans as one. The difference without rounding is kept apart: nothing passes or fails by it."""
    kinds = sorted({k for f in found for k in f["plans"]})
    most = {what: np.max([f[what] for f in found], 0) for what in (*IN_PLANS, UNROUNDED)}
    compared = {what: sum(f["compared"][what] for f in found) for what in most}
    ahead = {what: {str(h): float(v[h - 1]) for h in AHEAD} for what, v in most.items()}
    return {"plans": {k: sum(f["plans"].get(k, 0) for f in found) for k in kinds},
            "plans_compared": {what: compared[what] for what in IN_PLANS},
            "largest_difference_by_hours_ahead": {what: ahead[what] for what in IN_PLANS},
            "largest_difference_in_any_hour": {what: float(most[what].max()) for what in IN_PLANS},
            UNROUNDED: {"plans_compared": compared[UNROUNDED],
                        "largest_difference_by_hours_ahead": ahead[UNROUNDED],
                        "largest_difference_in_any_hour": float(most[UNROUNDED].max())}}


def stretch(name: str) -> dict:
    """The first hours of a lane 5 run, watched."""
    held, hours, plans, sent_plans = {}, [], [], []
    lane = lane5.Lane5()

    def start():
        held["env"] = runner.start()
        return held["env"]

    decide, send, act, planned = lane.planner.decide, lane.planner.send, lane.act, {}
    tried = {"now": Tried(lane.planner)}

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
        plans.append(tried["now"].plans)
        planned["path"] = tried["now"].off_the_path, tried["now"].on_the_path
        tried["now"].plans, tried["now"].off_the_path, tried["now"].on_the_path = [], 0.0, 0
        return out

    def arrived(shown):
        """The hour the last plan was sent for, against what that plan said of it."""
        rows = [shown.observations[h] for h in lane.names]
        real = (np.array([r["indoor_dry_bulb_temperature"] for r in rows]),
                np.array([r["electrical_storage_soc"] for r in rows]))
        sent_plans.append([float(np.abs(a - b).max()) for a, b in zip(planned.pop("next"), real)])

    def watched_act(shown):
        if shown.step:
            arrived(shown)
        if shown.step == STRETCH_HOURS:
            lane.advance(*lane.taken)
            lane.compare(shown)
            raise Enough
        outside = fingerprint(held["env"])
        began = time.perf_counter()
        out = act(shown)
        whole = time.perf_counter() - began
        hours.append({
            "step": shown.step, "decision_seconds": planned["seconds"],
            "other_seconds": whole - planned["watching"], "status": out.events["solve_status"],
            "simulator_unchanged": planned["same"][0] and fingerprint(held["env"]) == outside,
            "off_the_thermostat_path": planned["path"][0], "hours_on_the_thermostat_path": planned["path"][1],
            "lasting_copies_unchanged": planned["same"][1], "random_states_unchanged": planned["same"][2]})
        return out

    lane.planner.decide, lane.planner.send, lane.act = watched_decide, sent, watched_act
    path = FOLDER / f"{name}.jsonl"
    try:
        harness.run(lane, path, start=start)
    except Enough:
        pass
    if len(hours) != STRETCH_HOURS:
        raise RuntimeError(f"{len(hours)} decisions were made")
    if len(sent_plans) != STRETCH_HOURS:
        raise RuntimeError(f"{len(sent_plans)} sent plans were compared")
    return {"path": path, "plans": plans, "hours": hours, "largest_difference": lane.largest_difference,
            "sent_plans_off_by": sent_plans,
            "peak_memory_mb": peak_memory_mb(), "log_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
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
    plans = [p for f in found for p in f["sent_plans_off_by"]]
    out = {
        "decisions": STRETCH_HOURS, "at_the_same_time": len(found),
        "identical_logs": len({f["log_sha256"] for f in found}) == 1,
        "largest_difference": {k: max(f["largest_difference"][k] for f in found) for k in CHECKED},
        "decisions_solved": sum(h["status"] == "ok" for h in found[0]["hours"]),
        **{k: all(h[k] for h in hours) for k in ("simulator_unchanged", "lasting_copies_unchanged",
                                                 "random_states_unchanged")},
        **{k: all(f[k] for f in found) for k in ("copies_share_nothing_with_the_simulator",
                                                 "trials_share_nothing_with_the_lasting_copies")},
        "sent_plans_compared_each": min(len(f["sent_plans_off_by"]) for f in found),
        "sent_plan_first_hour_off_by": {k: max(p[i] for p in plans) for i, k in enumerate(CHECKED)},
        "trial_plans_against_the_simulator": trial_plans(found[0]["path"], found[0]["plans"]),
        "same_heating_as_the_thermostat_path": {
            "home_hours": sum(h["hours_on_the_thermostat_path"] for h in found[0]["hours"]),
            "largest_difference_c": max(h["off_the_thermostat_path"] for h in hours)},
        "timed_decisions_each": len(later) // len(found),
        "seconds_a_decision": {"mean": sum(later) / len(later), "most": max(later)},
        "january_estimate_minutes": sum(later) / len(later) * 743 / 60,
        "peak_memory_mb": max(f["peak_memory_mb"] or 0 for f in found),
    }
    exact = (*out["largest_difference"].values(), *out["sent_plan_first_hour_off_by"].values(),
             *out["trial_plans_against_the_simulator"]["largest_difference_in_any_hour"].values(),
             out["same_heating_as_the_thermostat_path"]["largest_difference_c"])
    out["passed"] = (all(v for v in out.values() if isinstance(v, bool)) and all(v == 0.0 for v in exact)
                     and all(h["status"] == "ok" for h in hours) and out["decisions_solved"] == STRETCH_HOURS)
    return out


def with_record(content: dict, proof: str, record: dict) -> dict:
    """The proof file with a new record. The one it replaces is kept under "earlier", which nothing reads."""
    earlier = content.get("earlier", []) + ([{"proof": proof, **content[proof]}] if proof in content else [])
    return {**content, proof: record, **({"earlier": earlier} if earlier else {})}


def prove(proof: str, commit: str) -> dict:
    with ProcessPoolExecutor(max_workers=2) as pool:
        if proof == "replay":
            lanes = dict(zip(("1", "2"), pool.map(replay_lane, (1, 2))))
            return {"passed": all(replay_passes(v) and v["weights_that_differ"] == 0 for v in lanes.values()),
                    "lanes": lanes}
        if proof == "diagnostic":
            runs = list(pool.map(diagnostic_hours, [f"dry_{commit[:7]}_{x}" for x in "ab"]))
            found = {"decisions": STRETCH_HOURS, "at_the_same_time": 2,
                     "decisions_solved": min(sum(r["solved"]) for r in runs),
                     "identical_logs": len({r["log_sha256"] for r in runs}) == 1}
            return {**found, "passed": found["identical_logs"] and found["decisions_solved"] == STRETCH_HOURS}
        return in_the_stretch(list(pool.map(stretch, [f"stretch_{commit[:7]}_{x}" for x in "ab"])))


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("proofs", nargs="+", choices=("replay", "stretch", "diagnostic"))
    proofs = parser.parse_args(arguments).proofs
    commit, clean = harness.code_state()
    if not clean:
        raise SystemExit("commit the code first")
    content, passed = json.loads(lane5.PROOF.read_text()) if lane5.PROOF.exists() else {}, True
    for proof in proofs:
        content = with_record(content, proof, {**prove(proof, commit), "tolerance": lane5.TOLERANCE,
                                               "code_commit": commit, "code_sha256": lane5.code_hash()})
        print(json.dumps({proof: content[proof]}, indent=1), flush=True)
        passed = content[proof]["passed"]
        if not passed:
            break
    lane5.PROOF.write_bytes((json.dumps(content, indent=2) + "\n").encode())
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
