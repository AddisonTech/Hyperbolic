"""Lane 4's advisor: the reply's rules, what a caller is sent through the launcher, the retry, the fallback, the input
limit, the stop reason and the advisor's log."""

import ast
import dataclasses
import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(Path(__file__).parent)]

import harness  # noqa: E402
import lane4_advisor as adv  # noqa: E402
import lane4_launcher  # noqa: E402
import lane4_prompts  # noqa: E402
import lane4_settings as settings  # noqa: E402
import lane4_spending as sp  # noqa: E402
import lane4_stand_in as stand_in  # noqa: E402
from annex96_lane4_fakes import (CALLER, FILES, advisor, already_charged, charge_by_hand, launcher,  # noqa: E402
                                 patch_the_harness, purse, write_prompts)
from lane4_pipes import LauncherGone  # noqa: E402
from runner import Refused  # noqa: E402

BLOCK = b'{\n"made":"' + b"up" * 600 + b'"\n}\n'  # more bytes than the 1,000 tokens the stand in reports
SHORT = 1.5  # seconds, for the callers that never answer


@pytest.fixture(autouse=True)
def no_simulator(monkeypatch):
    patch_the_harness(monkeypatch)


def lines(folder, name="a"):
    first, *rest = [json.loads(line) for line in (folder / f"{name}.advisor.jsonl").read_text().splitlines()]
    return first, rest


def days(folder, answers, count=3, charged_after_the_first=None, **changes):
    """The branches of a run of a few days and everything in the advisor's log."""
    own = advisor(folder, answers, **changes)
    if charged_after_the_first:
        settle = own.purse.settle

        def and_more(ticket, usage):
            cost = settle(ticket, usage)
            if ticket == 1:
                charge_by_hand(own.purse, charged_after_the_first)
            return cost

        own.purse.settle = and_more
    own.begin(folder / "a.jsonl")
    used = [own.decide(day, max(24 * day - 25, 0), BLOCK + b"%d" % day) for day in range(1, count + 1)]
    own.close()
    own.purse.close()
    return used, lines(folder)[1], own


# The reply

@pytest.mark.parametrize("text, expected", [
    ('{"branch": 1, "reason": "x"}', (1, "x")), ('{"reason":"warm day","branch":27}', (27, "warm day")),
    (' \n\t{"branch": 5, "reason": "x"}\r\n ', (5, "x")), ('{"branch": 2, "reason": "%s"}' % ("y" * 200), (2, "y" * 200)),
    ('{"branch": 2, "reason": " x "}', (2, " x "))])
def test_a_valid_reply(text, expected):
    assert adv.check_reply(text) == expected


@pytest.mark.parametrize("name, rule", [
    ("missing_branch", "missing field: branch"), ("missing_reason", "missing field: reason"),
    ("additional_field", "additional field"), ("duplicate_key", "duplicate key"),
    ("branch_0", "1 to 27"), ("branch_28", "1 to 27"), ("branch_negative", "1 to 27"), ("branch_fraction", "1 to 27"),
    ("branch_with_a_point", "1 to 27"), ("branch_as_text", "1 to 27"), ("branch_boolean", "1 to 27"),
    ("branch_null", "1 to 27"), ("reason_empty", "empty reason"), ("reason_white_space", "empty reason"),
    ("reason_two_lines", "more than one line"), ("reason_201_characters", "over 200"), ("reason_not_text", "not text"),
    ("text_before", "text outside"), ("text_after", "text outside"), ("code_fence", "text outside"),
    ("not_json", "no JSON object"), ("not_an_object", "no JSON object")])
def test_every_kind_of_invalid_reply_is_rejected_for_its_own_reason(name, rule):
    with pytest.raises(adv.InvalidReply, match=rule):
        adv.check_reply(stand_in.ANSWERS[name]("a good reason"))


def test_every_answer_of_the_stand_in_is_in_the_table_above():
    table = next(m for m in test_every_kind_of_invalid_reply_is_rejected_for_its_own_reason.pytestmark)
    assert {n for n, _ in table.args[1]} | {"no_reply"} == set(stand_in.ANSWERS)


