"""The recovery of a lane 4 run that was cut off between its two marks: one that passes, and one that fails for every
check. Made up homes, a stand in and no simulator. The ledgers and the logs are in the tests' own folders."""

import hashlib
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent)]

import annex96_hindsight_fakes as made_up  # noqa: E402
import harness  # noqa: E402
import lane4  # noqa: E402
import lane4_advisor as adv  # noqa: E402
import lane4_launcher  # noqa: E402
import lane4_recovery as recovery  # noqa: E402
import lane4_spending as sp  # noqa: E402
import mpc  # noqa: E402
import run_lane4 as tool  # noqa: E402
from annex96_lane4_fakes import THREE_DAYS, advisor, patch_the_harness, purse  # noqa: E402
from runner import Refused  # noqa: E402
from test_annex96_lane4 import no_plan  # noqa: E402

ANSWERS = (4, "code_fence", 11, "branch_0", "no_reply")  # a good call, a retry and a fallback
ONE_HOUR = 3  # rows: two homes and the neighborhood
NAMES = ("a.jsonl", "a.advisor.jsonl")


class PowerLoss(BaseException):
    """The process is gone. Nobody writes anything down."""


@pytest.fixture(autouse=True)
def no_simulator(monkeypatch):
    patch_the_harness(monkeypatch)


def run_until(folder, step, how, plan=None, answers=ANSWERS, usage=(1000, 100), counts=None, **more):
    """A run that ends at a step after its last decision, and the parameters it was made with. Without a step it ends
    right after the last decision, before the hour of that decision is written down. `counts` is given what the run
    itself would have reported about its attempts."""
    with pytest.MonkeyPatch.context() as patch:
        patch_the_harness(patch)
        if plan:
            patch.setattr(mpc.Planner, "plan", plan)
        env, parameters = made_up.make()
        own, act = advisor(folder, answers, usage, **more), lane4.Lane4.act

        def ends(self, shown):
            if shown.step == step:
                raise how
            done = act(self, shown)
            if step is None and not own.purse.calls_left:
                raise how
            return done

        patch.setattr(lane4.Lane4, "act", ends)
        if isinstance(how, PowerLoss):
            patch.setattr(adv.Advisor, "interrupted", lambda self, error: None)
        with pytest.raises(type(how)):
            lane4.run(own, folder / "a.jsonl", parameters=parameters, start=lambda: env)
        if counts is not None:
            counts.update(own.counts)
        own.close()
        own.purse.close()
    return parameters


@pytest.fixture(scope="module")
def gone(tmp_path_factory):
    """Cut off at step 60 without a word, so the ledger has no hashes of what is left. The planner is replaced: what is
    looked at in most tests here is the bookkeeping."""
    folder = tmp_path_factory.mktemp("gone")
    return folder, run_until(folder, 60, PowerLoss(), no_plan)


@pytest.fixture
def left(gone, tmp_path, monkeypatch):
    """A copy of it for one test."""
    monkeypatch.setattr(mpc.Planner, "plan", no_plan)
    for path in gone[0].iterdir():
        shutil.copy2(path, tmp_path)
    return tmp_path


def recover(folder, parameters, name="a"):
    own = purse(folder)
    try:
        return recovery.recover(own, name, start=lambda: made_up.make()[0], parameters=parameters)
    finally:
        own.close()


def hashes(folder):
    return {n: hashlib.sha256((folder / n).read_bytes()).hexdigest() for n in NAMES}


def ledger(folder):
    return [json.loads(x) for x in (folder / "ledger.jsonl").read_text().splitlines()]


def change(path, number, how):
    """Change one line of a log. `how` gets the value and may change it, or give another."""
    lines = path.read_bytes().split(b"\n")
    value = json.loads(lines[number])
    value = how(value) or value
    lines[number] = json.dumps(value, separators=(",", ":")).encode()
    path.write_bytes(b"\n".join(lines))


# One that passes

