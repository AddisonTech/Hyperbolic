"""The Data Hall page (docs/hall) and its replay file, written by scripts/export_hall_replay.py."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
HALL = ROOT / "docs" / "hall"
RUN = "runs/v11opus/citylearn_challenge_2023_phase_2_online_evaluation_1_month_07_agent_citylearn_20261115T223945Z"


def load_export():
    spec = importlib.util.spec_from_file_location("export_hall_replay", ROOT / "scripts" / "export_hall_replay.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def replay() -> dict:
    return json.loads((HALL / "replay.json").read_text(encoding="utf-8"))


def test_replay_is_the_0160_opus_blind_month():
    """The replay is the 0.16.0 Opus blind run on tuning July, with the numbers its release reported."""
    d = replay()
    r = d["run"]
    assert d["format"] == "hyperbolic-hall-replay/1"
    assert (r["model_id"], r["prompt_version"], r["month"], r["release"]) == ("claude-opus-5-5", 11, "tuning-07",
                                                                             "0.16.0")
    assert (r["hours"], r["calls"], r["clamped_hours"], r["fallback_hours"]) == (743, 743, 45, 0)
    assert r["model_api_cost_usd"] == 9.90935
    assert r["source"] == {"run": RUN, "baseline": "results/baseline_tuning07"}
    assert d["kpi"]["model"]["cost_total"] == 0.939348 and d["kpi"]["baseline"]["cost_total"] == 1.0
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert RUN in changelog and "Opus blind $77.44" in changelog
    assert f"${d['totals']['model_cost_usd']:.2f}" == "$77.44"
    # The baseline side matches the committed baseline's own result.
    base = json.loads((ROOT / "results" / "baseline_tuning07" / "result.json").read_text(encoding="utf-8"))
    assert d["kpi"]["baseline"] == {k: base["district_kpis"][k] for k in d["kpi"]["baseline"]}


def test_replay_keeps_every_hour_and_stays_small():
    d = replay()
    s = d["steps"]
    n = len(s["time"])
    assert n == 743 and all(len(v) == n for v in s.values())
    assert (HALL / "replay.json").stat().st_size < 300_000
    assert all(s["reason"]) and set(s["status"]) <= {"ok", "clamped"}
    assert s["status"].count("clamped") == d["run"]["clamped_hours"]
    assert sum(s["acted"]) == d["totals"]["hours_acted"] == 459
    # The envelope only clamps a request, so every clamped hour is an hour the model acted.
    assert all(a for a, st in zip(s["acted"], s["status"]) if st == "clamped")
    assert s["time"][0] == "Day 1, 00:00" and s["time"][-1] == "Day 31, 22:00"
    # Running totals end at the run totals.
    t = d["totals"]
    assert (s["cum_base_cost"][-1], s["cum_model_cost"][-1]) == (t["base_cost_usd"], t["model_cost_usd"])
    assert (s["cum_base_grid"][-1], s["cum_model_grid"][-1]) == (t["base_grid_kwh"], t["model_grid_kwh"])
    # An hour the model acted on has at least one explicit request (null keeps the baseline action).
    for asked, acted in zip(s["asked"], s["acted"]):
        if acted:
            assert any(v is not None for row in asked for v in row)


def test_replay_holds_no_request_or_key():
    text = (HALL / "replay.json").read_text(encoding="utf-8")
    for bad in ("sk-ant", "request_sha256", "api_key", "ANTHROPIC", "tokens"):
        assert bad not in text


def test_replay_rebuilds_from_its_run():
    """When the run is on disk (runs/ is not committed), the export reproduces docs/hall/replay.json byte for byte."""
    if not (ROOT / RUN / "steps.jsonl").is_file():
        pytest.skip("run folder not on disk")
    mod = load_export()
    assert mod.dump(mod.build(ROOT / RUN, ROOT / "results" / "baseline_tuning07")) == (
        HALL / "replay.json").read_text(encoding="utf-8")


def test_hall_page_is_honest_and_safe():
    html = (HALL / "index.html").read_text(encoding="utf-8")
    assert "fetch('replay.json'" in html
    assert 'id="mReplay"' in html and ">Replay a real run<" in html
    assert "The hall, rack temperatures and chillers are an illustrative scene; no run value drives them." in html
    assert "built-in rule set stays in control" in html  # what it says when the file does not load
    assert "a single run on one tuning month" in html
    assert '<a href="https://github.com/AddisonTech/Hyperbolic/blob/main/docs/LIMITS.md">' in html
    assert not re.search(r"\.innerHTML\s*=", html) and "insertAdjacentHTML" not in html
    assert chr(0x2014) not in html and chr(0x2013) not in html


def test_viewer_and_readme_link_the_hall():
    assert '<a href="hall/">Data Hall Live</a>' in (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
    assert "(https://addisontech.github.io/Hyperbolic/hall/)" in (ROOT / "README.md").read_text(encoding="utf-8")


def test_vendor_files_match_their_recorded_hashes():
    """Every file in docs/hall/vendor is listed in its README with the sha256 of the npm package's file
    (scripts/vendor_hall.py --check compares with the packages themselves, over the network)."""
    import hashlib

    vendor = HALL / "vendor"
    rows = re.findall(r"^\| `([^`]+)` \| `([^`]+)` \| `([0-9a-f]{64})` \|$",
                      (vendor / "README.md").read_text(encoding="utf-8"), re.M)
    listed = {dest: digest for dest, _, digest in rows}
    on_disk = {p.relative_to(vendor).as_posix() for p in vendor.rglob("*") if p.is_file()} - {"README.md"}
    assert set(listed) == on_disk and len(listed) == 17
    for dest, digest in listed.items():
        assert hashlib.sha256((vendor / dest).read_bytes()).hexdigest() == digest, dest
    for lic in ("three/LICENSE", "fonts/barlow-condensed/LICENSE", "fonts/ibm-plex-sans/LICENSE"):
        assert lic in listed
    assert "three 0.128.0" in (vendor / "README.md").read_text(encoding="utf-8")


def test_hall_page_loads_nothing_from_outside():
    html = (HALL / "index.html").read_text(encoding="utf-8")
    sources = re.findall(r'<script[^>]*\ssrc="([^"]+)"', html) + re.findall(r'<link[^>]*\shref="([^"]+)"', html)
    sources += re.findall(r"url\(([^)]+)\)", html)
    assert sources and all(not re.match(r"^(https?:)?//", s) for s in sources), sources
    assert "fonts.googleapis.com" not in html and "cdnjs" not in html and "jsdelivr" not in html
    for s in sources:
        if not s.startswith("data:"):
            assert (HALL / s.strip("'\"")).is_file(), s
    assert "@font-face{font-family:'Barlow Condensed'" in html and "@font-face{font-family:'IBM Plex Sans'" in html


# -- the data hall run (0.18.0): docs/hall/datahall.json and the Data hall run mode --------------------

DH_RUN = "results/datahall/sustaindc_datahall_ny_july_agent_opus_20261202T220508Z"
DH_BASE = "results/datahall/sustaindc_datahall_ny_july_baseline_20261202T220420Z"


def datahall() -> dict:
    return json.loads((HALL / "datahall.json").read_text(encoding="utf-8"))


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_datahall_replay_is_the_0180_opus_month():
    d = datahall()
    r = d["run"]
    res = json.loads((ROOT / DH_RUN / "result.json").read_text(encoding="utf-8"))
    assert d["format"] == "hyperbolic-datahall-replay/1"
    assert (r["model_id"], r["release"], r["effort"], r["prompt_cache"]) == ("claude-opus-5-5", "0.18.0", "low", True)
    assert r["mode"].startswith("blind (no strategy given)")
    assert (r["hours"], r["calls"], r["clamped_hours"], r["fallback_hours"]) == (744, 744, res["clamped_steps"],
                                                                                res["fallback_steps"])
    assert r["model_api_cost_usd"] == res["cost_usd"] and r["source"] == {"run": DH_RUN, "baseline": DH_BASE}
    assert r["sustaindc_commit"] == "a92b4755aca560e34a98d14028dda629eb968482"
    from hyperbolic.hall_score import score

    assert d["score"] == json.loads(json.dumps(score(ROOT / DH_BASE, ROOT / DH_RUN)))
    assert d["score"] == json.loads((ROOT / DH_RUN / "score.json").read_text(encoding="utf-8"))


def test_datahall_replay_keeps_every_hour_word_for_word():
    d = datahall()
    s = d["steps"]
    assert all(len(v) == 744 for v in s.values())
    assert (HALL / "datahall.json").stat().st_size < 500_000
    steps, base = _jsonl(ROOT / DH_RUN / "steps.jsonl"), _jsonl(ROOT / DH_BASE / "steps.jsonl")
    assert s["reason"] == [x["decision"]["reason"] for x in steps]  # the model's reasons, unchanged
    assert s["applied"] == [round(x["decision"]["setpoint_c"], 2) for x in steps]
    assert s["status"].count("clamped") == d["run"]["clamped_hours"]
    # Faults, chiller states and utilization are the same in both runs, and play out where they were scheduled.
    for x, b in zip(steps, base):
        assert x["outcome"]["faults"] == b["outcome"]["faults"] and x["outcome"]["chillers"] == b["outcome"]["chillers"]
    for f in d["faults"]:
        assert all(f["id"] in s["faults"][h].split(",") for h in range(f["start_hour"], f["end_hour"]))
        assert f["id"] not in s["faults"][f["start_hour"] - 1].split(",")
    assert all(len(c) == 12 and set(c) <= set("RSsTF") for c in s["chillers"])
    assert "F" in "".join(s["chillers"]) and "T" in "".join(s["chillers"])
    # Each row's inlet is the supply air plus the row's approach, as in SustainDC.
    ap = d["layout"]["row_approach_c"]
    assert ap == [5.3, 5.0, 5.0, 5.3]
    for rows, sup in zip(s["m_rows"], s["m_supply"]):
        assert max(abs(x - (max(sup) + a)) for x, a in zip(rows, ap)) < 0.02
    assert s["cum_m_kwh"][-1] == round(d["score"]["model"]["total_kwh"], 1)
    assert s["cum_b_kwh"][-1] == round(d["score"]["baseline"]["total_kwh"], 1)


def test_datahall_replay_rebuilds_byte_for_byte_and_holds_no_request():
    mod = load_export()
    text = (HALL / "datahall.json").read_text(encoding="utf-8")
    assert mod.dump(mod.build_datahall(ROOT / DH_RUN, ROOT / DH_BASE)) == text
    for bad in ("sk-ant", "request_sha256", "api_key", "ANTHROPIC", "tokens", "OBSERVATION_JSON"):
        assert bad not in text


def test_hall_page_data_hall_mode_is_honest():
    html = (HALL / "index.html").read_text(encoding="utf-8")
    assert "fetch('datahall.json'" in html and 'id="mHall"' in html and ">Data hall run<" in html
    assert ("Rack colors, load columns, chiller states, alarms, the cooling unit and floor tile colors, the tiles and "
            "the log are driven by the run.") in html
    assert "so racks are colored by row (zone)" in html and "each SustainDC rack is shown on 2 or 3 neighboring racks" in html
    assert "The building, airflow particles, pipe flow, lights and camera are illustrative." in html
    assert "r*5+Math.floor(j*5/12)" in html  # the rack mapping the page states
    assert "One month, one run, on a simulator, with scripted faults" in html
    assert "Could not load '+what+'" in html and "the data hall run file" in html
    # The page says Claude lost; that is the pre-registered reading of the run.
    assert "Claude lost to the baseline in this run." in html and datahall()["score"]["reading"] == "lost to the baseline"
    assert '<a href="datahall.json">datahall.json</a>' in html
