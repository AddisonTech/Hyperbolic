"""The hindsight diagnostic's processes, proofs, record and report, on made up homes. No simulator."""

import collections
import copy
import functools
import hashlib
import inspect
import json
import random
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent)]

import annex96_hindsight_fakes as made_up  # noqa: E402
import harness  # noqa: E402
import hindsight as hs  # noqa: E402
import run_hindsight as tool  # noqa: E402
from lane3 import FROZEN, Lane3  # noqa: E402

LANE_1 = {"a": [24, 48, 72], "b": [24, 48, 72]}
SIX = hs.branches("A")[:3] + hs.branches("A")[9:12]


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    """A small stage from end to end: the proofs, the stage and lane 3's own log, with two real processes. The homes
    have a device that draws random values when it is built, and lane 3's own log is of homes without one."""
    folder, notes, before = tmp_path_factory.mktemp("hindsight"), tmp_path_factory.mktemp("notes"), random.getstate()
    make = functools.partial(made_up.make_by_january, notes)
    with pytest.MonkeyPatch.context() as patch:
        for name in ("installed_packages", "code_state", "build_thermostat"):
            patch.setattr(harness, name, getattr(harness, name))
        patch.setattr(harness.runner, "start", lambda *a, **k: pytest.fail("the simulator was started"))
        env, parameters = made_up.make()
        path = harness.run(Lane3(parameters, **FROZEN), folder / "lane3_a.jsonl", start=lambda: env)["path"]
        official = path, hashlib.sha256(path.read_bytes()).hexdigest()
        patch.setattr(tool, "official", lambda lane: official)
        patch.setattr(tool, "FOLDER", folder)
        patch.setattr(tool.hs, "branches", lambda stage: SIX)
        env, _ = made_up.make()
        other = harness.run(Lane3(parameters, **SIX[3]), folder / "other.jsonl", start=lambda: env)["path"]
        patch.setattr(tool, "day_1_in_tuning", lambda *a: {1: (53, tool.first_day(path)), 4: (22, tool.first_day(other))})
        proofs = tool.prove("A", "small", LANE_1, make, 2, out_days=())
        result = tool.run_stage("A", "small", LANE_1, make, 2)
    random.setstate(before)
    return {"folder": folder, "proofs": proofs, "result": result, "official": official, "builds": builds(notes)}


def builds(notes):
    """How often the homes were built on each path through the tool, and whether it was right after the seed."""
    paths = {"serve": "a worker", "one_after_another": "one after another", "run_stage": "straight through",
             "one_fixed": "a fixed run"}
    found = [json.loads(p.read_text()) for p in Path(notes).iterdir()]
    return collections.Counter((next((paths[a] for a in f["asked"] if a in paths), "?"), f["seeded"]) for f in found)


def test_the_forced_run_is_lane_3s_log_and_gives_the_same_one_after_another(ran):
    proofs = ran["proofs"]
    assert proofs["passed"] and proofs["official_log"]["passed"] and proofs["numbers_as_recorded"]
    assert proofs["day_1_the_same_as_in_tuning_runs"] == [22, 53]
    assert proofs["one_after_another"] == {"branch_days": 18, "different": 0, "starting_states_unchanged": True}
    first, rows = tool.split(ran["folder"] / "small_forced.jsonl")
    assert rows == tool.split(ran["official"][0])[1]
    assert json.loads(first)["lane"] == "diagnostic_daily_settings" and not json.loads(first)["official"]


def test_the_stage_counts_and_its_schedule_run_straight_through_gives_its_rows(ran):
    result = ran["result"]
    assert result["counts"] and all(result["proofs"].values()) and len(result["proofs"]) == 7
    assert result["choices_again"]["days"] == 3 and result["choices_again"]["mismatches"] == []
    days = result["days"]
    assert sum(result["setting_53_days"].values()) == len(days) == 3
    assert any(d["chosen"] != 1 for d in days)  # so another branch than lane 3's was carried on
    for d in days:
        assert d["cv_rmse"] == min(d["cv_rmse_by_branch"]) and len(d["cv_rmse_by_branch"]) == 6
    first = harness.read_log(ran["official"][0])
    assert [d["lane_3_cv_rmse"] for d in days] == harness.score(first)["tracking"]["daily_cv_rmse"]
    assert days[0]["cv_rmse_by_branch"][0] == days[0]["lane_3_cv_rmse"]  # day 1 starts where lane 3 does
    assert result["deciding_number"] == pytest.approx(sum(d["cv_rmse"] for d in days) / 3, abs=1e-12)


def test_every_branch_is_recorded_and_the_seconds_are_kept_apart(ran):
    lines = [json.loads(x) for x in (ran["folder"] / "small.branches.jsonl").read_text().splitlines()]
    assert lines[0]["branches"] == SIX and [(r["day"], r["branch"]) for r in lines[1:]] == [
        (d, b) for d in (1, 2, 3) for b in range(1, 7)]
    assert not any("seconds" in key for r in lines[1:] for key in r)
    assert len((ran["folder"] / "small.timing.jsonl").read_text().splitlines()) == 19


def test_another_log_or_another_first_line_is_not_taken_for_the_official_one(ran, tmp_path):
    path, (official, digest) = ran["folder"] / "small_forced.jsonl", ran["official"]
    first, rows = tool.split(path)
    changed = tmp_path / "changed.jsonl"
    changed.write_bytes(first + rows[:-3] + b"9" + rows[-2:])
    assert not tool.against_the_official_log(changed, official, digest)["passed"]
    header = json.loads(first)
    header["equipment"]["a"]["battery_kwh"] += 1
    changed.write_bytes(json.dumps(header).encode() + b"\n" + rows)
    found = tool.against_the_official_log(changed, official, digest)
    assert found["fields_that_differ"] == ["equipment"] and not found["passed"]


# The seed

