"""Lane 4's paid runs: what refuses one, the five prompts, and the command that clears a trip. No paid attempt is made
here. The ledgers are in the tests' own folders."""

import datetime
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent)]

import harness  # noqa: E402
import lane4_advisor as adv  # noqa: E402
import lane4_launcher as launching  # noqa: E402
import lane4_prompts as prompts  # noqa: E402
import lane4_settings as settings  # noqa: E402
import lane4_spending as sp  # noqa: E402
import run_lane4 as tool  # noqa: E402
from annex96_lane4_fakes import Record, patch_the_harness, purse, write_prompts  # noqa: E402
from runner import Refused  # noqa: E402

IN_THE_REPOSITORY = prompts.SHARED, dict(prompts.GUIDANCE)


@pytest.fixture(autouse=True)
def no_simulator(monkeypatch, tmp_path):
    patch_the_harness(monkeypatch)
    monkeypatch.setattr(sp, "PAID", tmp_path / "paid" / "ledger.jsonl")
    monkeypatch.setattr(tool, "run", lambda *a, **k: pytest.fail("a paid run was started"))


def on(monkeypatch, day):
    monkeypatch.setattr(sp, "first_date", lambda: datetime.date.fromisoformat(day))


def refused(match, *run):
    with pytest.raises(Refused, match=match):
        tool.paid(None, *(run or ("development", 1, 1)))
    assert not sp.PAID.parent.exists()  # nothing was made, not even the folder


# Before 2027, and without the texts

def test_nothing_here_makes_a_paid_attempt_before_2027(monkeypatch):
    """With everything else in order. The launcher and the caller have the same check of their own, tested with them."""
    write_prompts(monkeypatch)
    on(monkeypatch, "2026-12-31")
    refused("before 2027-01-01")
    own = sp.Purse(sp.PAID, settings.MAXIMUM, settings.PRICE_IN, settings.PRICE_OUT, stand_in=False)
    with pytest.raises(Refused, match="before 2027-01-01"):
        own.begin("development", 1, "a")
    with pytest.raises(Refused):
        own.attempt(1, False, 100)
    own.close()


def test_the_earlier_of_the_two_dates_counts(monkeypatch):
    class Clock(datetime.datetime):
        @classmethod
        def now(cls, zone=None):
            return cls(2026, 12, 31, 23, 30, tzinfo=zone)

    class Day(datetime.date):
        @classmethod
        def today(cls):
            return datetime.date(2027, 1, 1)

    for module in (sp, launching):
        with monkeypatch.context() as patch:
            patch.setattr(module.datetime, "datetime", Clock)
            patch.setattr(module.datetime, "date", Day)
            assert (module.first_date if module is sp else module.today)() == datetime.date(2026, 12, 31)


def test_a_paid_run_is_refused_while_any_text_is_missing(monkeypatch):
    on(monkeypatch, "2027-01-01")
    refused("not complete: the shared part, the guidance of prompt 1")
    write_prompts(monkeypatch)
    whole = prompts.SHARED, dict(prompts.GUIDANCE)
    for number in prompts.NAMES:
        for missing in (None, "", " \n"):
            monkeypatch.setattr(prompts, "GUIDANCE", {**whole[1], number: missing})
            refused(f"not complete: the guidance of prompt {number}")  # also when it is another prompt than the run's
    monkeypatch.setattr(prompts, "GUIDANCE", whole[1])
    monkeypatch.setattr(prompts, "SHARED", "")
    refused("not complete: the shared part")


def test_none_of_the_texts_is_in_the_repository_yet():
    assert IN_THE_REPOSITORY == (None, {n: None for n in range(1, 6)})


def test_a_paid_run_needs_a_clean_tree_and_a_registered_run(monkeypatch):
    on(monkeypatch, "2027-01-01")
    write_prompts(monkeypatch)
    for run in (("development", 0, 1), ("development", 11, 1), ("january", 4, 1), ("january", 1, 6), ("else", 1, 1)):
        refused("there is no", *run)
    for run in (("development", 1, 2), ("development", 6, 5), ("development", 10, 1)):
        refused("registered with another prompt", *run)
    refused("February", "february", 1, 1)
    monkeypatch.setattr(harness, "code_state", lambda: ("0" * 40, False))
    refused("clean tree")


