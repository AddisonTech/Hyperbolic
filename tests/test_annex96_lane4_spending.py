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
from annex96_lane4_fakes import patch_the_harness, purse  # noqa: E402
from runner import Refused  # noqa: E402

HIGHEST = Fraction(75, 664)
CENT = Fraction(1, 100)
FULL = {"scheduled": sp.SCHEDULED}


@pytest.fixture(autouse=True)
def no_simulator(monkeypatch):
    patch_the_harness(monkeypatch)


def spend(own, calls, usage=None, attempts=2):
    """Scheduled calls in which every attempt is made and none succeeds."""
    for _ in range(calls):
        own.next_call()
        for retry in (False, True)[:attempts]:
            assert own.propose(retry).fits
            own.settle(own.attempt(1, retry), usage)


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
    assert own.settle(own.attempt(1, False), {"tokens_in": 1000, "tokens_out": 100}) == Fraction(1500, 1_000_000)
    for n, usage in enumerate((None, {}, {"tokens_in": 5}, {"tokens_in": -1, "tokens_out": 1}, {"tokens_in": True, "tokens_out": 1},
                  {"tokens_in": 1.0, "tokens_out": 1}, {"tokens_in": 1, "tokens_out": 1, "more": 1}, "none"), 2):
        ticket = own.attempt(1, True)
        assert own.settle(ticket, usage) == CENT and own.usage(ticket) is None and ticket == n
    assert own.charged == Fraction(1500, 1_000_000) + 8 * CENT and own.left == 75 - own.charged


def test_a_reported_cost_over_the_maximum_is_charged_in_full(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("development", 1, "a")
    own.next_call()
    assert own.settle(own.attempt(1, False), {"tokens_in": 50_000, "tokens_out": 0}) == Fraction(5, 100)


def test_the_ledger_is_added_up_again_at_every_start_and_an_open_attempt_stays_at_the_maximum(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("development", 1, "a")
    own.next_call()
    own.settle(own.attempt(1, False), {"tokens_in": 1000, "tokens_out": 100})
    own.attempt(1, True)  # the run breaks off here
    own.close()
    again = purse(tmp_path, **FULL)
    assert again.charged == CENT + Fraction(1500, 1_000_000)
    again.begin("development", 2, "b")
    again.next_call()
    assert again.attempt(1, False) == 3


def test_an_attempt_is_in_the_ledger_before_it_is_made(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("development", 1, "a")
    own.next_call()
    own.attempt(1, False)
    last = json.loads(own.path.read_text().splitlines()[-1])
    assert last["event"] == "attempt" and Fraction(last["charged"]) == CENT


# The cap and the reserve

def test_one_development_round_and_all_measurements_fit_exactly_and_nothing_more_does(tmp_path):
    own = purse(tmp_path, maximum=HIGHEST, **FULL)
    for number in range(1, 6):
        own.begin("development", number, f"d{number}")
        spend(own, 31)
        own.finish()
    assert own.charged + own.reserve() == 75
    with pytest.raises(Refused, match="does not fit"):
        own.begin("development", 6, "d6")
    for kind in sp.MEASUREMENTS:
        for number in (1, 2, 3):
            own.begin(kind, number, f"{kind}{number}")
            spend(own, sp.SCHEDULED[kind])
            own.finish()
    assert own.charged == 75 and own.left == 0 and own.attempts_to_come(False) == 0


def test_the_reserve_counts_what_is_still_to_come_after_the_proposed_attempt(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("january", 1, "m")
    own.next_call()
    assert own.propose(False).reserve == 353 * CENT  # its own retry and everything after it
    assert own.propose(True).reserve == 352 * CENT


def test_an_unused_retry_is_released_when_its_call_succeeds(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("january", 1, "m")
    own.next_call()
    own.settle(own.attempt(1, False), {"tokens_in": 1, "tokens_out": 1})
    assert own.reserve(retry_to_come=True) == 353 * CENT and own.reserve() == 352 * CENT
    own.next_call()
    assert own.propose(False).reserve == 351 * CENT


def test_a_measurement_run_leaves_the_reserve_when_it_is_finished_and_not_before(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("january", 1, "m")
    spend(own, 2)
    own.close()  # broken off
    own = purse(tmp_path, **FULL)
    assert own.attempts_to_come(False) == 354
    own.begin("january", 1, "again")
    spend(own, 31)
    own.finish()
    assert own.attempts_to_come(False) == 354 - 62
    own.close()
    own = purse(tmp_path, **FULL)
    assert own.attempts_to_come(False) == 354 - 62
    with pytest.raises(Refused, match="has been made"):
        own.begin("january", 1, "third")


def test_the_check_comes_before_every_attempt_and_a_refusal_is_for_the_rest_of_the_run(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("development", 1, "a")
    own.next_call()
    own.settle(own.attempt(1, False), {"tokens_in": 71_450_000, "tokens_out": 0})  # 71.45 of 75, and 3.54 are reserved
    assert own.propose(True).fits  # to the cent
    own.settle(own.attempt(1, True), None)
    own.next_call()
    check = own.propose(False)
    assert not check.fits and check.charged + check.maximum + check.reserve == 75 + CENT
    with pytest.raises(Refused, match="cap or the reserve"):
        own.attempt(2, False)
    assert len(own.costs) == 2


def test_an_attempt_cannot_be_made_past_the_check(tmp_path):
    own = purse(tmp_path, **FULL)
    with pytest.raises(Refused):
        own.attempt(1, False)  # no run
    own.begin("development", 1, "a")
    own.next_call()
    own.settle(own.attempt(1, False), {"tokens_in": 75_000_000, "tokens_out": 0})
    with pytest.raises(Refused):
        own.attempt(1, True)  # nobody asked propose() first


def test_a_development_run_starts_only_if_its_worst_case_fits_and_no_later_one_does_after_a_refusal(tmp_path):
    own = purse(tmp_path, **FULL)
    own.begin("development", 1, "a")
    own.next_call()
    own.settle(own.attempt(1, False), {"tokens_in": 70_840_000, "tokens_out": 0})
    own.finish()
    own.begin("development", 2, "b")  # 70.84 + 0.62 + 3.54 is 75
    own.next_call()
    own.settle(own.attempt(1, False), {"tokens_in": 1, "tokens_out": 0})
    own.finish()
    with pytest.raises(Refused, match="does not fit"):
        own.begin("development", 3, "c")
    own.close()
    own = purse(tmp_path, **FULL)
    with pytest.raises(Refused, match="no later one"):
        own.begin("development", 4, "d")
    own.begin("january", 1, "m")  # what was reserved is still there
    own.next_call()
    assert own.propose(False).fits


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
        own.attempt(1, False)
    own.finish()
    day[0] = datetime.date(2027, 1, 1)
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
    lambda text: text + "\n",
    lambda text: text.replace('"maximum_per_attempt":"1/100"', '"maximum_per_attempt":"1/50"'),
    lambda text: text.replace('"stand_in":true', '"stand_in":false')])
def test_a_ledger_that_cannot_be_read_in_full_is_refused(tmp_path, change):
    own = purse(tmp_path)
    own.begin("development", 1, "a")
    own.next_call()
    own.settle(own.attempt(1, False), {"tokens_in": 1000, "tokens_out": 100})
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
    own.finish()
    with pytest.raises(Refused, match="already"):
        own.begin("development", 1, "a")