def test_a_recovered_run_is_the_whole_run_and_asks_nobody(tmp_path, monkeypatch):
    """With the real planner, against the same run made without an interruption."""
    whole, cut = tmp_path / "whole", tmp_path / "cut"
    whole.mkdir(), cut.mkdir()
    env, parameters = made_up.make()
    own = advisor(whole, ANSWERS)
    made = lane4.run(own, whole / "a.jsonl", parameters=parameters, start=lambda: env)
    own.purse.close()
    run_until(cut, 60, OSError("made up"))
    before, charged = hashes(cut), purse(cut)
    spent = charged.charged
    charged.close()
    for where, name in ((adv, "ask"), (lane4_launcher.subprocess, "Popen"), (adv.Launcher, "attempt")):
        monkeypatch.setattr(where, name, lambda *a, **k: pytest.fail("somebody was asked"))
    found = recover(cut, parameters)
    assert found["passed"] is True and found["checks"] == dict.fromkeys(recovery.CHECKS, True)
    assert hashes(cut) == before
    rows = [(f / n).read_bytes().split(b"\n", 1)[1] for f, n in ((whole, "a.jsonl"), (cut, "a.recovery_1.jsonl"))]
    assert rows[0] == rows[1]
    header = harness.read_log(cut / "a.recovery_1.jsonl")["header"]
    assert header["settings"]["recovered_from"] == "a"
    checks = json.loads((cut / "a.recovery_1.check.json").read_text())
    for name in ("scheduled_decisions", "calls", "retries", "valid_replies", "invalid_replies", "missing_replies",
                 "timeouts", "refused_attempts", "decisions_without_a_call", "fallbacks",
                 "attempts_charged_at_the_maximum", "attempts_at_the_output_limit"):
        assert checks[name] == made["checks"][name], name
    assert checks["advisor_log_sha256"] == before["a.advisor.jsonl"]
    line, record = ledger(cut)[-1], cut / "a.recovery_1.record.json"
    assert line["event"] == "run_recovered" and (line["run"], line["recovery"]) == ("a", "a.recovery_1")
    assert {n: f["sha256"] for n, f in line["original"]["files"].items()} == before
    assert line["recovered"]["a.recovery_1.jsonl"] == adv.file_sha256(cut / "a.recovery_1.jsonl")
    assert line["record"] == {record.name: adv.file_sha256(record)} and json.loads(record.read_text())["passed"] is True
    again = purse(cut)
    assert again.states == {"a": sp.RECOVERED} and again.charged == spent


def test_a_recovered_run_counts_once_and_settles_its_number(left, gone):
    assert recover(left, gone[1])["passed"] is True
    before = ledger(left)
    with pytest.raises(Refused, match="Its state: recovered"):
        recover(left, gone[1])
    own = purse(left)
    assert own.settled(1)
    own.close()
    assert ledger(left) == before


def test_a_run_that_was_stopped_by_hand_between_its_marks_is_recovered_the_same_way(tmp_path, monkeypatch):
    parameters = run_until(tmp_path, 60, KeyboardInterrupt(), no_plan)
    monkeypatch.setattr(mpc.Planner, "plan", no_plan)
    cut = [x for x in ledger(tmp_path) if x.get("event") == "run_interrupted"]
    assert [x["cause"] for x in cut] == [sp.BY_HAND] and cut[0]["state"] == sp.BETWEEN
    assert {n: f["sha256"] for n, f in cut[0]["evidence"].items()} == hashes(tmp_path)
    assert recover(tmp_path, parameters)["passed"] is True


def test_a_last_line_that_breaks_off_is_kept_and_reported_and_is_no_row(left, gone):
    path = left / "a.jsonl"
    path.write_bytes(path.read_bytes()[:-5])
    rest = path.read_bytes().rsplit(b"\n", 1)[1]
    before = hashes(left)
    found = recover(left, gone[1])
    assert found["passed"] is True and hashes(left) == before and found["original"]["whole_hourly_rows"] == 60 * 3 - 1
    assert found["original"]["lines_that_break_off"] == {
        "hourly": {"bytes": len(rest), "sha256": hashlib.sha256(rest).hexdigest()}}


def test_a_log_with_its_first_line_only_can_be_recovered(left, gone):
    path = left / "a.jsonl"
    path.write_bytes(path.read_bytes().split(b"\n", 1)[0] + b"\n")
    assert recover(left, gone[1])["passed"] is True


# One that fails, for every check

def advisors(number, how):
    return lambda folder, patch: change(folder / "a.advisor.jsonl", number, how)


def hourly(number, how):
    return lambda folder, patch: change(folder / "a.jsonl", number, how)


def every_line(folder, number, how):
    for path in NAMES:
        change(folder / path, number, how)


def decision(folder):
    """The numbers of the lines with a decision."""
    return [n for n, x in enumerate((folder / "a.advisor.jsonl").read_text().splitlines()) if '"decision"' in x]


def without_a_decision(folder, patch):
    lines = (folder / "a.advisor.jsonl").read_bytes().split(b"\n")
    del lines[decision(folder)[1]]
    (folder / "a.advisor.jsonl").write_bytes(b"\n".join(lines))


def a_decision_twice(folder, patch):
    lines = (folder / "a.advisor.jsonl").read_bytes().split(b"\n")
    lines.insert(decision(folder)[1], lines[decision(folder)[1]])
    (folder / "a.advisor.jsonl").write_bytes(b"\n".join(lines))


def two_decisions_change_places(folder, patch):
    lines, (_, one, two) = (folder / "a.advisor.jsonl").read_bytes().split(b"\n"), decision(folder)
    lines[one], lines[two] = lines[two], lines[one]
    (folder / "a.advisor.jsonl").write_bytes(b"\n".join(lines))


def the_last_record_breaks_off(folder, patch):
    path = folder / "a.advisor.jsonl"
    path.write_bytes(path.read_bytes()[:-3])


def of_decision(which, **values):
    return lambda folder, patch: change(
        folder / "a.advisor.jsonl", decision(folder)[which], lambda r: r.update(values))


def more_rows_than_a_month(folder, patch):
    with open(folder / "a.jsonl", "ab") as file:
        file.write(b"[1]\n" * 40)


def several(*hows):
    return lambda folder, patch: [how(folder, patch) for how in hows]


