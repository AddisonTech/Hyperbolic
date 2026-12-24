"""The hindsight diagnostic's branches, choosing rule, copied state and days, on made up homes. No simulator."""

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent)]

import annex96_hindsight_fakes as made_up  # noqa: E402
import fingerprint as fp  # noqa: E402
import harness  # noqa: E402
import hindsight as hs  # noqa: E402
from lane3 import FROZEN, Lane3  # noqa: E402

LANE_1 = {"a": [24, 48, 72], "b": [24, 48, 72]}


@pytest.fixture(autouse=True)
def no_simulator(monkeypatch):
    for name in ("installed_packages", "code_state", "build_thermostat"):
        monkeypatch.setattr(harness, name, getattr(harness, name))  # put back what make() replaces
    monkeypatch.setattr(harness.runner, "start", lambda *a, **k: pytest.fail("the simulator was started"))


def record(branch, cv, worst=0):
    return {"branch": branch, "cv_rmse": cv, "worst_extra_hours": worst, "out": worst > 7, "extra_hours": {"a": worst}}


# The branches

def test_the_branches_are_the_ones_written_down_and_in_that_order():
    a, b = hs.branches("A"), hs.branches("B")
    assert (len(a), len(b)) == (27, 81) and a[0] == b[0] == FROZEN and b[:27] == a
    assert len({tuple(s.items()) for s in b}) == 81
    assert [s["tomorrow_weight"] for s in a[:4]] == [1.0, 0.5, 0.25, 1.0]
    assert [s["stored_value"] for s in a[:10:3]] == [0.0, 0.03, 0.08, 0.0]
    assert [s["heat_price"] for s in a[::9]] == [0.03, 0.01, 0.06]
    assert [s["surprise_c"] for s in b[::27]] == [5.0, 8.0, 3.0]
    assert {(s["margin_high"], s["margin_low"]) for s in b} == {(0.5, 1.5)}


def test_the_numbers_a_pass_is_read_from_are_the_ones_in_the_record():
    text = (ROOT / "annex96" / "PREREG.md").read_text()
    assert f"**below {hs.PASS_BELOW}**" in text and f"lane 3's {hs.LANE_3}, compared unrounded" in text
    assert hs.PASS_BELOW == hs.LANE_3 * 0.95
    assert not hs.passes(hs.PASS_BELOW, True) and not hs.passes(1.0, False)
    assert hs.passes(np.nextafter(hs.PASS_BELOW, 0), True)


# The rule

@pytest.mark.parametrize("records, expected", [
    ([record(1, 5.0), record(2, 4.0), record(3, 4.5)], (2, False)),
    ([record(1, 5.0), record(2, 4.0, 8), record(3, 4.5, 7)], (3, False)),  # 7 over is allowed and 8 is not
    ([record(1, 4.0), record(2, 4.0)], (1, False)),
    ([record(1, 5.0), record(2, 4.0), record(3, 4.0)], (2, False)),
    ([record(1, 4.0), record(2, float(np.nextafter(4.0, 0)))], (2, False)),  # not rounded
    ([record(1, 1.0, 12), record(2, 9.0, 9), record(3, 8.0, 9)], (3, True)),  # fewest hours, then CV-RMSE
    ([record(1, 8.0, 9), record(2, 8.0, 9)], (1, True))])
def test_the_choice(records, expected):
    assert hs.choose(records) == hs.choose(records[::-1]) == expected


@pytest.mark.parametrize("records, expected", [
    ([record(1, 4.0), record(2, 5.0)], hs.CHOSEN), ([record(1, 5.0), record(2, 4.0)], hs.LOST),
    ([record(1, 3.0, 8), record(2, 4.0)], hs.OUT), ([record(1, 3.0, 9), record(2, 4.0, 8)], hs.ALL_OUT),
    ([record(1, 3.0, 8), record(2, 4.0, 9)], hs.CHOSEN)])
def test_what_happened_to_lane_3s_setting_is_one_of_four(records, expected):
    assert hs.fate_of_the_first(records, *hs.choose(records)) == expected