@pytest.mark.parametrize("text", [
    "", " ", "{", "{}", "null", '{"branch": 1, "reason": "x"', '{"branch": 1, "reason": "x"}{}', "\ufeff" + '{"branch": 1, "reason": "x"}',
    '{"branch": 1, "reason": "x",}', "{'branch': 1, 'reason': 'x'}", '{"branch": NaN, "reason": "x"}',
    '{"branch": 1e0, "reason": "x"}', '{"branch": [1], "reason": "x"}', '{"branch": 1, "reason": {"a": 1, "a": 2}}',
    '{"branch": 1, "reason": "x\\n"}', '{"branch": 1, "reason": "x\\u2028y"}', '{"branch": 1, "reason": "x\ny"}',
    '{"branch": 1, "Reason": "x"}', '{"branch": %s, "reason": "x"}' % ("9" * 5000), "[" * 100_000,
    '{"a":' * 100_000, "\u00a0" + '{"branch": 1, "reason": "x"}'], ids=lambda text: ascii(text)[:30])
def test_other_broken_replies_are_rejected_too(text):
    with pytest.raises(adv.InvalidReply):
        adv.check_reply(text)


# The caller's process

def recorder(tmp_path):
    """A caller that keeps what it was sent and what it was started with, and answers branch 3."""
    script = tmp_path / "recorder.py"
    script.write_text(
        "import json, os, sys\n"
        "folder = sys.argv[1]\n"
        "open(folder + '/sent', 'wb').write(sys.stdin.buffer.read())\n"
        "open(folder + '/started', 'w').write(json.dumps([sys.argv[2:], sorted(os.environ)]))\n"
        "print(json.dumps({'reply': json.dumps({'branch': 3, 'reason': 'x'}), 'usage': None}))\n")
    return [sys.executable, "-I", "-S", "-B", str(script), str(tmp_path)]


def test_a_caller_is_sent_the_prompt_the_logged_block_and_the_settings_and_nothing_else(tmp_path, monkeypatch):
    monkeypatch.setenv("SOMETHING_OF_THE_RUNS", "x")
    used, log, own = days(tmp_path, (1,), count=1, command=lambda attempt: recorder(tmp_path))
    assert used == [3]
    sent = (tmp_path / "sent").read_bytes()
    first, rest = sent.split(b"\n", 1)
    first, text = json.loads(first), adv.PLACEHOLDER.text.encode("utf-8")
    assert first == {"model_settings": own.caller.model_settings, "prompt_bytes": len(text),
                     "input_bytes": len(BLOCK) + 1}
    logged = log[0]["input_block"].encode("ascii")
    assert rest == text + logged and logged == BLOCK + b"1"
    assert hashlib.sha256(rest[len(text):]).hexdigest() == log[0]["input_sha256"]
    arguments, names = json.loads((tmp_path / "started").read_text())
    assert arguments == [] and set(names) <= {"SYSTEMROOT", "LC_CTYPE"}  # Python sets the last one itself on Linux


def test_the_stand_in_names_the_hashes_of_what_arrived(tmp_path):
    _, log, own = days(tmp_path, (4,))
    for r in log:
        assert r["reason"] == f"stand in, prompt {own.prompt.sha256} input {r['input_sha256']}"
        assert hashlib.sha256(r["input_block"].encode("ascii")).hexdigest() == r["input_sha256"]


def test_the_stand_in_refuses_anything_more_than_the_interface_allows():
    own = launcher()
    good = adv.request(adv.PLACEHOLDER, BLOCK, {"model": "m", "inference": {}})
    assert adv.ask(own, good, 60).problem is None
    assert adv.ask(own, good + b"more", 60).problem == adv.NO_REPLY
    assert adv.ask(own, good.replace(b'"model_settings"', b'"history":1,"model_settings"'), 60).problem == adv.NO_REPLY


def test_the_stand_in_answers_a_fixed_list_and_repeats_the_last(tmp_path):
    assert days(tmp_path, (9, 27, 2), count=3)[0] == [9, 27, 2]
    assert lane4_launcher.stand_in((9, 27))(5)[-3] == "27"