def lines_changed(how, path="a.advisor.jsonl"):
    """`how` changes the list of a file's whole lines."""
    def change_them(folder, patch):
        *lines, rest = (folder / path).read_bytes().split(b"\n")
        how(lines)
        (folder / path).write_bytes(b"\n".join([*lines, rest]))
    return change_them


def put(lines, number, **values):
    """Change one of them. The number after the last one makes another out of the last."""
    lines[number:number + 1] = [json.dumps({**json.loads([*lines, lines[-1]][number]), **values}).encode()]


def in_the_ledger(number, **values):
    """Change what the ledger has of an attempt."""
    def change_it(lines):
        at = next(n for n, x in enumerate(lines) if b'"attempt"' in x and json.loads(x)["id"] == number)
        lines[at] = json.dumps({**json.loads(lines[at]), **values}).encode()
    return lines_changed(change_it, "ledger.jsonl")


def without_the_last_attempt(lines):
    lines[:] = [x for x in lines if json.loads(x).get("id") != 5]


def places_changed(one, two):
    def change_them(lines):
        lines[one], lines[two] = lines[two], lines[one]
    return lines_changed(change_them)


def says(lines, number, reply, **values):
    """Another reply, with everything the log says of it in order, so that only the day's decision can disagree."""
    branch = recovery.branch_of({"reply": reply})
    problem = None if branch is not None else adv.NO_REPLY if reply is None else adv.INVALID
    put(lines, number, reply=reply, valid=branch is not None, problem=problem, branch_used=branch, **values)


def said(number, reply):
    return lines_changed(lambda lines: says(lines, number, reply))


SAME = "0" * 64
VALID = '{"branch": 11, "reason": "made up"}'  # what the retry of the second day says too, but for the reason
# The lines of the advisor's log: 1 a call and 2 its decision. 3 a call without a valid reply, 4 a retry with one and 5
# the decision. 6 a call and 7 a retry without a valid reply and 8 the fallback. In the ledger the attempts are 1 to 5.
ATTEMPTS = {
    # the log and the ledger
    "a retry is not in the log": lines_changed(lambda lines: lines.pop(4)),
    "a call is not in the log": lines_changed(lambda lines: lines.pop(1)),
    "a call is in the log twice": lines_changed(lambda lines: lines.insert(3, lines[3])),
    "the ledger has another day": in_the_ledger(2, day=1),
    "the ledger has a call for the retry": in_the_ledger(3, retry=False),
    "the ledger has one less": lines_changed(without_the_last_attempt, "ledger.jsonl"),
    "the log has a retry for the call": advisors(3, lambda r: r.update(record="retry")),
    "the log has an attempt of another day": advisors(7, lambda r: r.update(day=2)),
    "the attempts are not in order": places_changed(3, 4),
    "an attempt is logged as refused": advisors(7, lambda r: r.update(record="refused", why="made up")),
    # the decision and its attempts
    "an attempt of another day in both": several(advisors(3, lambda r: r.update(day=1)), in_the_ledger(2, day=1)),
    "an attempt after its decision": places_changed(7, 8),
    "a refusal after the last decision": lines_changed(lambda lines: put(lines, len(lines), record="refused")),
    "the step of a call": advisors(3, lambda r: r.update(step=r["step"] + 1)),
    "the step of a retry": advisors(4, lambda r: r.update(step=r["step"] + 1)),
    "the input hash of a call": advisors(1, lambda r: r.update(input_sha256=SAME)),
    "the input hash of a retry": advisors(7, lambda r: r.update(input_sha256=SAME)),
    "the input hash of a decision": of_decision(1, input_sha256=SAME),
    "a day that is true": advisors(1, lambda r: r.update(day=True)),
    # the replies, with everything the log says of each in order
    "a reply that is not valid": said(1, '{"branch": 4}'),
    "no reply where one was used": said(4, None),
    "a reply with another branch": said(1, VALID),
    "a retry after a call with a valid reply": said(3, VALID),
    "a fallback after a valid call": said(6, VALID),
    "a fallback after a valid retry": said(7, VALID),
    "a call without a valid reply and nothing after it": several(
        lines_changed(lambda lines: lines.pop(7)), lines_changed(without_the_last_attempt, "ledger.jsonl")),
    # the reason for a fallback
    "a fallback that is not said": of_decision(2, fallback=None),
    "a fallback that was none": of_decision(1, fallback=adv.BOTH_FAILED, branch_used=1),
    "a fallback for another reason": of_decision(2, fallback=adv.NO_CALL),
}
FAILS = {
    "the prompt in the hourly log": (recovery.PROMPT, hourly(0, lambda h: h["settings"].update(prompt_sha256=SAME))),
    "the prompt in the advisor's log": (recovery.PROMPT, advisors(0, lambda h: h.update(prompt_sha256=SAME))),
    "the prompt of one record": (recovery.PROMPT, of_decision(1, prompt_sha256=SAME)),
    "the prompt in the code": (recovery.PROMPT, lambda folder, patch: patch.setattr(
        recovery, "PLACEHOLDER", adv.Prompt(0, "another text"))),
    "the commit of a log": (recovery.CODE_VERSION, hourly(0, lambda h: h.update(code_commit="1" * 40))),
    "a tree that was not clean": (recovery.CODE_VERSION, advisors(0, lambda h: h.update(clean_tree=False))),
    "the code itself": (recovery.CODE_VERSION, lambda folder, patch: patch.setattr(
        recovery, "code_sha256", lambda: SAME)),
    "the run's number": (recovery.IDENTITY, hourly(0, lambda h: h.update(run=2))),
    "the lane": (recovery.IDENTITY, advisors(0, lambda h: h.update(lane=3))),
    "another run's advisor log": (recovery.IDENTITY, advisors(0, lambda h: h.update(log="b.jsonl"))),
    "another run's record": (recovery.IDENTITY, of_decision(0, run="b")),
    "a setting": (recovery.IDENTITY, hourly(0, lambda h: h["settings"].update(margin_high=0.4))),
    "the homes": (recovery.IDENTITY, hourly(0, lambda h: h.update(homes=h["homes"][::-1]))),
    "no hourly log": (recovery.IDENTITY, lambda folder, patch: (folder / "a.jsonl").unlink()),
    "a decision is missing": (recovery.ONE_RECORD, without_a_decision),
    "a decision is there twice": (recovery.ONE_RECORD, a_decision_twice),
    "the decisions are not in order": (recovery.ONE_RECORD, two_decisions_change_places),
    "the last decision breaks off": (recovery.ONE_RECORD, the_last_record_breaks_off),
    "a branch that is none": (recovery.ONE_RECORD, of_decision(1, branch_used=28)),
    "a branch that is true": (recovery.ONE_RECORD, of_decision(1, branch_used=True)),
    "a fallback to another branch": (recovery.ONE_RECORD, of_decision(2, branch_used=2)),
    "another branch than was used": (recovery.ONE_RECORD, of_decision(1, branch_used=12)),
    "the hash of an input block": (recovery.INPUTS, several(*(
        advisors(n, lambda r: r.update(input_sha256=SAME)) for n in (3, 4, 5)))),
    **{name: (recovery.ONE_RECORD, how) for name, how in ATTEMPTS.items()},
    "one digit of a row": (recovery.ROWS, hourly(20, lambda row: row[:-1] + [0.123])),
    "a row that is missing": (recovery.ROWS, lambda folder, patch: (folder / "a.jsonl").write_bytes(
        b"\n".join(line for n, line in enumerate((folder / "a.jsonl").read_bytes().split(b"\n")) if n != 9))),
    "more rows than there can be": (recovery.ROWS, more_rows_than_a_month),
}


