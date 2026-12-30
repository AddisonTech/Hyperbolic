"""Which lane 4 run may be made next: trips and the entries that clear them, runs that were cut off before their first
mark, the order of development and the selected prompt. The paid ledger's rules are tried on ledgers in the tests' own
folders, with a made up PREREG.md beside them. The real one of either is never opened here."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent)]

import harness  # noqa: E402
import lane4_advisor as adv  # noqa: E402
import lane4_entries as entries  # noqa: E402
import lane4_prompts as prompts  # noqa: E402
import lane4_settings as settings  # noqa: E402
import lane4_size  # noqa: E402
import lane4_spending as sp  # noqa: E402
import run_lane4 as tool  # noqa: E402
from annex96_lane4_fakes import Record, paid_purse, patch_the_harness, purse, write_prompts  # noqa: E402
from runner import Refused  # noqa: E402

A, B = "a" * 64, "b" * 64  # made up hashes
SENT = 5000  # bytes
OVER = {"tokens_in": SENT + 1, "tokens_out": 1}
FILES = {"made up.jsonl": {"bytes": 1, "sha256": A}}


@pytest.fixture(autouse=True)
def no_simulator(monkeypatch, tmp_path):
    patch_the_harness(monkeypatch)
    monkeypatch.setattr(sp, "PAID", tmp_path / "paid" / "ledger.jsonl")


@pytest.fixture
def record(monkeypatch, tmp_path):
    return Record(monkeypatch, tmp_path)


def about(number, **changes):
    n = (number - 1) % 5 + 1
    return {"model": "made up", "inference": {"x": 1}, "prompt": n, "prompt_sha256": f"{n}" * 64,
            "all_prompts_sha256": A, "time_limit_seconds": 120, "input_limit_bytes": 13000, "code_commit": "0" * 40,
            "code_sha256": B, **changes}


def begin(own, kind, number, name, **changes):
    own.begin(kind, number, name, about(number, **changes))


def attempts(own, count=2):
    own.next_call()
    for retry in (False, True)[:count]:
        own.settle(own.attempt(1, retry, SENT), None)


def finish(own):
    while own.calls_left:
        own.next_call()
    own.decisions_finished()
    own.complete(A, B)


def round_of(own, *numbers):
    for number in numbers:
        begin(own, "development", number, f"d{number}")
        finish(own)


def again(own, day="2027-01-05"):
    own.close()
    return paid_purse(day)


def last(own):
    return json.loads(own.path.read_text().splitlines()[-1])


# A trip, and the entry that clears it

def trip(day="2027-01-05"):
    own = paid_purse(day)
    begin(own, "development", 1, "a")
    own.next_call()
    own.settle(own.attempt(1, False, SENT), OVER)
    return again(own, day)


def test_the_ledger_keeps_the_day_of_the_trip_and_the_attempts_and_reads_them_again(record):
    before = record.path.read_bytes()
    own = trip()
    assert own.tripped == [1] and own.trip == {
        "date": "2027-01-05", **entries.as_it_is_now()} and own.trip["prereg_bytes"] == len(before)
    line = [json.loads(x) for x in own.path.read_text().splitlines() if '"settled"' in x][0]
    assert line["tripped"] == ["more tokens in than bytes sent"] and line["date"] == "2027-01-05"


REFUSED = {  # how the entry comes about, and why it does not clear the trip
    "dated before the trip": (lambda r: r.trip("2027-01-04: The trip was reviewed"), "dated before 2027-01-05"),
    "not in PREREG.md": (lambda r: "2027-01-05: Nothing", "no entry"),
    "there twice": (lambda r: r.trip() and r.trip(), "more than one"),
    "about other attempts": (lambda r: r.trip(Tripped_attempts="2"), "does not name exactly"),
    "about more attempts": (lambda r: r.trip(Tripped_attempts="1, 2"), "does not name exactly"),
    "with attempts in words": (lambda r: r.trip(Tripped_attempts="the first"), "does not name exactly"),
    "without attempts": (lambda r: r.trip(Tripped_attempts=None), "does not say: Tripped attempts"),
    "without a finding": (lambda r: r.trip(Finding=None), "does not say: Finding"),
    "with an empty finding": (lambda r: r.trip(Finding=" "), "does not say: Finding"),
    "without a reason": (lambda r: r.trip(Reason_to_go_on=None), "does not say: Reason to go on"),
    "unrelated, of the same day": (lambda r: r.add("2027-01-05: Something else", Note="attempt 1"), "does not say"),
    "without a date": (lambda r: r.trip("The trip was reviewed"), "no entry"),
    "with a date that is none": (lambda r: r.trip("2027-13-45: Reviewed"), "no date"),
}


@pytest.mark.parametrize("name", REFUSED)
def test_an_entry_that_does_not_fit_clears_nothing(record, name):
    own, (make, why) = trip(), REFUSED[name]
    heading, before = make(record), own.path.read_bytes()
    with pytest.raises(Refused, match=why):
        own.clear(heading)
    assert own.path.read_bytes() == before and own.tripped == [1]
    with pytest.raises(Refused, match="trip"):
        begin(own, "development", 1, "b")


def test_an_entry_of_the_same_day_that_was_there_before_the_trip_does_not_clear_it(record):
    """It even says all the right things."""
    heading = record.trip()
    own = trip()
    record.add("2027-01-05: Something else")
    with pytest.raises(Refused, match="was in PREREG.md already"):
        own.clear(heading)


def test_an_entry_does_not_count_once_the_text_before_it_was_changed(record):
    own, heading = trip(), record.trip()
    text = record.path.read_bytes()
    record.path.write_bytes(text.replace(b"made up record", b"made up rec0rd"))
    with pytest.raises(Refused, match="does not begin with what it was"):
        own.clear(heading)
    record.path.write_bytes(text.replace(b"\n", b"\r\n"))  # only what a checkout does to the line ends
    assert own.clear(heading) == [1]


def test_an_entry_has_to_be_committed(record, monkeypatch):
    own, heading = trip(), record.trip()
    monkeypatch.setattr(harness, "code_state", lambda: ("0" * 40, False))
    with pytest.raises(Refused, match="committed first"):
        own.clear(heading)


def test_a_cleared_trip_stays_cleared_and_its_charge_stays_and_the_next_one_needs_its_own_entry(record):
    own, heading = trip(), record.trip()
    charged = own.charged
    assert own.clear(heading) == [1] and last(own)["entry"] == heading and last(own)["tripped_on"] == "2027-01-05"
    own = again(own)
    assert own.tripped == [] and own.charged == charged > 0
    own.allow_restart("a", record.crash("a"), FILES)
    begin(own, "development", 1, "b")
    own.next_call()
    own.settle(own.attempt(1, False, SENT), OVER)
    own = again(own)
    assert own.tripped == [2]
    with pytest.raises(Refused, match="was in PREREG.md already"):
        own.clear(heading)
    assert own.clear(record.trip("2027-01-06: Another trip", Tripped_attempts="2")) == [2]


def test_clearing_a_trip_gets_past_no_other_check(record):
    own = trip()
    own.clear(record.trip())
    with pytest.raises(Refused, match="cut off before its first mark"):
        begin(own, "development", 1, "b")
    own.costs[99] = sp.CAP  # nothing is left
    own.allow_restart("a", record.crash("a"), FILES)
    with pytest.raises(Refused):
        begin(own, "development", 1, "b")


def test_a_trip_without_a_date_in_the_ledger_cannot_be_cleared(record):
    own = trip()
    text = own.path.read_text().splitlines()
    own.close()
    lines = [json.loads(x) for x in text]
    for line in lines:
        if line.get("tripped"):
            line.pop("date"), line.pop("prereg_bytes"), line.pop("prereg_sha256")
    own.path.write_text("\n".join(map(json.dumps, lines)) + "\n")
    own = paid_purse()
    assert own.tripped == [1]
    with pytest.raises(Refused, match="does not say when it tripped"):
        own.clear(record.trip())


# Cut off before the first mark

RUNS = [("development", 1), ("january", 1)]


def cut(kind, cause=None):
    """A paid run that was cut off after two attempts. Without a cause it left no word."""
    own = paid_purse()
    if kind != "development":
        round_of(own, 1, 2, 3, 4, 5)
    begin(own, kind, 1, "cut")
    attempts(own)
    if cause:
        own.interrupted(cause, FILES)
    return again(own)


@pytest.mark.parametrize("cause", ["error: LauncherGone", sp.TIME, None])
@pytest.mark.parametrize("kind, number", RUNS)
def test_a_restart_needs_its_entry_and_keeps_what_was_spent(record, kind, number, cause):
    own = cut(kind, cause)
    charged, to_come = own.charged, own.attempts_to_come(False)
    with pytest.raises(Refused, match="only after the command"):
        begin(own, kind, number, "second")
    before = own.path.read_bytes()
    for heading, why in ((record.add("2027-01-05: Nothing about it"), "does not say"), ("2027-01-05: x", "no entry"),
                         (record.crash("other", "2027-01-05: 1"), "about another run"),
                         (record.crash("cut", "2027-01-04: 2"), "dated before"),
                         (record.crash("cut", "2027-01-05: 3", Cause="stopped by hand"), "is one of: crash"),
                         (record.crash("cut", "2027-01-05: 4", Cause="unknown"), "is one of: crash"),
                         (record.crash("cut", "2027-01-05: 5", Cause=sp.TIME), "is one of: crash"),
                         (record.crash("cut", "2027-01-05: 6", What_happened=None), "does not say: What happened"),
                         (record.fault("cut", "2027-01-05: 7"), "does not say: What happened")):
        with pytest.raises(Refused, match=why):
            own.allow_restart("cut", heading, FILES)
    assert own.path.read_bytes() == before
    assert own.allow_restart("cut", record.crash("cut"), FILES) == "loss of power"
    own = again(own)
    begin(own, kind, number, "second", code_commit="1" * 40)  # the entry itself made a new commit
    assert last(own)["restarts"] == "cut" and own.charged == charged and own.runs["cut"]["cut"]["evidence"] == FILES
    assert own.attempts_to_come(False) == to_come - (2 if kind != "development" else 0) * own.scheduled[kind] + (
        2 * own.calls_left if kind != "development" else 0)
    finish(own)
    own = again(own)
    assert own.states["cut"] == sp.STARTED and own.states["second"] == sp.COMPLETE and own.charged == charged


def test_a_run_that_left_no_word_is_written_down_first_and_as_that(record):
    own = cut("development")
    own.allow_restart("cut", record.crash("cut"), FILES)
    lines = [json.loads(x) for x in own.path.read_text().splitlines()[-2:]]
    assert [x["event"] for x in lines] == ["run_interrupted", "restart_allowed"]
    assert lines[0]["cause"] == sp.NOT_RECORDED and lines[0]["attempts"] == [1, 2] and lines[0]["evidence"] == FILES
    assert lines[0]["charged"] == "1/50"


@pytest.mark.parametrize("kind, number", RUNS)
def test_a_run_stopped_by_hand_is_never_started_again(record, kind, number):
    own = cut(kind, sp.BY_HAND)
    with pytest.raises(Refused, match="stopped by hand is not started again"):
        own.allow_restart("cut", record.crash("cut"), FILES)
    with pytest.raises(Refused, match="cut off before its first mark"):
        begin(own, kind, number, "second")
    if kind == "development":  # and development has ended
        with pytest.raises(Refused, match="run 1 is not complete or recovered"):
            begin(own, kind, 2, "next")


@pytest.mark.parametrize("kind, number", RUNS)
def test_a_permission_is_for_one_interruption_only(record, kind, number):
    own = cut(kind, "error: OSError")
    heading = record.crash("cut")
    own.allow_restart("cut", heading, FILES)
    with pytest.raises(Refused, match="has its permission already"):
        own.allow_restart("cut", heading, FILES)
    begin(own, kind, number, "second")
    attempts(own)
    own.interrupted(sp.TIME, FILES)
    own = again(own)
    with pytest.raises(Refused, match="cut off before its first mark"):
        begin(own, kind, number, "third")
    for name, why in (("cut", "has its permission already"), ("second", "was in PREREG.md already")):
        with pytest.raises(Refused, match=why):
            own.allow_restart(name, heading, FILES)
    own.allow_restart("second", record.crash("second", "2027-01-05: Again"), FILES)
    begin(own, kind, number, "third")


def test_a_restart_has_the_same_configuration(record):
    own = cut("development", "error: OSError")
    own.allow_restart("cut", record.crash("cut"), FILES)
    for change in ({"prompt_sha256": A}, {"model": "x"}, {"inference": {}}, {"time_limit_seconds": 60}, {"prompt": 2},
                   {"code_sha256": A}, {"input_limit_bytes": 1}):
        with pytest.raises(Refused, match=f"these differ: {next(iter(change))}"):
            begin(own, "development", 1, "second", **change)


def test_a_run_that_did_not_reach_the_model_needs_the_fault_and_what_corrected_it(record):
    own = cut("development", sp.NOT_REACHED)
    for heading, why in ((record.crash("cut"), "does not say: Fault, Corrected by"),
                         (record.fault("cut", "2027-01-05: 1", Corrected_by=None), "does not say: Corrected by"),
                         (record.fault("cut", "2027-01-05: 2", Fault=None), "does not say: Fault"),
                         (record.fault("cut", "2027-01-05: 3", Cause="loss of power"), "is one of: fault")):
        with pytest.raises(Refused, match=why):
            own.allow_restart("cut", heading, FILES)
    own.allow_restart("cut", record.fault("cut"), FILES)
    with pytest.raises(Refused, match="these differ: model"):
        begin(own, "development", 1, "second", code_sha256=A, model="x")
    begin(own, "development", 1, "second", code_sha256=A)  # what was corrected may have been in the code


def test_no_command_here_is_for_a_february_run(record):
    own = paid_purse()
    round_of(own, 1, 2, 3, 4, 5)
    begin(own, "february", 1, "feb")
    own = again(own)
    with pytest.raises(Refused, match="February"):
        own.allow_restart("feb", record.crash("feb"), FILES)
    with pytest.raises(Refused, match="cut off before its first mark"):
        begin(own, "february", 1, "again")
    with pytest.raises(Refused, match="February"):
        own.dealt_with("feb", sp.BETWEEN)


@pytest.mark.parametrize("line", [
    {"event": "restart_allowed", "run": "cut", "entry": "2027-01-05: x"},
    {"event": "run_started", "run": "second", "kind": "development", "number": 1, "restarts": "cut"},
    {"event": "attempt", "run": "cut", "id": 3, "day": 1, "retry": False, "charged": "0.01"},
    {"event": "decisions_finished", "run": "cut"}, {"event": "run_recovered", "run": "cut", "recovery": "x"}])
def test_a_ledger_with_a_line_that_breaks_these_rules_cannot_be_read(line):
    """It was stopped by hand, so none of these can follow."""
    own = cut("development", sp.BY_HAND)
    own.close()
    with open(own.path, "a", encoding="ascii") as file:
        file.write(json.dumps(line) + "\n")
    with pytest.raises(Refused, match="cannot be read"):
        paid_purse()


def test_the_stand_ins_development_runs_have_no_order_and_need_no_permission(tmp_path):
    own = purse(tmp_path)
    for number, name in ((3, "a"), (1, "b"), (1, "c")):
        own.begin("development", number, name)
        own.close()
        own = purse(tmp_path)
    with pytest.raises(Refused, match="needs no permission"):
        own.allow_restart("a", "x", {})


# The order

def test_development_goes_in_the_registered_order_and_each_run_is_settled_first():
    own = paid_purse()
    with pytest.raises(Refused, match="run 1 is not complete or recovered. Its state: not made"):
        begin(own, "development", 2, "x")
    round_of(own, 1)
    with pytest.raises(Refused, match="has been made"):
        begin(own, "development", 1, "x")
    with pytest.raises(Refused, match="run 2 is not complete"):
        begin(own, "development", 3, "x")
    begin(own, "development", 2, "two")
    own = again(own)
    for number in (3, 6):
        with pytest.raises(Refused, match="run 2 is not complete or recovered. Its state: started"):
            begin(own, "development", number, "x")


def test_a_lost_run_ends_development():
    own = paid_purse()
    begin(own, "development", 1, "a")
    while own.calls_left:
        own.next_call()
    own.decisions_finished()
    own = again(own)
    assert own.recovery_started("a", FILES) == "a.recovery_1"
    own.recovery_ended("a", False, {"failed": "made up"})
    own = again(own)
    assert own.states == {"a": sp.LOST}
    for number, why in ((1, "is not started again"), (2, "lost, its recovery failed")):
        with pytest.raises(Refused, match=why):
            begin(own, "development", number, "x")
    with pytest.raises(Refused, match="Its state: lost"):
        own.recovery_started("a", FILES)


def test_a_recovered_run_settles_its_number_and_is_not_made_again():
    own = paid_purse()
    begin(own, "development", 1, "a")
    while own.calls_left:
        own.next_call()
    own.decisions_finished()
    own.interrupted(sp.BY_HAND, FILES)
    own.recovery_started("a", FILES)
    own = again(own)
    with pytest.raises(Refused, match="run 1 is not complete or recovered"):
        begin(own, "development", 2, "b")
    own.recovery_ended("a", True, {"checks": {}})
    own = again(own)
    assert own.states == {"a": sp.RECOVERED}
    with pytest.raises(Refused, match="not started again. Its state: recovered"):
        begin(own, "development", 1, "b")
    begin(own, "development", 2, "b")


def test_measurement_needs_the_whole_first_round():
    own = paid_purse()
    round_of(own, 1, 2, 3, 4)
    with pytest.raises(Refused, match="complete first round"):
        begin(own, "january", 1, "m")
    round_of(own, 5)
    begin(own, "january", 1, "m")


@pytest.mark.parametrize("name", sp.FIXED)
def test_what_is_fixed_at_the_first_attempt_stays_that_way(name):
    own = paid_purse()
    begin(own, "development", 1, "a")
    finish(own)  # without an attempt
    begin(own, "development", 2, "b", **{name: "other"})
    attempts(own)
    finish(own)
    with pytest.raises(Refused, match=f"fixed since the first paid attempt, and different now: {name}"):
        begin(own, "development", 3, "c")
    begin(own, "development", 3, "c", **{name: "other"})


# The selected prompt

def test_the_selected_prompt_is_empty_until_it_is_registered():
    assert prompts.SELECTED is None


@pytest.fixture
def on_2027(monkeypatch):
    monkeypatch.setattr(sp, "first_date", lambda: __import__("datetime").date(2027, 1, 5))
    write_prompts(monkeypatch)
    monkeypatch.setattr(tool, "run", lambda *a, **k: pytest.fail("a paid run was started"))


OTHER = "selected"


def test_a_measurement_run_needs_the_selected_number_and_hash(monkeypatch, on_2027):
    full = prompts.hashes()["full"]
    for selected, why in ((None, "no prompt has been selected"), ((3, full[3]), OTHER), ((2, full[3]), OTHER),
                          ((2, A), OTHER)):
        monkeypatch.setattr(prompts, "SELECTED", selected)
        with pytest.raises(Refused, match=why):
            tool.paid(None, "january", 1, 2)
        assert not sp.PAID.exists()
        own = sp.Purse(sp.PAID, settings.MAXIMUM, settings.PRICE_IN, settings.PRICE_OUT, stand_in=False)
        # and an advisor made in any other way refuses too
        with pytest.raises(Refused, match=why):
            adv.Advisor(adv.Model(), adv.Prompt(2, prompts.full_text(2)), own, None, kind="january", number=1)
        own.close()
        monkeypatch.setattr(sp, "PAID", sp.PAID.parent.with_name(sp.PAID.parent.name + "_") / "ledger.jsonl")
    started = []
    monkeypatch.setattr(prompts, "SELECTED", (2, full[2]))
    monkeypatch.setattr(tool, "run", lambda *a, **k: started.append(a) or {})
    tool.paid(None, "january", 1, 2)
    monkeypatch.setattr(prompts, "SELECTED", None)
    tool.paid(None, "development", 1, 1)  # development needs none
    assert len(started) == 2


# The size of the prompts and of the input

@pytest.mark.parametrize("letter", ["a", "\u00e9", "\u20ac", "\U0001f300"])
def test_a_full_text_of_2500_bytes_is_taken_and_one_byte_more_is_refused(monkeypatch, letter):
    """Counted in bytes of UTF-8, the shared part and everything between included."""
    shared, wide = "s" * 100 + "\n", len(letter.encode("utf-8"))
    count = (2500 - 101) // wide
    fits = letter * count + "x" * (2500 - 101 - count * wide)
    monkeypatch.setattr(prompts, "SHARED", shared)
    monkeypatch.setattr(prompts, "GUIDANCE", {n: fits for n in range(1, 6)})
    assert len(prompts.full_text(1).encode("utf-8")) == 2500 == settings.PROMPT_LIMIT
    monkeypatch.setattr(prompts, "GUIDANCE", {**prompts.GUIDANCE, 1: fits + "x"})
    assert wide == 1 or len(prompts.full_text(2)) < 2500
    with pytest.raises(Refused, match="2501 bytes, over the limit of 2500"):
        prompts.full_text(1)


def test_no_block_is_longer_than_the_bound_and_one_reaches_it():
    found = lane4_size.report()
    assert found["largest_case_tried_bytes"] == found["shown_upper_bound_bytes"] == lane4_size.bound()
    assert found["cases_tried_bytes"]["digits like measured ones"] < found["shown_upper_bound_bytes"]
    assert found["left_for_the_block_bytes"] == 10_500 and found["homes"] == 25 and found["days"] == 31
    assert found["it_fits_whatever_the_numbers_are"] is (found["bound_plus_the_longest_prompt_bytes"] <= 13_000)
    by_day = [len(lane4_size.on_day(day)) for day in range(1, 32)]
    for name in lane4_size.CASES:
        assert all(tried <= most for tried, most in zip(lane4_size.tried(name), by_day))


@pytest.mark.parametrize("value", [-2.2250738585072014e-308, -1.7976931348623157e308, 5e-324, 0.1 + 0.2, -123456789.12345678,
                                   -1.2345678901234567e-05, -0.00012345678901234567, 1e16, -1234567890123456.7, 1e22])
def test_no_float_is_longer_than_the_bound_takes_it_to_be(value):
    assert len(repr(value)) <= len(repr(lane4_size.LONGEST_FLOAT)) == 24


def test_the_size_command_prints_which_figure_is_which(capsys):
    assert tool.main(["input_size"]) == 0
    found = json.loads(capsys.readouterr().out)
    assert {"shown_upper_bound_bytes", "largest_case_tried_bytes"} <= set(found)