@pytest.mark.parametrize("name", ["lane4_stand_in.py"])
def test_the_stand_in_opens_no_file_and_uses_no_network_and_nothing_of_the_runs(name):
    text = (ROOT / "annex96" / name).read_text(encoding="utf-8")
    assert imports(text) == {"hashlib", "json", "sys", "time"}
    tree = ast.parse(text)
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree)
                                                                      if isinstance(n, ast.Attribute)}
    assert not used & {"open", "environ", "getenv", "eval", "exec", "__import__", "socket"}


def imports(text):
    found = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            found |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module.split(".")[0])
    return found


NETWORK = {"requests", "urllib", "urllib3", "http", "httpx", "socket", "ssl", "aiohttp", "importlib", "ftplib",
           "asyncio", "smtplib", "socketserver", "xmlrpc", "multiprocessing", "webbrowser"}


def test_the_callers_file_is_the_only_one_of_lane_4s_with_a_way_to_a_network():
    ways = {name: imports((ROOT / "annex96" / name).read_text(encoding="utf-8")) & NETWORK for name in FILES}
    assert {name for name, found in ways.items() if found} == {CALLER} and ways[CALLER] == {"requests"}
    assert {p.name for p in (ROOT / "annex96").glob("lane4*.py")} == {n for n in FILES if "/" not in n}


def test_nothing_the_run_loads_can_start_a_process_or_look_into_the_environment_for_a_caller():
    """The run gets to a caller only through the launcher. lane4.py looks at the names in the environment, to refuse
    the key. lane4_entries.py asks git for one file, for the command that clears a trip."""
    for name in set(FILES) - {CALLER, "lane4_launcher.py", "lane4_stand_in.py"}:
        text = (ROOT / "annex96" / name).read_text(encoding="utf-8")
        ways = {"subprocess"} if name == "lane4_entries.py" else set()
        assert imports(text) & {"subprocess", "ctypes", "_winapi", "lane4_launcher", "lane4_caller"} == ways, name
        used = {n.attr for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Attribute)}
        assert not used & {"system", "popen", "startfile", "spawnl", "spawnv", "execv", "putenv", "getenv"}, name
        assert ("environ" in used) == (name == "lane4.py"), name


def test_the_one_process_that_the_entries_start_is_git_and_it_only_reads_one_file():
    text = (ROOT / "annex96" / "lane4_entries.py").read_text(encoding="utf-8")
    tree = ast.parse(text)
    uses = {n.attr for n in ast.walk(tree)
            if isinstance(n, ast.Attribute) and getattr(n.value, "id", "") == "subprocess"}
    started = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "run"]
    assert uses == {"run", "SubprocessError"} and len(started) == 1
    words = " ".join(ast.get_source_segment(text, started[0].args[0]).split())
    assert words == ('["git", "-C", str(REPO), "-c", "protocol.allow=never", "--no-replace-objects", "cat-file", "blob", '
                     'f"{PUBLISHED}:annex96/PREREG.md"]')


def test_a_caller_that_does_not_start_or_returns_something_else_has_no_reply(tmp_path):
    def printing(text):
        return launcher(command=lambda attempt: [sys.executable, "-I", "-S", "-c", f"print({text!r})"])

    answer = adv.ask(launcher(command=lambda attempt: [str(tmp_path / "nothing")]), b"", 60)
    assert answer.problem == adv.NO_REPLY and answer.why == "the caller did not start: FileNotFoundError"
    for text in ("", "x", "[]", "null", '{"reply": "x"}', '{"reply": 1, "usage": null}',
                 '{"reply": "x", "usage": null, "key": 1}', '{"reply": "x", "stop_reason": "end_turn"}'):
        answer = adv.ask(printing(text), b"", 60)
        assert (answer.problem, answer.reply, answer.usage) == (adv.NO_REPLY, None, None)


# The retry and the fallback

@pytest.mark.parametrize("bad", sorted(stand_in.ANSWERS) + [stand_in.SILENT])
def test_one_retry_follows_every_bad_reply_and_its_answer_counts(tmp_path, bad):
    used, log, _ = days(tmp_path, (bad, 8, 2), count=2)
    assert used == [8, 2] and [r["record"] for r in log] == ["call", "retry", "decision", "call", "decision"]
    first = log[0]
    assert first["valid"] is False and first["why"] and first["branch_used"] is None
    assert first["problem"] == (adv.NO_REPLY if bad in ("no_reply", "silent") else adv.INVALID)
    assert (first["reply"] is None) == (bad in ("no_reply", "silent"))
    assert log[2]["fallback"] is None and log[2]["branch_used"] == 8