@pytest.mark.parametrize("name", FAILS)
def test_every_check_loses_the_run_by_itself(left, gone, monkeypatch, name):
    check, how = FAILS[name]
    how(left, monkeypatch)
    before = {n: (left / n).read_bytes() for n in NAMES if (left / n).exists()}
    found = recover(left, gone[1])
    assert found["passed"] is False and found["checks"][check] is False and found["failed"].startswith(check)
    assert [c for c, passed in found["checks"].items() if passed is False] == [check]
    assert {n: (left / n).read_bytes() for n in NAMES if (left / n).exists()} == before
    line = ledger(left)[-1]
    assert line["event"] == "recovery_failed" and line["checks"] == found["checks"] and line["failed"] == found["failed"]
    own = purse(left)
    assert own.states == {"a": sp.LOST} and not own.settled(1)
    own.close()
    with pytest.raises(Refused, match="Its state: lost"):
        recover(left, gone[1])


def test_there_is_a_failing_case_for_every_check():
    assert {check for check, _ in FAILS.values()} == set(recovery.CHECKS)


# The last day, with no hourly row after its decision

LATE = (1, "branch_0", "no_reply", "code_fence", 11)  # branch 1 chosen, branch 1 imposed, and a retry on the last day


@pytest.fixture(scope="module")
def at_once(tmp_path_factory):
    """The process is gone right after the last decision, and nobody wrote down the hashes of what is left."""
    folder = tmp_path_factory.mktemp("at_once")
    return folder, run_until(folder, None, PowerLoss(), no_plan, LATE)


@pytest.fixture
def late(at_once, tmp_path, monkeypatch):
    monkeypatch.setattr(mpc.Planner, "plan", no_plan)
    for path in at_once[0].iterdir():
        shutil.copy2(path, tmp_path)
    own = purse(tmp_path)
    assert own.states == {"a": sp.BETWEEN} and own.runs["a"]["cut"] is None  # so no hash is compared first
    own.close()
    last_decision = records(tmp_path)[-1]
    assert last_decision["record"] == "decision" and last_decision["fallback"] is None
    rows = [json.loads(x) for x in (tmp_path / "a.jsonl").read_text().splitlines()[1:]]
    assert len(rows) == last_decision["step"] * ONE_HOUR  # the hours before it, and not the one it was made in
    return tmp_path


def records(folder):
    return [json.loads(x) for x in (folder / "a.advisor.jsonl").read_text().splitlines()[1:]]


