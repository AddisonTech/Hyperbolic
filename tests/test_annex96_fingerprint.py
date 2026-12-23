"""The fingerprint that shows whether anything changed. Made up homes, no simulator."""

import sys
from pathlib import Path

import numpy as np
import pytest
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent)]

import annex96_lane5_fakes as fakes  # noqa: E402
import fingerprint as fp  # noqa: E402


@pytest.mark.parametrize("change", [
    lambda h: h.dynamics._hidden_state[0].add_(1e-6), lambda h: h.dynamics._model_input[7].__setitem__(-1, 0.5),
    lambda h: h.store.soc.__setitem__(3, 0.5), lambda h: h.store._efficiency_history.append(0.9),
    lambda h: h.store._capacity_history.append(9.0), lambda h: h.pump.next_time_step(),
    lambda h: h.dynamics.linear.bias.data.add_(1e-6)])
def test_the_fingerprint_sees_every_kind_of_state(change):
    homes = [fakes.Home("a", 48, seed=1), fakes.Home("b", 48, seed=2)]
    before = fp.fingerprint(homes)
    assert fp.fingerprint(homes) == before
    with torch.no_grad():
        change(homes[1])
    assert fp.fingerprint(homes) != before


def test_the_random_states_are_watched():
    before = fp.random_states()
    assert fp.random_states() == before
    np.random.random()
    after = fp.random_states()
    torch.rand(1)
    assert before != after != fp.random_states()


def test_something_that_cannot_be_looked_into_is_an_error_and_not_skipped():
    with pytest.raises(TypeError, match="no way to look inside"):
        fp.fingerprint({"a": iter([1, 2])})


def test_shared_finds_objects_arrays_and_tensors_that_both_can_reach():
    table, numbers = np.zeros(4), torch.zeros(4)
    for mine, theirs in (([1], None), (table[1:3], table), (numbers.view(2, 2), numbers)):
        theirs = mine if theirs is None else theirs
        assert fp.shared({"mine": mine}, [theirs]) and not fp.shared({"mine": mine}, [np.zeros(4), torch.zeros(4), [1]])