def test_two_bad_replies_give_branch_1_until_the_next_scheduled_call_and_no_third_attempt(tmp_path):
    used, log, own = days(tmp_path, (5, "code_fence", "branch_28", 6))
    assert used == [5, 1, 6]
    assert [(r["day"], r["record"]) for r in log] == [
        (1, "call"), (1, "decision"), (2, "call"), (2, "retry"), (2, "decision"), (3, "call"), (3, "decision")]
    decision = log[4]
    assert decision["branch_used"] == 1 and decision["reason"] is None and "both failed" in decision["fallback"]
    assert own.counts == {"scheduled_decisions": 3, "calls": 3, "retries": 1, "valid_replies": 2, "invalid_replies": 2,
                          "missing_replies": 0, "timeouts": 0, "refused_attempts": 0, "decisions_without_a_call": 0,
                          "fallbacks": 1, "attempts_charged_at_the_maximum": 0,
                          "attempts_at_the_output_limit": 0}


def test_the_limit_is_for_each_attempt_and_a_timeout_is_retried_and_charged_at_the_maximum(tmp_path, monkeypatch):
    limits, ask = [], adv.ask
    monkeypatch.setattr(adv, "ask", lambda own, sent, limit: limits.append(limit) or ask(own, sent, limit))
    used, log, own = days(tmp_path, ("slow", 9, "slow", "slow"), count=2, limit=SHORT)
    assert used == [9, 1] and limits == [SHORT] * 4
    assert [r["problem"] for r in log if r["record"] in ("call", "retry")] == [adv.TIMED_OUT, None] + [adv.TIMED_OUT] * 2
    assert [r["charged_dollars"] for r in log if r["problem"] == adv.TIMED_OUT] == [0.01] * 3
    assert own.counts["timeouts"] == 3 and own.counts["fallbacks"] == 1
    assert own.counts["attempts_charged_at_the_maximum"] == 3


def test_lane_4s_own_limit_is_120_seconds_and_only_a_stand_in_can_have_another(tmp_path, monkeypatch):
    assert adv.TIME_LIMIT == 120 and advisor(tmp_path).limit == 120
    write_prompts(monkeypatch)
    paid = SimpleNamespace(stand_in=False, maximum=settings.MAXIMUM, price_in=4, price_out=20)
    good = adv.Prompt(1, lane4_prompts.full_text(1))
    assert adv.Advisor(adv.Model(), good, paid, None).lane == 4
    for changes in ({"limit": 5}, {"prompt": adv.PLACEHOLDER}, {"prompt": adv.Prompt(1, good.text + " ")},
                    {"prompt": adv.Prompt(2, good.text)}):
        with pytest.raises(Refused, match="120 seconds|prompts 1 to 5"):
            adv.Advisor(adv.Model(), changes.get("prompt", good), paid, None, limit=changes.get("limit", 120))
    for name, value in (("maximum", Fraction(1, 100)), ("price_in", 1), ("price_out", 25)):
        other = SimpleNamespace(**{**vars(paid), name: value})
        with pytest.raises(Refused, match="settings and the prices"):
            adv.Advisor(adv.Model(), good, other, None)
    with pytest.raises(Refused, match="settings and the prices"):
        adv.Advisor(adv.Model({"model": "another", "inference": {}}), good, paid, None)
    with pytest.raises(Refused, match="own ledger"):
        adv.Advisor(adv.Model(), good, purse(tmp_path / "b"), None)
    with pytest.raises(Refused, match="own ledger"):
        adv.Advisor(adv.StandIn(), adv.PLACEHOLDER, paid, None)