def test_branch_1_chosen_and_branch_1_imposed_are_told_apart_and_both_pass(late, at_once):
    chosen, imposed, _ = [r for r in records(late) if r["record"] == "decision"]
    assert (chosen["branch_used"], chosen["fallback"]) == (1, None)
    assert (imposed["branch_used"], imposed["fallback"]) == (1, adv.BOTH_FAILED)
    assert recover(late, at_once[1])["passed"] is True


LATE_FAILS = {
    "another branch in the last decision": lambda lines: put(lines, 8, branch_used=12),
    "branch 1 in the last decision": lambda lines: put(lines, 8, branch_used=1),
    "the last retry is not in the log": lambda lines: lines.pop(7),
    "the last call is not in the log": lambda lines: lines.pop(6),
    "the last retry has another reply": lambda lines: says(lines, 7, '{"branch": 12, "reason": "made up"}'),
    "the last retry has no valid reply": lambda lines: says(lines, 7, "branch 11"),
    "the last call has a valid reply": lambda lines: says(lines, 6, VALID),
    "a fallback on the last day": lambda lines: put(lines, 8, branch_used=1, fallback=adv.BOTH_FAILED),
    "the input hash of the last retry": lambda lines: put(lines, 7, input_sha256=SAME),
    "the branch that was chosen, said to be imposed": lambda lines: put(lines, 2, fallback=adv.BOTH_FAILED),
    "the branch that was imposed, said to be chosen": lambda lines: put(lines, 5, fallback=None),
}


@pytest.mark.parametrize("name", LATE_FAILS)
def test_what_is_wrong_on_the_last_day_is_found_although_no_row_shows_it(late, at_once, monkeypatch, name):
    before = (late / "ledger.jsonl").read_bytes()
    lines_changed(LATE_FAILS[name])(late, monkeypatch)
    kept = hashes(late)
    found = recover(late, at_once[1])
    assert found["passed"] is False and found["failed"].startswith(recovery.ONE_RECORD)
    assert [c for c, passed in found["checks"].items() if passed is False] == [recovery.ONE_RECORD]
    assert found["checks"][recovery.INPUTS] is None  # it was found before anything was simulated again
    after = (late / "ledger.jsonl").read_bytes()
    assert hashes(late) == kept and after.startswith(before) and b'"attempt"' not in after[len(before):]
    own = purse(late)
    assert own.states == {"a": sp.LOST} and len(own.costs) == 5
    own.close()


# Refusals

OVER = (1_000_000, 1)  # more tokens in than bytes, so the first attempt trips the ledger and the next is refused


@pytest.mark.parametrize("answers, kinds", [
    ((4,), ["call", "decision", "refused", "decision", "decision"]),
    (("code_fence",), ["call", "refused", "decision", "decision", "decision"])])
def test_a_run_with_a_refusal_is_recovered_and_its_days_without_a_call_are_fallbacks(
        tmp_path, monkeypatch, answers, kinds):
    parameters = run_until(tmp_path, None, PowerLoss(), no_plan, answers, OVER)
    monkeypatch.setattr(mpc.Planner, "plan", no_plan)
    found = records(tmp_path)
    assert [r["record"] for r in found] == kinds and found[-1]["fallback"] == adv.NO_CALL
    copies = {name: tmp_path / name for name in ("whole", "none", "why", "said", "branch")}
    for folder in copies.values():
        folder.mkdir()
        for path in tmp_path.glob("*.jsonl"):
            shutil.copy2(path, folder)
    at = kinds.index("refused") + 1
    lines_changed(lambda lines: lines.pop(at))(copies["none"], None)
    lines_changed(lambda lines: put(lines, at, why="another reason"))(copies["why"], None)
    lines_changed(lambda lines: put(lines, 5, fallback=adv.BOTH_FAILED))(copies["said"], None)
    lines_changed(lambda lines: put(lines, 5, branch_used=2, fallback=None))(copies["branch"], None)
    for name, folder in copies.items():
        made = recover(folder, parameters)
        assert made["passed"] is (name == "whole"), name
        assert name == "whole" or made["failed"].startswith(recovery.ONE_RECORD)


def made_up_day(day, *kinds, reply=None, **decided):
    about = {"day": day, "step": 24 * day, "input_sha256": SAME, "reply": reply, "why": "made up"}
    return [*({**about, "record": kind} for kind in kinds),
            {**about, "record": "decision", "branch_used": 1, "fallback": adv.NO_CALL, **decided}]


@pytest.mark.parametrize("later", [("call",), ("call", "retry"), ("refused",)])
def test_nothing_follows_a_refusal_on_a_later_day(later):
    """A ledger that refused once refuses for the rest of the run, so these can only be made up."""
    first = made_up_day(1, "refused", fallback=adv.refused_because(False, "made up"))
    recovery.check_the_attempts([*first, *made_up_day(2)], [])
    attempts = [(2, kind == "retry") for kind in later if kind != "refused"]
    with pytest.raises(recovery.CheckFailed, match="after a refusal"):
        recovery.check_the_attempts([*first, *made_up_day(2, *later)], attempts)


