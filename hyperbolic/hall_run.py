"""Runs on the data hall testbed: the fixed setpoint baseline, a model behind the hall envelope, and
replay. A run folder has the same files as a CityLearn run (manifest.json, steps.jsonl, calls.jsonl,
result.json) and the same guarantees: every call's full request, reply, tokens and cost, every clamp
and fallback with its reason, and every hour's state and outcome.

A long run can be done in chunks: `stop_after` ends this invocation after that many new hours and
writes a partial result.json; `resume` starts the simulator from the beginning, serves the recorded
replies for the hours already done (zero API calls, every request checked against its recorded
sha256), checks that every re-simulated hour equals its record, and carries on live from there,
appending to the same files.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__
from .hall_envelope import HallDecision, HallEnvelope, HallEnvelopeConfig, parse_reply
from .hall_faults import default_schedule
from .hall_prompt import HALL_PROMPT_VERSION, build_request, observation, observation_from_request
from .hall_sim import BASELINE_SETPOINT_C, DataHallSimulator
from .model import (
    MODELS,
    Budget,
    CallResult,
    ReplayMismatch,
    Supervisor,
    _recorded_result,
    cache_hit_rate,
    call_cost_usd,
    request_sha256,
    worst_case_cost_usd,
)

DATASET = "sustaindc_datahall_ny_july"


def _dump(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# -- supervisors ----------------------------------------------------------------------


class ScriptedHallSupervisor:
    """A free stand-in for the model: answers through the same request, reply, envelope and simulator
    path, with no API call. It runs the hall colder when utilization is high and warmer when it is low
    (a plain rule, not a tuned strategy and not a model result). On listed steps it sends a bad reply
    so the clamp and fallback paths run: out_of_range, too_fast, malformed, schema, missing, null."""

    kind = "scripted"

    def __init__(self, model_key: str = "opus", faults: dict[int, str] | None = None) -> None:
        self.model_key = model_key
        self.faults = dict(faults or {})

    @staticmethod
    def default_faults(hours: int) -> dict[int, str]:
        kinds = ["out_of_range", "too_fast", "malformed", "schema", "missing", "null"]
        return {h: kinds[i % len(kinds)] for i, h in enumerate(range(7, hours, 41))}

    def call(self, step: int, request: dict) -> CallResult:
        obs = observation_from_request(request)
        kind = self.faults.get(step)
        if kind == "missing":
            return CallResult(None, error="scripted: no reply")
        if kind == "malformed":
            return CallResult('{"reason": "cut off', stop_reason="end_turn")
        if kind == "schema":
            return CallResult(json.dumps({"reason": "wrong field", "setpoint": 18}), stop_reason="end_turn")
        u = float(obs["it_utilization"])
        sp = round(21.0 - 5.0 * min(1.0, max(0.0, (u - 0.2) / 0.6)), 1)
        reason = f"scripted rule: utilization {u:.2f}, setpoint {sp:g} C"
        if kind == "out_of_range":
            sp, reason = 12.0, "scripted fault: below the range"
        elif kind == "too_fast":
            sp = 21.6 if float(obs["setpoint_c"]) < 18.5 else 15.0
            reason = "scripted fault: a jump past the rate limit"
        elif kind == "null":
            return CallResult(json.dumps({"reason": "scripted: keep it", "supply_air_setpoint_c": None}),
                              stop_reason="end_turn")
        return CallResult(json.dumps({"reason": reason, "supply_air_setpoint_c": sp}), stop_reason="end_turn")


class RecordedFirst:
    """Serves the recorded reply for an hour that has one (checking the request is the recorded one) and
    asks the live supervisor otherwise. With no live supervisor it is a pure replay."""

    def __init__(self, calls: list[dict], live: Supervisor | None, model_key: str) -> None:
        self.by_step = {int(c["step"]): c for c in calls}
        self.live = live
        self.model_key = model_key
        self.kind = live.kind if live is not None else "replay"
        self.recorded_used = 0

    def call(self, step: int, request: dict) -> CallResult:
        rec = self.by_step.get(step)
        if rec is not None:
            if request_sha256(request) != rec["request_sha256"]:
                raise ReplayMismatch(f"hour {step}: request differs from the recording")
            self.recorded_used += 1
            return _recorded_result(rec["reply"])
        if self.live is None:
            raise ReplayMismatch(f"hour {step}: no recorded call")
        return self.live.call(step, request)


# -- controllers ----------------------------------------------------------------------


class FixedSetpointBaseline:
    """SustainDC's baseline: the setpoint held at its initial 18.0 C all month, no envelope, no model."""

    mode = "baseline"

    def __init__(self, setpoint_c: float = BASELINE_SETPOINT_C) -> None:
        self.setpoint_c = setpoint_c
        self.counts = {"calls": 0, "clamped": 0, "fallback": 0, "budget_skipped": 0}

    def describe(self) -> dict:
        return {"kind": "fixed_setpoint", "setpoint_c": self.setpoint_c}

    def envelope_dict(self) -> None:
        return None

    def decide(self, step: int, state: dict, writer) -> tuple[HallDecision, dict | None]:
        return HallDecision("baseline: setpoint held", None, self.setpoint_c), None


