"""`hyperbolic hall`: the data hall testbed (SustainDC) from the command line.

    hyperbolic hall fetch                     fetch SustainDC's pinned files (once, needs the network)
    hyperbolic hall baseline                  the fixed 18.0 C setpoint month
    hyperbolic hall run --scripted            the model path with a free scripted stand-in, no API calls
    hyperbolic hall run --model opus          a model month behind the hall envelope
    hyperbolic hall run --resume RUN_DIR      carry on a run stopped by --stop-after
    hyperbolic hall replay RUN_DIR            re-run a recorded run with zero API calls, check every hour
    hyperbolic hall score BASELINE_DIR RUN_DIR
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from . import sustaindc
from .hall_envelope import HallEnvelope
from .hall_faults import default_schedule
from .hall_run import (
    FixedSetpointBaseline,
    HallAgentController,
    HallWriter,
    RecordedFirst,
    ScriptedHallSupervisor,
    controller_from_manifest,
    load_jsonl,
    new_run_dir,
    replay_hall,
    run_hall,
)
from .hall_sim import HOURS, DataHallSimulator
from .model import DEFAULT_EFFORT, DEFAULT_MAX_TOKENS, MODELS, Budget, KeyMissing, LiveSupervisor, resolve_api_key

DEFAULT_RESULTS = Path("results/datahall")


def _print(res: dict) -> None:
    print(f"  {res['steps']} hours{'' if res['complete'] else ' (partial)'}: IT {res['it_kwh']:.1f} kWh, cooling "
          f"{res['cooling_kwh']:.1f} kWh, total {res['total_kwh']:.1f} kWh, PUE {res['pue']}, "
          f"{res['hours_over_limit']:g} h over the inlet limit, hottest inlet {res['max_inlet_c']} C")
    if res.get("calls"):
        print(f"  calls {res['calls']}, clamped {res['clamped_steps']}, fallback {res['fallback_steps']}, "
              f"cost ${res['cost_usd']:.6f}" + (f"; {res['budget_stop_reason']}" if res["budget_stopped"] else ""))
    if res.get("stopped_for"):
        print(f"  stopped for: {res['stopped_for']}")


def cmd_fetch(args) -> int:
    if args.check:
        bad = sustaindc.problems()
        for b in bad:
            print(b)
        print(f"SustainDC {sustaindc.COMMIT}: " + ("ok" if not bad else "not ready") + f" at {sustaindc.cache_dir()}")
        return 1 if bad else 0
    root = sustaindc.fetch()
    print(f"SustainDC {sustaindc.COMMIT} ready at {root} ({sustaindc.LICENSE_NOTE})")
    return 0


def cmd_baseline(args) -> int:
    sim = DataHallSimulator(default_schedule(), hours=args.hours)
    run_dir = new_run_dir(args.out_dir, "baseline")
    print(f"data hall baseline (setpoint 18.0 C) -> {run_dir}")
    _print(run_hall(sim, FixedSetpointBaseline(), HallWriter(run_dir)))
    return 0


def _projected(calls: list[dict], hours: int) -> float:
    done = len({c["step"] for c in calls})
    return 0.0 if not done else math.fsum(c["cost_usd"] for c in calls) / done * hours


def cmd_run(args) -> int:
    if args.resume:
        run_dir = args.resume
        m = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        calls = load_jsonl(run_dir / "calls.jsonl")
        if args.max_projected is not None and m["supervisor"]["kind"] == "live":
            proj = _projected(calls, int(m["episode_hours"]))
            if proj > args.max_projected:
                print(f"projected month cost ${proj:.4f} is over ${args.max_projected:.2f}: not resuming")
                return 3
        live = None
        if m["supervisor"]["kind"] == "live":
            key, _ = resolve_api_key()
            live = LiveSupervisor(m["supervisor"]["model_key"], api_key=key)
        elif m["supervisor"]["kind"] == "scripted":
            faults = {int(k): v for k, v in m["supervisor"].get("scripted_faults", {}).items()}
            live = ScriptedHallSupervisor(m["supervisor"]["model_key"], faults)
        controller = controller_from_manifest(m, live, calls)
        sim = DataHallSimulator(default_schedule(), hours=int(m["episode_hours"]))
        print(f"resuming {run_dir} at hour {len(load_jsonl(run_dir / 'steps.jsonl'))}")
        writer = HallWriter(run_dir, resume=True)
    else:
        if args.scripted:
            faults = ScriptedHallSupervisor.default_faults(HOURS) if args.inject_faults else None
            sup = ScriptedHallSupervisor(args.model, faults)
        else:
            try:
                key, var = resolve_api_key()
            except KeyMissing as exc:
                print(f"error: {exc}")
                return 2
            print(f"API key from {var}")
            sup = LiveSupervisor(args.model, api_key=key)
        controller = HallAgentController(supervisor=RecordedFirst([], sup, args.model), envelope=HallEnvelope(),
                                         budget=Budget(limit_usd=args.budget), max_tokens=args.max_tokens,
                                         effort=args.effort)
        sim = DataHallSimulator(default_schedule(), hours=args.hours)
        run_dir = new_run_dir(args.out_dir, "agent", "scripted" if args.scripted else args.model)
        print(f"data hall {'scripted' if args.scripted else MODELS[args.model]['id']} -> {run_dir}")
        writer = HallWriter(run_dir)
    res = run_hall(sim, controller, writer, stop_after=args.stop_after)
    _print(res)
    if not res["complete"] and res.get("stopped_for") == "chunk":
        print(f"  carry on with: hyperbolic hall run --resume {run_dir}")
    return 0


def cmd_replay(args) -> int:
    rep = replay_hall(args.run_dir)
    print(f"{args.run_dir}: {rep.identical}/{rep.steps} hours identical, {rep.calls} recorded calls "
          f"(${rep.cost_usd:.6f}), 0 API calls" + (f"; error: {rep.error}" if rep.error else ""))
    if rep.mismatched:
        print(f"  mismatched hours: {rep.mismatched[:20]}")
    print("  deterministic" if rep.deterministic else "  NOT deterministic")
    return 0 if rep.deterministic else 1


def cmd_score(args) -> int:
    from .hall_score import score

    s = score(args.baseline, args.run)
    text = json.dumps(s, indent=2)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


def add_hall_parser(sub) -> None:
    h = sub.add_parser("hall", help="the data hall testbed (SustainDC): fetch, baseline, run, replay, score")
    hs = h.add_subparsers(dest="hall_cmd", required=True)

    f = hs.add_parser("fetch", help="fetch SustainDC's pinned files into the cache and check their hashes")
    f.add_argument("--check", action="store_true", help="only check the cached files against the pins")
    f.set_defaults(func=cmd_fetch)

    b = hs.add_parser("baseline", help="the fixed 18.0 C setpoint month")
    b.add_argument("--hours", type=int, default=None, help=f"hours to run (default: the month, {HOURS})")
    b.add_argument("--out-dir", type=Path, default=DEFAULT_RESULTS)
    b.set_defaults(func=cmd_baseline)

    r = hs.add_parser("run", help="a supervisor month behind the hall envelope")
    r.add_argument("--model", default="opus", choices=sorted(MODELS))
    r.add_argument("--budget", type=float, default=15.0, help="hard USD budget for the run (default: 15)")
    r.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS)
    r.add_argument("--effort", default=DEFAULT_EFFORT, choices=["low", "medium", "high"])
    r.add_argument("--scripted", action="store_true", help="the free scripted stand-in, no API calls")
    r.add_argument("--inject-faults", action="store_true", help="with --scripted, send bad replies now and then")
    r.add_argument("--hours", type=int, default=None, help=f"episode length (default: the month, {HOURS})")
    r.add_argument("--stop-after", type=int, default=None, help="stop this invocation after this many new hours")
    r.add_argument("--resume", type=Path, default=None, help="carry on this run folder")
    r.add_argument("--max-projected", type=float, default=None,
                   help="with --resume, refuse to carry on when the month's projected cost is over this")
    r.add_argument("--out-dir", type=Path, default=Path("runs/datahall"))
    r.set_defaults(func=cmd_run)

    rp = hs.add_parser("replay", help="re-run a recorded run with zero API calls and check every hour")
    rp.add_argument("run_dir", type=Path)
    rp.set_defaults(func=cmd_replay)

    s = hs.add_parser("score", help="score a run against the baseline (hyperbolic.hall_score)")
    s.add_argument("baseline", type=Path)
    s.add_argument("run", type=Path)
    s.add_argument("--out", type=Path, default=None)
    s.set_defaults(func=cmd_score)