@pytest.fixture
def same_generator(monkeypatch):
    """Puts back what the made up homes replace, and Python's generator."""
    for name in ("installed_packages", "code_state", "build_thermostat"):
        monkeypatch.setattr(harness, name, getattr(harness, name))
    monkeypatch.setattr(tool.runner, "start", lambda: pytest.fail("the simulator was started"))
    before = random.getstate()
    yield
    random.setstate(before)


def test_without_the_seed_two_builds_differ_and_the_start_check_fails(same_generator):
    one, other = (hs.begin(*made_up.make_unseeded()) for _ in range(2))
    assert one.fingerprint() != other.fingerprint()
    team = tool.Team(made_up.make_unseeded, LANE_1, 2)
    with pytest.raises(tool.ProofFailed, match="do not start from the same state"):
        team.__enter__()
    assert not any(p.is_alive() for p in team.processes)


DRAWN = [f"simulator.buildings[{n}].unused_tank.{what}" for n in (0, 1) for what in ("random_seed", "efficiency")]


@pytest.mark.parametrize("command, good", [("prove", "passed"), ("run_stage", "counts")])
def test_a_failed_start_check_records_the_facts_and_every_place_that_differ(same_generator, monkeypatch, command, good):
    monkeypatch.setattr(tool, "official", lambda lane: (None, None))
    monkeypatch.setattr(tool, "day_1_in_tuning", lambda *a: {})
    found = getattr(tool, command)("A", "x", LANE_1, made_up.make_unseeded, 2)
    assert found == {good: False, "stopped": "the processes do not start from the same state",
                     "facts_that_differ": ["fingerprint"], "places_that_differ": DRAWN,
                     "places_in_the_same_order": True}
    assert json.loads(json.dumps(found)) == found


def test_every_fact_and_place_that_is_not_the_same_everywhere_is_named():
    facts, places = {"steps": 1, "homes": ["a"]}, {"x": "1", "y": "2"}
    same = {"facts_that_differ": [], "places_that_differ": [], "places_in_the_same_order": True}
    assert tool.start_differences([facts] * 3, [places] * 3) == same
    assert tool.start_differences([facts, facts, {**facts, "steps": 2}], [places, places, {**places, "z": "3"}]) == {
        "facts_that_differ": ["steps"], "places_that_differ": ["z"], "places_in_the_same_order": False}
    assert tool.start_differences([facts] * 2, [places, {"y": "2", "x": "1"}]) == {
        **same, "places_in_the_same_order": False}
    assert tool.start_differences([facts] * 2, [places, {"x": "1"}])["places_that_differ"] == ["y"]


def test_with_the_seed_two_builds_are_the_same_and_the_start_check_passes(same_generator):
    one, other = (hs.begin(*made_up.make_by_january()) for _ in range(2))
    assert one.fingerprint() == other.fingerprint()
    assert one.env.buildings[0].unused_tank.efficiency != one.env.buildings[1].unused_tank.efficiency  # still drawn
    with tool.Team(made_up.make_by_january, LANE_1, 2) as team:
        assert team.facts["fingerprint"] == one.fingerprint()


def test_january_seeds_pythons_generator_right_before_the_build_and_no_other(same_generator, monkeypatch):
    import torch

    def states():
        return random.getstate(), repr(np.random.get_state()), torch.get_rng_state().tolist()

    seen = []
    monkeypatch.setattr(tool.runner, "start", lambda: seen.append(states()) or "homes")
    random.random()
    before = states()
    assert tool.january() == ("homes", None)
    assert seen[0][0] == random.Random(0).getstate() != before[0] and seen[0][1:] == before[1:]


def test_the_seed_comes_before_the_build_in_the_proofs_and_in_the_stage(ran):
    assert ran["proofs"]["passed"] and ran["result"]["counts"]
    assert ran["builds"] == {("a worker", True): 4, ("one after another", True): 2, ("straight through", True): 1}


def test_the_seed_comes_before_the_build_in_the_fixed_runs(same_generator, tmp_path, monkeypatch):
    notes = tmp_path / "notes"
    notes.mkdir()
    monkeypatch.setattr(tool, "FOLDER", tmp_path)
    monkeypatch.setattr(tool.hs, "branches", lambda stage: SIX[:2])
    monkeypatch.setattr(tool, "run_in_tuning", lambda *a: [])
    content = tool.fixed("A", "abc", None, LANE_1, {}, functools.partial(made_up.make_by_january, notes), 2)
    assert [r["branch"] for r in content["stages"]["A"]["fixed"]["runs"]] == [1, 2]
    assert builds(notes) == {("a fixed run", True): 2}


def test_nothing_in_the_tool_builds_the_simulator_but_january():
    for command in (tool.prove, tool.run_stage, tool.fixed):
        assert inspect.signature(command).parameters["make"].default is tool.january
    assert "make" not in inspect.getsource(tool.main)  # so the commands use january
    assert inspect.getsource(tool).count("runner.start") == inspect.getsource(tool.january).count("runner.start") == 1
    assert "runner.start" not in inspect.getsource(hs)


# What stops a stage

class FakeTeam:
    """Two days of made up answers, for what cannot go wrong with real copies."""

    def __init__(self, untouched=True, held="end", tie=True, change=lambda played: played):
        self.untouched, self.held, self.tie, self.change = untouched, held, tie, change

    def play(self, day, settings):
        return self.change(self.all_of(day, settings))

    def all_of(self, day, settings):
        return [{"record": {"day": day, "branch": n, "settings": settings[n - 1], "cv_rmse": 5.0 + (0 if self.tie else n), "out": False,
                            "worst_extra_hours": 0, "extra_hours": {"a": 0}, "end_fingerprint": "end"},
                 "rows": "", "hour_24": None, "actions": [], "controller": b"", "seconds": 1.0, "copy_seconds": 0.1}
                for n in range(1, len(settings) + 1)]

    def everyone(self, what, *arguments):
        return [True, self.untouched] if what == "unchanged" else ["end", self.held]