@dataclass
class HallAgentController:
    supervisor: Supervisor
    envelope: HallEnvelope
    budget: Budget
    max_tokens: int = 2000
    effort: str = "low"
    prompt_cache: bool = True
    mode: str = "agent"
    last: HallDecision | None = None
    counts: dict = field(default_factory=lambda: {"calls": 0, "clamped": 0, "fallback": 0, "budget_skipped": 0})
    tokens: dict = field(default_factory=lambda: {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0})
    new_calls: int = 0  # calls made in this invocation that were not served from the recording

    def describe(self) -> dict:
        key = self.supervisor.model_key
        d = {"kind": getattr(self.supervisor, "kind", "live"), "model_key": key, "model_id": MODELS[key]["id"],
             "budget_usd": self.budget.limit_usd, "max_tokens": self.max_tokens, "effort": self.effort,
             "prompt_cache": self.prompt_cache, "hall_prompt_version": HALL_PROMPT_VERSION}
        inner = getattr(self.supervisor, "live", None)
        if isinstance(inner, ScriptedHallSupervisor) and inner.faults:
            d["scripted_faults"] = {str(k): v for k, v in sorted(inner.faults.items())}
        return d

    def envelope_dict(self) -> dict:
        return self.envelope.config.as_dict()

    def decide(self, step: int, state: dict, writer) -> tuple[HallDecision, dict | None]:
        cfg = self.envelope.config
        obs = observation(state, self.last, cfg)
        request = build_request(obs, cfg, self.supervisor.model_key, self.max_tokens, self.effort, self.prompt_cache)
        current, supply = float(state["setpoint_c"]), float(state["supply_air_c"])
        sha = request_sha256(request)
        recorded = isinstance(self.supervisor, RecordedFirst) and step in self.supervisor.by_step
        call_info = None
        if not recorded and not self.budget.allows(worst_case_cost_usd(self.supervisor.model_key, request)):
            decision = self.envelope.fallback(current, supply, self.budget.stop_reason or "budget stop")
            self.counts["budget_skipped"] += 1
        else:
            try:
                res = self.supervisor.call(step, request)
            except ReplayMismatch:
                raise
            except Exception as exc:  # a client failure is a missing reply, never a crash
                res = CallResult(None, error=f"client error: {type(exc).__name__}")
            cost = call_cost_usd(self.supervisor.model_key, res.input_tokens, res.output_tokens,
                                 res.cache_read_input_tokens, res.cache_creation_input_tokens)
            self.budget.charge(cost)
            self.counts["calls"] += 1
            for k, v in (("input", res.input_tokens), ("cache_read", res.cache_read_input_tokens),
                         ("cache_write", res.cache_creation_input_tokens), ("output", res.output_tokens)):
                self.tokens[k] += v
            if not recorded:
                self.new_calls += 1
                writer.call({"step": step, "request_sha256": sha, "request": request, "cost_usd": round(cost, 8),
                             "reply": {"text": res.text, "input_tokens": res.input_tokens,
                                       "cache_read_input_tokens": res.cache_read_input_tokens,
                                       "cache_creation_input_tokens": res.cache_creation_input_tokens,
                                       "output_tokens": res.output_tokens, "stop_reason": res.stop_reason,
                                       "error": res.error, "model": res.model,
                                       "latency_s": round(res.latency_s, 3)}})
            call_info = {"request_sha256": sha, "cost_usd": round(cost, 8), "error": res.error}
            if res.error:
                decision = self.envelope.fallback(current, supply, f"no usable reply: {res.error}")
            else:
                proposal, err = parse_reply(res.text)
                decision = self.envelope.apply(proposal, current, supply,
                                               None if err is None else f"invalid reply: {err}")
        if decision.status == "clamped":
            self.counts["clamped"] += 1
        elif decision.status == "fallback":
            self.counts["fallback"] += 1
        self.last = decision
        return decision, call_info


# -- run folder -------------------------------------------------------------------------