def test_a_run_stops_when_its_launcher_is_gone(tmp_path):
    own = advisor(tmp_path)
    own.begin(tmp_path / "a.jsonl")
    own.decide(1, 0, BLOCK)
    own.launcher.requests.close()  # the launcher then closes its own end
    own.launcher.listener.join(30)
    attempts = len(own.purse.costs)
    with pytest.raises(LauncherGone):
        own.decide(2, 23, BLOCK)
    assert len(own.purse.costs) == attempts  # nothing was written down for an attempt that nobody could make
    own.close()


# Money

def test_an_attempt_over_the_input_limit_is_not_made_and_branch_1_holds_for_the_rest_of_the_run(tmp_path):
    own = advisor(tmp_path, (7,))
    own.begin(tmp_path / "a.jsonl")
    room = settings.INPUT_LIMIT - len(adv.PLACEHOLDER.text.encode("utf-8"))
    used = [own.decide(day, max(24 * day - 25, 0), b"x" * size) for day, size in ((1, room), (2, room + 1), (3, 2000))]
    own.close()
    assert used == [7, 1, 1] and own.launcher.attempts == own.launcher.callers.attempt == 1
    log = lines(tmp_path)[1]
    assert [r["record"] for r in log] == ["call", "decision", "refused", "decision", "decision"]
    assert log[0]["bytes_sent"] == 13_000 and log[2]["bytes_sent"] is None and log[2]["charged_dollars"] is None
    assert log[2]["why"] == "the prompt and the input block have 13001 bytes, over the limit of 13000"
    assert log[2]["why"] in log[3]["fallback"] and "refused earlier" in log[4]["fallback"]
    assert own.counts["refused_attempts"] == 1 and own.counts["decisions_without_a_call"] == 2
    events = [json.loads(x)["event"] for x in own.purse.path.read_text().splitlines()[1:]]
    assert events == ["run_started", "attempt", "settled", "decisions_finished"]


def test_an_attempt_that_trips_the_ledger_is_the_last_one_and_its_answer_still_counts(tmp_path):
    used, log, own = days(tmp_path, (7,), usage=(1000, 1801))
    assert used == [7, 1, 1] and own.launcher.callers.attempt == 1
    assert "tripped at attempt 1" in log[2]["why"] and log[0]["valid"] is True
    with pytest.raises(Refused, match="tripped at attempt 1"):
        advisor(tmp_path, number=2).begin(tmp_path / "b.jsonl")
    assert not (tmp_path / "b.advisor.jsonl").exists()


def stopped_for(reason, reply):
    text = json.dumps({"reply": reply, "usage": {"tokens_in": 900, "tokens_out": 60}, "stop_reason": reason})
    return [sys.executable, "-I", "-S", "-c", f"print({text!r})"]


def test_a_stop_reason_is_logged_and_counted_and_changes_nothing_else(tmp_path):
    good, bad = '{"branch": 5, "reason": "x"}', '{"branch": 5, "rea'
    answers = [("max_tokens", good), ("max_tokens", bad), ("max_tokens", bad), ("end_turn", bad), ("refusal", None),
               (7, good)]
    used, log, own = days(tmp_path, (1,), count=4, command=lambda attempt: stopped_for(*answers[attempt - 1]),
                          scheduled={"january": 31, "february": 28, "development": 4})
    # Day 1 is cut off and valid all the same, day 2 is cut off twice, day 3 fails in two other ways, day 4 has no reason
    made = [r for r in log if r["record"] in ("call", "retry")]
    assert [r["day"] for r in made[:5]] == [1, 2, 2, 3, 3] and used[:3] == [5, 1, 1]
    assert [r["stop_reason"] for r in made] == ["max_tokens"] * 3 + ["end_turn", "refusal", None]
    assert [r["problem"] for r in made] == [None, adv.INVALID, adv.INVALID, adv.INVALID, adv.NO_REPLY, None]
    assert used[3] == 5 and own.counts["attempts_at_the_output_limit"] == 3
    assert {r["charged_dollars"] for r in made} == {0.0012}


# Money