def with_first(**changes):
    return lambda played: [{**played[0], "record": {**played[0]["record"], **changes}}, *played[1:]]


@pytest.mark.parametrize("change, reason", [
    (lambda played: played[:-1], r"missing \[3\]$"), (lambda played: played[:1] + played, r"repeated \[1\]$"),
    (with_first(branch=2), r"missing \[1\], repeated \[2\], with other settings \[2\]$"),
    (with_first(branch=4), r"missing \[1\], unexpected \[4\]$"), (with_first(day=9), r"of another day \[1\]$"),
    (with_first(settings=SIX[1]), r"with other settings \[1\]$"), (lambda played: [], r"missing \[1, 2, 3\]$")])
def test_a_day_without_exactly_its_branches_stops_before_anything_is_chosen(tmp_path, monkeypatch, change, reason):
    monkeypatch.setattr(tool.hs, "choose", lambda records: pytest.fail("a branch was chosen"))
    monkeypatch.setattr(FakeTeam, "everyone", lambda *a: pytest.fail("a proof was made"))
    with pytest.raises(tool.ProofFailed, match="day 1: branches " + reason):
        tool.carry(FakeTeam(change=change), SIX[:3], tmp_path / "x.jsonl", {"steps": 48}, forced=False)


def test_a_repeated_answer_from_a_process_is_not_hidden(monkeypatch):
    class Pipe:
        def send(self, message): ...
        def recv(self): return True, {"record": {"branch": 1}}

    team = tool.Team.__new__(tool.Team)
    team.pipes = [Pipe()]
    monkeypatch.setattr(tool, "wait", lambda pipes: pipes)
    assert [p["record"]["branch"] for p in team.play(1, SIX[:3])] == [1, 1, 1]


@pytest.mark.parametrize("team, reason", [
    (FakeTeam(untouched=False), "day 1: the starting state"), (FakeTeam(held="other"), "day 1: a process does not"),
    (FakeTeam(tie=False), "day 2: branches that differ only in tomorrow_weight")])
def test_a_failed_proof_stops_the_run(tmp_path, team, reason):
    with pytest.raises(tool.ProofFailed, match=reason):
        tool.carry(team, SIX[:3], tmp_path / "x.jsonl", {"steps": 48}, forced=False)


def test_the_forced_run_has_to_be_out_on_exactly_the_days_written_down(ran, monkeypatch, tmp_path):
    assert tool.OUT_IN_THE_FORCED_RUN == [22, 23]
    monkeypatch.setattr(tool, "FOLDER", tmp_path)
    monkeypatch.setattr(tool, "official", lambda lane: ran["official"])
    monkeypatch.setattr(tool.hs, "branches", lambda stage: SIX[:3])
    monkeypatch.setattr(tool, "day_1_in_tuning", lambda *a: {})
    monkeypatch.setattr(tool, "again_in_turn", lambda *a: pytest.fail("it went on"))
    for name in ("installed_packages", "code_state", "build_thermostat"):
        monkeypatch.setattr(harness, name, getattr(harness, name))
    made_up.replace_in_the_harness()
    found = tool.prove("A", "out", LANE_1, made_up.make, 1, out_days=(2,))
    assert found["official_log"]["passed"] and found["setting_53_out_on_days"] == [] and not found["passed"]


def broken():
    raise ValueError("no homes today")


def test_an_error_in_a_process_ends_the_run_with_its_reason():
    team = tool.Team(broken, LANE_1, 1)
    with pytest.raises(RuntimeError, match="no homes today"):
        team.__enter__()
    assert not any(p.is_alive() for p in team.processes)


# Day 1 against tuning

TUNING_RUNS = {r["run"]: r["settings"] for r in json.loads(tool.TUNING.read_text())["corrected_optimizer"]["runs"]
               if r["run"] in tool.TUNED["B"]}


@pytest.fixture
def kept_harness(monkeypatch):
    for name in ("installed_packages", "code_state", "build_thermostat"):
        monkeypatch.setattr(harness, name, getattr(harness, name))  # put back what make() replaces


def switched_on_day_1(settings):
    """Day 1 as a branch runs it: started with lane 3's own setting, copied, then switched."""
    state = hs.begin(*made_up.make())
    assert state.controller.planner.settings == FROZEN
    return hs.play(state.copied(), settings, 1, LANE_1)


@pytest.mark.parametrize("run", tool.TUNED["B"])
def test_a_controller_started_with_a_setting_has_the_day_1_of_one_switched_to_it(tmp_path, kept_harness, run):
    env, parameters = made_up.make()
    path = harness.run(Lane3(parameters, **TUNING_RUNS[run]), tmp_path / "t.jsonl", start=lambda: env)["path"]
    header, day = json.loads(tool.split(path)[0]), tool.first_day(path)
    assert len(day["rows"].splitlines()) == 23 * 3 and len(day["hour_24"]) == 3
    assert tool.day_1_differences([switched_on_day_1(TUNING_RUNS[run])], {1: (run, day)}, header) == []


