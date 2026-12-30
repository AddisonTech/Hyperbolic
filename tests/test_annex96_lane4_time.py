"""Lane 4's time limit: when an attempt begins, what is in time, and when another attempt may follow. The other end of the
pipes is the test itself, or the launcher's own code with a caller that cannot be ended. No limit here is a real one."""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent)]

import lane4_advisor as adv  # noqa: E402
import lane4_launcher as launching  # noqa: E402
import lane4_pipes as pipes  # noqa: E402
import lane4_spending as sp  # noqa: E402
from annex96_lane4_fakes import OPEN, advisor, launcher, patch_the_harness, purse  # noqa: E402
from lane4_pipes import ASK, GIVE_UP, GONE, NOT_GONE, REPLY, CannotGoOn, Message  # noqa: E402

ENOUGH = 60  # seconds, for what has to happen on a busy machine
SHORT, SOON = 0.3, 0.5  # seconds: a time limit, and a time for the confirmation
SLEEP = [sys.executable, "-I", "-S", "-c", "import time; time.sleep(3600)"]
BLOCK = b"{}" + b" " * 2000


@pytest.fixture(autouse=True)
def no_simulator(monkeypatch):
    patch_the_harness(monkeypatch)


class Other:
    """The other end of the run's pipes, played by the test. `script` is called with every message that comes."""

    def __init__(self, script=lambda other, message: None, reads=True):
        replies_out, replies_in = os.pipe()
        requests_out, requests_in = os.pipe()
        self.replies, self.requests = open(replies_in, "wb", buffering=0), open(requests_out, "rb", buffering=0)
        self.got, self.script = [], script
        self.run = pipes.Launcher(open(replies_out, "rb", buffering=0), open(requests_in, "wb", buffering=0))
        if reads:
            threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            message = pipes.read(self.requests)
            if message is None:
                self.replies.close()
                return
            self.got.append((message.kind, message.attempt))
            self.script(self, message)

    def say(self, kind, attempt, content=b""):
        pipes.write(self.replies, Message(kind, attempt, 0, content))


def confirms(other, message):
    if message.kind == GIVE_UP:
        other.say(GONE, message.attempt)


# What is in time

def test_the_registered_times_and_a_clock_that_only_goes_forward():
    assert adv.TIME_LIMIT == 120 and pipes.CONFIRMATION == 10
    assert pipes.clock is time.perf_counter and time.get_clock_info("perf_counter").monotonic
    text = (ROOT / "annex96" / "lane4_pipes.py").read_text(encoding="utf-8")
    assert "time.time" not in text and "datetime" not in text


def test_the_time_begins_before_the_first_write(monkeypatch):
    """The clock is read first, and only then does the writing thread get the request."""
    order, other = [], Other(lambda other, m: other.say(REPLY, m.attempt, b"x") if m.kind == ASK else None)
    send, clock = other.run.send, pipes.clock
    monkeypatch.setattr(other.run, "send", lambda message: order.append("write") or send(message))
    monkeypatch.setattr(pipes, "clock", lambda: order.append("clock") or clock())
    assert other.run.attempt(b"1", ENOUGH).content == b"x"
    ours = [what for what in order if what]
    assert ours.index("clock") < ours.index("write")


def test_a_reply_that_arrived_in_time_counts_even_if_it_is_handled_after_the_limit(monkeypatch):
    """The run looks only after the limit has passed. The stamp of the thread that reads decides."""
    other, handled = Other(lambda other, m: other.say(REPLY, m.attempt, b"in time") if m.kind == ASK else None), []
    next_, limit = other.run.next, 1.0

    def late(end):
        time.sleep(max(end - pipes.clock(), 0) + 0.3)
        handled.append(pipes.clock() > end)
        return next_(end)

    monkeypatch.setattr(other.run, "next", late)
    assert other.run.attempt(b"1", limit).content == b"in time" and handled == [True]
    assert other.got == [(ASK, 1)]  # nothing was given up