def test_a_refused_attempt_means_branch_1_for_the_rest_of_the_run_and_no_more_calls(tmp_path):
    # With 3.54 reserved and 0.01 for the next attempt, 71.46 dollars are too much
    used, log, own = days(tmp_path, (7,), charged_after_the_first="71.46")
    assert used == [7, 1, 1]
    assert [(r["day"], r["record"]) for r in log] == [
        (1, "call"), (1, "decision"), (2, "refused"), (2, "decision"), (3, "decision")]
    assert "over 75.0 dollars" in log[2]["why"] and "was refused" in log[3]["fallback"]
    assert "no call was made" in log[4]["fallback"] and log[4]["input_block"]
    assert own.counts["refused_attempts"] == 1 and own.counts["decisions_without_a_call"] == 2
    assert own.counts["fallbacks"] == 2 and own.launcher.attempts == own.launcher.callers.attempt == 1


def test_a_refused_retry_is_a_refusal_too(tmp_path):
    used, log, own = days(tmp_path, ("code_fence", 7), charged_after_the_first="71.46")
    assert used == [1, 1, 1] and [r["record"] for r in log] == ["call", "refused", "decision", "decision", "decision"]
    assert "the retry was refused" in log[2]["fallback"] and own.counts["decisions_without_a_call"] == 2


def test_the_check_comes_right_before_every_attempt(tmp_path, monkeypatch):
    order, own = [], advisor(tmp_path, ("code_fence", 7))
    propose, attempt = own.purse.propose, own.purse.attempt
    own.purse.propose = lambda retry, sent: order.append(("check", retry)) or propose(retry, sent)
    own.purse.attempt = lambda day, retry, sent: order.append(("attempt", retry)) or attempt(day, retry, sent)
    ask = adv.ask
    monkeypatch.setattr(adv, "ask", lambda *a: order.append("made") or ask(*a))
    own.begin(tmp_path / "a.jsonl")
    own.decide(1, 0, BLOCK)
    # attempt() makes the check once more itself
    assert order == [("check", False), ("attempt", False), ("check", False), "made",
                     ("check", True), ("attempt", True), ("check", True), "made"]
    own.close()


def test_what_is_left_is_logged_after_every_attempt(tmp_path):
    _, log, own = days(tmp_path, ("code_fence", 7), kind="january", scheduled={"january": 3, "february": 3, "development": 3})
    assert [r["charged_dollars"] for r in log[:2]] == [0.0015] * 2
    assert [r["left_under_the_cap_dollars"] for r in log[:3]] == [74.9985, 74.997, 74.997]
    others = 5 * 6
    assert [r["reserve_dollars"] for r in log[:3]] == [(others + 5) / 100, (others + 4) / 100, (others + 4) / 100]
    assert (log[0]["tokens_in"], log[0]["tokens_out"]) == (1000, 100)


# The log

def test_every_line_has_every_field_and_every_decision_its_full_input(tmp_path):
    days(tmp_path, ("code_fence", 7, 3), usage=None)
    first, log = lines(tmp_path)
    assert first["fields"] == list(adv.FIELDS) and first["costs_are_simulated"] is True
    assert first["log"] == "a.jsonl" and first["lane"] == adv.STAND_IN_RUN and first["cap_dollars"] == 75.0
    for r in log:
        assert list(r) == list(adv.FIELDS)
        assert r["run"] == "a" and r["prompt"] == 0 and r["prompt_sha256"] == adv.PLACEHOLDER.sha256
        assert r["input_block"] == (BLOCK + b"%d" % r["day"]).decode() and r["step"] == max(24 * r["day"] - 25, 0)
    assert log[0]["reply"].startswith("```json") and log[0]["tokens_in"] is None and log[0]["charged_dollars"] == 0.01


def test_the_log_is_on_disk_line_by_line_and_never_overwritten(tmp_path):
    own = advisor(tmp_path)
    own.begin(tmp_path / "a.jsonl")
    own.decide(1, 0, BLOCK)
    assert len(lines(tmp_path)[1]) == 2  # before anything is closed
    own.close()
    own.purse.close()
    other = advisor(tmp_path)
    with pytest.raises(Refused, match="already"):
        other.begin(tmp_path / "a.jsonl")


def test_a_run_that_development_can_not_afford_leaves_no_log(tmp_path):
    already_charged(tmp_path, "71.46")
    own = advisor(tmp_path)
    with pytest.raises(Refused, match="does not fit"):
        own.begin(tmp_path / "b.jsonl")
    assert not (tmp_path / "b.advisor.jsonl").exists()


