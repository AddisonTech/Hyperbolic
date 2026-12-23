"""Lane 2's tuning list and the rule for the setting kept. No run is made."""

import json
import sys
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools")]

import tune_lane2 as tl  # noqa: E402


def test_the_list_has_40_different_settings_and_covers_every_pair_evenly():
    todo = tl.settings_to_try()
    assert len(todo) == len({tuple(s.values()) for s in todo}) == 40 == tl.MOST_RUNS
    assert all(tuple(s) == tuple(tl.VALUES) for s in todo)
    for a, b in combinations(tl.VALUES, 2):
        pairs = [(s[a], s[b]) for s in todo[13:]]
        assert {pairs.count((x, y)) for x in tl.VALUES[a] for y in tl.VALUES[b]} == {3}


def test_the_recorded_list_is_the_one_the_code_makes_and_nothing_else_was_run():
    recorded = json.loads(tl.TUNING.read_text())
    assert recorded["settings_to_try"] == tl.settings_to_try()
    assert [r["settings"] for r in recorded["runs"]] in ([], recorded["settings_to_try"])
    assert recorded["kept"] == (tl.kept(recorded["runs"]) if recorded["runs"] else None)


def test_the_lowest_number_that_meets_the_comfort_condition_is_kept():
    def r(run, number, met):
        return {"run": run, "deciding_number": number, "comfort_condition_met": met}

    assert tl.kept([r(1, 20.0, True), r(2, 10.0, False), r(3, 15.0, True), r(4, 15.0, True)])["run"] == 3
    assert tl.kept([r(1, 20.0, False)]) is None