def test_the_attempts_of_an_earlier_run_with_the_same_number_are_not_this_runs(tmp_path, monkeypatch):
    own = advisor(tmp_path, ("branch_0", 5))
    own.begin(tmp_path / "earlier.jsonl")
    own.decide(1, 0, b"{}" + b" " * 2000)
    own.close()
    own.purse.close()
    parameters = run_until(tmp_path, None, PowerLoss(), no_plan)
    monkeypatch.setattr(mpc.Planner, "plan", no_plan)
    again = purse(tmp_path)
    assert (again.runs["earlier"]["number"], again.runs["a"]["number"]) == (1, 1)
    assert again.runs["earlier"]["made"] == [(1, False), (1, True)]
    assert again.runs["a"]["made"] == [(r["day"], r["record"] == "retry") for r in records(tmp_path)
                                       if r["record"] in ("call", "retry")] and len(again.runs["a"]["made"]) == 5
    again.close()
    assert recover(tmp_path, parameters)["passed"] is True


# What the log says of each reply

OWN_LIMIT, ITS_MESSAGE = 8.5, "no answer within 8.5 seconds"  # seconds, not 120, and long enough for a busy machine
REPORTS = json.dumps({"reply": None, "usage": None, "stop_reason": None, "http_status": None,
                      "failure": "no_response_timeout"})
NOTHING = dict.fromkeys(("tokens_in", "tokens_out", "stop_reason", "http_status", "failure"))


def copied(folder, tmp_path, monkeypatch):
    monkeypatch.setattr(mpc.Planner, "plan", no_plan)
    for path in folder.iterdir():
        shutil.copy2(path, tmp_path)
    return tmp_path


@pytest.fixture(scope="module")
def timed(tmp_path_factory):
    """A run with every kind of reply: a real timeout and its retry, an invalid one, a missing one and two valid ones.
    Its log: 1 the timeout and 2 the retry, 4 the invalid one and 5 the missing one, and 7 a call."""
    folder, counts = tmp_path_factory.mktemp("timed"), {}
    return folder, run_until(folder, None, PowerLoss(), no_plan, ("slow", 4, "branch_0", "no_reply", 11),
                             limit=OWN_LIMIT, counts=counts), counts


@pytest.fixture(scope="module")
def unanswered(tmp_path_factory):
    """A run whose first caller cannot be started and whose third reports a timeout of its own. The others answer 4."""
    def command(attempt):
        if attempt == 1:
            return [str(Path("no such folder") / "no such program")]
        if attempt == 3:
            return [sys.executable, "-I", "-S", "-B", "-c", f"import sys; sys.stdin.read(); print({REPORTS!r})"]
        return lane4_launcher.stand_in((4,))(attempt)

    folder, counts = tmp_path_factory.mktemp("unanswered"), {}
    return folder, run_until(folder, None, PowerLoss(), no_plan, (4,), command=command, counts=counts), counts


def counted(folder):
    checks = json.loads((folder / "a.recovery_1.check.json").read_text())
    return {name: checks[name] for name in ("scheduled_decisions", "calls", "retries", "valid_replies",
                                            "invalid_replies", "missing_replies", "timeouts", "refused_attempts",
                                            "decisions_without_a_call", "fallbacks", "attempts_charged_at_the_maximum",
                                            "attempts_at_the_output_limit")}


def test_a_run_with_a_real_timeout_and_a_limit_of_its_own_is_recovered_with_the_counts_it_had(
        timed, tmp_path, monkeypatch):
    folder, parameters, counts = timed
    copied(folder, tmp_path, monkeypatch)
    first, retry = records(tmp_path)[:2]
    assert (first["problem"], first["why"], first["reply"]) == (adv.TIMED_OUT, ITS_MESSAGE, None)
    assert {name: first[name] for name in NOTHING} == NOTHING and (retry["record"], retry["branch_used"]) == ("retry", 4)
    assert recover(tmp_path, parameters)["passed"] is True
    assert counted(tmp_path) == counts
    assert {n: counts[n] for n in ("calls", "retries", "valid_replies", "invalid_replies", "missing_replies", "timeouts",
                                   "fallbacks")} == {"calls": 3, "retries": 2, "valid_replies": 2, "invalid_replies": 1,
                                                     "missing_replies": 1, "timeouts": 1, "fallbacks": 1}


def test_a_caller_that_could_not_start_and_one_that_reports_a_timeout_are_no_reply_and_no_timeout(
        unanswered, tmp_path, monkeypatch):
    folder, parameters, counts = unanswered
    copied(folder, tmp_path, monkeypatch)
    found = records(tmp_path)
    not_started, reports = found[0], found[3]
    assert not_started["problem"] == adv.NO_REPLY and not_started["why"].startswith("the caller did not start")
    assert {name: not_started[name] for name in NOTHING} == NOTHING  # as after a timeout, and it is none
    assert (reports["problem"], reports["failure"]) == (adv.NO_REPLY, "no_response_timeout")
    assert recover(tmp_path, parameters)["passed"] is True
    assert counted(tmp_path) == counts and (counts["missing_replies"], counts["timeouts"]) == (2, 0)