# A development run that cannot reach the model

NOTHING = adv.Answer(problem=adv.NO_REPLY, failure="connection_failed")
REPLY = adv.Answer(reply='{"branch": 6, "reason": "x"}')
INVALID = adv.Answer(reply="SECRET")
USAGE = adv.Answer(problem=adv.NO_REPLY, usage={"tokens_in": 10, "tokens_out": 0})
USELESS = adv.Answer(problem=adv.NO_REPLY, usage={"tokens_in": "10", "tokens_out": 0})


def told(monkeypatch, folder, answers, **changes):
    """An advisor whose attempts come back like this."""
    left, own = list(answers), advisor(folder, **changes)
    monkeypatch.setattr(adv, "ask", lambda *a: left.pop(0))
    own.begin(folder / "a.jsonl")
    return own


@pytest.mark.parametrize("second", [NOTHING, USELESS, adv.Answer(problem=adv.TIMED_OUT)])
def test_a_development_run_stops_when_nothing_came_back_from_its_first_call_and_the_retry(tmp_path, monkeypatch, second):
    own = told(monkeypatch, tmp_path, [NOTHING, second])
    with pytest.raises(adv.ModelNotReached) as error:
        own.decide(1, 0, BLOCK)
    own.interrupted(error.value)
    records = [json.loads(x) for x in (tmp_path / "a.advisor.jsonl").read_text().splitlines()[1:]]
    assert [r["record"] for r in records] == ["call", "retry"]  # nothing was decided
    assert records[0]["failure"] == "connection_failed" and [r["charged_dollars"] for r in records] == [0.01, 0.01]
    cut = own.purse.runs["a"]["cut"]
    assert cut["cause"] == sp.NOT_REACHED and cut["attempts"] == [1, 2] and cut["charged"] == "1/50"
    assert own.purse.states == {"a": sp.STARTED}


@pytest.mark.parametrize("answers", [
    (NOTHING, INVALID), (INVALID, NOTHING), (NOTHING, USAGE), (USAGE, NOTHING), (NOTHING, REPLY)])
def test_a_reply_or_a_usage_report_on_either_attempt_rules_that_out(tmp_path, monkeypatch, answers):
    own = told(monkeypatch, tmp_path, answers)
    assert own.decide(1, 0, BLOCK) == (6 if REPLY in answers else 1) and own.counts["scheduled_decisions"] == 1


def test_a_refused_attempt_is_not_one_that_came_back_with_nothing(tmp_path):
    used, log, own = days(tmp_path, ("no_reply",), usage=None, charged_after_the_first="71.46")
    assert used == [1, 1, 1] and [r["record"] for r in log] == ["call", "refused", "decision", "decision", "decision"]
    assert log[0]["problem"] == adv.NO_REPLY and log[0]["tokens_in"] is None and own.counts["refused_attempts"] == 1


def test_it_is_only_about_the_first_scheduled_call(tmp_path, monkeypatch):
    own = told(monkeypatch, tmp_path, [REPLY, NOTHING, NOTHING])
    assert [own.decide(day, step, BLOCK) for day, step in ((1, 0), (2, 23))] == [6, 1]


@pytest.mark.parametrize("kind", ["january", "february"])
def test_a_measurement_run_follows_the_ordinary_fallback(tmp_path, monkeypatch, kind):
    own = told(monkeypatch, tmp_path, [NOTHING, NOTHING, REPLY], kind=kind)
    assert [own.decide(day, step, BLOCK) for day, step in ((1, 0), (2, 23))] == [1, 6] and not own.stopped


# What a caller says about its request

@pytest.mark.parametrize("said, logged", [
    ({}, (None, None, None)), ({"http_status": 529, "failure": "overloaded_error"}, (None, 529, "overloaded_error")),
    ({"stop_reason": "end_turn", "http_status": 200, "failure": None}, ("end_turn", 200, None)),
    ({"stop_reason": ["SECRET"], "http_status": "SECRET", "failure": "SECRET"}, (None, None, "other")),
    ({"http_status": True, "failure": ["SECRET"]}, (None, None, "other")),
    ({"http_status": 1e3, "failure": 7}, (None, None, "other"))])