def test_any_difference_on_day_1_is_found_and_the_action_of_hour_24_is_left_out(tmp_path, kept_harness):
    env, parameters = made_up.make()
    path = harness.run(Lane3(parameters, **FROZEN), tmp_path / "t.jsonl", start=lambda: env)["path"]
    header, played = json.loads(tool.split(path)[0]), [switched_on_day_1(FROZEN)]
    lines = path.read_text().splitlines(keepends=True)

    def changed(line, column, columns):
        row = json.loads(lines[line])
        at = header[columns].index(column)
        row[at] = "another" if isinstance(row[at], str) else (row[at] or 0.0) + 1e-9
        copy_ = tmp_path / "changed.jsonl"
        copy_.write_bytes("".join([*lines[:line], json.dumps(row, separators=(",", ":")) + "\n",
                                   *lines[line + 1:]]).encode())
        return tool.day_1_differences(played, {1: (53, tool.first_day(copy_))}, header)

    first_of_24 = 1 + 23 * 3
    for column in ("battery_action_requested", "heating_action_applied"):
        assert changed(first_of_24 - 3, column, "home_columns") == [
            "branch 1 differs from tuning run 53 in the first 23 decisions"]
    for column in hs.DECIDED:
        assert changed(first_of_24, column, "home_columns") == []
    assert changed(first_of_24 + 2, "solve_status", "hour_columns") == []
    for line, column, columns in ((first_of_24, "indoor_c", "home_columns"), (first_of_24 + 2, "floored_kwh", "hour_columns"),
                                  (first_of_24 + 1, "obs_electrical_storage_soc", "home_columns")):
        assert changed(line, column, columns) == ["branch 1 differs from tuning run 53 in hour 24"]
    assert changed(first_of_24 + 3, "indoor_c", "home_columns") == []  # day 2
    day = tool.first_day(path)
    assert tool.day_1_differences([switched_on_day_1(TUNING_RUNS[22])], {1: (53, day)}, header) != []


def test_a_day_1_that_differs_stops_the_run_before_anything_is_chosen(tmp_path, monkeypatch):
    monkeypatch.setattr(tool.hs, "choose", lambda records: pytest.fail("a branch was chosen"))
    header = {"steps": 48, "home_columns": ["x"], "hour_columns": ["y"]}
    day = {"columns": [["x"], ["y"]], "rows": "[1]\n", "hour_24": None}
    with pytest.raises(tool.ProofFailed, match="day 1: branch 2 differs from tuning run 22 in the first 23 decisions$"):
        tool.carry(FakeTeam(), SIX[:3], tmp_path / "x.jsonl", header, False, {2: (22, day)})


def test_the_tuning_logs_for_day_1_are_checked(tmp_path, monkeypatch):
    log = tmp_path / "log.jsonl"
    header = {"lane": 3, "settings": {**SIX[0], "batteries_only": False}, "clean_tree": True}
    log.write_text(json.dumps(header) + "\n")
    runs = [{"run": 53, "settings": SIX[0], "log": "log.jsonl", "log_sha256": hashlib.sha256(log.read_bytes()).hexdigest()}]
    monkeypatch.setattr(harness, "RUNS", tmp_path)
    monkeypatch.setattr(tool, "TUNING", tmp_path / "tuning.json")
    tool.TUNING.write_text(json.dumps({"corrected_optimizer": {"runs": runs}}))
    assert tool.in_tuning(SIX) == [(1, 53, log)]
    with pytest.raises(SystemExit, match=r"tuning runs \[22, 53\]"):  # one is missing
        tool.day_1_in_tuning("A", SIX)
    runs[0]["settings"] = SIX[1]
    tool.TUNING.write_text(json.dumps({"corrected_optimizer": {"runs": runs}}))
    with pytest.raises(RuntimeError, match="not a log of branch 2: settings"):
        tool.in_tuning(SIX)
    log.write_text("another log")
    with pytest.raises(SystemExit, match="not the log that was recorded"):
        tool.in_tuning(SIX)


# The second look at every choice

def on_disk(folder, days, carried):
    """A log of one home and its branch records. `days`: each day's (CV-RMSE, extra hours) by branch."""
    path, texts = folder / "s.jsonl", {}
    with open(folder / "s.branches.jsonl", "w") as file:
        file.write(json.dumps({"log": "s.jsonl", "branches": SIX[:3]}) + "\n")
        for d, branches in enumerate(days, 1):
            steps = [*hs.decision_steps(d), *([24 * d - 1] if d == len(days) else [])]
            for n, (cv, extra) in enumerate(branches, 1):
                text = texts[d, n] = "".join(f"[{t},{n}]\n[{t}]\n" for t in steps)
                file.write(json.dumps({"day": d, "branch": n, "settings": SIX[n - 1], "cv_rmse": cv, "extra_hours": {"a": extra, "b": -3},
                                       "out": extra > 7, "rows_sha256": hashlib.sha256(text.encode()).hexdigest()})
                           + "\n")
    path.write_bytes((json.dumps({"homes": ["a"], "steps": 24 * len(days)}) + "\n" + "".join(
        texts[d, n] for d, n in enumerate(carried, 1))).encode())
    return path


def told(days, chosen, rule_4=()):
    return [{"day": d, "chosen": n, "cv_rmse": branches[n - 1][0], "rule_4_used": d in rule_4,
             "branches_out": [i for i, (_, extra) in enumerate(branches, 1) if extra > 7],
             "cv_rmse_by_branch": [cv for cv, _ in branches]} for d, (branches, n) in enumerate(zip(days, chosen), 1)]


FOUR_DAYS = [[(5.0, 0), (4.0, 0), (4.5, 0)],  # the lowest
             [(5.0, 7), (4.0, 8), (4.5, 0)],  # the lowest is out
             [(4.0, 0), (4.0, 0), (9.0, 0)],  # a tie
             [(3.0, 9), (6.0, 8), (5.0, 8)]]  # all out: fewest hours, then the lowest
RIGHT = [2, 3, 1, 3]


def test_the_second_look_agrees_with_the_right_choices_and_with_choose(tmp_path):
    found = tool.choices_again(on_disk(tmp_path, FOUR_DAYS, RIGHT), told(FOUR_DAYS, RIGHT, [4]), SIX[:3])
    assert found == {"days": 4, "days_with_a_tie": [3], "mismatches": []}
    for branches, right in zip(FOUR_DAYS, RIGHT):
        assert hs.choose([{"branch": n, "cv_rmse": cv, "worst_extra_hours": extra, "out": extra > 7}
                          for n, (cv, extra) in enumerate(branches, 1)])[0] == right