def seen_late(monkeypatch, then):
    """A reply that the reading thread stamped in time, and was held up with until GIVE_UP was sent. `then` is what the
    other end does after the run has it."""
    other = Other()
    put, held = other.run.arrived.put, []

    def held_up(item):
        held.append(item)

    monkeypatch.setattr(other.run.arrived, "put", held_up)

    def later():
        while not held:
            time.sleep(0.01)
        while (GIVE_UP, 1) not in other.got:
            time.sleep(0.01)
        monkeypatch.setattr(other.run.arrived, "put", put)
        for item in held:
            put(item)
        while not other.run.arrived.empty():
            time.sleep(0.01)
        then(other)

    threading.Thread(target=later, daemon=True).start()
    other.say(REPLY, 1, b"in time")
    return other


def test_a_reply_that_arrived_in_time_and_is_seen_only_after_the_timeout_was_declared_counts(monkeypatch):
    """Once the launcher has confirmed that the caller is gone, and not before. Nothing is left over for the next."""
    waited = []

    def confirm(other):
        waited.append(other.run.attempts)  # the run has the reply, and is still in its first attempt
        other.say(GONE, 1)

    other = seen_late(monkeypatch, confirm)
    assert other.run.attempt(b"1", 1.0).content == b"in time"
    assert waited == [1] and other.got == [(ASK, 1), (GIVE_UP, 1)] and other.run.arrived.empty()
    other.script = lambda other, m: other.say(REPLY, m.attempt, b"the next one") if m.kind == ASK else None
    assert other.run.attempt(b"2", ENOUGH).content == b"the next one"


@pytest.mark.parametrize("then, why", [
    (lambda other: other.say(NOT_GONE, 1), "cannot show that its caller is gone"),
    (lambda other: other.say(GONE, 2), "no confirmation"), (lambda other: None, "no confirmation")])
def test_a_reply_that_is_seen_after_the_timeout_does_not_count_without_the_confirmation(monkeypatch, then, why):
    monkeypatch.setattr(pipes, "CONFIRMATION", 3)
    other = seen_late(monkeypatch, then)
    cannot(other.run, why, 1.0)
    assert other.got[-1] == (GIVE_UP, 1)


NOW, LIMIT = 1000.0, 999.0  # the made up times at which the timeout is declared, and at which it was reached
LAST = NOW + 10  # and until which the confirmation has to be there
AFTER = 1e-9
IN_TIME, NEXT = Message(REPLY, 7, 0, b"in time"), Message(GONE, 7)


def given_up(monkeypatch, *arrived):
    """What the run makes of these messages, each with its stamp, after a timeout in its attempt 7. The clock stands
    still, so only the stamps decide. Also the times until which it waited for each of them."""
    run, waited, arrived = Other().run, [], list(arrived)
    run.attempts = 7

    def next_(until):
        waited.append(until)
        return arrived.pop(0) if arrived else None

    monkeypatch.setattr(pipes, "clock", lambda: NOW)
    monkeypatch.setattr(run, "next", next_)
    try:
        return run.give_up(LIMIT), waited
    except CannotGoOn as error:
        return str(error), waited


def test_the_confirmation_counts_until_its_last_moment_and_a_reply_until_the_limit(monkeypatch):
    assert pipes.CONFIRMATION == 10
    assert given_up(monkeypatch, (LIMIT, IN_TIME), (LAST, NEXT)) == (IN_TIME, [LAST] * 2)
    assert given_up(monkeypatch, (LIMIT + AFTER, IN_TIME), (LAST, NEXT)) == (None, [LAST] * 2)
    assert given_up(monkeypatch, (LAST, NEXT)) == (None, [LAST])


def test_a_confirmation_a_moment_late_stops_the_run_although_the_reply_was_in_time(monkeypatch):
    for held in ([], [(LIMIT, IN_TIME)]):
        said, waited = given_up(monkeypatch, *held, (LAST + AFTER, NEXT))
        assert "no confirmation within 10 seconds" in said and set(waited) == {LAST}


def test_finding_the_reply_does_not_start_the_clock_again(monkeypatch):
    """The time until which the run waits is the same before and after it, whatever else comes."""
    ticks = iter(range(1000, 2000))
    messages = [(LIMIT, IN_TIME), (NOW, Message(GONE, 6)), (NOW, Message(REPLY, 6)), (NOW, Message(NOT_GONE, 6))]
    run, waited = Other().run, []
    run.attempts = 7
    monkeypatch.setattr(pipes, "clock", lambda: float(next(ticks)))
    monkeypatch.setattr(run, "next", lambda until: waited.append(until) or (messages.pop(0) if messages else None))
    with pytest.raises(CannotGoOn, match="no confirmation"):
        run.give_up(LIMIT)
    assert waited == [LAST] * 5