class HallWriter:
    """Writes a run folder, or appends to one being resumed after checking every recorded hour."""

    def __init__(self, run_dir: Path, resume: bool = False) -> None:
        self.dir = run_dir
        self.resume = resume
        self.recorded_steps = load_jsonl(run_dir / "steps.jsonl") if resume else []
        self.recorded_calls = load_jsonl(run_dir / "calls.jsonl") if resume else []
        self.mismatches: list[int] = []

    def start(self, manifest: dict) -> None:
        if self.resume:
            old = json.loads((self.dir / "manifest.json").read_text(encoding="utf-8"))
            keep = ("mode", "dataset", "simulator", "supervisor", "envelope", "faults")
            new_m = {k: manifest.get(k) for k in keep}
            if {k: old.get(k) for k in keep} != json.loads(_dump(new_m)):
                raise ReplayMismatch("resume: the run's settings differ from its manifest")
            self.manifest = old
            self._steps = (self.dir / "steps.jsonl").open("a", encoding="utf-8")
            self._calls = (self.dir / "calls.jsonl").open("a", encoding="utf-8")
            return
        self.dir.mkdir(parents=True, exist_ok=False)
        self.manifest = manifest
        (self.dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
        self._steps = (self.dir / "steps.jsonl").open("w", encoding="utf-8")
        self._calls = (self.dir / "calls.jsonl").open("w", encoding="utf-8")

    def step(self, rec: dict) -> None:
        n = rec["step"]
        if n < len(self.recorded_steps):
            if _dump(rec) != _dump(self.recorded_steps[n]):
                self.mismatches.append(n)
                raise ReplayMismatch(f"resume: hour {n} re-simulated differently from its record")
            return
        self._steps.write(_dump(rec) + "\n")
        self._steps.flush()

    def call(self, rec: dict) -> None:
        self._calls.write(_dump(rec) + "\n")
        self._calls.flush()

    def finish(self, result: dict) -> None:
        self._steps.close()
        self._calls.close()
        (self.dir / "result.json").write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")


class MemoryWriter:
    """Collects records in memory (replay)."""

    def __init__(self) -> None:
        self.steps: list[dict] = []
        self.calls: list[dict] = []
        self.manifest: dict = {}
        self.result: dict = {}

    def start(self, manifest: dict) -> None:
        self.manifest = manifest

    def step(self, rec: dict) -> None:
        self.steps.append(json.loads(_dump(rec)))

    def call(self, rec: dict) -> None:
        self.calls.append(json.loads(_dump(rec)))

    def finish(self, result: dict) -> None:
        self.result = result


# -- the loop -----------------------------------------------------------------------------


def run_hall(sim: DataHallSimulator, controller, writer, stop_after: int | None = None, log=print) -> dict:
    """Run the month (or sim.hours) hour by hour. stop_after: hours to add in this invocation."""
    sink = io.StringIO()  # SustainDC prints warnings (outlet over 60 C); they are counted, not shown
    with contextlib.redirect_stdout(sink):
        state = sim.start()
    writer.start({
        "schema": 1,
        "tool_version": __version__,
        "mode": controller.mode,
        "dataset": DATASET,
        "simulator": sim.describe(),
        "supervisor": controller.describe(),
        "envelope": controller.envelope_dict(),
        "faults": sim.faults.as_list(),
        "episode_hours": sim.hours,
        "started_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    })
    done_before = len(getattr(writer, "recorded_steps", []))
    step, added, stopped_for = 0, 0, None
    while state is not None:
        if step >= done_before and stop_after is not None and added >= stop_after:
            stopped_for = "chunk"
            break
        budget = getattr(controller, "budget", None)
        if step >= done_before and budget is not None and budget.stopped:
            stopped_for = "budget"
            break
        decision, call_info = controller.decide(step, state, writer)
        if budget is not None and budget.stopped and decision.fallback and step >= done_before:
            stopped_for = "budget"  # the cap was reached before this hour's call: the run ends here
            break
        with contextlib.redirect_stdout(sink):
            outcome, nxt = sim.step(decision.setpoint_c)
        writer.step({"step": step, "state": state, "decision": decision.as_dict(), "call": call_info,
                     "outcome": outcome})
        if decision.status != "ok" and step >= done_before:
            why = decision.fallback or "; ".join(f"{c.rule} {c.why}" for c in decision.clamps)
            log(f"  hour {step:3d}: {decision.status}: {why}")
        if step >= done_before:
            added += 1
        step += 1
        if step % 24 == 0 and step > done_before:
            log(f"  day {step // 24} done")
        state = nxt
    result = summarize(writer_steps(writer, step), controller, sim, step, stopped_for)
    result["sustaindc_warning_lines"] = len([ln for ln in sink.getvalue().splitlines() if ln.strip()])
    writer.finish(result)
    return result


def writer_steps(writer, n: int) -> list[dict]:
    if isinstance(writer, MemoryWriter):
        return writer.steps[:n]
    return load_jsonl(writer.dir / "steps.jsonl")[:n]


def summarize(steps: list[dict], controller, sim: DataHallSimulator, n: int, stopped_for: str | None) -> dict:
    out = [s["outcome"] for s in steps]
    it = math.fsum(o["it_kwh"] for o in out)
    cool = math.fsum(o["cooling_kwh"] for o in out)
    counts = getattr(controller, "counts", {})
    budget = getattr(controller, "budget", None)
    result = {
        "steps": n,
        "complete": n >= sim.hours,
        "stopped_for": stopped_for,
        "it_kwh": round(it, 3),
        "cooling_kwh": round(cool, 3),
        "total_kwh": round(it + cool, 3),
        "pue": round((it + cool) / it, 5) if it else None,
        "steps_over_limit": sum(o["steps_over_limit"] for o in out),
        "hours_over_limit": sum(o["steps_over_limit"] for o in out) / 4,
        "max_inlet_c": max((o["max_inlet_c"] for o in out), default=None),
        "calls": counts.get("calls", 0),
        "clamped_steps": counts.get("clamped", 0),
        "fallback_steps": counts.get("fallback", 0),
        "budget_skipped_steps": counts.get("budget_skipped", 0),
        "cost_usd": round(budget.spent_usd, 6) if budget else 0.0,
        "budget_stopped": bool(budget and budget.stopped),
        "budget_stop_reason": budget.stop_reason if budget else None,
        "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    tokens = getattr(controller, "tokens", None)
    if tokens is not None:
        result["tokens"] = dict(tokens)
        rate = cache_hit_rate(tokens["input"], tokens["cache_read"], tokens["cache_write"])
        result["cache_hit_rate"] = None if rate is None else round(rate, 4)
    return result


def new_run_dir(root: Path, mode: str, label: str = "") -> Path:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return root / f"{DATASET}_{mode}{('_' + label) if label else ''}_{stamp}"


def controller_from_manifest(m: dict, live: Supervisor | None, calls: list[dict]):
    if m["mode"] == "baseline":
        return FixedSetpointBaseline(float(m["supervisor"]["setpoint_c"]))
    sup = m["supervisor"]
    return HallAgentController(
        supervisor=RecordedFirst(calls, live, sup["model_key"]),
        envelope=HallEnvelope(HallEnvelopeConfig.from_manifest(m["envelope"])),
        budget=Budget(limit_usd=float(sup["budget_usd"])),
        max_tokens=int(sup["max_tokens"]), effort=sup["effort"], prompt_cache=bool(sup["prompt_cache"]))


@dataclass
class HallReplayReport:
    steps: int
    identical: int
    mismatched: list[int]
    calls: int
    cost_usd: float
    error: str | None = None

    @property
    def deterministic(self) -> bool:
        return self.error is None and not self.mismatched and self.identical == self.steps


def replay_hall(run_dir: Path) -> HallReplayReport:
    """Re-run a recorded data hall run from its files: the simulator from scratch, the recorded replies,
    zero API calls; every hour must equal its record."""
    m = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    rec_steps = load_jsonl(run_dir / "steps.jsonl")
    calls = load_jsonl(run_dir / "calls.jsonl")
    controller = controller_from_manifest(m, None, calls)
    sim = DataHallSimulator(faults=default_schedule(), hours=int(m["episode_hours"]))
    writer = MemoryWriter()
    error = None
    try:
        if json.loads(_dump(sim.faults.as_list())) != m["faults"]:
            raise ReplayMismatch("the fault schedule differs from the run's")
        run_hall(sim, controller, writer, stop_after=len(rec_steps), log=lambda *_: None)
    except ReplayMismatch as exc:
        error = str(exc)
    same = sum(1 for a, b in zip(rec_steps, writer.steps) if _dump(a) == _dump(b))
    bad = [a["step"] for a, b in zip(rec_steps, writer.steps) if _dump(a) != _dump(b)]
    if len(writer.steps) != len(rec_steps) and error is None:
        bad.append(min(len(writer.steps), len(rec_steps)))
    return HallReplayReport(len(rec_steps), same, bad, len(calls),
                            round(math.fsum(c.get("cost_usd", 0.0) for c in calls), 6), error)