def test_the_message_of_a_timeout_is_the_one_the_run_writes_and_has_the_runs_own_limit():
    assert adv.no_answer_within(adv.TIME_LIMIT) == "no answer within 120 seconds"
    assert adv.no_answer_within(OWN_LIMIT) == ITS_MESSAGE and adv.no_answer_within(0.3) == "no answer within 0.3 seconds"

    class NoAnswer:
        def attempt(self, sent, limit):
            return None

    for limit, other in ((adv.TIME_LIMIT, OWN_LIMIT), (OWN_LIMIT, adv.TIME_LIMIT)):
        answer = adv.ask(NoAnswer(), b"", limit)
        record = {"day": 1, "record": "call", "valid": False, "branch_used": None, "reply": answer.reply,
                  "problem": answer.problem, "why": answer.why, **NOTHING}
        recovery.check_what_is_said_of(record, limit)
        with pytest.raises(recovery.CheckFailed, match="a timeout and its message"):
            recovery.check_what_is_said_of(record, other)


# Each changes one field of one record. In the first run line 1 is a valid call for branch 4, 3 an invalid call, 4 a valid
# retry for branch 11 and 7 a retry without a reply. In the second line 1 is a valid call for branch 1. In the third line
# 1 is the timeout and 5 a retry without a reply.
ONE_FIELD = {
    "a valid reply said to be invalid": ("gone", 1, {"valid": False}),
    "a valid retry said to be invalid": ("gone", 4, {"valid": False}),
    "an invalid reply said to be valid": ("gone", 3, {"valid": True}),
    "no reply said to be valid": ("gone", 7, {"valid": True}),
    "valid is 1": ("gone", 1, {"valid": 1}),
    "valid is 0": ("gone", 3, {"valid": 0}),
    "valid is null": ("gone", 3, {"valid": None}),
    "valid is a text": ("gone", 1, {"valid": "true"}),
    "a reply that is a number": ("gone", 3, {"reply": 11}),
    "a reply that is an object": ("gone", 3, {"reply": {"branch": 11, "reason": "made up"}}),
    "a problem with a valid reply": ("gone", 1, {"problem": adv.INVALID}),
    "a missing reply that is there": ("gone", 1, {"problem": adv.NO_REPLY}),
    "no problem with an invalid text": ("gone", 3, {"problem": None}),
    "an invalid text said to be missing": ("gone", 3, {"problem": adv.NO_REPLY}),
    "an invalid text said to be timed out": ("gone", 3, {"problem": adv.TIMED_OUT}),
    "no problem without a reply": ("gone", 7, {"problem": None}),
    "no reply said to be invalid": ("gone", 7, {"problem": adv.INVALID}),
    "no reply with another word": ("gone", 7, {"problem": "lost"}),
    "timed out with another message": ("gone", 7, {"problem": adv.TIMED_OUT}),
    "no reply with the message of a timeout": ("gone", 7, {"why": "no answer within 120 seconds"}),
    "a timeout without its message": ("timed", 1, {"why": None}),
    "a timeout with the message of another limit": ("timed", 1, {"why": "no answer within 120 seconds"}),
    "a timeout said to be no reply": ("timed", 1, {"problem": adv.NO_REPLY}),
    **{f"a timeout with {name}": ("timed", 1, {name: value}) for name, value in (
        ("tokens_in", 1000), ("tokens_out", 100), ("stop_reason", "end_turn"), ("http_status", 200),
        ("failure", "no_response_timeout"))},
    "a timeout with no tokens counted": ("timed", 1, {"tokens_out": 0}),
    "another branch for a call": ("gone", 1, {"branch_used": 5}),
    "another branch for a retry": ("gone", 4, {"branch_used": 4}),
    "no branch for a valid reply": ("gone", 1, {"branch_used": None}),
    "a branch for an invalid reply": ("gone", 3, {"branch_used": 1}),
    "a branch for no reply": ("gone", 7, {"branch_used": 1}),
    "a branch for a timeout": ("timed", 1, {"branch_used": 1}),
    "a branch that is false": ("gone", 3, {"branch_used": False}),
    "a branch that is true": ("at_once", 1, {"branch_used": True}),
    "a branch with a point": ("gone", 1, {"branch_used": 4.0}),
}


def events(ledger_bytes):
    return [json.loads(line)["event"] for line in ledger_bytes.splitlines()]


def charges(folder):
    own = purse(folder)
    try:
        return dict(own.costs), own.states["a"]
    finally:
        own.close()


@pytest.mark.parametrize("name", ONE_FIELD)
def test_one_wrong_field_about_a_reply_loses_the_run(request, tmp_path, monkeypatch, name):
    fixture, number, values = ONE_FIELD[name]
    folder, parameters, *_ = request.getfixturevalue(fixture)
    copied(folder, tmp_path, monkeypatch)
    lines_changed(lambda lines: put(lines, number, **values))(tmp_path, None)
    before, kept, (costs, _) = (tmp_path / "ledger.jsonl").read_bytes(), hashes(tmp_path), charges(tmp_path)
    monkeypatch.setattr(harness, "run", lambda *a, **k: pytest.fail("something was simulated again"))
    found = recover(tmp_path, parameters)
    assert found["passed"] is False and found["failed"].startswith(recovery.ONE_RECORD)
    assert [c for c, passed in found["checks"].items() if passed is False] == [recovery.ONE_RECORD]
    assert found["checks"][recovery.INPUTS] is found["checks"][recovery.ROWS] is None
    after = (tmp_path / "ledger.jsonl").read_bytes()
    assert after.startswith(before) and hashes(tmp_path) == kept
    assert events(after[len(before):]) == ["run_interrupted", "recovery_started", "recovery_failed"]
    assert charges(tmp_path) == (costs, sp.LOST)


