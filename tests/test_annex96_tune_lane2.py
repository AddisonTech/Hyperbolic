"""Lane 2's tuning lists and the rule for the setting kept. No run is made."""

import hashlib
import json
import sys
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools")]

import tune_lane2 as tl  # noqa: E402
from lane2 import FROZEN  # noqa: E402

FIRST_ROUND_SHA256 = "40f4d25940655cecfd458add97f684650c3dcbbc8d74b4260a7816bd0fb269bc"


def test_the_first_list_has_40_different_settings_and_covers_every_pair_evenly():
    todo = tl.settings_to_try()
    assert len(todo) == len({tuple(s.values()) for s in todo}) == 40
    assert all(tuple(s) == tuple(tl.VALUES) for s in todo)
    for a, b in combinations(tl.VALUES, 2):
        pairs = [(s[a], s[b]) for s in todo[13:]]
        assert {pairs.count((x, y)) for x in tl.VALUES[a] for y in tl.VALUES[b]} == {3}


def test_the_recorded_list_is_the_one_the_code_makes_and_nothing_else_was_run():
    recorded = json.loads(tl.TUNING.read_text())
    assert recorded["settings_to_try"] == tl.settings_to_try()
    assert [r["settings"] for r in recorded["runs"]] in ([], recorded["settings_to_try"])
    second = recorded["second_list"]
    assert second["settings_to_try"] == tl.second_list()
    assert [r["settings"] for r in second["runs"]] in ([], second["settings_to_try"])
    runs = recorded["runs"] + second["runs"]
    assert [r["run"] for r in runs] == list(range(1, len(runs) + 1))
    assert second["kept"] == (tl.kept(runs) if second["runs"] else None)


def test_the_frozen_setting_is_the_one_that_was_kept():
    assert FROZEN == json.loads(tl.TUNING.read_text())["second_list"]["kept"]["settings"]


def test_the_first_40_runs_are_as_they_were_recorded():
    recorded = json.loads(tl.TUNING.read_text())
    first = {k: recorded[k] for k in ("settings_to_try", "runs", "kept")}
    assert len(first["runs"]) == 40 and first["kept"] is None
    assert hashlib.sha256((json.dumps(first, indent=2) + "\n").encode()).hexdigest() == FIRST_ROUND_SHA256


def test_the_second_list_has_20_different_settings_and_batteries_only_comes_first():
    todo = tl.second_list()
    assert len(todo) == len({tuple(s.values()) for s in todo}) == 20 == tl.MOST_RUNS - 40
    assert all(tuple(s) == tl.SETTINGS for s in todo)
    assert todo[0]["raise_max"] == 0.0 and all(s["raise_max"] > 0 for s in todo[1:])


def test_batteries_only_is_compared_with_lane_1_exactly():
    def log(*temperatures):
        return {"home_rows": [{"indoor_c": t, "heating_action_applied": 0.1, "heat_pump_kwh": 1.0} for t in temperatures]}

    assert tl.differs_from_lane_1(log(20.0, 21.0), log(20.0, 21.0)) == []
    assert tl.differs_from_lane_1(log(20.0, 21.0), log(20.0, 21.000000000000004)) == ["indoor_c"]
    assert tl.differs_from_lane_1(log(20.0), log(20.0, 21.0)) != []


def test_the_lowest_number_that_meets_the_comfort_condition_is_kept():
    def r(run, number, met):
        return {"run": run, "deciding_number": number, "comfort_condition_met": met}

    assert tl.kept([r(1, 20.0, True), r(2, 10.0, False), r(3, 15.0, True), r(4, 15.0, True)])["run"] == 3
    assert tl.kept([r(1, 20.0, False)]) is None
