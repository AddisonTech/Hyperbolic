"""The one declared diagnostic run, on made up homes. No simulator."""

import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent)]

import annex96_lane5_fakes as fakes  # noqa: E402
import diagnostic  # noqa: E402
import harness as hs  # noqa: E402
import lane3  # noqa: E402
from annex96_fakes import FakeThermostat  # noqa: E402
from test_annex96_lane3 import parameters  # noqa: E402
from test_annex96_lane5 import shown  # noqa: E402


@pytest.fixture(autouse=True)
def no_simulator(monkeypatch):
    monkeypatch.setattr(hs, "installed_packages", lambda: {})
    monkeypatch.setattr(hs, "code_state", lambda: ("0" * 40, True))
    monkeypatch.setattr(hs, "build_thermostat", FakeThermostat)
    monkeypatch.setattr(hs, "periodic_encoder", lambda: fakes.Encoder)


def test_the_diagnostic_run_is_lane_3_with_only_the_future_replaced(tmp_path):
    controller = diagnostic.RealFuture(parameters(), **lane3.FROZEN)
    seen = []
    plain = controller.planner.decide
    controller.planner.decide = lambda s, v: seen.append((s.step, v)) or plain(s, v)
    made = hs.run(controller, tmp_path / "diagnostic.jsonl", start=fakes.neighborhood)
    header = hs.read_log(made["path"])["header"]
    assert header["lane"] == "diagnostic_real_future" and header["settings"] == {**lane3.FROZEN,
                                                                                 "batteries_only": False}
    env = fakes.neighborhood()
    guess = lane3.Lane3(parameters(), **lane3.FROZEN)
    guess.start(controller_info(env))
    now, view = seen[0]
    same = guess.view(shown(env))
    for name in ("error_high", "error_low", "miss", "usable"):  # lane 3's own
        assert (getattr(view, name) == getattr(same, name)).all()
    assert type(view.temperature) is lane3.Temperature and type(view.battery) is lane3.Battery
    home = env.buildings[1]
    assert view.other[1] == pytest.approx(np.array(home.load[1:25]) + home.cooling_electricity_consumption[1:25])
    assert view.solar[1] == pytest.approx(-home.solar_generation[1:25])
    assert view.target.tolist() == [5.0] * 23 + [6.0] and view.released.all()
    assert not (view.other == same.other).all()


def controller_info(env):
    return hs.RunInfo(tuple(b.name for b in env.buildings), env.steps,
                      {b.name: hs.read_equipment(b) for b in env.buildings})