@pytest.mark.parametrize("held", [[], [(LIMIT, IN_TIME)], [(LIMIT + AFTER, IN_TIME)]])
def test_only_the_confirmation_of_the_same_attempt_ends_the_wait(monkeypatch, held):
    said, _ = given_up(monkeypatch, *held, (NOW, Message(GONE, 6)))
    assert "no confirmation" in said
    said, _ = given_up(monkeypatch, *held, (NOW, Message(NOT_GONE, 7)), (NOW, NEXT))
    assert "cannot show that its caller is gone" in said
    said, _ = given_up(monkeypatch, *held, (NOW, None), (NOW, NEXT))
    assert "went before it confirmed" in said
    found, _ = given_up(monkeypatch, *held, (NOW, Message(NOT_GONE, 6)), (NOW, NEXT))
    assert found == (IN_TIME if held == [(LIMIT, IN_TIME)] else None)


def test_that_a_caller_could_not_be_started_is_held_in_the_same_way(monkeypatch):
    message = Message(pipes.NO_START, 7, 0, b"OSError")
    assert given_up(monkeypatch, (LIMIT, message), (NOW, NEXT))[0] == message
    assert "no confirmation" in given_up(monkeypatch, (LIMIT, message))[0]


def test_a_reply_a_moment_after_the_limit_does_not_count():
    def script(other, message):
        if message.kind == GIVE_UP:
            other.say(REPLY, message.attempt, b"too late")
            other.say(GONE, message.attempt)

    other = Other(script)
    assert other.run.attempt(b"1", SHORT) is None and other.got == [(ASK, 1), (GIVE_UP, 1)]


def test_the_stamp_is_compared_with_the_limit_to_the_last_digit():
    own = Other().run
    own.attempts = 3
    assert own.answers(Message(REPLY, 3), 10.0, 10.0) and not own.answers(Message(REPLY, 3), 10.000001, 10.0)
    assert not own.answers(Message(REPLY, 2), 1.0, 10.0) and not own.answers(Message(GONE, 3), 1.0, 10.0)


def test_part_of_a_reply_is_no_reply():
    whole = pipes.HEAD.pack(REPLY, 1, 0, 8) + b"complete"

    def script(other, message):
        if message.kind == ASK:
            other.replies.write(whole[:-1])
        else:
            other.replies.write(whole[-1:])  # its last byte comes after the limit
            other.say(GONE, 1)

    assert Other(script).run.attempt(b"1", SHORT) is None


def test_a_reply_is_only_used_for_its_own_attempt():
    def script(other, message):
        if message == Message(ASK, 2, 0, b"2"):
            other.say(REPLY, 1, b"the first answer")
            other.say(REPLY, 3, b"an answer to nothing")
            other.say(REPLY, 2, b"the second answer")
        confirms(other, message)

    other = Other(script)
    assert other.run.attempt(b"1", SHORT) is None
    assert other.run.attempt(b"2", ENOUGH).content == b"the second answer"
    assert other.got == [(ASK, 1), (GIVE_UP, 1), (ASK, 2)]


def test_every_attempt_has_the_whole_limit(monkeypatch):
    ends, other = [], Other(confirms)
    next_ = other.run.next
    monkeypatch.setattr(other.run, "next", lambda end: ends.append(end - pipes.clock()) or next_(end))
    for _ in range(2):
        assert other.run.attempt(b"x", 1.0) is None
    first = [left for left in ends if left <= 1.0]
    assert len(first) == 2 and min(first) > 0.9


# When no other attempt may follow

def cannot(run, match, limit=SHORT):
    with pytest.raises(CannotGoOn, match=match):
        run.attempt(b"x" * 100_000, limit)
    attempts = run.attempts
    with pytest.raises(CannotGoOn, match=match):  # and it stays that way
        run.attempt(b"x", ENOUGH)
    assert run.attempts == attempts


def test_a_request_of_which_not_one_byte_gets_through_is_bounded(monkeypatch):
    other, tried = Other(reads=False), threading.Event()

    def stuck(pipe, message):
        tried.set()
        time.sleep(3600)

    monkeypatch.setattr(pipes, "write", stuck)
    began = time.perf_counter()
    cannot(other.run, "attempt 1: the request could not be written within the limit")
    assert tried.is_set() and SHORT <= time.perf_counter() - began < 5