@pytest.mark.parametrize("day, wrong", [(1, 1), (1, 3), (2, 2), (2, 1), (3, 2), (4, 1), (4, 2)])
def test_a_wrong_choice_is_found_whichever_rule_it_breaks(tmp_path, day, wrong):
    chosen = [wrong if d == day else n for d, n in enumerate(RIGHT, 1)]
    found = tool.choices_again(on_disk(tmp_path, FOUR_DAYS, chosen), told(FOUR_DAYS, chosen, [4]), SIX[:3])["mismatches"]
    assert f"day {day}: the branch chosen" in found and f"day {day}: the rows carried on" in found
    assert all(m.startswith(f"day {day}:") for m in found)


def test_the_right_choice_with_another_branch_carried_on_or_misreported_is_found(tmp_path):
    path = on_disk(tmp_path, FOUR_DAYS, [2, 3, 2, 3])
    assert tool.choices_again(path, told(FOUR_DAYS, RIGHT, [4]), SIX[:3])["mismatches"] == ["day 3: the rows carried on"]
    path = on_disk(tmp_path, FOUR_DAYS, RIGHT)
    assert tool.choices_again(path, told(FOUR_DAYS, RIGHT), SIX[:3])["mismatches"] == ["day 4: rule 4"]
    report = told(FOUR_DAYS, RIGHT, [4])
    report[1]["branches_out"] = []
    report[2]["cv_rmse_by_branch"][2] = float(np.nextafter(9.0, 0))
    assert tool.choices_again(path, report, SIX[:3])["mismatches"] == ["day 2: the branches out", "day 3: every CV-RMSE"]
    assert tool.choices_again(path, report[:3], SIX[:3])["mismatches"] == ["the days are not the same"]


def rewritten(records_path, change):
    """Changes the branch records on disk. `change` gets them without the first line and gives back what to write."""
    first, *lines = records_path.read_text().splitlines()
    records = change([json.loads(line) for line in lines])
    records_path.write_text("\n".join([first, *(json.dumps(r) for r in records)]) + "\n")


def on_day_1(branch, change):
    """Puts what change(record) gives in the place of one branch's record of day 1."""
    return lambda records: [new for r in records for new in (
        change(r) if (r["day"], r["branch"]) == (1, branch) else [r])]


# Everything else in the records stays as it was, so the numbers alone show nothing
CHANGED_RECORDS = [
    (on_day_1(2, lambda r: [{**r, "cv_rmse": 1.0}, r]), "day 1: branches repeated [2]"),  # the last copy is the right one
    (on_day_1(2, lambda r: [r, {**r, "cv_rmse": 1.0}]), "day 1: branches repeated [2]"),
    (on_day_1(2, lambda r: [r, r]), "day 1: branches repeated [2]"),
    (on_day_1(3, lambda r: [{**r, "settings": SIX[4]}]), "day 1: branches with other settings [3]"),
    (on_day_1(3, lambda r: [{**r, "branch": 999}]), "day 1: branches missing [3], unexpected [999]"),
    (on_day_1(3, lambda r: []), "day 1: branches missing [3]")]


@pytest.mark.parametrize("change, reason", CHANGED_RECORDS)
def test_records_on_disk_that_are_not_exactly_the_stages_branches_are_refused(tmp_path, change, reason):
    path = on_disk(tmp_path, FOUR_DAYS, RIGHT)
    rewritten(tmp_path / "s.branches.jsonl", change)
    assert tool.choices_again(path, told(FOUR_DAYS, RIGHT, [4]), SIX[:3])["mismatches"] == [reason]


@pytest.mark.parametrize("first", [
    {"log": "s.jsonl", "branches": SIX[:2]}, {"log": "s.jsonl", "branches": [SIX[1], SIX[0], SIX[2]]},
    {"log": "other.jsonl", "branches": SIX[:3]}, {}])
def test_the_first_line_of_the_branch_records_has_to_be_the_stages(tmp_path, first):
    path, records = on_disk(tmp_path, FOUR_DAYS, RIGHT), tmp_path / "s.branches.jsonl"
    records.write_text("\n".join([json.dumps(first), *records.read_text().splitlines()[1:]]) + "\n")
    assert tool.choices_again(path, told(FOUR_DAYS, RIGHT, [4]), SIX[:3])["mismatches"] == [
        "the first line of the branch records is not the stage's"]


@pytest.fixture
def quick_stage(ran, tmp_path, monkeypatch):
    """A stage of two days with made up answers. Call it with what happens to the branch records on disk before the
    second look."""
    class OneAnswer(FakeTeam):
        facts = None

        def __init__(self, *a):
            super().__init__(tie=True)

        def __enter__(self): return self
        def __exit__(self, *a): ...

        def all_of(self, day, settings):
            played = super().all_of(day, settings)
            for n, p in enumerate(played, 1):
                p["rows"] = "".join(f"[{n}]\n[0]\n" for _ in range(24 if day == 2 else 23)) + "[1]\n[0]\n" * (day == 2)
                p["record"].update(rows_sha256=hashlib.sha256(p["rows"].encode()).hexdigest(), worst_home="a",
                                   homes_held_by_margins=0, homes_held_by_surprise=0, solve_status={})
            return played

    monkeypatch.setattr(tool, "Team", OneAnswer)
    monkeypatch.setattr(tool, "FOLDER", tmp_path)
    monkeypatch.setattr(tool.hs, "branches", lambda stage: SIX[:3])
    monkeypatch.setattr(tool, "day_1_in_tuning", lambda *a: {})
    monkeypatch.setattr(tool, "header_for", lambda *a: {"homes": ["a"], "steps": 48})
    monkeypatch.setattr(tool, "official", lambda lane: ran["official"])
    monkeypatch.setattr(tool, "month", lambda *a: {"daily_cv_rmse": [5.0, 5.0], "deciding_number": 5.0,
                                                   "comfort_condition_met": True, "worst_extra_hours": 0})
    monkeypatch.setattr(tool, "as_recorded", lambda *a: True)

    def stage(change=lambda records: records):
        def straight_through(controller, path, start):
            rewritten(tmp_path / "s.branches.jsonl", change)
            return {"path": tmp_path / "s.jsonl"}

        monkeypatch.setattr(harness, "run", straight_through)
        return tool.run_stage("A", "s", LANE_1, lambda: (None, made_up.parameters()), 1)

    return stage


