"""Who is given the real future and the home models, and what is refused. Made up homes, no simulator."""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent)]

import annex96_lane5_fakes as fakes  # noqa: E402
import harness as hs  # noqa: E402
import runner  # noqa: E402

LANE_5 = SimpleNamespace(lane=5)


@pytest.fixture(autouse=True)
def no_simulator(monkeypatch):
    monkeypatch.setattr(hs, "periodic_encoder", lambda: fakes.Encoder)


def test_only_lane_5_and_the_diagnostic_run_get_information():
    env = fakes.neighborhood()
    for lane in (1, 2, 3, 4):
        assert hs.lane_5_information(env, SimpleNamespace(lane=lane)) is None
    assert hs.lane_5_information(env, LANE_5).models is not None
    future = hs.lane_5_information(env, SimpleNamespace(lane=hs.DIAGNOSTIC))
    assert future.models is None and future.inputs is None


def test_what_a_device_cannot_give_is_capped_before_anyone_is_told():
    """As in the simulator: the network and the meter get the cooling that was delivered, not the demand."""
    future = hs.lane_5_information(fakes.neighborhood(), LANE_5)
    cold = future.inputs[0, :, fakes.INPUTS.index("cooling_demand")] * 10
    assert cold[[2, 3, 10]] == pytest.approx([0.0, 2.0, 2.0])
    assert future.other[0, 3] - fakes.neighborhood().buildings[0].load[3] == pytest.approx(0.5)


@pytest.mark.parametrize("name", ["lane1.py", "lane2.py", "lane3.py", "mpc.py"])
def test_no_other_lane_and_not_the_optimizer_names_the_information(name):
    text = (ROOT / "annex96" / name).read_text()
    assert "lane_5_information" not in text and "lane5" not in text and "Lane5" not in text


def test_the_information_refuses_anything_after_january_31():
    assert hs.lane_5_information(fakes.neighborhood(31), LANE_5).other.shape == (2, 744)
    with pytest.raises(runner.Refused, match="743"):
        hs.lane_5_information(fakes.neighborhood(32), LANE_5)


@pytest.mark.parametrize("where, name", [("energy_simulation", "non_shiftable_load"),
                                         ("weather", "outdoor_dry_bulb_temperature"),
                                         ("energy_simulation", "indoor_dry_bulb_temperature")])
def test_a_series_that_goes_past_the_run_is_refused(where, name):
    env = fakes.neighborhood(31)
    data = getattr(env.buildings[1], where)
    setattr(data, name, np.append(getattr(data, name), 1.0))
    with pytest.raises(runner.Refused, match="745 hours and the run has 744"):
        hs.lane_5_information(env, LANE_5)
