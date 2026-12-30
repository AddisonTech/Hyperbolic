"""Lane 4's spending rules and its ledger, on simulated costs."""

import datetime
import json
import re
import sys
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(Path(__file__).parent)]

import lane4_spending as sp  # noqa: E402
from annex96_lane4_fakes import Record, already_charged, charge_by_hand, patch_the_harness, purse  # noqa: E402
from runner import Refused  # noqa: E402

HIGHEST = Fraction(75, 664)
CENT = Fraction(1, 100)
FULL = {"scheduled": sp.SCHEDULED}
SENT = 5000  # bytes
A, B = "a" * 64, "b" * 64  # made up hashes


@pytest.fixture(autouse=True)
def no_simulator(monkeypatch):
    patch_the_harness(monkeypatch)


def spend(own, calls, usage=None, attempts=2):
    """Scheduled calls in which every attempt is made and none succeeds."""
    for _ in range(calls):
        own.next_call()
        for retry in (False, True)[:attempts]:
            assert own.propose(retry, SENT).fits
            own.settle(own.attempt(1, retry, SENT), usage)


def finish(own):
    """The rest of a run's scheduled calls without an attempt, and both marks."""
    while own.calls_left:
        own.next_call()
    own.decisions_finished()
    own.complete(A, B)


def broken_off(own):
    """The process ends here. What it wrote stays."""
    own.close()


# The figures

def test_the_figures_are_the_registered_ones(tmp_path):
    text = (ROOT / "annex96" / "PREREG.md").read_text(encoding="utf-8")
    assert "A hard cap of 75 US dollars" in text and "can be at most 75 / 664 dollars" in text
    assert sp.CAP == 75 and sp.HIGHEST_MAXIMUM == HIGHEST
    measurement = sp.MEASUREMENT_RUNS * (sp.SCHEDULED["january"] + sp.SCHEDULED["february"]) * 2
    assert measurement == 354 and measurement + 5 * sp.SCHEDULED["development"] * 2 == 664
    assert re.search(r"62 attempts at the maximum cost", text) and sp.SCHEDULED["development"] * 2 == 62
    own = purse(tmp_path, **FULL)
    assert own.attempts_to_come(False) == 354


def test_the_maximum_can_be_75_over_664_and_not_a_hair_more(tmp_path):
    purse(tmp_path / "a", maximum=HIGHEST).close()
    for wrong in (HIGHEST + Fraction(1, 10 ** 30), Decimal("0.113"), 1, 0, "-0.01"):
        with pytest.raises(Refused, match="75 / 664"):
            purse(tmp_path / "b", maximum=wrong)
    with pytest.raises(TypeError):
        purse(tmp_path / "b", maximum=75 / 664)  # as a float it is not 75 / 664


def test_there_is_no_maximum_unless_one_is_given(tmp_path):
    with pytest.raises(TypeError):
        sp.Purse(tmp_path / "ledger.jsonl", price_in=1, price_out=1, stand_in=True)


# What is charged