@pytest.mark.parametrize("change, reason", CHANGED_RECORDS)
def test_a_stage_whose_records_on_disk_are_not_its_branches_does_not_count(quick_stage, change, reason):
    result = quick_stage(change)
    assert result["counts"] is False and "passes" not in result
    assert result["choices_again"]["mismatches"] == [reason]
    assert [name for name, fine in result["proofs"].items() if not fine] == ["choices_the_same_when_worked_out_again"]


@pytest.mark.parametrize("wrong", [False, True])
def test_a_stage_with_a_wrong_choice_does_not_count(quick_stage, monkeypatch, wrong):
    if wrong:
        monkeypatch.setattr(tool.hs, "choose", lambda records: (2, False))  # a tie that has to go to branch 1
    result = quick_stage()
    assert result["counts"] is not wrong and ("passes" in result) is not wrong
    if wrong:
        assert "day 1: the branch chosen" in result["choices_again"]["mismatches"]


# The order of things

def done(counts=True, passes=False, code="c"):
    return {"proofs": {"passed": True, "code_sha256": code},
            "result": {"counts": counts, "passes": passes, "code_sha256": code}}


@pytest.mark.parametrize("stages, what, stage, reason", [
    ({}, "stage", "A", "before its proofs"), ({}, "prove", "B", "stage A comes first"),
    ({"A": {"proofs": {"passed": False, "code_sha256": "c"}}}, "stage", "A", "before its proofs"),
    ({"A": {"proofs": {"passed": True, "code_sha256": "old"}}}, "stage", "A", "before its proofs"),
    ({"A": done()}, "stage", "A", "has been run"), ({"A": done()}, "prove", "A", "has been run"),
    ({"A": done(counts=False)}, "prove", "B", "has to count"), ({"A": done()}, "stage", "B", "before its proofs"),
    ({"A": {**done(), "result": {"counts": False, "code_sha256": "c"}}}, "stage", "A", "did not count with this code"),
    ({"A": {**done(), "fixed": {}}}, "fixed", "A", "have been made"),
    ({"A": done(), "B": done(passes=True)}, "fixed", "B", "of stage A come first"),
    ({"A": done(code="old")}, "fixed", "A", "was run with other code"),
    ({"A": done(code="old")}, "prove", "A", "has been run"), ({"A": done(code="old")}, "stage", "A", "has been run"),
    ({"A": done(code="old")}, "prove", "B", "stage A was run with other code"),
    ({"A": done(code="old"), "B": {"proofs": done()["proofs"]}}, "stage", "B", "stage A was run with other code"),
    ({"A": {**done(code="old"), "fixed": {}}, "B": done(passes=True)}, "fixed", "B", "stage A was run with other code"),
    ({"A": {}}, "fixed", "A", "come after the stage"), ({"A": done(), "B": done()}, "fixed", "B", "only made if"),
    ({"A": done(passes=True), "B": done(passes=True)}, "fixed", "B", "only made if")])
def test_what_may_not_be_run_yet(stages, what, stage, reason):
    with pytest.raises(SystemExit, match=reason):
        tool.allowed({"stages": stages}, what, stage, "c")


@pytest.mark.parametrize("stages, what, stage", [
    ({}, "prove", "A"), ({"A": {"proofs": {"passed": True, "code_sha256": "c"}}}, "stage", "A"),
    ({"A": done()}, "fixed", "A"), ({"A": done(passes=True)}, "prove", "B"), ({"A": done()}, "prove", "B"),
    ({"A": {**done(), "fixed": {}}, "B": done(passes=True)}, "fixed", "B")])
def test_what_may_be_run(stages, what, stage):
    tool.allowed({"stages": stages}, what, stage, "c")


@pytest.mark.parametrize("stages, what, stage, again, reason", [
    ({"A": done()}, "prove", "A", "a reason", "the code is the same"),
    ({"A": done(code="old")}, "prove", "A", "  ", "needs a written reason"),
    ({"A": done(code="old")}, "stage", "A", "a reason", "goes with prove"),
    ({"A": done(code="old")}, "fixed", "A", "a reason", "goes with prove"),
    ({}, "prove", "A", "a reason", "nothing to run again"),
    ({"A": done(counts=False, code="old")}, "prove", "A", "a reason", "nothing to run again"),
    ({"A": done(code="old"), "B": done(code="old")}, "prove", "B", "a reason", "stage A was run with other code")])
def test_what_running_again_needs(stages, what, stage, again, reason):
    with pytest.raises(SystemExit, match=reason):
        tool.allowed({"stages": stages}, what, stage, "c", again)


def commands(monkeypatch, tmp_path, code):
    """The command line with everything that takes long replaced. `code` holds the hash the files have at the moment."""
    monkeypatch.setattr(tool, "OUTPUT", tmp_path / "out.json")
    monkeypatch.setattr(harness, "code_state", lambda: ("1" * 40, True))
    monkeypatch.setattr(tool, "code_hash", lambda files: code[0])
    monkeypatch.setattr(tool, "official", lambda lane: (lane, ""))
    monkeypatch.setattr(harness, "read_log", lambda path: {"run": harness.scorer.Run({}, {}, {}, {}, {})})
    monkeypatch.setattr(tool, "month", lambda path, lane_1: {"deciding_number": hs.LANE_3})
    monkeypatch.setattr(tool, "prove", lambda *a: {"passed": True})
    monkeypatch.setattr(tool, "run_stage", lambda stage, *a: {"counts": True, "passes": stage == "B", "days": []})
    monkeypatch.setattr(tool, "fixed", lambda stage, commit, code, lane_1, content: tool.kept(
        content, stage, "fixed", {"runs": []}))
    return lambda: json.loads((tmp_path / "out.json").read_text())