def test_the_status_and_the_failure_are_logged_and_nothing_else_a_caller_could_put_there(said, logged):
    assert tuple(adv.observed(said).values()) == logged and tuple(adv.observed(said)) == adv.OBSERVED


def test_the_observations_change_no_rule(tmp_path, monkeypatch):
    """The same two replies with every kind of failure beside them."""
    for number, failure in enumerate((None, *settings.FAILURES)):
        folder = tmp_path / str(number)
        folder.mkdir()
        about = {"http_status": 200, "failure": failure, "stop_reason": "max_tokens"}
        own = told(monkeypatch, folder, [dataclasses.replace(INVALID, **about), dataclasses.replace(REPLY, **about)])
        assert own.decide(1, 0, BLOCK) == 6
        records = [json.loads(x) for x in (folder / "a.advisor.jsonl").read_text().splitlines()[1:]]
        assert [(r["http_status"], r["failure"]) for r in records] == [(200, failure)] * 2 + [(None, None)]
        assert own.counts["attempts_at_the_output_limit"] == 2


# The marks

def test_every_record_is_on_the_disk_before_the_first_mark_is_written(tmp_path, monkeypatch):
    own, order = told(monkeypatch, tmp_path, [REPLY] * 3), []
    log, ledger, write = own.log.file.fileno(), own.purse.file.fileno(), own.purse.write
    monkeypatch.setattr(adv.os, "fsync", lambda number: order.append({log: "log", ledger: "ledger"}[number]))
    monkeypatch.setattr(own.purse, "write", lambda line: order.append(line["event"]) or write(line))
    for day, step in ((1, 0), (2, 23), (3, 47)):
        own.decide(day, step, BLOCK)
    assert order[-4:] == ["log", "log", "decisions_finished", "ledger"]
    assert order.count("log") == 6 and order.count("decisions_finished") == 1


def finished(folder, monkeypatch):
    own = told(monkeypatch, folder, [REPLY] * 3)
    for day, step in ((1, 0), (2, 23), (3, 47)):
        own.decide(day, step, BLOCK)
    own.finish()
    (folder / "a.jsonl").write_text("made up")
    return own, adv.file_sha256(folder / "a.jsonl")


def test_the_second_mark_has_the_hashes_and_the_commit(tmp_path, monkeypatch):
    own, sha = finished(tmp_path, monkeypatch)
    own.complete(tmp_path / "a.jsonl", sha)
    line = json.loads(own.purse.path.read_text().splitlines()[-1])
    assert line["event"] == "run_complete" and line["code_commit"] == "0" * 40 and line["hourly_log_sha256"] == sha


@pytest.mark.parametrize("change, why", [
    (lambda p, folder: p.setattr(harness, "code_state", lambda: ("1" * 40, True)), "code is at commit 1111"),
    (lambda p, folder: p.setattr(harness, "code_state", lambda: ("0" * 40, False)), "tree is not clean"),
    (lambda p, folder: (folder / "a.jsonl").write_text("other"), "the hourly log is not what it was"),
    (lambda p, folder: (folder / "a.advisor.jsonl").write_text("other"), "the advisor's log is not what it was")])
def test_the_second_mark_is_not_written_if_anything_is_different(tmp_path, monkeypatch, change, why):
    own, sha = finished(tmp_path, monkeypatch)
    change(monkeypatch, tmp_path)
    with pytest.raises(adv.CompletionFailed, match=why) as error:
        own.complete(tmp_path / "a.jsonl", sha)
    own.interrupted(error.value)
    assert own.purse.states == {"a": sp.BETWEEN} and why.split()[-1] in own.purse.runs["a"]["cut"]["cause"]


def test_a_tree_that_was_not_clean_at_the_start_gives_no_second_mark(tmp_path, monkeypatch):
    monkeypatch.setattr(harness, "code_state", lambda: ("0" * 40, False))
    own, sha = finished(tmp_path, monkeypatch)
    monkeypatch.setattr(harness, "code_state", lambda: ("0" * 40, True))
    with pytest.raises(adv.CompletionFailed, match="the tree was not clean"):
        own.complete(tmp_path / "a.jsonl", sha)