def test_a_reply_is_charged_from_its_usage_and_one_without_usage_at_the_maximum(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("development", 1, "a")
    own.next_call()
    assert own.settle(own.attempt(1, False, SENT), {"tokens_in": 1000, "tokens_out": 100}) == Fraction(1500, 1_000_000)
    for n, usage in enumerate((None, {}, {"tokens_in": 5}, {"tokens_in": -1, "tokens_out": 1}, {"tokens_in": True, "tokens_out": 1},
                  {"tokens_in": 1.0, "tokens_out": 1}, {"tokens_in": 1, "tokens_out": 1, "more": 1}, "none"), 2):
        ticket = own.attempt(1, True, SENT)
        assert own.settle(ticket, usage) == CENT and own.usage(ticket) is None and ticket == n
    assert own.charged == Fraction(1500, 1_000_000) + 8 * CENT and own.left == 75 - own.charged


def test_a_reported_cost_over_the_maximum_is_charged_in_full(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("development", 1, "a")
    own.next_call()
    assert own.settle(own.attempt(1, False, SENT), {"tokens_in": 50_000, "tokens_out": 0}) == Fraction(5, 100)
    assert own.tripped == [1]


def test_the_ledger_is_added_up_again_at_every_start_and_an_open_attempt_stays_at_the_maximum(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("development", 1, "a")
    own.next_call()
    own.settle(own.attempt(1, False, SENT), {"tokens_in": 1000, "tokens_out": 100})
    own.attempt(1, True, SENT)  # the run breaks off here
    own.close()
    again = purse(tmp_path, **FULL)
    assert again.charged == CENT + Fraction(1500, 1_000_000)
    again.begin("development", 2, "b")
    again.next_call()
    assert again.attempt(1, False, SENT) == 3


def test_an_attempt_is_in_the_ledger_before_it_is_made(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("development", 1, "a")
    own.next_call()
    own.attempt(1, False, SENT)
    last = json.loads(own.path.read_text().splitlines()[-1])
    assert last["event"] == "attempt" and Fraction(last["charged"]) == CENT


# The cap and the reserve

def test_one_development_round_and_all_measurements_fit_exactly_and_nothing_more_does(tmp_path):
    own = purse(tmp_path, maximum=HIGHEST, **FULL)
    for number in range(1, 6):
        own.begin("development", number, f"d{number}")
        spend(own, 31)
        finish(own)
    assert own.charged + own.reserve() == 75
    with pytest.raises(Refused, match="does not fit"):
        own.begin("development", 6, "d6")
    for kind in sp.MEASUREMENTS:
        for number in (1, 2, 3):
            own.begin(kind, number, f"{kind}{number}")
            spend(own, sp.SCHEDULED[kind])
            finish(own)
    assert own.charged == 75 and own.left == 0 and own.attempts_to_come(False) == 0


def test_the_reserve_counts_what_is_still_to_come_after_the_proposed_attempt(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("january", 1, "m")
    own.next_call()
    assert own.propose(False, SENT).reserve == 353 * CENT  # its own retry and everything after it
    assert own.propose(True, SENT).reserve == 352 * CENT


def test_an_unused_retry_is_released_when_its_call_succeeds(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("january", 1, "m")
    own.next_call()
    own.settle(own.attempt(1, False, SENT), {"tokens_in": 1, "tokens_out": 1})
    assert own.reserve(retry_to_come=True) == 353 * CENT and own.reserve() == 352 * CENT
    own.next_call()
    assert own.propose(False, SENT).reserve == 351 * CENT


def test_a_measurement_run_leaves_the_reserve_when_it_is_finished_and_not_before(tmp_path, monkeypatch):
    record = Record(monkeypatch, tmp_path)
    own = purse(tmp_path, **FULL)
    own.begin("january", 1, "m")
    spend(own, 2)
    own.close()  # broken off
    own = purse(tmp_path, **FULL)
    assert own.attempts_to_come(False) == 354
    own.allow_restart("m", record.crash("m"), {})
    assert own.attempts_to_come(False) == 354
    own.begin("january", 1, "again")
    spend(own, 31)
    finish(own)
    assert own.attempts_to_come(False) == 354 - 62
    own.close()
    own = purse(tmp_path, **FULL)
    assert own.attempts_to_come(False) == 354 - 62
    with pytest.raises(Refused, match="has been made"):
        own.begin("january", 1, "third")


def test_the_check_comes_before_every_attempt_and_a_refusal_is_for_the_rest_of_the_run(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("development", 1, "a")
    charge_by_hand(own, "71.45")  # of 75, and 3.54 are reserved
    own.next_call()
    assert own.propose(False, SENT).fits  # to the cent
    own.settle(own.attempt(1, False, SENT), None)
    own.next_call()
    check = own.propose(False, SENT)
    assert not check.fits and check.charged + check.maximum + check.reserve == 75 + CENT
    with pytest.raises(Refused, match="cap or the reserve"):
        own.attempt(2, False, SENT)
    assert len(own.costs) == 2


def test_an_attempt_cannot_be_made_past_the_check(tmp_path):
    own = purse(tmp_path, **FULL)
    with pytest.raises(Refused):
        own.attempt(1, False, SENT)  # no run
    own.begin("development", 1, "a")
    charge_by_hand(own, "71.46")
    own.next_call()
    with pytest.raises(Refused):
        own.attempt(1, False, SENT)  # nobody asked propose() first


def test_a_development_run_starts_only_if_its_worst_case_fits_and_no_later_one_does_after_a_refusal(tmp_path):
    already_charged(tmp_path, "70.84", **FULL)
    own = purse(tmp_path, **FULL)
    own.begin("development", 2, "b")  # 70.84 + 0.62 + 3.54 is 75
    own.next_call()
    own.settle(own.attempt(1, False, SENT), {"tokens_in": 1, "tokens_out": 0})
    finish(own)
    with pytest.raises(Refused, match="does not fit"):
        own.begin("development", 3, "c")
    own.close()
    own = purse(tmp_path, **FULL)
    with pytest.raises(Refused, match="no later one"):
        own.begin("development", 4, "d")
    own.begin("january", 1, "m")  # what was reserved is still there
    own.next_call()
    assert own.propose(False, SENT).fits


def test_a_run_has_no_more_calls_than_its_schedule(tmp_path):
    own = purse(tmp_path)
    own.begin("development", 1, "a")
    spend(own, 3)
    with pytest.raises(Refused, match="no scheduled call"):
        own.next_call()


# The ledger's place

def test_a_ledger_stays_outside_the_repository(tmp_path):
    with pytest.raises(Refused, match="outside the repository"):
        sp.Purse(ROOT / "annex96" / "ledger.jsonl", "0.01", 1, 1, stand_in=True)


def test_a_stand_in_never_gets_the_paid_ledger_and_a_paid_run_no_other(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "PAID", tmp_path / "lane4" / "ledger.jsonl")
    for path in (sp.PAID, sp.PAID.with_name("other.jsonl")):
        with pytest.raises(Refused, match="own ledger"):
            sp.Purse(path, "0.01", 1, 1, stand_in=True)
    with pytest.raises(Refused, match="own ledger"):
        sp.Purse(tmp_path / "ledger.jsonl", "0.01", 1, 1, stand_in=False)
    assert not (tmp_path / "lane4").exists()


def test_the_two_ledgers_are_in_the_folder_of_the_run_logs():
    import harness

    text = (ROOT / "annex96" / "lane4_spending.py").read_text(encoding="utf-8")
    assert 'PAID = harness.RUNS / "lane4" / "ledger.jsonl"' in text
    assert sp.STAND_IN == harness.RUNS / "lane4_stand_in" / "ledger.jsonl"


def test_no_paid_run_before_2027_and_its_schedule_is_fixed(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "PAID", tmp_path / "lane4" / "ledger.jsonl")
    day = [datetime.date(2026, 12, 31)]
    own = sp.Purse(sp.PAID, "0.01", 1, 1, stand_in=False, today=lambda: day[0])
    with pytest.raises(Refused, match="2027-01-01"):
        own.begin("development", 1, "a")
    day[0] = datetime.date(2027, 1, 1)
    own.begin("development", 1, "a")
    own.next_call()
    day[0] = datetime.date(2026, 12, 31)
    with pytest.raises(Refused, match="2027-01-01"):
        own.attempt(1, False, SENT)
    day[0] = datetime.date(2027, 1, 1)
    finish(own)
    with pytest.raises(Refused, match="has been made"):
        own.begin("development", 1, "b")
    with pytest.raises(Refused, match="there is no development run 11"):
        own.begin("development", 11, "b")
    own.close()
    with pytest.raises(Refused, match="schedule is registered"):
        sp.Purse(sp.PAID, "0.01", 1, 1, stand_in=False, scheduled={**sp.SCHEDULED, "february": 1})


def test_one_ledger_has_one_holder(tmp_path):
    own = purse(tmp_path)
    with pytest.raises(Refused, match="another run"):
        purse(tmp_path)
    own.close()
    purse(tmp_path).close()


@pytest.mark.parametrize("change", [
    lambda text: text[:-5],
    lambda text: text.replace('"id":1', '"id":7', 1),
    lambda text: text.replace('"settled"', '"refunded"'),
    lambda text: text.replace('"charged":"3/2000"', '"charged":"-1"'),
    lambda text: text + '{"event":"run_complete","run":"a","hourly_log_sha256":"x","advisor_log_sha256":"x"}\n',
    lambda text: text + '{"event":"trip_cleared","attempts":[],"entry":"x"}\n',
    lambda text: text + "\n",
    lambda text: text.replace('"maximum_per_attempt":"1/100"', '"maximum_per_attempt":"1/50"'),
    lambda text: text.replace('"stand_in":true', '"stand_in":false')])
def test_a_ledger_that_cannot_be_read_in_full_is_refused(tmp_path, change):
    own = purse(tmp_path)
    own.begin("development", 1, "a")
    own.next_call()
    own.settle(own.attempt(1, False, SENT), {"tokens_in": 1000, "tokens_out": 100})
    own.close()
    purse(tmp_path).close()
    text = own.path.read_text()
    assert change(text) != text
    own.path.write_text(change(text))
    with pytest.raises(Refused, match="cannot be read"):
        purse(tmp_path)
    own.path.write_text(text)
    purse(tmp_path).close()  # a refusal lets go of the ledger


def test_a_run_name_is_used_once(tmp_path):
    own = purse(tmp_path)
    own.begin("development", 1, "a")
    finish(own)
    with pytest.raises(Refused, match="already"):
        own.begin("development", 1, "a")


# The input limit

def test_an_attempt_over_the_input_limit_is_refused_before_the_ledger_writes_it_down(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("development", 1, "a")
    own.next_call()
    assert own.propose(False, 13_000).fits
    own.settle(own.attempt(1, False, 13_000), None)
    before = own.path.read_bytes()
    check = own.propose(True, 13_001)
    assert not check.fits and "13001 bytes, over the limit of 13000" in check.why
    with pytest.raises(Refused):
        own.attempt(1, True, 13_001)
    own.next_call()
    with pytest.raises(Refused):
        own.attempt(2, False, 10)  # for the rest of the run
    assert own.path.read_bytes() == before


# The tripwire

OVER = {"cost": {"tokens_in": 4000, "tokens_out": 1201}, "tokens": {"tokens_in": SENT + 1, "tokens_out": 0}}
AT_THE_LIMIT = {"tokens_in": SENT, "tokens_out": 1000}  # exactly the maximum, and exactly as many tokens as bytes


def test_what_is_at_the_limits_does_not_trip(tmp_path):
    own = purse(tmp_path)
    own.begin("development", 1, "a")
    own.next_call()
    assert own.settle(own.attempt(1, False, SENT), AT_THE_LIMIT) == CENT
    own.settle(own.attempt(1, True, SENT), None)  # charged at the maximum, which is not above it
    assert own.tripped == [] and own.propose(True, SENT).fits


@pytest.mark.parametrize("what", OVER)
def test_a_trip_stops_every_attempt_and_every_run_and_holds_across_a_restart(tmp_path, what):
    own = purse(tmp_path)
    own.begin("development", 1, "a")
    own.next_call()
    own.settle(own.attempt(1, False, SENT), OVER[what])
    assert json.loads(own.path.read_text().splitlines()[-1])["tripped"]
    check = own.propose(True, SENT)
    assert not check.fits and "tripped at attempt 1" in check.why
    with pytest.raises(Refused):
        own.attempt(1, True, SENT)
    broken_off(own)
    for _ in range(2):
        own = purse(tmp_path)
        assert own.tripped == [1] and not own.development_over
        for kind in ("development", "january", "february"):
            with pytest.raises(Refused, match="tripped at attempt 1"):
                own.begin(kind, 2, "b")
        with pytest.raises(Refused):
            own.attempt(1, False, SENT)
        own.close()


def test_a_trip_holds_when_the_run_is_cut_off_at_any_byte_of_its_record(tmp_path):
    """The line that settles the attempt is the only record of the trip. Before its first byte the attempt is not
    settled. In the middle of it nobody can open the ledger. After its last the ledger has tripped."""
    own = purse(tmp_path)
    own.begin("development", 1, "a")
    own.next_call()
    ticket = own.attempt(1, False, SENT)
    before = own.path.read_bytes()
    own.settle(ticket, OVER["cost"])
    own.close()
    whole = own.path.read_bytes()
    for length in range(len(before) + 1, len(whole)):
        own.path.write_bytes(whole[:length])
        with pytest.raises(Refused, match="cannot be read"):
            purse(tmp_path)
    own.path.write_bytes(whole)
    assert purse(tmp_path).tripped == [1]


def test_a_failed_write_of_the_record_stops_this_process_too(tmp_path, monkeypatch):
    own = purse(tmp_path)
    own.begin("development", 1, "a")
    own.next_call()
    ticket = own.attempt(1, False, SENT)
    monkeypatch.setattr(own, "write", lambda line: (_ for _ in ()).throw(OSError("the disk is full")))
    with pytest.raises(OSError):
        own.settle(ticket, OVER["cost"])
    monkeypatch.undo()
    assert not own.propose(True, SENT).fits


def test_the_trip_is_worked_out_from_the_numbers_and_not_from_the_word(tmp_path):
    own = purse(tmp_path)
    own.begin("development", 1, "a")
    own.next_call()
    own.settle(own.attempt(1, False, SENT), OVER["tokens"])
    own.close()
    text = own.path.read_text()
    changed = re.sub(r',"tripped":\[.*?\]', "", text)
    assert changed != text
    own.path.write_text(changed)
    assert purse(tmp_path).tripped == [1]


def test_only_a_registered_entry_clears_a_trip_and_the_ledger_keeps_which(tmp_path, monkeypatch):
    record = Record(monkeypatch, tmp_path)
    own = purse(tmp_path)
    with pytest.raises(Refused, match="no trip"):
        own.clear("any")
    own.begin("development", 1, "a")
    own.next_call()
    own.settle(own.attempt(1, False, SENT), OVER["cost"])
    entry = record.trip()
    with pytest.raises(Refused, match="a run is going on"):
        own.clear(entry)
    own.close()
    own = purse(tmp_path)
    for wrong in ("", "looks fine", "Lane 4, design"):
        with pytest.raises(Refused, match="no entry"):
            own.clear(wrong)
    assert own.clear(entry) == [1]
    line = json.loads(own.path.read_text().splitlines()[-1])
    assert len(line.pop("entry_sha256")) == 64 and line == {
        "event": "trip_cleared", "attempts": [1], "tripped_on": "2027-01-05", "entry": entry, "date": "2027-01-05"}
    own.begin("development", 2, "b")
    own.close()
    own = purse(tmp_path)
    assert own.tripped == [] and own.charged == Fraction(4000 + 5 * 1201, 1_000_000)  # what was charged stays


def test_nothing_but_the_command_clears_a_trip():
    folder = ROOT / "annex96"
    calls = {name: len(re.findall(r"\.clear\(", (folder / name).read_text(encoding="utf-8")))
             for name in ("lane4.py", "lane4_advisor.py", "lane4_spending.py", "tools/run_lane4.py")}
    assert calls == {"lane4.py": 0, "lane4_advisor.py": 0, "lane4_spending.py": 0, "tools/run_lane4.py": 1}


# The two marks

def test_the_attempts_leave_the_reserve_with_the_last_decision_and_the_run_is_complete_with_its_logs(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("january", 1, "m")
    spend(own, 30)
    with pytest.raises(Refused, match="no last scheduled decision"):
        own.decisions_finished()
    spend(own, 1)
    with pytest.raises(Refused, match="not finished"):
        own.complete(A, B)
    own.decisions_finished()
    assert own.attempts_to_come(False) == 354 - 62 and own.states == {"m": sp.BETWEEN}
    own.complete(A, B)
    assert own.states == {"m": sp.COMPLETE}
    assert json.loads(own.path.read_text().splitlines()[-1]) == {
        "event": "run_complete", "run": "m", "hourly_log_sha256": A, "advisor_log_sha256": B, "code_commit": None,
        "date": "2027-01-05"}


@pytest.mark.parametrize("kind", ["january", "february"])
def test_a_run_cut_off_between_the_marks_is_told_apart_and_never_made_again(tmp_path, kind):
    own = purse(tmp_path, **FULL)
    own.begin(kind, 1, "cut off")
    spend(own, sp.SCHEDULED[kind])
    own.decisions_finished()
    broken_off(own)
    own = purse(tmp_path, **FULL)
    own.begin(kind, 2, "whole")
    spend(own, sp.SCHEDULED[kind])
    finish(own)
    own.close()
    own = purse(tmp_path, **FULL)
    assert own.states == {"cut off": sp.BETWEEN, "whole": sp.COMPLETE}
    assert own.attempts_to_come(False) == 354 - 4 * sp.SCHEDULED[kind]
    before = own.path.read_bytes()
    for number, state in ((1, "logs not complete"), (2, "complete")):
        with pytest.raises(Refused, match=f"not started again. Its state: .*{state}"):
            own.begin(kind, number, "again")
    assert own.path.read_bytes() == before


def test_a_paid_development_run_cut_off_between_the_marks_is_never_made_again(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "PAID", tmp_path / "lane4" / "ledger.jsonl")

    def paid():
        return sp.Purse(sp.PAID, "0.01", 1, 1, stand_in=False, today=lambda: datetime.date(2027, 1, 1))

    own = paid()
    own.begin("development", 1, "a")
    while own.calls_left:
        own.next_call()
    own.decisions_finished()
    broken_off(own)
    own = paid()
    with pytest.raises(Refused, match="logs not complete"):
        own.begin("development", 1, "b")
    with pytest.raises(Refused, match="run 1 is not complete or recovered. Its state: .*logs not complete"):
        own.begin("development", 2, "b")


def test_the_stand_ins_ledger_as_it_was_before_its_lines_had_dates_still_reads(tmp_path):
    (tmp_path / "ledger.jsonl").write_text("\n".join((
        '{"ledger":"lane 4, stand in, simulated costs","stand_in":true,"maximum_per_attempt":"1/100",'
        '"price_in_per_million":"1","price_out_per_million":"5"}',
        '{"event":"run_started","run":"two_days","kind":"development","number":1}',
        '{"event":"attempt","run":"two_days","id":1,"day":1,"retry":false,"charged":"1/100"}',
        '{"event":"settled","run":"two_days","id":1,"tokens_in":1000,"tokens_out":100,"charged":"3/2000"}',
        '{"event":"run_started","run":"proof","kind":"development","number":1}',
        '{"event":"attempt","run":"proof","id":2,"day":1,"retry":false,"charged":"1/100"}',
        '{"event":"settled","run":"proof","id":2,"tokens_in":1000,"tokens_out":100,"charged":"3/2000"}',
        '{"event":"run_finished","run":"proof"}',
        '{"event":"run_started","run":"second proof","kind":"development","number":1}',
        '{"event":"attempt","run":"second proof","id":3,"day":1,"retry":false,"bytes":5000,"charged":"1/100"}',
        '{"event":"settled","run":"second proof","id":3,"tokens_in":1000,"tokens_out":100,"charged":"3/2000"}',
        '{"event":"decisions_finished","run":"second proof"}',
        '{"event":"run_complete","run":"second proof","hourly_log_sha256":"' + A + '","advisor_log_sha256":"' + B + '"}',
    )) + "\n")
    before = (tmp_path / "ledger.jsonl").read_bytes()
    own = purse(tmp_path, **FULL)
    assert own.charged == Fraction(9, 2000) and own.tripped == []
    assert own.states == {"two_days": sp.STARTED, "proof": sp.ONE_MARK, "second proof": sp.COMPLETE}
    own.begin("development", 1, "new")
    finish(own)
    own.close()
    assert own.path.read_bytes().startswith(before)
    assert purse(tmp_path, **FULL).states["new"] == sp.COMPLETE


# The paid settings

def test_the_paid_settings_give_the_registered_maximum():
    import lane4_settings as settings

    assert settings.MODEL_SETTINGS == {"model": "claude-opus-5-6", "inference": {"max_tokens": 2800, "effort": "medium"}}
    assert (settings.PRICE_IN, settings.PRICE_OUT, settings.INPUT_LIMIT) == (4, 20, 13_000)
    assert settings.MAXIMUM == Fraction(108, 1000) < HIGHEST
