"""Lane 4's paid runs: what refuses one, the five prompts, and the command that clears a trip. No paid attempt is made
here. The ledgers are in the tests' own folders."""

import datetime
import hashlib
import importlib.util
import json
import re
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
ENTRY = "### 2026-12-30: Lane 4, the five prompt texts, the input size and what was built"
REGISTERED = {  # the table in that entry: bytes and SHA-256
    "shared": (1177, "519a73426e91ad99773fefd5c2fbaf91297838373e015ebad664a650e9544593"),
    "guidance 1": (109, "898101425dab4ab5c77c7ed4791189c1cf787a668d411811c3bb5c56a34f331f"),
    "guidance 2": (98, "aa1138afda92ba6db8124a3bdef6501fc9f6b0283bf927c1ce906c23382b0126"),
    "guidance 3": (253, "70e6522c37cfe2811fc8d0e84fc0f2c83c7129f1aca4dd833585b882b418741b"),
    "guidance 4": (411, "82c626f224f253e87dd82d811f5dbd3e58bb9a3bfc906413bfe8982549e6e18d"),
    "guidance 5": (222, "4c217e1355872cb6d087392ed08864adba70fbfcf78fc020c7d645ced6be1543"),
    "full 1": (1286, "78ca7a6d6db120e1bc35cec7f5b69557cc12d528d45f7caef2285e1e6017b045"),
    "full 2": (1275, "77d960bf8df0dfa74dfce7c608f05078e05fdf2a120479a665f93ec9654ad7ba"),
    "full 3": (1430, "fb8c892c811a65d4fba91fe71cd481a7abbb25dde2c2d8d2781650e422c37b05"),
    "full 4": (1588, "13a7e4401a4c76ff7b0ce8cc90696e21e31052b4dbb64a9071555826032e7006"),
    "full 5": (1399, "2c6481065106c1f0413cdaf7b53ed00ad514865f8fa276cb4f4a649a93b1d4ec"),
}
ALL_FIVE = "7663b7d6b6a8efc4182b955aa0b95403670e91ea81889a9f2fd453ab64b49e4f"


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


def without_the_texts(monkeypatch):
    """As it was before they were written."""
    monkeypatch.setattr(prompts, "SHARED", None)
    monkeypatch.setattr(prompts, "GUIDANCE", dict.fromkeys(prompts.NAMES))


def test_a_paid_run_is_refused_while_any_text_is_missing(monkeypatch):
    on(monkeypatch, "2027-01-01")
    without_the_texts(monkeypatch)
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


def sizes_and_hashes(shared, guidance):
    texts = {"shared": shared, **{f"guidance {n}": text for n, text in guidance.items()},
             **{f"full {n}": shared + text for n, text in guidance.items()}}
    return {name: (len(text.encode("utf-8")), hashlib.sha256(text.encode("utf-8")).hexdigest())
            for name, text in texts.items()}


def test_the_registered_texts_are_in_the_repository():
    assert sizes_and_hashes(*IN_THE_REPOSITORY) == REGISTERED and len(REGISTERED) == 11


def test_the_hashes_that_are_printed_and_fixed_are_the_registered_ones(capsys):
    assert tool.main(["prompts"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert {"shared": printed["shared"], **{f"{kind} {n}": digest for kind in ("guidance", "full")
                                            for n, digest in printed[kind].items()}} == {
        name: digest for name, (_, digest) in REGISTERED.items()}
    assert prompts.all_sha256() == ALL_FIVE
    assert hashlib.sha256("".join(REGISTERED[f"full {n}"][1] for n in range(1, 6)).encode()).hexdigest() == ALL_FIVE


def test_the_five_full_texts_are_the_blocks_in_the_registered_entry():
    """Everything between two fence lines, the last line end included, under this entry's own heading. The design entry
    has a heading of the same name."""
    text = (ROOT / "annex96" / "PREREG.md").read_bytes().replace(b"\r\n", b"\n").decode("utf-8")
    assert text.count(f"\n{ENTRY}\n") == 1
    entry = re.split(r"\n(?=#{1,3} )", text.split(f"\n{ENTRY}\n")[1])[0]
    part = entry.split("\n#### The five prompts\n")[1].split("\n#### ")[0]
    blocks = re.findall(r"^```text\n(.*?)^```$", part, re.M | re.S)
    assert part.count("```") == 10 and blocks == [prompts.full_text(n) for n in range(1, 6)]
    for name, (size, digest) in REGISTERED.items():
        assert f"| {size:,} | `{digest}` |" in part, name
    assert f"| Combined | | `{ALL_FIVE}` |" in part


def test_the_texts_are_ascii_with_line_feeds_and_the_parts_end_as_registered():
    shared, guidance = IN_THE_REPOSITORY
    for text in (shared, *guidance.values()):
        assert text.isascii() and "\r" not in text
    assert shared.endswith(".\n\n") and set(guidance) == set(prompts.NAMES)
    for text in guidance.values():
        assert text.startswith("Guidance: ") and text.count("\n") == 1 and text.endswith(".\n")
    assert max(len(prompts.full_text(n)) for n in prompts.NAMES) == 1588 < settings.PROMPT_LIMIT == 2500


@pytest.mark.parametrize("line_end", [b"\n", b"\r\n"])
def test_the_texts_do_not_depend_on_how_the_file_is_checked_out(tmp_path, line_end):
    source = (ROOT / "annex96" / "lane4_prompts.py").read_bytes().replace(b"\r\n", b"\n").replace(b"\n", line_end)
    path = tmp_path / "checked_out.py"
    path.write_bytes(source)
    spec = importlib.util.spec_from_file_location("checked_out", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert sizes_and_hashes(module.SHARED, module.GUIDANCE) == REGISTERED


def test_no_prompt_is_selected_and_a_measurement_run_is_refused_with_the_registered_texts(monkeypatch):
    on(monkeypatch, "2027-01-01")
    assert prompts.SELECTED is None
    for kind in ("january", "february"):
        for number in prompts.NAMES:
            refused("no prompt has been selected" if kind == "january" else "February", kind, 1, number)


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


def test_the_command_says_which_texts_are_missing(monkeypatch, capsys):
    without_the_texts(monkeypatch)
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
