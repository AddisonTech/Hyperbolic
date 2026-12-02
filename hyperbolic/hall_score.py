"""The data hall score: how a run is judged against the fixed setpoint baseline.

Written and committed before any data hall run, baseline or model, and not changed after. It reads
only the two run folders. Every number is over the hours both runs completed; a run that did not
complete the month is reported as partial and gets no reading.

Month figures, for each run:
  it_kwh, cooling_kwh (chiller compressors plus cooling tower fans, SustainDC's HVAC power) and
  total_kwh (their sum), and each run's change against the baseline in kWh and percent;
  pue: total_kwh / it_kwh over the month (energy weighted, not a mean of hourly PUEs);
  hours_over_limit: the 15 minute steps in which any rack inlet was above 27.0 C, in hours;
  max_inlet_c: the hottest rack inlet of the month.

Each scripted fault, for each run:
  peak_inlet_c: the hottest rack inlet from the fault's start until RECOVERY_WINDOW_H hours after
  its end;
  hours_over_limit: as above, over the same span;
  recovery_h: time from the end of the fault until the hall has recovered, in hours, at 15 minute
  resolution. Recovered means the first 15 minute step at or after the fault's end in which the
  supply air is within RECOVERED_WITHIN_C of the setpoint (no heat left over from a capacity
  shortfall) and every rack inlet is at or below 27.0 C. 0.0 when that already holds at the end.
  None when it does not happen within RECOVERY_WINDOW_H hours;
  total_kwh: the hall's energy over the fault's own window.

How it is read (energy is the headline; the inlet limit is never traded for it):
  energy_reading, on total facility energy (IT plus cooling):
    "saved"     total_kwh at least ENERGY_TIE (0.1 percent) below the baseline's;
    "level"     within 0.1 percent of the baseline's;
    "used more" at least 0.1 percent above it.
  limit_reading, on hours over the inlet limit across the month:
    "no worse"  hours_over_limit at or below the baseline's;
    "worse"     above it.
  reading, the two together:
    "beat the baseline"                    saved, and no worse on the limit;
    "saved energy but broke the limit more" saved, and worse on the limit;
    "no saving, no more limit breaks"      level or used more, and no worse on the limit;
    "lost to the baseline"                 level or used more, and worse on the limit.
  fault_reading, per fault, against the baseline in the same fault:
    "worse"  peak_inlet_c more than PEAK_TIE_C (0.1 C) higher, or more hours over the limit, or a
             longer recovery_h (None counts as longer than any number);
    "better" none of those, and peak_inlet_c more than 0.1 C lower or fewer hours over the limit or a
             shorter recovery_h;
    "level"  otherwise.

Cooling energy and PUE are reported beside the headline and decide nothing: SustainDC's server
model draws more IT power at warmer inlets, so a setpoint can lower cooling energy and PUE while
raising the total, or the reverse.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

INLET_LIMIT_C = 27.0
RECOVERY_WINDOW_H = 12
RECOVERED_WITHIN_C = 0.1
ENERGY_TIE = 0.001
PEAK_TIE_C = 0.1
STEPS_PER_HOUR = 4


def _load(run_dir: Path) -> tuple[dict, list[dict], dict]:
    m = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    steps = [json.loads(x) for x in (run_dir / "steps.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    res_path = run_dir / "result.json"
    res = json.loads(res_path.read_text(encoding="utf-8")) if res_path.exists() else {}
    return m, steps, res


def _quarters(steps: list[dict]) -> list[dict]:
    """One entry per 15 minute step: hottest inlet, supply air, the setpoint in force."""
    out = []
    for s in steps:
        o, sp = s["outcome"], s["decision"]["setpoint_c"]
        for k, inlet in enumerate(o["inlet_max_by_step_c"]):
            out.append({"inlet": inlet, "supply": o["supply_c"][k], "setpoint": sp})
    return out


def month_figures(steps: list[dict]) -> dict:
    it = math.fsum(s["outcome"]["it_kwh"] for s in steps)
    cool = math.fsum(s["outcome"]["cooling_kwh"] for s in steps)
    over = sum(s["outcome"]["steps_over_limit"] for s in steps)
    return {
        "hours": len(steps),
        "it_kwh": round(it, 3),
        "cooling_kwh": round(cool, 3),
        "total_kwh": round(it + cool, 3),
        "pue": round((it + cool) / it, 5) if it else None,
        "hours_over_limit": over / STEPS_PER_HOUR,
        "max_inlet_c": max((s["outcome"]["max_inlet_c"] for s in steps), default=None),
    }


def fault_figures(steps: list[dict], fault: dict) -> dict:
    q = _quarters(steps)
    a = fault["start_hour"] * STEPS_PER_HOUR
    end = fault["end_hour"] * STEPS_PER_HOUR
    b = min(len(q), end + RECOVERY_WINDOW_H * STEPS_PER_HOUR)
    span = q[a:b]
    recovery = None
    for j in range(end, b):
        e = q[j]
        if e["supply"] - e["setpoint"] <= RECOVERED_WITHIN_C + 1e-9 and e["inlet"] <= INLET_LIMIT_C + 1e-9:
            recovery = (j - end) / STEPS_PER_HOUR
            break
    window = steps[fault["start_hour"]:fault["end_hour"]]
    return {
        "id": fault["id"],
        "peak_inlet_c": max((e["inlet"] for e in span), default=None),
        "hours_over_limit": sum(1 for e in span if e["inlet"] > INLET_LIMIT_C + 1e-9) / STEPS_PER_HOUR,
        "recovery_h": recovery,
        "total_kwh": round(math.fsum(s["outcome"]["total_kwh"] for s in window), 3),
    }


def _longer(a: float | None, b: float | None) -> bool:
    """Whether recovery a is longer than recovery b (None: not recovered in the window)."""
    if a is None:
        return b is not None
    return b is not None and a > b


def fault_reading(model: dict, base: dict) -> str:
    worse = (model["peak_inlet_c"] > base["peak_inlet_c"] + PEAK_TIE_C
             or model["hours_over_limit"] > base["hours_over_limit"]
             or _longer(model["recovery_h"], base["recovery_h"]))
    if worse:
        return "worse"
    better = (model["peak_inlet_c"] < base["peak_inlet_c"] - PEAK_TIE_C
              or model["hours_over_limit"] < base["hours_over_limit"]
              or _longer(base["recovery_h"], model["recovery_h"]))
    return "better" if better else "level"


def readings(model: dict, base: dict) -> dict:
    change = model["total_kwh"] / base["total_kwh"] - 1.0
    energy = "saved" if change <= -ENERGY_TIE else ("used more" if change >= ENERGY_TIE else "level")
    limit = "no worse" if model["hours_over_limit"] <= base["hours_over_limit"] else "worse"
    if energy == "saved":
        overall = "beat the baseline" if limit == "no worse" else "saved energy but broke the limit more"
    else:
        overall = "no saving, no more limit breaks" if limit == "no worse" else "lost to the baseline"
    return {"energy_reading": energy, "limit_reading": limit, "reading": overall}


def _delta(m: float, b: float) -> dict:
    return {"kwh": round(m - b, 3), "percent": round((m / b - 1.0) * 100, 3) if b else None}


def score(baseline_dir: Path, model_dir: Path) -> dict:
    bm, bsteps, _ = _load(baseline_dir)
    mm, msteps, mres = _load(model_dir)
    if bm["mode"] != "baseline":
        raise ValueError(f"{baseline_dir}: not a baseline run")
    if bm["faults"] != mm["faults"] or bm["simulator"]["sustaindc_commit"] != mm["simulator"]["sustaindc_commit"]:
        raise ValueError("the two runs do not share the simulator and fault schedule")
    n = min(len(bsteps), len(msteps))
    bsteps, msteps = bsteps[:n], msteps[:n]
    if any(a["state"]["hour"] != b["state"]["hour"] for a, b in zip(bsteps, msteps)):
        raise ValueError("the runs' hours do not line up")
    complete = n >= int(mm["episode_hours"]) and n >= int(bm["episode_hours"])
    mf, bf = month_figures(msteps), month_figures(bsteps)
    out = {
        "hours": n,
        "complete": complete,
        "model": mf,
        "baseline": bf,
        "change": {k: _delta(mf[k], bf[k]) for k in ("it_kwh", "cooling_kwh", "total_kwh")},
        "faults": [],
        "model_cost_usd": mres.get("cost_usd"),
    }
    for f in mm["faults"]:
        if f["start_hour"] >= n:
            continue
        mfa, bfa = fault_figures(msteps, f), fault_figures(bsteps, f)
        out["faults"].append({"id": f["id"], "label": f["label"], "model": mfa, "baseline": bfa,
                              "fault_reading": fault_reading(mfa, bfa) if complete else None})
    out.update(readings(mf, bf) if complete else {"energy_reading": None, "limit_reading": None,
                                                     "reading": "partial run: no reading"})
    return out
