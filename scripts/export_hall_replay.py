"""Export one recorded run as the replay file for the Data Hall page (docs/hall/replay.json).

The hall page is an illustrative 3D scene. Its "Replay a real run" mode steps through a recorded
Hyperbolic run: the model's reason for each hour, what it asked for, what reached the buildings,
and CityLearn's hourly cost and grid draw for that run and for the no-control baseline on the
same month. Every number is read from the run folders; nothing is typed in by hand.

    .venv\\Scripts\\python scripts\\export_hall_replay.py
    .venv\\Scripts\\python scripts\\export_hall_replay.py --check   # fail if the committed file differs

The default run is the 0.16.0 Opus blind month on tuning July (prompt version 11, no strategy
given), the blind-mode run with the lowest cost_total. Its folder is in runs/, which is kept on
this machine and not in git; the baseline is the committed results/baseline_tuning07.

Every hour is kept (743 on tuning July), so nothing is downsampled. Hourly values are rounded
for size (dollars to 4 decimals, kWh to 3); the running totals are summed at full precision first
and then rounded, so the last running total equals the run total. No request, reply, token count
or key is copied: only the decision's reason and actions, its status, and the simulated outcome.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RUN = ROOT / "runs" / "v11opus" / (
    "citylearn_challenge_2023_phase_2_online_evaluation_1_month_07_agent_citylearn_20261115T223945Z")
DEFAULT_BASELINE = ROOT / "results" / "baseline_tuning07"
DEFAULT_OUT = ROOT / "docs" / "hall" / "replay.json"
MAX_BYTES = 300_000

DEVICES = ("cooling", "dhw", "battery")
KPIS = ("cost_total", "carbon_emissions_total", "electricity_consumption_total", "discomfort_proportion",
        "all_time_peak_average")
MODES = {9: "rules computed in code", 10: "free to override the rules", 11: "blind (no strategy given)",
         12: "rules in words"}
MONTHS = {"tuning-06": "tuning June", "tuning-07": "tuning July", "tuning-08": "tuning August",
          "phase2": "phase 2 month"}
RELEASES = {"claude-opus-5-5": "0.16.0", "claude-fable-5-2": "0.17.0"}


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def model_name(model_id: str) -> str:
    """claude-opus-5-5 -> Opus 5.5"""
    m = re.fullmatch(r"claude-([a-z]+)-(\d+)-(\d+)", model_id)
    return f"{m.group(1).capitalize()} {m.group(2)}.{m.group(3)}" if m else model_id


def rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


def r(x: float | None, n: int) -> float | None:
    return None if x is None else round(x, n)


def build(run_dir: Path, baseline_dir: Path) -> dict:
    man = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    res = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
    bman = json.loads((baseline_dir / "manifest.json").read_text(encoding="utf-8"))
    bres = json.loads((baseline_dir / "result.json").read_text(encoding="utf-8"))
    sup = man["supervisor"]
    if sup.get("kind") != "live":
        raise SystemExit(f"{rel(run_dir)}: not a live model run")
    if not res.get("complete") or res.get("steps") != man["episode_hours"]:
        raise SystemExit(f"{rel(run_dir)}: run is not complete")
    if bman["mode"] != "baseline" or bman["dataset"] != man["dataset"]:
        raise SystemExit(f"{rel(baseline_dir)}: not the no-control baseline for {man['dataset']}")

    steps, base = load_jsonl(run_dir / "steps.jsonl"), load_jsonl(baseline_dir / "steps.jsonl")
    if len(steps) != len(base) or any(a["state"]["time_step"] != b["state"]["time_step"] for a, b in zip(steps, base)):
        raise SystemExit("run and baseline hours do not line up")
    buildings = man["buildings"]
    first = steps[0]["state"]["time_step"]

    def hour_sum(rec: dict, field: str) -> float:
        return math.fsum(rec["outcome"][b][field] for b in buildings)

    cols = {k: [] for k in ("time", "reason", "status", "acted", "asked", "applied", "base_cost", "model_cost",
                            "base_grid", "model_grid", "cum_base_cost", "cum_model_cost", "cum_base_grid",
                            "cum_model_grid")}
    run_tot = {"base_cost": [], "model_cost": [], "base_grid": [], "model_grid": []}
    for s, b in zip(steps, base):
        st, dec = s["state"], s["decision"]
        day = (st["time_step"] - first) // 24 + 1
        cols["time"].append(f"Day {day}, {int(st['shared']['hour']) - 1:02d}:00")
        cols["reason"].append(dec["reason"])
        cols["status"].append(dec["status"])
        asked = [[dec["actions"][bd][d] for d in DEVICES] for bd in buildings]
        base_act = st["baseline"]
        cols["acted"].append(1 if any(v is not None and round(v, 4) != round(base_act[bd][d], 4)
                                      for bd, row in zip(buildings, asked) for d, v in zip(DEVICES, row)) else 0)
        cols["asked"].append([[r(v, 4) for v in row] for row in asked])
        cols["applied"].append([[r(s["actions"][bd][d], 4) for d in DEVICES] for bd in buildings])
        for key, rec, field in (("base_cost", b, "cost_usd"), ("model_cost", s, "cost_usd"),
                                ("base_grid", b, "grid_kwh"), ("model_grid", s, "grid_kwh")):
            v = hour_sum(rec, field)
            run_tot[key].append(v)
            n = 4 if field == "cost_usd" else 3
            cols[key].append(round(v, n))
            cols["cum_" + key].append(round(math.fsum(run_tot[key]), n))

    model_id = sup["model_id"]
    month = man["simulator"]["month"]
    out = {
        "format": "hyperbolic-hall-replay/1",
        "run": {
            "model": model_name(model_id),
            "model_id": model_id,
            "prompt_version": sup["prompt_version"],
            "mode": MODES.get(sup["prompt_version"], f"prompt version {sup['prompt_version']}"),
            "release": RELEASES.get(model_id),
            "dataset": man["dataset"],
            "month": month,
            "month_label": MONTHS.get(month, month),
            "simulator": "CityLearn 3.0.2, three buildings with batteries, hot water tanks and heat pump cooling",
            "started_at": man["started_at"],
            "finished_at": res["finished_at"],
            "hours": res["steps"],
            "calls": res["calls"],
            "clamped_hours": res["clamped_steps"],
            "fallback_hours": res["fallback_steps"],
            "model_api_cost_usd": res["cost_usd"],
            "source": {"run": rel(run_dir), "baseline": rel(baseline_dir)},
        },
        "kpi": {"model": {k: res["district_kpis"][k] for k in KPIS},
                "baseline": {k: bres["district_kpis"][k] for k in KPIS}},
        "totals": {"base_cost_usd": round(math.fsum(run_tot["base_cost"]), 4),
                   "model_cost_usd": round(math.fsum(run_tot["model_cost"]), 4),
                   "base_grid_kwh": round(math.fsum(run_tot["base_grid"]), 3),
                   "model_grid_kwh": round(math.fsum(run_tot["model_grid"]), 3),
                   "hours_acted": sum(cols["acted"])},
        "buildings": buildings,
        "devices": list(DEVICES),
        "notes": [
            "Every hour of the run is included; nothing is downsampled.",
            "time is the start of the hour the decision governs, as the replay viewer labels it.",
            "asked is what the model asked for per building and device (null keeps CityLearn's baseline "
            "action); applied is what reached the building after the safety envelope.",
            "acted is 1 when the model asked, for any device, for an action other than that hour's baseline "
            "action (compared at 4 decimals); asking for the baseline's own value is not acting.",
            "base_cost and model_cost are CityLearn's hourly cost in dollars summed over the buildings; "
            "base_grid and model_grid are grid import in kWh summed the same way.",
            "kpi.cost_total is CityLearn's score: the mean over the buildings of each building's cost "
            "against the baseline, so it differs from the ratio of the summed dollars.",
        ],
        "steps": cols,
    }
    return out


def dump(data: dict) -> str:
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run", type=Path, default=DEFAULT_RUN)
    ap.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--check", action="store_true", help="compare with the file on disk instead of writing")
    a = ap.parse_args(argv)
    text = dump(build(a.run, a.baseline))
    size = len(text.encode("utf-8"))
    if size > MAX_BYTES:
        raise SystemExit(f"replay file is {size} bytes, over {MAX_BYTES}")
    if a.check:
        same = a.out.is_file() and a.out.read_text(encoding="utf-8") == text
        print(f"{rel(a.out)}: " + ("matches the run" if same else "differs from the run; rerun the export"))
        return 0 if same else 1
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {rel(a.out)}: {size} bytes, {len(json.loads(text)['steps']['time'])} hours")
    return 0


if __name__ == "__main__":
    sys.exit(main())