def test_an_interruption_that_was_written_down_already_is_not_written_again(left, gone):
    """The log was wrong before the interruption was written down, so its hash does not give it away."""
    lines_changed(lambda lines: put(lines, 1, valid=False))(left, None)
    own = purse(left)
    own.not_recorded("a", adv.evidence(left / "a.jsonl"))
    own.close()
    before = (left / "ledger.jsonl").read_bytes()
    assert recover(left, gone[1])["failed"].startswith(recovery.ONE_RECORD)
    assert events((left / "ledger.jsonl").read_bytes()[len(before):]) == ["recovery_started", "recovery_failed"]


def test_the_replies_are_counted_from_the_texts_and_not_from_the_flags(timed):
    """What a recovery reports is counted after the checks. Here the flags are wrong and there is no check."""
    folder, _, counts = timed
    turned = [{**r, "valid": not r["valid"], "problem": r["problem"] if r["reply"] is None else adv.TIMED_OUT}
              if r["record"] in ("call", "retry") else r for r in records(folder)]
    assert recovery.counts_of(turned) == counts


# One that is refused, and says nothing about the run

@pytest.mark.parametrize("code", [("1" * 40, True), ("0" * 40, False)])
def test_another_commit_or_a_tree_that_is_not_clean_is_refused_and_loses_nothing(left, gone, monkeypatch, code):
    before = (left / "ledger.jsonl").read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(harness, "code_state", lambda: code)
        with pytest.raises(Refused, match="with its own code"):
            recover(left, gone[1])
    assert (left / "ledger.jsonl").read_bytes() == before
    assert recover(left, gone[1])["passed"] is True


def test_originals_that_changed_since_the_interruption_was_written_down_are_refused(tmp_path, monkeypatch):
    parameters = run_until(tmp_path, 60, OSError("made up"), no_plan)
    monkeypatch.setattr(mpc.Planner, "plan", no_plan)
    path = tmp_path / "a.jsonl"
    whole, before = path.read_bytes(), (tmp_path / "ledger.jsonl").read_bytes()
    path.write_bytes(whole[:-1])
    with pytest.raises(Refused, match="not what they were"):
        recover(tmp_path, parameters)
    assert (tmp_path / "ledger.jsonl").read_bytes() == before
    path.write_bytes(whole)
    assert recover(tmp_path, parameters)["passed"] is True


def test_a_recovery_that_is_itself_cut_off_can_be_made_again_beside_the_first(left, gone, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(recovery.Original, "compare", lambda *a: (_ for _ in ()).throw(PowerLoss()))
        with pytest.raises(PowerLoss):
            recover(left, gone[1])
    first = (left / "a.recovery_1.jsonl").read_bytes()
    assert ledger(left)[-1]["event"] == "recovery_started"
    found = recover(left, gone[1])
    assert found["passed"] is True and found["recovery"] == "a.recovery_2"
    assert (left / "a.recovery_1.jsonl").read_bytes() == first


def test_only_a_run_between_its_marks_is_recovered(tmp_path, monkeypatch):
    parameters = run_until(tmp_path, 30, OSError("made up"), no_plan)
    for name, why in (("a", "Its state: started"), ("b", "no run named b")):
        with pytest.raises(Refused, match=why):
            recover(tmp_path, parameters, name)
    monkeypatch.setenv(lane4.KEY, "x")
    with pytest.raises(Refused):
        recover(tmp_path, parameters)


def test_february_is_refused(tmp_path):
    own = purse(tmp_path, scheduled=THREE_DAYS)
    own.begin("february", 1, "feb")
    while own.calls_left:
        own.next_call()
    own.decisions_finished()
    own.close()
    with pytest.raises(Refused, match="February"):
        recover(tmp_path, None, "feb")


def test_the_command_reports_and_says_by_its_code_whether_it_passed(left, gone, monkeypatch, capsys):
    monkeypatch.setattr(tool, "STAND_IN", left / "ledger.jsonl")
    monkeypatch.setattr(tool, "with_the_ledger", lambda stand_in, do: do(purse(left)))
    whole = recovery.recover
    monkeypatch.setattr(recovery, "recover", lambda own, name: whole(
        own, name, start=lambda: made_up.make()[0], parameters=gone[1]))
    assert tool.main(["recover", "a", "--stand_in"]) == 0
    assert json.loads(capsys.readouterr().out)["passed"] is True


def test_the_recovery_has_no_way_to_a_caller():
    text = (ROOT / "annex96" / "lane4_recovery.py").read_text(encoding="utf-8")
    for word in ("subprocess", "requests", "lane4_pipes", "lane4_caller", "lane4_launcher", "Advisor("):
        assert word not in text