def test_after_a_code_correction_everything_is_kept_and_nothing_that_depended_on_it_counts(monkeypatch, tmp_path):
    code = ["first"]
    read = commands(monkeypatch, tmp_path, code)
    for line in ("prove A", "stage A", "fixed A", "prove B", "stage B", "fixed B"):
        assert tool.main(line.split()) == 0
    before = read()
    assert before["lane_4_list"][-1] == "surprise_c"
    code[0] = "corrected"
    for line in ("prove A", "stage A", "fixed A", "prove B", "stage B"):
        with pytest.raises(SystemExit):
            tool.main(line.split())
    assert read() == before
    assert tool.main(["prove", "A", "--again", " a wrong hour was read "]) == 0
    after = read()
    why = after["run_again"][0]
    assert why == {"reason": "a wrong hour was read", "stage_run_again": "A", "code_commit": "1" * 40,
                   "code_sha256": "corrected"}
    for stage in "AB":
        assert after["stages"][stage]["earlier"] == [
            {what: before["stages"][stage][what], "no_longer_counts": why} for what in ("proofs", "result", "fixed")]
        assert "result" not in after["stages"][stage] and "fixed" not in after["stages"][stage]
    assert "lane_4_list" not in after and after["earlier_lane_4_lists"] == [
        {"lane_4_list": before["lane_4_list"], "no_longer_counts": why}]
    with pytest.raises(SystemExit, match="stage A comes first"):
        tool.main(["prove", "B"])
    assert tool.main(["stage", "A"]) == 0 and tool.main(["prove", "B"]) == 0
    assert read()["stages"]["A"]["result"]["code_sha256"] == "corrected"


def test_code_that_changes_while_a_stage_runs_makes_it_not_count(monkeypatch, tmp_path):
    code = ["first"]
    read = commands(monkeypatch, tmp_path, code)
    assert tool.main(["prove", "A"]) == 0

    def run_stage(*a):
        code[0] = "changed"
        return {"counts": True, "passes": True}

    monkeypatch.setattr(tool, "run_stage", run_stage)
    assert tool.main(["stage", "A"]) == 1
    result = read()["stages"]["A"]["result"]
    assert result["counts"] is False and "changed while it ran" in result["stopped"] and "passes" not in result


def test_nothing_is_started_from_a_tree_that_is_not_clean(monkeypatch):
    monkeypatch.setattr(harness, "code_state", lambda: ("0" * 40, False))
    monkeypatch.setattr(tool, "prove", lambda *a: pytest.fail("it was started"))
    with pytest.raises(SystemExit, match="commit first"):
        tool.main(["prove", "A"])


# The report

def day(number, chosen, *branches, all_out=False):
    return {"day": number, "chosen": chosen, "every_branch_out": all_out, "records": [
        {"branch": n, "cv_rmse": cv, "out": extra > 7, "worst_extra_hours": extra, "worst_home": "a",
         "extra_hours": {"a": extra}, "homes_held_by_margins": 4, "homes_held_by_surprise": 2,
         "solve_status": {"ok": 24}} for n, (cv, extra) in enumerate(branches, 1)]}


def test_the_report_keeps_losing_on_tracking_apart_from_being_out():
    days = [day(1, 1, (5.0, 0), (6.0, 0)), day(2, 2, (5.0, 0), (4.0, 0)), day(3, 2, (3.0, 8), (4.0, 0)),
            day(4, 2, (3.0, 9), (4.0, 8), all_out=True)]
    cv = [5.0, 4.0, 4.0, 4.0]
    found = {"deciding_number": 4.25, "daily_cv_rmse": cv, "comfort_condition_met": False, "worst_extra_hours": 8}
    out = tool.stage_result(found, days, [6.0, 4.0, 5.0, 3.0])
    assert out["setting_53_days"] == {"chosen": 1, "lost_on_tracking": 1, "out_under_the_comfort_rule": 1,
                                      "every_branch_out": 1}
    assert [d.get("setting_53_had_the_lower_cv_rmse") for d in out["days"]] == [None, None, True, True]
    assert out["days_better_than_lane_3"] == 2 and out["days_rule_4_was_used"] == 1
    assert out["days_each_branch_was_chosen"] == {"1": 1, "2": 3} and not out["passes"]
    assert out["days"][2]["branches_out"] == [1] and out["change_in_percent"] == pytest.approx(-62.85, abs=0.01)


def test_the_best_fixed_setting_is_given_twice():
    def run(branch, number, met, out_days):
        return {"branch": branch, "deciding_number": number, "comfort_condition_met": met,
                "days_out_under_the_comfort_rule": out_days}

    runs = [run(1, 11.4, True, [22, 23]), run(2, 11.0, False, [31]), run(3, 11.6, True, [])]
    assert tool.best_fixed(runs) == {"by_the_monthly_condition": 1, "never_out_to_date": 3}
    assert tool.best_fixed(runs[1:2]) == {"by_the_monthly_condition": None, "never_out_to_date": None}


def test_the_settings_run_in_tuning_are_the_ones_written_down():
    runs = json.loads(tool.TUNING.read_text())["corrected_optimizer"]["runs"]
    a, b = hs.branches("A"), hs.branches("B")
    assert [r["run"] for r in runs if r["settings"] in a] == [22, 53]
    assert [r["run"] for r in runs if r["settings"] in b and r["settings"] not in a] == [21, 23, 44]


