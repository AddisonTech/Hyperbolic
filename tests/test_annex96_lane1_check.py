"""Amendment 1's arithmetic, on made up numbers. The simulator and the evidence file are not needed."""

import hashlib
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load():
    path = ROOT / "annex96" / "tools" / "lane1_check.py"
    spec = importlib.util.spec_from_file_location("annex96_lane1_check", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


lc = load()


def test_swap_takes_out_one_solar_and_puts_in_the_other():
    # Home a uses 5 and 4. With solar 2 and 6 its net is 3 and -2. With solar 1 and 3 instead it is 4 and 1.
    # Home b uses 1 in both hours and has no solar of its own. With solar 0 and 2 it is 1 and -1.
    net = {"a": [3.0, -2.0], "b": [1.0, 1.0]}
    own = {"a": [-2.0, -6.0], "b": [0.0, 0.0]}
    other = {"a": [-1.0, -3.0], "b": [0.0, -2.0]}
    swapped = lc.swap_solar(net, own, other)
    assert swapped == {"a": [4.0, 1.0], "b": [1.0, -1.0]}
    # The zero floor comes after the swap: home b's surplus does not help home a.
    assert lc.scorer.neighborhood(swapped) == [5.0, 1.0]
    # Swapping back gives the original.
    assert lc.swap_solar(swapped, other, own) == net


@pytest.mark.parametrize("own, other", [
    ({"a": [2.0]}, {"a": [-1.0]}),         # generation given as positive
    ({"a": [-2.0]}, {"a": [1.0]}),
    ({"a": [-2.0]}, {"b": [-1.0]}),        # another home
    ({"a": [-2.0]}, {"a": [-1.0, -1.0]}),  # another length
])
def test_swap_refuses_tables_that_do_not_line_up(own, other):
    with pytest.raises(ValueError):
        lc.swap_solar({"a": [3.0]}, own, other)


def test_comfort_numbers():
    indoor = {
        "a": [18.0, 19.5, 20.0, 24.0],  # 2 hours below, the limits are inside
        "b": [25.5, 22.0, 21.0, 19.0],  # 1 above, 1 below
        "c": [17.0, 18.0, 19.0, 19.5],  # below all the time
    }
    setpoint = {
        "a": [19.0, 21.0, 21.0, 21.0],  # 1.0 below is not more than 1 C below, 1.5 is, 1.0 is not
        "b": [20.0, 20.0, 20.0, 20.0],  # only the last hour is below, by 1.0
        "c": [18.5, 18.5, 18.5, 22.0],  # 1.5 below, 0.5 below, above, 2.5 below
    }
    out = lc.comfort_numbers(indoor, setpoint)
    assert out["home_hours"] == 12
    assert out["percent_below_20c"] == pytest.approx(7 / 12 * 100)
    assert out["percent_above_24c"] == pytest.approx(1 / 12 * 100)
    assert out["percent_in_band"] == pytest.approx(4 / 12 * 100)
    assert out["hours_outside"] == {"a": 2, "b": 2, "c": 4}
    assert out["hours_below_20c"] == {"a": 2, "b": 1, "c": 4}
    assert (out["median_hours_below_20c"], out["worst_hours_below_20c"]) == (2, 4)
    assert out["homes_below_20c_every_hour"] == 1
    assert out["degree_hours_below_20c"] == {"a": 2.5, "b": 1.0, "c": 6.5}
    assert out["degree_hours_above_24c"] == {"a": 0.0, "b": 1.5, "c": 0.0}
    assert out["coldest_indoor_c"] == 17.0
    assert out["percent_more_than_1c_below_setpoint"] == pytest.approx(3 / 12 * 100)
    # Setpoint 20 or more: 3 hours of a (19.5 is below), 4 of b (19.0 is below), 1 of c (19.5 is below).
    assert out["home_hours_with_setpoint_20c_or_more"] == 8
    assert out["percent_below_20c_when_setpoint_20c_or_more"] == pytest.approx(3 / 8 * 100)


def test_comfort_with_no_setpoint_at_20_or_more():
    out = lc.comfort_numbers({"a": [19.0]}, {"a": [18.0]})
    assert out["percent_below_20c_when_setpoint_20c_or_more"] is None


def test_nonbinding_starts_at_the_month_less_the_allowance():
    # 744 scored hours and an allowance of 7: 737 hours is nonbinding, 736 can still be exceeded by 8.
    out = lc.nonbinding({"a": 744, "b": 737, "c": 736, "d": 0}, 744)
    assert out == {"homes": 2, "percent_of_homes": 50.0, "lane_1_hours_outside": {"a": 744, "b": 737}}


def test_nonbinding_agrees_with_the_comfort_condition():
    # The worst any controller can do is every hour outside. The condition still passes exactly for nonbinding homes.
    lane_1 = {"a": 744, "b": 737, "c": 736, "d": 0}
    failing = lc.scorer.comfort_condition({h: 744 for h in lane_1}, lane_1)["failing_homes"]
    assert set(lane_1) - set(failing) == set(lc.nonbinding(lane_1, 744)["lane_1_hours_outside"])


def test_differences_between_two_runs():
    # Home a is apart by +1 and -3 from step 1 on: mean -2 / 4, absolute mean 4 / 4. Home b is 0.01 off, not apart.
    out = lc.differences({"a": [2.0, 3.0, 2.0, 0.0], "b": [0.01, 0.0, 0.0, 0.0]},
                         {"a": [2.0, 2.0, 5.0, 0.0], "b": [0.0, 0.0, 0.0, 0.0]})
    assert out["mean_hourly_difference_kwh_by_home"] == {"a": -0.5, "b": pytest.approx(0.0025)}
    assert out["mean_hourly_absolute_difference_kwh_by_home"] == {"a": 1.0, "b": pytest.approx(0.0025)}
    assert out["largest_hourly_difference_kwh_by_home"] == {"a": 3.0, "b": 0.01}
    assert out["first_step_apart_by_home"] == {"a": 1}


def evidence(tmp_path, rows):
    path = tmp_path / "e.csv"
    path.write_text("home,hour,net,solar,heating,battery,indoor_c,setpoint_c\n" + "".join(rows))
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def test_evidence_is_read_by_home_and_refused_when_wrong(tmp_path):
    rows = [f"{home},{hour},{home + hour},-1,2,0,19,20\n" for home in range(2) for hour in range(lc.HOURS)]
    path, digest = evidence(tmp_path, rows)
    out = lc.read_evidence(["x", "y"], path, digest)
    assert out["net"]["y"][:2] == [1.0, 2.0] and len(out["net"]["x"]) == lc.HOURS
    with pytest.raises(SystemExit, match="hash"):
        lc.read_evidence(["x", "y"], path)
    path, digest = evidence(tmp_path, [rows[1], rows[0], *rows[2:]])
    with pytest.raises(SystemExit, match="is not home"):
        lc.read_evidence(["x", "y"], path, digest)
    path, digest = evidence(tmp_path, rows[:-1])
    with pytest.raises(SystemExit, match="not 2 homes"):
        lc.read_evidence(["x", "y"], path, digest)
