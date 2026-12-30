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


def run_until(folder, step, how, plan=None):
    """A run that ends at a step after its last decision, and the parameters it was made with."""
    with pytest.MonkeyPatch.context() as patch:
        patch_the_harness(patch)
        if plan:
            patch.setattr(mpc.Planner, "plan", plan)
        env, parameters = made_up.make()
        own, act = advisor(folder, ANSWERS), lane4.Lane4.act

        def ends(self, shown):
            if shown.step == step:
                raise how
            return act(self, shown)

        patch.setattr(lane4.Lane4, "act", ends)
        if isinstance(how, PowerLoss):
            patch.setattr(adv.Advisor, "interrupted", lambda self, error: None)
        with pytest.raises(type(how)):
            lane4.run(own, folder / "a.jsonl", parameters=parameters, start=lambda: env)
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


SAME = "0" * 64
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
    "the hash of an input block": (recovery.INPUTS, of_decision(1, input_sha256=SAME)),
    "another branch than was used": (recovery.INPUTS, of_decision(1, branch_used=12)),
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
