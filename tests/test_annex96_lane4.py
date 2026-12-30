"""Lane 4's controller: when it asks, what it counts, that every hour goes through once, and what it can change. Made up
homes and no simulator."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent)]

import annex96_hindsight_fakes as made_up  # noqa: E402
import harness  # noqa: E402
import hindsight as hs  # noqa: E402
import lane4  # noqa: E402
import lane4_advisor as adv  # noqa: E402
import lane4_input as li  # noqa: E402
import lane4_spending as sp  # noqa: E402
import mpc  # noqa: E402
from annex96_lane4_fakes import NAMES, advisor, hours, information, patch_the_harness, purse  # noqa: E402
from fingerprint import fingerprint  # noqa: E402
from lane3 import FROZEN, Lane3  # noqa: E402
from lane4_pipes import LauncherGone  # noqa: E402
from runner import Refused  # noqa: E402
from test_annex96_lane3 import observed, parameters, planner, view  # noqa: E402

JANUARY = [0, *range(23, 720, 24)]


@pytest.fixture(autouse=True)
def no_simulator(monkeypatch):
    patch_the_harness(monkeypatch)


class Told:
    """An advisor without a process: a list of branches, and everything it was asked."""

    lane, described = adv.STAND_IN_RUN, staticmethod(lambda: {})
    launcher = SimpleNamespace(check=lambda: None)

    def __init__(self, branches=(1,)):
        self.branches, self.asked = branches, []

    def decide(self, day, step, block):
        self.asked.append((day, step, block))
        return self.branches[min(len(self.asked), len(self.branches)) - 1]


def started(branches=(1,), days=3, **changes):
    own = lane4.Lane4(Told(branches), parameters(NAMES, **changes))
    own.start(information(days=days))
    return own


def no_plan(self, shown, view):
    """In place of the optimizer, where only the bookkeeping is looked at."""
    nothing = {h: 0.0 for h in self.homes}
    return nothing, nothing, {"solve_status": "ok"}


# When

def test_january_has_exactly_31_decisions_at_the_day_boundary():
    days = lane4.decision_days(744)
    assert list(days) == JANUARY and len(days) == 31 and list(days.values()) == list(range(1, 32))
    assert all(day == harness.day_of(step + 1) and (step == 0 or (step + 1) % 24 == 0) for step, day in days.items())
    assert all(step == hs.decision_steps(day)[0] for step, day in days.items())
    assert len(lane4.decision_days(672)) == 28


# Once

def test_every_hour_of_january_goes_through_exactly_once(monkeypatch):
    """All 743 calls to act(), steps 0 to 742, against a plain lane 3 that is shown the same hours."""
    monkeypatch.setattr(mpc.Planner, "plan", no_plan)
    own, plain = started(days=31), Lane3(parameters(NAMES), **FROZEN)
    plain.start(information(days=31))
    times = {"stored": [], "judged": [], "built": [], "looked ahead": []}
    for name, thing, call in (("stored", own, "remember"), ("judged", own.planner, "observe"),
                              ("built", own.builder, "take"), ("looked ahead", own, "view")):
        def once(shown, *more, name=name, inner=getattr(thing, call)):
            times[name].append(shown.step)
            return inner(shown, *more)
        monkeypatch.setattr(thing, call, once)

    def warm(step, seen, targets):  # a surprise now and then, some of them at a decision step
        if step in (95, 200, 311):
            seen[NAMES[step % 2]]["indoor_dry_bulb_temperature"] = 40.0

    for shown in hours(days=31, change=warm):
        own.act(shown)
        plain.act(shown)
        for name in ("indoor", "heat", "other", "solar", "setpoint", "errors", "outdoor", "sun"):
            assert np.array_equal(getattr(own, name), getattr(plain, name)), (shown.step, name)
        assert np.array_equal(own.planner.total, plain.planner.total)
        assert np.array_equal(own.planner.surprised, plain.planner.surprised)
        assert own.planner.today == plain.planner.today and len(own.planner.today) == shown.step % 24 + 1
    assert times == dict.fromkeys(times, list(range(743)))
    assert [step for _, step, _ in own.advisor.asked] == JANUARY
    assert own.planner.surprised.any()


def test_a_step_that_comes_twice_or_is_left_out_stops_the_run(monkeypatch):
    monkeypatch.setattr(mpc.Planner, "plan", no_plan)
    shown, own = hours(), started()
    own.act(shown[0])
    for wrong in (shown[0], shown[2]):
        with pytest.raises(ValueError, match="after step 0"):
            own.act(wrong)


def test_the_last_step_is_taken_in_by_nobody(tmp_path, monkeypatch):
    monkeypatch.setattr(mpc.Planner, "plan", no_plan)
    env, own_parameters = made_up.make()
    told = advisor(tmp_path)
    own = lane4.Lane4(told, own_parameters)
    told.begin(tmp_path / "a.jsonl")
    harness.run(own, tmp_path / "a.jsonl", start=lambda: env)
    assert own.builder.now == own.planner.now == 70 and env.time_step == 71


# The counts

@pytest.mark.parametrize("name, surprised, miss, usable, high, only, expected", [
    ("nothing", [0, 0, 0, 0], [0, 0, 0, 0], [1, 1, 1, 1], [.5, .5, .5, .5], False, (0, 0, 4)),
    ("held from before", [1, 0, 0, 0], [0, 0, 0, 0], [1, 1, 1, 1], [.5, .5, .5, .5], False, (0, 1, 3)),
    ("a surprise in this very hour", [1, 0, 0, 0], [0, 5.01, 5.0, 0], [1, 1, 1, 1], [.5, .5, .5, .5], False, (0, 2, 2)),
    ("margins and a surprise in one home", [1, 0, 0, 0], [9, 0, 0, 0], [1, 1, 1, 1], [9, .5, .5, .5], False, (1, 0, 3)),
    ("a home without a usable model", [0, 0, 0, 0], [0, 0, 0, 0], [0, 1, 1, 1], [.5, .5, .5, .5], False, (0, 0, 3)),
    ("all of them at once", [1, 1, 0, 0], [0, 0, 9, 0], [0, 1, 0, 1], [9, .5, .5, .5], False, (1, 2, 1)),
    ("batteries only", [0, 1, 0, 0], [0, 0, 0, 0], [1, 1, 1, 1], [9, .5, .5, .5], True, (1, 1, 0))])
def test_the_counts_are_the_planners_own_a_moment_later_and_change_nothing(name, surprised, miss, usable, high, only,
                                                                       expected):
    settings, four = {**FROZEN, "margin_high": 1.0, "margin_low": 1.0}, {h: observed() for h in "abcd"}
    v = view(homes=4, miss=np.array(miss, float), usable=np.array(usable, bool),
             error_high=np.repeat(np.array(high, float)[:, None], 24, 1))
    p, shown = planner(view(homes=4), homes=four, settings=settings, only=only)
    p.surprised = np.array(surprised, bool)
    before = fingerprint(p, v)
    held = lane4.held_now(p, v)
    assert (held.by_margins, held.by_surprise, held.free) == expected
    assert fingerprint(p, v) == before
    events = p.decide(shown, v).events
    assert events["solve_status"] == "ok" and lane4.differs_from_the_planner(held, events, 4) == []
    assert (events["homes_held_by_margins"], events["homes_held_by_surprise"],
            4 - events["homes_held_to_thermostat"]) == expected


def test_a_surprise_seen_at_the_decision_step_is_in_the_counts_the_advisor_gets(tmp_path):
    def warm(step, seen, targets):
        if step == 23:
            seen[NAMES[0]]["indoor_dry_bulb_temperature"] = 40.0

    own = started()
    for shown in hours(change=warm)[:24]:
        own.act(shown) if shown.step in (0, 22, 23) else plainly(own, shown)
    first, second = (json.loads(block) for _, _, block in own.advisor.asked)
    assert (first["homes_held_by_surprise"], first["homes_free"]) == (0, 2)
    assert (second["homes_held_by_surprise"], second["homes_free"]) == (1, 1)


def plainly(own, shown):
    """A step without the optimizer."""
    own.builder.take(shown)
    own.planner.observe(shown, own.view(shown))


def test_counts_that_are_not_the_planners_stop_the_run(monkeypatch):
    monkeypatch.setattr(lane4, "held_now", lambda planner, view: li.Held(1, 0, 1))
    with pytest.raises(RuntimeError, match="other counts"):
        started().act(hours()[0])


def test_an_hour_without_a_plan_has_no_counts_to_compare(monkeypatch):
    def fail(self, shown, view):
        raise mpc.SolveFailed(mpc.SOLVER)

    monkeypatch.setattr(mpc.Planner, "plan", fail)
    decision = started().act(hours()[0])
    assert decision.events == {"solve_status": mpc.SOLVER}
    assert lane4.differs_from_the_planner(li.Held(9, 9, 9), decision.events, 2) == []


# What it can change

def test_a_branch_changes_the_three_settings_and_nothing_else():
    for number, branch in enumerate(hs.branches("A"), 1):
        own = started()
        own.builder.take(hours()[0])
        own.builder.block(li.Held(0, 0, 2))
        before = {k: v for k, v in vars(own.planner).items() if k != "settings"}
        rest = {k: v for k, v in vars(own).items() if k != "builder"}
        own.choose(number)
        assert own.planner.settings == branch
        assert {k: own.planner.settings[k] for k in ("margin_high", "margin_low", "surprise_c")} == {
            "margin_high": 0.5, "margin_low": 1.5, "surprise_c": 5.0}
        assert all(vars(own.planner)[k] is v for k, v in before.items()) and all(vars(own)[k] is v for k, v in rest.items())


@pytest.mark.parametrize("wrong", [0, 28, True, 1.0, "1", None, {"heat_price": 0.0}, np.int64(3)])
def test_nothing_but_a_branch_number_gets_through(wrong):
    own = started((wrong,))
    with pytest.raises(ValueError, match="no branch"):
        own.act(hours()[0])
    assert own.planner.settings == FROZEN


def test_the_branch_holds_for_the_whole_day_and_the_day_is_the_one_the_action_lands_in(monkeypatch):
    monkeypatch.setattr(mpc.Planner, "plan", no_plan)
    own, used = started((10, 3, 19)), []
    for shown in hours():
        own.act(shown)
        used.append(hs.branches("A").index(own.planner.settings) + 1)
    assert used == [10] * 23 + [3] * 24 + [19] * 24


def test_a_schedule_of_branches_gives_the_rows_of_the_diagnostics_daily_settings(tmp_path):
    numbers = [10, 3, 19]
    env, own_parameters = made_up.make()
    own = advisor(tmp_path, numbers)
    made = lane4.run(own, tmp_path / "a.jsonl", parameters=own_parameters, start=lambda: env)
    env, _ = made_up.make()
    straight = harness.run(hs.DailySettings([hs.branches("A")[n - 1] for n in numbers], numbers, own_parameters),
                           tmp_path / "b.jsonl", start=lambda: env)
    assert made["path"].read_bytes().split(b"\n", 1)[1] == straight["path"].read_bytes().split(b"\n", 1)[1]


# The run

@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """A run of three days with a good call, a retry and a fallback."""
    folder = tmp_path_factory.mktemp("lane4")
    with pytest.MonkeyPatch.context() as patch:
        patch_the_harness(patch)
        env, own_parameters = made_up.make()
        own = advisor(folder, (4, "code_fence", 11, "branch_0", "no_reply"))
        result = lane4.run(own, folder / "a.jsonl", parameters=own_parameters, start=lambda: env)
        own.purse.close()
    return {"result": result, "folder": folder, "log": harness.read_log(folder / "a.jsonl"), "advisor": [
        json.loads(line) for line in (folder / "a.advisor.jsonl").read_text().splitlines()]}


def test_the_hourly_log_is_lane_3s_with_empty_ai_columns_and_the_settings_in_its_first_line(made):
    header = made["log"]["header"]
    assert header["hour_columns"] == list(harness.HOUR_COLUMNS) and header["format"] == harness.LOG_FORMAT
    assert all(r[c] is None for r in made["log"]["hour_rows"]
               for c in ("ai_recommendation", "ai_accepted_change", "ai_fallback"))
    settings = header["settings"]
    assert settings["model"] == "stand_in_not_a_model" and settings["inference"] == {}
    assert settings["prompt"] == 0 and settings["prompt_sha256"] == adv.PLACEHOLDER.sha256
    assert not set(settings) & set(li.CHOSEN_BY_THE_ADVISOR)
    assert {k: settings[k] for k in ("margin_high", "margin_low", "surprise_c")} == {
        "margin_high": 0.5, "margin_low": 1.5, "surprise_c": 5.0}


def test_the_counts_in_every_input_are_the_hourly_logs(made):
    decisions = [r for r in made["advisor"][1:] if r["record"] == "decision"]
    assert [r["step"] for r in decisions] == [0, 23, 47] and [r["branch_used"] for r in decisions] == [4, 11, 1]
    for r in decisions:
        said, hour = json.loads(r["input_block"]), made["log"]["hour_rows"][r["step"]]
        assert said["homes_held_by_margins"] == hour["homes_held_by_margins"]
        assert said["homes_held_by_surprise"] == hour["homes_held_by_surprise"]
        assert said["homes_free"] == 2 - hour["homes_held_to_thermostat"]
    history = json.loads(decisions[-1]["input_block"])["history"]
    assert [line[li.HISTORY_COLUMNS.index("branch")] for line in history] == [4, 11]


def test_what_is_reported_about_a_run_is_kept_beside_its_log(made):
    checks = json.loads((made["folder"] / "a.check.json").read_text())
    assert checks == made["result"]["checks"] and checks["log_sha256"] == made["result"]["sha256"]
    assert (checks["scheduled_decisions"], checks["calls"], checks["retries"], checks["fallbacks"]) == (3, 3, 2, 1)
    assert checks["invalid_replies"] == 2 and checks["missing_replies"] == 1 and checks["costs_are_simulated"] is True


def test_a_whole_run_leaves_both_marks_with_the_hashes_of_its_two_logs(made):
    lines = [json.loads(x) for x in (made["folder"] / "ledger.jsonl").read_text().splitlines()]
    assert [x["event"] for x in lines[-2:]] == ["decisions_finished", "run_complete"]
    hashes = [hashlib.sha256((made["folder"] / n).read_bytes()).hexdigest() for n in ("a.jsonl", "a.advisor.jsonl")]
    assert [lines[-1]["hourly_log_sha256"], lines[-1]["advisor_log_sha256"]] == hashes


@pytest.mark.parametrize("where", ["after the last decision", "in the last step", "after the harness"])
def test_a_run_that_breaks_off_after_its_last_decision_has_only_the_first_mark(tmp_path, monkeypatch, where):
    monkeypatch.setattr(mpc.Planner, "plan", no_plan)
    env, own_parameters = made_up.make()
    own = advisor(tmp_path)

    def broken(*args, **kwargs):
        raise RuntimeError("broken off")

    if where == "after the last decision":
        act = lane4.Lane4.act
        monkeypatch.setattr(lane4.Lane4, "act", lambda self, shown: broken() if shown.step == 60 else act(self, shown))
    elif where == "in the last step":
        monkeypatch.setattr(adv.Advisor, "finish", broken)
    else:
        monkeypatch.setattr(adv.Advisor, "complete", broken)
    with pytest.raises(RuntimeError, match="broken off"):
        lane4.run(own, tmp_path / "a.jsonl", parameters=own_parameters, start=lambda: env)
    own.purse.close()
    assert purse(tmp_path).states == {"a": sp.BETWEEN}


def test_a_log_that_changed_after_it_was_closed_is_not_marked_complete(tmp_path, monkeypatch):
    monkeypatch.setattr(mpc.Planner, "plan", no_plan)
    env, own_parameters = made_up.make()
    own, run = advisor(tmp_path), harness.run

    def changed(*args, **kwargs):
        made = run(*args, **kwargs)
        (tmp_path / "a.advisor.jsonl").write_text("other")
        return made

    monkeypatch.setattr(harness, "run", changed)
    with pytest.raises(RuntimeError, match="not what it was"):
        lane4.run(own, tmp_path / "a.jsonl", parameters=own_parameters, start=lambda: env)
    assert own.purse.states == {"a": sp.BETWEEN}


def test_a_run_stops_at_its_next_hour_when_the_launcher_is_gone(tmp_path, monkeypatch):
    monkeypatch.setattr(mpc.Planner, "plan", no_plan)
    env, own_parameters = made_up.make()
    own, act = advisor(tmp_path), lane4.Lane4.act

    def and_then_it_goes(self, shown):
        if shown.step == 30:
            own.launcher.requests.close()
            own.launcher.listener.join(30)
        return act(self, shown)

    monkeypatch.setattr(lane4.Lane4, "act", and_then_it_goes)
    with pytest.raises(LauncherGone):
        lane4.run(own, tmp_path / "a.jsonl", parameters=own_parameters, start=lambda: env)
    assert env.time_step == 30 and own.purse.states == {"a": sp.STARTED}


def test_the_hash_of_the_code_covers_every_file_a_run_loads(monkeypatch, tmp_path):
    """In a process of its own, so that nothing the tests load counts."""
    program = ("import sys, pathlib\nh = pathlib.Path(sys.argv[1])\nsys.path[:0] = [str(h), str(h / 'tools')]\n"
               "import lane4_launcher, run_lane4\n"
               "files = [pathlib.Path(m.__file__).resolve() for m in list(sys.modules.values())"
               " if getattr(m, '__file__', None)]\n"
               "print('\\n'.join(f.relative_to(h).as_posix() for f in files if h in f.parents))\n")
    folder = (ROOT / "annex96").resolve()
    done = subprocess.run([sys.executable, "-B", "-c", program, str(folder)], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    started_as_files = {"lane4_caller.py", "lane4_stand_in.py"}
    assert set(done.stdout.split()) | started_as_files | {"lane3_parameters.json"} == set(lane4.CODE)
    before = lane4.code_sha256()
    for name in lane4.CODE:
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_bytes((folder / name).read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    monkeypatch.setattr(harness, "HERE", tmp_path)
    assert lane4.code_sha256() == before  # whatever the checkout did to the line ends
    (tmp_path / "tools" / "fingerprint.py").write_bytes(b"other")
    assert lane4.code_sha256() != before


def test_a_run_with_a_stand_in_is_no_lane_is_never_official_and_gets_nothing_of_the_future(made, tmp_path):
    header = made["log"]["header"]
    assert header["lane"] == made["advisor"][0]["lane"] == adv.STAND_IN_RUN == "not_a_lane_stand_in_advisor"
    assert header["official"] is False and header["settings"]["stand_in"] is True
    assert adv.STAND_IN_RUN not in (1, 2, 3, 4, 5, harness.DIAGNOSTIC)
    env, _ = made_up.make()
    assert harness.lane_5_information(env, type("C", (), {"lane": adv.STAND_IN_RUN})) is None
    with pytest.raises(Refused, match="never official"):
        lane4.run(advisor(tmp_path), tmp_path / "a.jsonl", official=True)
    assert not (tmp_path / "a.jsonl").exists()
    for name in ("lane4.py", "lane4_advisor.py", "lane4_input.py", "tools/run_lane4.py"):
        text = (ROOT / "annex96" / name).read_text(encoding="utf-8")
        assert "DIAGNOSTIC" not in text and "lane_5_information" not in text and "final_scoring" not in text


def test_a_run_refuses_to_start_with_the_key_in_its_environment(tmp_path, monkeypatch):
    own, plain = advisor(tmp_path), parameters(NAMES)
    ready = lane4.Lane4(Told(), plain)
    monkeypatch.setenv(lane4.KEY, "")  # an empty value is a value
    for start in (lambda: lane4.run(own, tmp_path / "a.jsonl"), lambda: lane4.Lane4(Told(), plain),
                  lambda: ready.start(information())):
        with pytest.raises(Refused, match="Start the run without it"):
            start()
    assert not (tmp_path / "a.jsonl").exists() and not (tmp_path / "a.advisor.jsonl").exists()


def test_only_the_name_of_the_key_is_looked_at():
    class Names:
        def __iter__(self):
            return iter(("PATH", "HYPERBOLIC_ANTHROPIC_KEY"))

        def __getitem__(self, name):
            pytest.fail("a value was read")

    with pytest.raises(Refused) as refused:
        lane4.refuse_the_key(Names())
    assert refused.value.__cause__ is None
    lane4.refuse_the_key({"HYPERBOLIC_ANTHROPIC_KEY_2": "", "PATH": ""})


def test_no_future_hour_and_no_unreleased_target_reaches_an_input_through_a_whole_run(tmp_path):
    """The made up month itself is changed, after hour 30: the loads, the setpoints and the third day's target."""
    def inputs(name, change):
        env, own_parameters = made_up.make()
        if change:
            for b in env.buildings:
                b.load[31:] = [9.0] * len(b.load[31:])
                b.energy_simulation.indoor_dry_bulb_temperature_heating_set_point[31:] = 17.0
            env.buildings[0].district_load_target.district_load_target[48:] = [50.0] * 24
        own = advisor(tmp_path / name)
        lane4.run(own, tmp_path / name / "a.jsonl", parameters=own_parameters, start=lambda: env)
        rows = [json.loads(x) for x in (tmp_path / name / "a.advisor.jsonl").read_text().splitlines()[1:]]
        return {r["step"]: r["input_block"] for r in rows if r["record"] == "decision"}

    one, other = inputs("one", False), inputs("other", True)
    assert (one[0], one[23]) == (other[0], other[23]) and one[47] != other[47]
    assert json.loads(other[47])["coming_day_target_kwh_per_hour"] == 50.0  # released by then