def test_with_everything_in_order_the_run_gets_the_registered_settings(monkeypatch):
    on(monkeypatch, "2027-01-01")
    write_prompts(monkeypatch)
    monkeypatch.setattr(prompts, "SELECTED", (4, prompts.hashes()["full"][4]))
    seen = []
    monkeypatch.setattr(tool, "run", lambda advisor, path, **how: seen.append((advisor, path, how)) or {})
    for run in [("development", n, (n - 1) % 5 + 1) for n in range(1, 11)] + [("january", 2, 4)]:
        tool.paid("the launcher", *run)
        advisor, path, how = seen[-1]
        assert advisor.caller.model_settings == settings.MODEL_SETTINGS and advisor.lane == 4 and advisor.limit == 120
        assert advisor.prompt == adv.Prompt(run[2], prompts.full_text(run[2])) and advisor.launcher == "the launcher"
        assert (advisor.kind, advisor.number) == run[:2] and path.parent == sp.PAID.parent
        assert how["official"] is (run[0] == "january") and how["run_number"] == run[1]
        described = advisor.described()
        assert described["prompt_shared_sha256"] == hashlib.sha256(prompts.SHARED.encode()).hexdigest()
        assert described["prompt_sha256"] == prompts.hashes()["full"][run[2]] and described["stand_in"] is False
    header = json.loads(sp.PAID.read_text().splitlines()[0])
    assert header["maximum_per_attempt"] == "27/250" and header["stand_in"] is False


# The prompts

def test_a_full_text_is_the_shared_part_and_the_guidance_and_every_part_has_its_hash(monkeypatch, capsys):
    write_prompts(monkeypatch)
    texts = {n: prompts.full_text(n) for n in prompts.NAMES}
    shared = prompts.SHARED.encode("utf-8")
    assert len(set(texts.values())) == 5
    for number, text in texts.items():
        assert text.encode("utf-8") == shared + prompts.GUIDANCE[number].encode("utf-8")
    assert tool.main(["prompts"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["shared"] == hashlib.sha256(shared).hexdigest()
    for number, text in texts.items():
        assert printed["full"][str(number)] == hashlib.sha256(text.encode()).hexdigest()
        assert printed["guidance"][str(number)] == hashlib.sha256(prompts.GUIDANCE[number].encode()).hexdigest()
    for wrong in (0, 6, True, "1"):
        with pytest.raises(Refused, match="1 to 5"):
            prompts.full_text(wrong)


def test_the_command_says_which_texts_are_missing(capsys):
    assert tool.main(["prompts"]) == 1
    assert capsys.readouterr().out.startswith("missing: the shared part, the guidance of prompt 1")


# Clearing a trip

def tripped(folder):
    own = purse(folder, scheduled=sp.SCHEDULED, **tool.SIMULATED)
    own.begin("development", 1, "a")
    own.next_call()
    own.settle(own.attempt(1, False, 5000), {"tokens_in": 5001, "tokens_out": 1})
    own.close()


def test_the_command_clears_a_trip_and_records_the_entry(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(tool, "STAND_IN", tmp_path / "ledger.jsonl")
    record = Record(monkeypatch, tmp_path)
    tripped(tmp_path)
    entry, before = record.trip(), tool.STAND_IN.read_bytes()
    with pytest.raises(Refused, match="no entry"):
        tool.main(["clear_trip", "no such entry", "--stand_in"])
    assert tool.STAND_IN.read_bytes() == before
    assert tool.main(["clear_trip", entry, "--stand_in"]) == 0
    assert "attempts [1]" in capsys.readouterr().out
    after = tool.STAND_IN.read_bytes()
    line = json.loads(after[len(before):])
    assert after.startswith(before) and (line["event"], line["attempts"], line["entry"]) == ("trip_cleared", [1], entry)
    with pytest.raises(Refused, match="no trip"):
        tool.main(["clear_trip", entry, "--stand_in"])


def test_the_command_makes_no_ledger_that_is_not_there(monkeypatch):
    with pytest.raises(Refused, match="no such ledger"):
        tool.main(["clear_trip", "2027-01-05: Any"])
    assert not sp.PAID.parent.exists()
