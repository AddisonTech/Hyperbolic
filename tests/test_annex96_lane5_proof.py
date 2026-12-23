"""The replay that lane 5 has to pass, on a recorded run of made up homes. No simulator."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent)]

import annex96_lane5_fakes as fakes  # noqa: E402
import harness as hs  # noqa: E402
import prove_lane5 as prove  # noqa: E402
from annex96_fakes import FakeThermostat  # noqa: E402
from lane1 import Lane1  # noqa: E402

LAWS = {"thermostat": {"kp": 0.01, "ki": 0.05, "dead_band": 0.5, "sum_limit": 10.0}}



@pytest.fixture(autouse=True)
def no_simulator(monkeypatch):
    monkeypatch.setattr(hs, "installed_packages", lambda: {})
    monkeypatch.setattr(hs, "code_state", lambda: ("0" * 40, True))
    monkeypatch.setattr(hs, "build_thermostat", FakeThermostat)
    monkeypatch.setattr(hs, "periodic_encoder", lambda: fakes.Encoder)


def test_the_replay_repeats_a_recorded_run_and_notices_a_changed_one(tmp_path):
    made = hs.run(Lane1(), tmp_path / "one.jsonl", start=fakes.neighborhood)
    log = hs.read_log(made["path"])
    found = prove.replay(log, fakes.neighborhood(), LAWS)
    assert found["hours"] == 48 and found["homes"] == 2
    assert found["largest_difference"]["indoor_c"] == found["largest_difference"]["battery_soc"] == 0.0
    assert prove.replay_passes(found, hours=48, homes=2)
    row = log["home_rows"][2 * 20]
    row["heating_action_applied"] = 0.0 if row["heating_action_applied"] > 0.5 else 1.0
    changed = prove.replay(log, fakes.neighborhood(), LAWS)
    assert changed["largest_difference"]["indoor_c"] > 1e-6 and not prove.replay_passes(changed, hours=48, homes=2)