def test_a_real_pipe_that_nobody_reads_is_bounded_and_does_not_keep_the_process(tmp_path):
    """The request is larger than what the pipe holds, so the write stalls in the system. The process still ends."""
    program = ("import os, sys\nsys.path.insert(0, sys.argv[1])\nimport lane4_pipes as p\n"
               "a, b = os.pipe()\nc, d = os.pipe()\n"
               "own = p.Launcher(open(a, 'rb', buffering=0), open(d, 'wb', buffering=0))\n"
               "try:\n    own.attempt(b'x' * 1_000_000, 0.5)\nexcept p.CannotGoOn as e:\n    print(e)\nown.close()\n")
    done = subprocess.run([sys.executable, "-c", program, str(ROOT / "annex96")], capture_output=True, text=True,
                          timeout=ENOUGH)
    assert done.returncode == 0 and "could not be written within the limit" in done.stdout, done.stderr


def test_a_write_that_ends_after_the_limit_was_not_in_time(monkeypatch):
    other, write = Other(confirms), pipes.write
    monkeypatch.setattr(pipes, "write", lambda pipe, m: time.sleep(SHORT + 0.2 if m.kind == ASK else 0) or write(pipe, m))
    cannot(other.run, "could not be written within the limit")


def test_a_confirmation_that_does_not_come_stops_the_run_after_its_own_time(monkeypatch):
    monkeypatch.setattr(pipes, "CONFIRMATION", SOON)
    other, began = Other(), time.perf_counter()
    cannot(other.run, "no confirmation within 0.5 seconds")
    assert SHORT + SOON <= time.perf_counter() - began < SHORT + SOON + 3
    assert other.got == [(ASK, 1), (GIVE_UP, 1)]


def test_the_time_for_the_confirmation_includes_a_cancellation_that_cannot_be_written(monkeypatch):
    monkeypatch.setattr(pipes, "CONFIRMATION", SOON)
    write, began = pipes.write, time.perf_counter()
    monkeypatch.setattr(pipes, "write", lambda pipe, m: time.sleep(3600) if m.kind == GIVE_UP else write(pipe, m))
    other = Other()
    cannot(other.run, "no confirmation within 0.5 seconds")
    assert SHORT + SOON <= time.perf_counter() - began < SHORT + SOON + 3 and other.got == [(ASK, 1)]


def test_a_confirmation_for_an_earlier_attempt_is_none_for_this_one(monkeypatch):
    monkeypatch.setattr(pipes, "CONFIRMATION", SOON)

    def script(other, message):
        if message.kind == GIVE_UP:
            other.say(GONE, 1)  # for the first attempt, every time

    other = Other(script)
    assert other.run.attempt(b"1", SHORT) is None
    cannot(other.run, "attempt 2: no confirmation")


def test_a_late_reply_is_no_confirmation(monkeypatch):
    monkeypatch.setattr(pipes, "CONFIRMATION", SOON)
    other = Other(lambda other, m: other.say(REPLY, m.attempt, b"late") if m.kind == GIVE_UP else None)
    cannot(other.run, "no confirmation")


def test_a_confirmation_after_its_time_does_not_count(monkeypatch):
    monkeypatch.setattr(pipes, "CONFIRMATION", SOON)
    other = Other()
    next_, seen = other.run.next, []

    def look_late(end):  # the run is held up past both limits, and the confirmation came in between them and now
        found = next_(end)
        if found is None and seen:
            other.say(GONE, 1)
            time.sleep(0.2)
            return other.run.arrived.get(timeout=ENOUGH) if len(seen) == 1 and not seen.append(1) else None
        seen or seen.append(0)
        return found

    monkeypatch.setattr(other.run, "next", look_late)
    cannot(other.run, "no confirmation")


def test_a_caller_that_cannot_be_shown_to_be_gone_stops_the_run_at_once():
    other, began = Other(lambda other, m: other.say(NOT_GONE, m.attempt) if m.kind == GIVE_UP else None), time.perf_counter()
    cannot(other.run, "cannot show that its caller is gone")
    assert time.perf_counter() - began < 5


def test_a_launcher_that_goes_before_it_confirms_stops_the_run_for_good():
    other = Other(lambda other, m: other.replies.close() if m.kind == GIVE_UP else None)
    cannot(other.run, "went before it confirmed")


