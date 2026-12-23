"""What the run tool starts for each lane. Nothing is run."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools")]

import lane2  # noqa: E402
import lane3  # noqa: E402
import run_lane  # noqa: E402


def test_every_lane_is_started_as_it_is_frozen():
    made = {lane: run_lane.controller(lane) for lane in (1, 2, 3, 5, "diagnostic")}
    assert [c.lane for c in made.values()] == [1, 2, 3, 5, "diagnostic_real_future"]
    assert made[2].settings == lane2.FROZEN
    assert made[3].settings == made[5].settings == made["diagnostic"].settings == {**lane3.FROZEN,
                                                                                   "batteries_only": False}


def test_lane_4_is_not_built():
    with pytest.raises(SystemExit, match="lane 4 is not built"):
        run_lane.controller(4)


@pytest.mark.parametrize("extra", [["--official"], ["--name", "lane3"]])
def test_the_diagnostic_run_cannot_pass_for_a_lane(monkeypatch, extra):
    monkeypatch.setattr(sys, "argv", ["run_lane.py", "diagnostic", *extra])
    monkeypatch.setattr(run_lane, "one", lambda *a: pytest.fail("it was started"))
    with pytest.raises(SystemExit, match="never official"):
        run_lane.main()