def test_a_fixed_run_goes_through_the_harness_and_cannot_pass_for_lane_3(tmp_path, monkeypatch):
    for name in ("installed_packages", "code_state", "build_thermostat"):
        monkeypatch.setattr(harness, name, getattr(harness, name))
    monkeypatch.setattr(tool, "code_at", lambda commit: f"code of {commit}")
    out = tool.one_fixed((4, SIX[3], tmp_path / "f.jsonl", LANE_1, made_up.make))
    assert out["code_commit"] == "0" * 40 and out["code_sha256"] == "code of " + "0" * 40
    header = harness.read_log(tmp_path / "f.jsonl")["header"]
    assert header["lane"] == "diagnostic_fixed_setting" and out["branch"] == 4 and out["settings"] == SIX[3]
    assert {k: header["settings"][k] for k in SIX[3]} == SIX[3]
    task = (4, SIX[3], tmp_path / "f.jsonl", LANE_1, lambda: pytest.fail("it was made again"))
    assert tool.one_fixed(task) == out
    beside, log = tmp_path / "f.record.json", tmp_path / "f.jsonl"
    hair = float(np.nextafter(out["deciding_number"], 0))
    for changes, reason in (({"deciding_number": hair}, "in deciding_number$"), ({"branch": 5}, "in branch$"),
                            ({"settings": SIX[4]}, "in settings$"), ({"code_sha256": "x"}, "in code_sha256$"),
                            ({"log_sha256": "0" * 64}, "not the log that was recorded")):
        beside.write_text(json.dumps({**out, **changes}))
        with pytest.raises(RuntimeError, match=reason):
            tool.one_fixed(task)
    beside.write_text(json.dumps(out))
    with pytest.raises(RuntimeError, match="not a log of branch 5: run, settings"):  # the log's own first line
        tool.one_fixed((5, SIX[4], *task[2:]))
    log.write_text(log.read_text() + " ")
    with pytest.raises(RuntimeError, match="not the log that was recorded"):
        tool.one_fixed(task)


def test_the_code_hash_at_a_commit_is_the_one_of_its_files():
    head = tool.subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout
    if not head:
        pytest.skip("not a git repository")
    shown = [tool.subprocess.run(["git", "-C", str(ROOT), "show", f"HEAD:annex96/{name}"], capture_output=True).stdout
             for name in tool.CODE]
    assert tool.code_at(head.strip()) == hashlib.sha256(b"".join(shown).replace(b"\r\n", b"\n")).hexdigest()
    assert tool.code_at("0" * 40) is None


def made(number, code="c"):
    return {"branch": number, "made_for": tool.OWN_RUN, "code_sha256": code, "log": f"{number}.jsonl", "deciding_number": 12.0 - number, "comfort_condition_met": number < 5,
            "days_out_under_the_comfort_rule": []}


def test_every_setting_has_one_fixed_run_and_the_ones_already_made_are_not_repeated(monkeypatch):
    class Pool:
        def __init__(self, *a, **k): ...
        def __enter__(self): return self
        def __exit__(self, *a): ...
        def imap_unordered(self, f, tasks, chunksize): return iter([made(t[0]) for t in tasks[::-1]])

    monkeypatch.setattr(tool.SPAWN, "Pool", Pool)
    again = []
    monkeypatch.setattr(tool, "checked_again", lambda record, number, *a: again.append(number) or record)
    monkeypatch.setattr(tool, "run_in_tuning", lambda settings, lane_1: [made(1), made(14)])
    content = tool.fixed("A", "abc", "c", LANE_1, {"stages": {"A": done()}})
    own = content["stages"]["A"]["fixed"]
    assert [r["branch"] for r in own["runs"]] == list(range(1, 28)) and own["best"]["by_the_monthly_condition"] == 4
    content["stages"]["B"] = done(passes=True)
    both = tool.fixed("B", "abc", "c", LANE_1, content)["stages"]["B"]["fixed"]["runs"]
    assert [r["branch"] for r in both] == list(range(1, 82))
    assert again == [n for n in range(2, 28) if n != 14]  # every reused one, and the tuning runs from their own logs
    with pytest.raises(RuntimeError, match="made with other code than the stage"):
        tool.fixed("A", "abc", "new", LANE_1, {"stages": {"A": done()}})
    content["stages"]["A"]["fixed"]["runs"][0]["deciding_number"] += 1e-12
    with pytest.raises(RuntimeError, match="branch 1: stage A's record does not match the tuning log"):
        tool.fixed("B", "abc", "c", LANE_1, content)


def test_two_fixed_runs_a_hair_apart_keep_their_order_through_the_record(tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "OUTPUT", tmp_path / "out.json")
    lower = 11.123456789012345
    higher = float(np.nextafter(lower, 12))
    runs = [{"branch": n, "deciding_number": number, "comfort_condition_met": True,
             "days_out_under_the_comfort_rule": []} for n, number in ((1, higher), (2, lower), (3, higher))]
    assert round(lower, 6) == round(higher, 6)  # rounded, branch 1 would win the tie
    tool.save({"stages": {"A": {"fixed": {"runs": runs}}}})
    read = json.loads((tmp_path / "out.json").read_text())["stages"]["A"]["fixed"]["runs"]
    assert read == runs
    assert tool.best_fixed(read) == {"by_the_monthly_condition": 2, "never_out_to_date": 2}


def test_the_record_keeps_what_it_replaces_and_rounds_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "OUTPUT", tmp_path / "out.json")
    first = tool.kept({}, "A", "proofs", {"passed": False})
    before = copy.deepcopy(first)
    second = tool.kept(first, "A", "proofs", {"passed": True})
    assert first == before and second["stages"]["A"]["earlier"] == [{"proofs": {"passed": False}}]
    number = hs.PASS_BELOW - 1e-12
    tool.save(tool.kept(second, "A", "result", {"deciding_number": number, "has_to_be_below": hs.PASS_BELOW,
                                                "change_in_percent": 1 / 3}))
    result = json.loads((tmp_path / "out.json").read_text())["stages"]["A"]["result"]
    assert result == {"deciding_number": number, "has_to_be_below": hs.PASS_BELOW, "change_in_percent": 1 / 3}