# The launcher's side

def test_the_launcher_confirms_only_once_the_system_says_that_the_process_has_ended(monkeypatch):
    order, own = [], launcher(command=lambda attempt: SLEEP)
    write = pipes.write

    def watched(pipe, message):
        if message.kind == GONE:
            order.append(process.poll())
        write(pipe, message)

    monkeypatch.setattr(pipes, "write", watched)
    began = threading.Thread(target=lambda: order.append(own.attempt(b"x", 1.5)))
    began.start()
    while own.callers.process is None:
        time.sleep(0.01)
    process = own.callers.process
    began.join(ENOUGH)
    assert order[0] is not None and order[1] is None and own.callers.process is None


@pytest.mark.parametrize("how", ["it cannot be ended", "it does not end"])
def test_the_launcher_says_so_when_it_cannot_show_that_a_caller_is_gone_and_starts_no_other(monkeypatch, how):
    own = launcher(command=lambda attempt: SLEEP)
    kill, wait, stubborn = subprocess.Popen.kill, subprocess.Popen.wait, [True]

    def refuses(process):
        if stubborn and how == "it cannot be ended":
            raise PermissionError
        return None if stubborn else kill(process)

    def never(process, timeout=None):
        if stubborn and how == "it does not end" and timeout == pipes.CONFIRMATION:
            raise subprocess.TimeoutExpired("x", timeout)
        return wait(process, timeout)

    monkeypatch.setattr(subprocess.Popen, "kill", refuses)
    monkeypatch.setattr(subprocess.Popen, "wait", never)
    cannot(own, "cannot show that its caller is gone", 1.0)
    assert own.callers.process is not None and own.callers.attempt == 1
    with pytest.raises(ValueError, match="out of turn"):
        own.callers.start(2, b"")
    stubborn.clear()
    own.callers.close()
    assert own.callers.process is None


def test_giving_up_another_attempt_than_the_one_at_hand_is_no_request(capfd):
    own = launcher(command=lambda attempt: SLEEP)
    own.send(Message(GIVE_UP, 1))
    own.listener.join(ENOUGH)
    assert own.gone and "not at hand" in capfd.readouterr().err


def test_a_caller_that_ended_by_itself_is_confirmed_too():
    callers = launching.Callers(None, {}, None)
    assert callers.end() is True


# What the run makes of it

def with_other(folder, script, **changes):
    own = advisor(folder, limit=SHORT, **changes)
    OPEN.pop().close()
    own.launcher = Other(script).run
    own.begin(folder / "a.jsonl")
    return own


@pytest.mark.parametrize("retry", [False, True])
def test_a_stop_is_logged_and_charged_like_a_timeout_and_no_decision_follows(tmp_path, retry):
    """On the retry of a development run's first call the exception about the model would be due. The stop is first."""
    own = with_other(tmp_path, lambda other, m: other.say(
        GONE if retry and m.attempt == 1 else NOT_GONE, m.attempt) if m.kind == GIVE_UP else None)
    with pytest.raises(CannotGoOn) as error:
        own.decide(1, 0, BLOCK)
    own.interrupted(error.value)
    own.purse.close()
    log = [json.loads(x) for x in (tmp_path / "a.advisor.jsonl").read_text().splitlines()[1:]]
    assert [r["record"] for r in log] == ["call", "retry"][:1 + retry]
    assert log[-1]["problem"] == adv.TIMED_OUT and "cannot show" in log[-1]["why"]
    assert [r["charged_dollars"] for r in log] == [0.01] * len(log)
    again = purse(tmp_path)
    assert again.states == {"a": sp.STARTED} and again.runs["a"]["cut"]["cause"] == sp.TIME
    assert again.runs["a"]["cut"]["attempts"] == [1, 2][:1 + retry]
    assert set(again.runs["a"]["cut"]["evidence"]) == {"a.jsonl", "a.advisor.jsonl"}


def test_a_confirmed_timeout_is_followed_by_the_retry(tmp_path):
    def script(other, message):
        if message == Message(ASK, 2, 0, message.content):
            other.say(REPLY, 2, json.dumps({"reply": '{"branch": 6, "reason": "x"}', "usage": None}).encode())
        confirms(other, message)

    own = with_other(tmp_path, script)
    assert own.decide(1, 0, BLOCK) == 6 and own.counts["timeouts"] == 1