def test_ties_are_asked_only_of_branches_that_differ_in_tomorrow_weight():
    settings = hs.branches("A")
    records = [record(n, float((n - 1) // 3)) for n in range(1, 28)]
    assert hs.ties_without_tomorrow(settings, records)
    assert not hs.ties_without_tomorrow(settings, records[:-1])
    records[4] = record(5, float(np.nextafter(1.0, 2)))
    assert not hs.ties_without_tomorrow(settings, records)
    records[4] = record(5, 1.0, 3)  # the same CV-RMSE and other comfort hours is no tie
    assert not hs.ties_without_tomorrow(settings, records)


@pytest.mark.parametrize("a, b, joins", [(True, True, False), (True, False, False), (False, True, True),
                                         (False, False, False)])
def test_surprise_c_joins_only_if_stage_a_fails_and_stage_b_passes(a, b, joins):
    assert hs.lane_4_list(a, b) == ["heat_price", "stored_value", "tomorrow_weight"] + ["surprise_c"] * joins


def test_comfort_is_counted_from_hour_0_to_the_end_of_each_day():
    warm = [21.0] * 72
    warm[0] = warm[23] = warm[24] = 24.5
    warm[71] = 19.9
    warm[30] = 20.0  # the limits are inside
    outside = hs.outside_to_date({"a": warm})
    assert outside == {"a": [2, 3, 4]}
    assert hs.comfort_to_date({"a": [8, 9, 9]}, {"a": [0, 2, 1]}, 1) == {
        "met": False, "extra_hours": {"a": 8}, "failing_homes": ["a"]}
    assert hs.comfort_to_date({"a": [8, 9, 9]}, {"a": [0, 2, 1]}, 2)["met"]


# The boundary

def test_every_decision_of_january_belongs_to_the_day_it_lands_in():
    steps = [(t, d) for d in range(1, 32) for t in hs.decision_steps(d)]
    assert [t for t, _ in steps] == list(range(743))
    assert all(harness.day_of(t + 1) == d for t, d in steps)
    assert hs.decision_steps(1) == range(0, 23) and hs.decision_steps(2) == range(23, 47)
    assert hs.decision_steps(31) == range(719, 743)


def test_a_days_target_is_released_at_its_first_decision():
    target = [float(t // 24 + 1) for t in range(72)]
    first = hs.decision_steps(2)[0]
    assert 2 not in harness.released_targets(target, first - 1) and 2 in harness.released_targets(target, first)


def test_the_days_setting_judges_the_last_hour_of_the_day_before_and_a_hold_stays(monkeypatch):
    state = hs.begin(*made_up.make())
    judged = []
    observe = type(state.controller.planner).observe

    def watched(self, shown, view):
        judged.append((shown.step, self.settings["surprise_c"]))
        if shown.step == 23:
            view.miss[:] = [4.0, 0.0]  # home a comes out 4 C above what was expected in day 1's last hour
        observe(self, shown, view)

    monkeypatch.setattr(type(state.controller.planner), "observe", watched)
    hs.play(state, {**FROZEN, "surprise_c": 5.0}, 1, LANE_1)
    kept = state.copied()
    low = hs.play(state, {**FROZEN, "surprise_c": 3.0}, 2, LANE_1)["record"]
    high = hs.play(kept, {**FROZEN, "surprise_c": 5.0}, 2, LANE_1)["record"]
    assert judged[22] == (22, 5.0) and judged[23] == (23, 3.0)
    assert low["homes_held_by_surprise"] == high["homes_held_by_surprise"] + 1
    after = hs.play(state, {**FROZEN, "surprise_c": 8.0}, 3, LANE_1)["record"]
    assert after["homes_held_by_surprise"] >= low["homes_held_by_surprise"]  # raising it releases nobody


# What is copied and carried

def test_a_branch_on_a_copy_leaves_the_state_alone_and_shares_nothing_with_it():
    state = hs.begin(*made_up.make())
    hs.play(state, FROZEN, 1, LANE_1)
    before, chance = state.fingerprint(), fp.random_states()
    copy = state.copied()
    assert copy.fingerprint() == before and copy.thermostat.env is copy.env is not state.env
    assert not [p for p in fp.shared(copy.parts(), state.parts())]
    other = hs.play(copy, hs.branches("A")[9], 2, LANE_1)["record"]
    assert state.fingerprint() == before != other["end_fingerprint"] and fp.random_states() == chance


@pytest.mark.parametrize("change", [
    lambda s: s.thermostat.sums.__setitem__(0, 9.0), lambda s: s.raw[0].__setitem__(3, 7.0),
    lambda s: s.controller.planner.surprised.__setitem__(0, True), lambda s: s.controller.planner.today.append(0.1),
    lambda s: s.controller.planner.previous[0].__setitem__((0, 0), 9.0),
    lambda s: s.controller.errors.__setitem__((20, 0), 9.0),
    lambda s: s.env.buildings[0].electrical_storage.soc.__setitem__(23, 0.9),
    lambda s: s.env.buildings[0].dynamics._hidden_state[0].add_(1e-6)])
def test_the_fingerprint_covers_everything_that_carries_over(change, a_day_in):
    state = a_day_in.copied()
    before, places = state.fingerprint(), state.places()
    change(state)
    assert state.fingerprint() != before == a_day_in.fingerprint()
    assert places == a_day_in.places() and state.places() != places  # and it can be said where


@pytest.fixture(scope="module")
def a_day_in():
    before = {n: getattr(harness, n) for n in ("installed_packages", "code_state", "build_thermostat")}
    state = hs.begin(*made_up.make())
    hs.play(state, FROZEN, 1, LANE_1)
    for name, value in before.items():
        setattr(harness, name, value)
    return state


def test_only_random_ids_are_left_out_of_the_fingerprint():
    one, other = hs.begin(*made_up.make()), hs.begin(*made_up.make())
    assert one.thermostat._Environment__uid != other.thermostat._Environment__uid
    assert one.fingerprint() == other.fingerprint()
    assert fp.fingerprint(*one.parts()) != fp.fingerprint(*other.parts())
    known = {"uid": "a", "x": [1, np.arange(3)]}
    assert hs.fingerprint_without_ids(known) == hs.fingerprint_without_ids({**known, "uid": "b"})
    assert hs.fingerprint_without_ids(known) != hs.fingerprint_without_ids({**known, "x": [1, np.arange(1, 4)]})
    assert hs.fingerprint_without_ids(known["x"]) == fp.fingerprint(known["x"])  # the same hash where there are no IDs


def test_the_places_are_exactly_what_the_fingerprint_covers(a_day_in):
    left_out = [p for p, v, _ in fp.walk(*a_day_in.parts()) if p[-1] in hs.RANDOM_IDS and isinstance(v, fp.PLAIN)]
    assert len(left_out) == 5  # the thermostat's, and each home's own and in the metadata
    assert len(a_day_in.places()) == sum(1 for _ in fp.walk(*a_day_in.parts())) - len(left_out)  # so none hides another
    one, two = [1.0], [1.0]
    shared, apart = hs.places_without_ids(x=[one, one]), hs.places_without_ids(x=[one, two])
    assert [p for p in shared if shared[p] != apart.get(p)] == ["x[1]"] and shared["x[1]"] == "the same as x[0]"
    assert list(hs.places_without_ids(x={"a": 1, 5: {"uid": 2, "b": 3}})) == ["x", "x['a']", "x[5]", "x[5]['b']"]


def test_a_state_that_follows_a_day_is_the_state_the_day_ended_in():
    state = hs.begin(*made_up.make())
    for day, number in ((1, 10), (2, 20)):
        played = hs.play(state.copied(), hs.branches("A")[number - 1], day, LANE_1)
        hs.follow(state, played["actions"], played["controller"])
        assert state.fingerprint() == played["record"]["end_fingerprint"]


def test_changing_the_settings_changes_nothing_else():
    state = hs.begin(*made_up.make())
    before = {k: v for k, v in vars(state.controller.planner).items() if k != "settings"}
    hs.use(state.controller, hs.branches("B")[80])
    assert state.controller.planner.settings == hs.branches("B")[80]
    assert all(vars(state.controller.planner)[k] is v for k, v in before.items())
    with pytest.raises(ValueError, match="exactly these settings"):
        hs.use(state.controller, {"heat_price": 0.01})


# Against the harness

def test_the_days_give_the_harness_own_rows_with_lane_3_and_with_a_daily_schedule(tmp_path):
    env, parameters = made_up.make()
    plain = harness.run(Lane3(parameters, **FROZEN), tmp_path / "lane3.jsonl", start=lambda: env)
    numbers = [10, 3, 19]
    schedule = [hs.branches("A")[n - 1] for n in numbers]
    env, _ = made_up.make()
    straight = harness.run(hs.DailySettings(schedule, numbers, parameters), tmp_path / "s.jsonl", start=lambda: env)
    for made, settings in ((plain, [FROZEN] * 3), (straight, schedule)):
        state, rows, cv = hs.begin(*made_up.make()), "", []
        for day, own in enumerate(settings, 1):
            played = hs.play(state, own, day, LANE_1)
            rows += played["rows"]
            cv.append(played["record"]["cv_rmse"])
        assert made["path"].read_bytes().split(b"\n", 1)[1] == rows.encode()
        assert made["score"]["tracking"]["daily_cv_rmse"] == cv
    header = json.loads(straight["path"].read_text().split("\n", 1)[0])
    assert header["lane"] == "diagnostic_daily_settings" and header["settings"] == {"branch_by_day": numbers}
    assert plain["path"].read_bytes().split(b"\n", 1)[1] != straight["path"].read_bytes().split(b"\n", 1)[1]


def test_no_branch_is_given_the_real_future():
    state = hs.begin(*made_up.make())
    assert type(state.controller) is Lane3
    for lane in (hs.DailySettings.lane, hs.FixedSetting.lane):
        controller = type("C", (), {"lane": lane})
        assert harness.lane_5_information(state.env, controller) is None
    text = (ROOT / "annex96" / "hindsight.py").read_text()
    assert "lane_5_information" not in text and "final_scoring" not in text
