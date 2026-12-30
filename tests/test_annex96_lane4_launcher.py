"""Lane 4's launcher: who gets the key, what goes through it, one caller for each attempt, and who ends with whom. The
processes these tests start are the launcher, a run, the stand in and made up callers without network code."""

import ast
import datetime
import hashlib
import json
import os
import signal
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
from annex96_lane4_fakes import launcher, patch_the_harness  # noqa: E402
from annex96_lane4_made_up_caller import ANOTHER_KEY, MADE_UP_KEY, MARKER  # noqa: E402

KEY = "HYPERBOLIC_ANTHROPIC_KEY"
START = ROOT / "tests" / "annex96_lane4_made_up_launcher.py"
PAID, PROVE = ("paid", "development", "1", "1"), ("prove",)
ENOUGH = 90  # seconds for a process to start or to be gone, on a busy machine
on_windows = pytest.mark.skipif(os.name != "nt", reason="a paid run, and the job that ends all processes, need Windows")


@pytest.fixture(autouse=True)
def no_simulator(monkeypatch):
    patch_the_harness(monkeypatch)


def alive(pid):
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True
    import ctypes

    system = ctypes.WinDLL("kernel32")
    system.OpenProcess.restype = ctypes.c_void_p
    handle = system.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return system.WaitForSingleObject(ctypes.c_void_p(handle), 0) == 0x102  # it has not ended
    finally:
        system.CloseHandle(ctypes.c_void_p(handle))


def until(true, what):
    end = time.monotonic() + ENOUGH
    while not true():
        assert time.monotonic() < end, f"waited in vain until {what}"
        time.sleep(0.05)


def gone(*pids):
    until(lambda: not any(map(alive, pids)), "every process is gone")


def start(folder, what, command=PROVE, **settings):
    """The launcher as a process, with this process's environment, as a person would start it."""
    environment = {**os.environ, "MADE_UP_FOLDER": str(folder), "MADE_UP_RUN": what,
                   **{f"MADE_UP_{name.upper()}": value for name, value in settings.items()}}
    return subprocess.Popen([sys.executable, str(START), *command], env=environment, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def written(folder, name):
    return json.loads((folder / f"{name}.json").read_text())


def everything(folder, *outputs):
    """All that was written anywhere: every file, every name of one, and what the processes put out."""
    files = [p for p in Path(folder).rglob("*") if p.is_file()]
    return b"\n".join([*outputs, *(p.read_bytes() for p in files), *(str(p).encode() for p in files)])


# The key

@on_windows
def test_the_key_gets_to_the_callers_and_to_nothing_else_in_a_whole_paid_run(tmp_path, monkeypatch):
    """The launcher's main() for a paid run and the paid command's own code, on three made up days, with made up callers
    that write down whether they have the made up key and print a marker to their error output."""
    monkeypatch.setenv(KEY, MADE_UP_KEY)
    process = start(tmp_path, "paid_month", PAID, answers="7,two_lines,9")
    out, error = process.communicate(timeout=300)
    assert process.returncode == 0, error.decode()
    assert b"a line of the run's own output" in out
    run, found = written(tmp_path, "run"), written(tmp_path, "found")
    assert KEY not in {name.upper() for name in run["environment"]}
    callers = [written(tmp_path, f"caller_{n}") for n in (1, 2, 3, 4)]
    assert not (tmp_path / "caller_5.json").exists()
    for caller in callers:
        assert caller["key"] == "the made up one"
        assert set(caller["environment"]) == {"SYSTEMROOT", KEY} and caller["flags"] == [1, 1]
    assert found["checks"]["calls"] == 3 and found["checks"]["retries"] == 1
    assert found["checks"]["attempts_at_the_output_limit"] == 4 and found["checks"]["costs_are_simulated"] is False
    names = {p.name for p in (tmp_path / "paid").iterdir()}
    assert {"ledger.jsonl"} < names and any(n.endswith(".advisor.jsonl") for n in names)
    ledger = [json.loads(x) for x in (tmp_path / "paid" / "ledger.jsonl").read_text().splitlines()]
    assert ledger[0]["stand_in"] is False and ledger[-1]["event"] == "run_complete"
    text = everything(tmp_path, out, error)  # the command lines of the run and of every caller are in it
    assert MADE_UP_KEY.encode() not in text and MARKER.encode() not in text
    gone(run["pid"], *(c["pid"] for c in callers))


@pytest.mark.parametrize("key, code", [(None, 0), (MADE_UP_KEY, 0), ("another-value-9876543210", ANOTHER_KEY),
                                       (MADE_UP_KEY + "x", ANOTHER_KEY), ("", ANOTHER_KEY)])
def test_the_made_up_caller_takes_no_key_or_the_made_up_one_and_writes_a_marker(tmp_path, key, code):
    script = ROOT / "tests" / "annex96_lane4_made_up_caller.py"
    done = subprocess.run([sys.executable, "-I", "-B", str(script), str(tmp_path), "1", "5"], input=b"x",
                          env=launching.callers_environment(key), capture_output=True, timeout=ENOUGH)
    assert done.returncode == code
    if key and code:
        assert key.encode() not in everything(tmp_path, done.stdout, done.stderr)
    if code:
        assert (done.stdout, done.stderr, list(tmp_path.iterdir())) == (b"", b"", [])
    else:
        assert done.stderr.split() == [MARKER.encode()] and MARKER.encode() not in done.stdout


def test_with_a_stand_in_no_key_is_needed_and_none_is_passed_on(tmp_path, monkeypatch):
    monkeypatch.setenv(KEY, MADE_UP_KEY)
    process = start(tmp_path, "month")
    out, error = process.communicate(timeout=300)
    assert process.returncode == 0, error.decode()
    assert KEY not in {name.upper() for name in written(tmp_path, "run")["environment"]}
    assert MADE_UP_KEY.encode() not in everything(tmp_path, out, error)
    found = written(tmp_path, "found")
    assert found["passed"] is True and found["advisor_log"] == []
    # What the stand in says it got, against what the run logged, on every attempt
    log = [json.loads(x) for x in (tmp_path / "proof.advisor.jsonl").read_text().splitlines()[1:]]
    calls = [r for r in log if r["record"] == "call"]
    assert len(calls) == 3 and len({r["input_sha256"] for r in calls}) == 3
    for r in calls:
        assert r["reason"] == f"stand in, prompt {r['prompt_sha256']} input {r['input_sha256']}"
        assert hashlib.sha256(r["input_block"].encode()).hexdigest() == r["input_sha256"]


def stopped(monkeypatch, *arguments):
    """The text a paid run is refused with, by the launcher itself. Nothing is started."""
    monkeypatch.setattr(launching, "launch", lambda *a: pytest.fail("it was started"))
    with pytest.raises(SystemExit) as refused:
        launching.main(arguments or PAID)
    assert refused.value.__context__ is None or MADE_UP_KEY not in repr(refused.value.__context__)
    assert MADE_UP_KEY not in str(refused.value)
    return str(refused.value)


def test_a_paid_run_is_refused_without_a_usable_key_and_only_the_name_is_named(monkeypatch):
    monkeypatch.setattr(launching, "today", lambda: datetime.date(2027, 1, 1))
    monkeypatch.setattr(launching, "ends_callers_when_killed", lambda: True)
    assert stopped(monkeypatch).startswith(f"{KEY} is missing")
    for value in ("", MADE_UP_KEY + " ", MADE_UP_KEY + "\n", " " + MADE_UP_KEY, MADE_UP_KEY + "\u00e9"):
        monkeypatch.setenv(KEY, value)
        assert stopped(monkeypatch).startswith(KEY) and KEY not in os.environ


def test_a_paid_run_is_refused_before_2027_and_the_key_is_not_even_looked_at(monkeypatch):
    monkeypatch.setenv(KEY, MADE_UP_KEY)
    monkeypatch.setattr(launching, "take_the_key", lambda: pytest.fail("the key was read"))
    monkeypatch.setattr(launching, "today", lambda: datetime.date(2026, 12, 31))
    assert stopped(monkeypatch) == "no paid call is made before 2027-01-01"


def test_a_paid_run_is_refused_where_a_caller_could_outlive_the_launcher(monkeypatch):
    monkeypatch.setattr(launching, "today", lambda: datetime.date(2027, 1, 1))
    monkeypatch.setattr(launching, "ends_callers_when_killed", lambda: False)
    assert "only made on Windows" in stopped(monkeypatch)


def test_the_first_word_alone_decides_which_caller_is_started(monkeypatch):
    seen = []
    monkeypatch.setattr(launching, "launch", lambda command, caller, environment: seen.append(
        (command, caller(1), environment)) or 0)
    monkeypatch.setattr(launching, "today", lambda: datetime.date(2027, 1, 1))
    monkeypatch.setattr(launching, "ends_callers_when_killed", lambda: True)
    for words in (PROVE, ("two_days",), PAID):
        monkeypatch.setenv(KEY, MADE_UP_KEY)
        launching.main(words)
        command, caller, environment = seen[-1]
        assert command == [sys.executable, str(ROOT / "annex96" / "tools" / "run_lane4.py"), *words]
        assert KEY not in os.environ and MADE_UP_KEY not in " ".join([*command, *caller])
        if words == PAID:
            assert caller == [sys.executable, "-I", "-B", str(ROOT / "annex96" / "lane4_caller.py")]
            assert environment.pop(KEY) == MADE_UP_KEY
        else:
            assert caller[1:5] == ["-I", "-S", "-B", str(ROOT / "annex96" / "lane4_stand_in.py")]
        assert set(environment) <= {"SYSTEMROOT"}
    for words in ((), ("replay",), ("clear_trip", "x"), ("Paid",)):
        assert "what to start" in stopped(monkeypatch, *(words or ("",)))


def test_the_launcher_does_not_start_a_run_with_the_key_still_in_its_environment(monkeypatch):
    monkeypatch.setenv(KEY.lower() if os.name != "nt" else KEY, MADE_UP_KEY)
    monkeypatch.setattr(launching, "start_the_run", lambda *a: pytest.fail("it was started"))
    with pytest.raises(SystemExit, match="still in the launcher's environment") as refused:
        launching.launch([], None, {})
    assert MADE_UP_KEY not in str(refused.value)


def test_the_real_callers_flags_leave_the_http_package_in_reach_and_the_stand_ins_do_not(tmp_path):
    """With a made up caller that only looks whether the package can be found. The real caller's file is never started."""
    look = "import importlib.util as u, sys; print(u.find_spec('requests') is not None, 'LOOK' in str(sys.path))"
    for flags, found in ((launching.real_caller(1)[1:-1], "True"), (launching.stand_in()(1)[1:4], "False")):
        out = subprocess.run([sys.executable, *flags, "-c", look], env=launching.callers_environment("made-up"),
                             cwd=tmp_path, capture_output=True, text=True, timeout=ENOUGH)
        assert out.stdout.split() == [found, "False"], out.stderr


def test_the_launcher_uses_the_standard_library_and_nothing_of_the_run():
    text = (ROOT / "annex96" / "lane4_launcher.py").read_text(encoding="utf-8")
    found = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module)
    assert found == {"__future__", "ctypes", "datetime", "lane4_pipes", "msvcrt", "os", "pathlib", "subprocess", "sys",
                     "threading", "typing"}
    assert text.count("subprocess.Popen(") == 2  # the run, and a caller


@pytest.mark.parametrize("words, given", [
    (PROVE, ["proof_0000000"]), pytest.param(PAID, ["development", 1, 1], marks=on_windows)])
def test_the_tools_own_command_finds_the_launcher_it_was_started_by(tmp_path, monkeypatch, words, given):
    monkeypatch.setenv(KEY, MADE_UP_KEY)
    process = start(tmp_path, "command", words, answers="4")
    out, error = process.communicate(timeout=ENOUGH)
    assert process.returncode == 0, error.decode()
    found, reply = written(tmp_path, "found")
    assert found == given and "attempt 1" in reply and MADE_UP_KEY.encode() not in everything(tmp_path, out, error)


# One attempt, one caller

def counted(what):
    """A launcher that keeps the number of every attempt it starts a caller for."""
    started = []
    return started, launcher(command=lambda attempt: started.append(attempt) or what)


def test_the_bytes_go_through_unchanged_both_ways():
    every = bytes(range(256)) * 700
    echo = [sys.executable, "-I", "-S", "-B", "-c",
            "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read()[::-1]); sys.exit(7)"]
    came = launcher(command=lambda attempt: echo).attempt(every, ENOUGH)
    assert (came.kind, came.exit_code, came.content) == (pipes.REPLY, 7, every[::-1])


@pytest.mark.parametrize("program", ["import sys; sys.exit(1)", "", "raise ValueError"])
def test_a_caller_that_fails_is_not_started_again(program):
    started, own = counted([sys.executable, "-I", "-S", "-B", "-c", program])
    assert own.attempt(b"x", ENOUGH).content == b"" and started == [1]
    assert own.attempt(b"x", ENOUGH).attempt == 2 and started == [1, 2]


def test_no_attempt_starts_no_caller(tmp_path):
    started, own = counted([])
    own.check()
    own.close()
    assert started == [] and own.callers.attempt == 0


def test_an_attempt_out_of_turn_or_a_message_that_is_no_request_gets_no_answer(capfd):
    for messages in ([pipes.Message(pipes.ASK, 2)], [pipes.Message(pipes.ASK, 0)], [pipes.Message(b"X", 1)],
                     [pipes.Message(pipes.REPLY, 1)]):
        started, own = counted([sys.executable, "-c", ""])
        for message in messages:
            own.send(message)
        own.listener.join(ENOUGH)
        assert own.gone and started == []
        with pytest.raises(pipes.LauncherGone):
            own.attempt(b"x", ENOUGH)
    assert "the launcher stops" in capfd.readouterr().err


def test_a_message_that_breaks_off_is_no_message():
    out, into = os.pipe()
    whole = pipes.HEAD.pack(pipes.REPLY, 1, 0, 10) + b"only"
    os.write(into, whole)
    os.close(into)
    with open(out, "rb", buffering=0) as pipe:
        assert pipes.read(pipe) is None


# Who ends with whom

def test_a_caller_that_is_given_up_is_gone_before_the_next_one_and_its_answer_never_comes(tmp_path):
    process = start(tmp_path, "ask", answers="slow,9,slow,3", limits=f"6,{ENOUGH},6,{ENOUGH}")
    out, error = process.communicate(timeout=300)
    assert process.returncode == 0, error.decode()
    first, second, third, fourth = written(tmp_path, "found")
    assert first is None and third is None
    for came, attempt, branch in ((second, 2, 9), (fourth, 4, 3)):
        assert came[0] == attempt and f"attempt {attempt}" in came[2] and f'\\"branch\\": {branch}' in came[2]
    for n in (1, 2, 3, 4):
        about = written(tmp_path, f"caller_{n}")
        assert about["sent"] == hashlib.sha256(b"request %d" % n).hexdigest()
        gone(about["pid"])
    assert not (tmp_path / "caller_5.json").exists()


def test_giving_up_ends_the_caller_at_once_and_not_only_at_the_end(tmp_path):
    script = [sys.executable, "-I", "-B", str(ROOT / "tests" / "annex96_lane4_made_up_caller.py"), str(tmp_path)]
    own = launcher(command=lambda attempt: [*script, str(attempt), "slow" if attempt == 1 else "5"])
    assert own.attempt(b"x", 6) is None
    first = written(tmp_path, "caller_1")["pid"]
    gone(first)
    assert own.callers.process is None and own.attempt(b"y", ENOUGH).attempt == 2


@pytest.mark.parametrize("how", ["by itself", "from outside"])
def test_when_the_run_ends_unexpectedly_its_caller_and_the_launcher_end(tmp_path, how):
    process = start(tmp_path, "die" if how == "by itself" else "after", answers="slow")
    until((tmp_path / "caller_1.json").exists, "the caller is at work")
    run, caller = written(tmp_path, "run")["pid"], written(tmp_path, "caller_1")["pid"]
    if how == "from outside":
        assert alive(run) and alive(caller)
        os.kill(run, signal.SIGTERM)
    process.communicate(timeout=ENOUGH)
    assert process.returncode == 5 if how == "by itself" else process.returncode != 0
    gone(run, caller)


@on_windows
def test_when_the_launcher_is_killed_the_run_and_the_caller_are_gone(tmp_path):
    process = start(tmp_path, "after", answers="slow")
    until((tmp_path / "caller_1.json").exists, "the caller is at work")
    run, caller = written(tmp_path, "run")["pid"], written(tmp_path, "caller_1")["pid"]
    assert alive(run) and alive(caller)
    process.kill()
    process.communicate(timeout=ENOUGH)
    gone(run, caller)


def test_without_the_job_a_run_still_stops_when_its_pipe_is_closed():
    slow = [sys.executable, "-I", "-S", "-c", "import time; time.sleep(3600)"]
    own = launcher(command=lambda attempt: slow)
    own.callers.replies.close()  # as if the launcher were gone
    with pytest.raises(pipes.LauncherGone):
        own.attempt(b"x", ENOUGH)
    with pytest.raises(pipes.LauncherGone):
        own.check()


def test_the_time_limit_is_the_runs_and_the_launcher_has_none():
    text = (ROOT / "annex96" / "lane4_launcher.py").read_text(encoding="utf-8")
    assert "120" not in text and "communicate(sent)" in text and adv.TIME_LIMIT == 120


# One end at a time. The callers here are no processes, so nothing below depends on the system, and no test goes by how
# long something takes: a thread is known to wait because the lock it asked for was taken

class MadeUpProcess:
    """A caller that is no process. The first call of `held` stays in there until it is let go. The first `failures`
    attempts to end it fail in `fails`."""

    def __init__(self, held=None, failures=0, fails="wait"):
        self.held, self.failures, self.fails, self.calls = held, failures, fails, []
        self.reached, self.let_go, self.ended = (threading.Event() for _ in range(3))

    def called(self, name, error):
        self.calls.append(name)
        if name == self.held and not self.reached.is_set():
            self.reached.set()
            assert self.let_go.wait(ENOUGH)
        if name == self.fails and self.failures:
            self.failures -= 1
            raise error

    def kill(self):
        self.called("kill", PermissionError("made up"))

    def wait(self, timeout=None):
        self.called("wait", subprocess.TimeoutExpired("made up", timeout))
        self.ended.set()

    def communicate(self, sent):
        return b"what a caller that was ended wrote", None


class Watched:
    """A lock that says so when a thread has to wait for it."""

    def __init__(self, waits):
        self.lock, self.waits = threading.Lock(), waits

    def __enter__(self):
        if not self.lock.acquire(blocking=False):
            self.waits.set()
            assert self.lock.acquire(timeout=ENOUGH)

    def __exit__(self, *error):
        self.lock.release()


class Replies:
    """The pipe to the run: the kind of each message, and whether the caller had ended when it was written."""

    def __init__(self, process):
        self.process, self.got = process, []

    def write(self, data):
        self.got.append((pipes.HEAD.unpack(bytes(data[:pipes.HEAD.size]))[0], self.process.ended.is_set()))
        return len(data)


class AtOnce:
    """Callers with a made up process at work, and two threads that end it. The first is held in the process. The
    second has then either come to wait for the first or returned, and `early` says whether it returned."""

    def __init__(self, process, first, second):
        self.process, self.replies, self.returned = process, Replies(process), {}
        self.callers = with_a_caller(process, self.replies)
        came = threading.Event()  # the second thread waits, or it has returned
        self.callers.ending = Watched(came)
        self.threads = [self.thread("first", first, threading.Event()), self.thread("second", second, came)]
        self.threads[0].start()
        assert process.reached.wait(ENOUGH)
        self.threads[1].start()
        try:
            assert came.wait(ENOUGH)
            self.early, self.said_early = "second" in self.returned, list(self.replies.got)
        except BaseException:
            process.let_go.set()
            raise

    def thread(self, name, what, done):
        def go():
            arguments = (1,) if what == "give_up" else ()
            result = getattr(self.callers, what)(*arguments)
            self.returned[name] = (result, self.process.ended.is_set())
            done.set()
        return threading.Thread(target=go, daemon=True)

    def finish(self):
        self.process.let_go.set()
        for thread in self.threads:
            thread.join(ENOUGH)
        assert not any(thread.is_alive() for thread in self.threads)


def with_a_caller(process, replies=None):
    callers = launching.Callers(None, {}, replies)
    callers.attempt, callers.process = 1, process
    return callers


@pytest.mark.parametrize("held", ["kill", "wait"])
@pytest.mark.parametrize("first, second", [("end", "close"), ("close", "close"), ("close", "end"), ("give_up", "close"),
                                           ("close", "give_up")])
def test_nobody_goes_on_while_another_thread_is_still_ending_the_caller(first, second, held):
    process = MadeUpProcess(held)
    both = AtOnce(process, first, second)
    both.finish()
    assert not both.early and both.said_early == []
    assert both.returned["first"][1] and both.returned["second"][1]  # it had ended when each of them returned
    assert process.calls == ["kill", "wait"] and both.callers.process is None
    assert both.replies.got == ([(pipes.GONE, True)] if "give_up" in (first, second) else [])
    assert both.returned["second"][0] is (True if second == "end" else None)


@pytest.mark.parametrize("fails", ["kill", "wait"])
@pytest.mark.parametrize("second, failures", [("end", 1), ("end", 2), ("close", 1), ("give_up", 1), ("give_up", 2)])
def test_after_an_end_that_failed_the_thread_that_waited_tries_again_on_the_same_caller(second, failures, fails):
    process = MadeUpProcess("kill", failures, fails)
    both = AtOnce(process, "end", second)
    both.finish()
    ends = failures == 1  # the second attempt works
    assert not both.early and both.said_early == []
    assert both.returned["first"][0] is False and process.calls.count("kill") == 2
    assert process.ended.is_set() is ends and both.callers.process is (None if ends else process)
    if second == "end":
        assert both.returned["second"] == (ends, ends)
    assert both.replies.got == ([] if second != "give_up" else [(pipes.GONE, True)] if ends else
                                [(pipes.NOT_GONE, False)])


@pytest.mark.parametrize("fails", ["kill", "wait"])
def test_a_caller_that_is_not_shown_to_have_ended_keeps_its_place_and_is_tried_again(fails):
    process = MadeUpProcess(failures=3, fails=fails)
    callers = with_a_caller(process, Replies(process))
    assert callers.end() is False and callers.process is process
    callers.give_up(1)
    assert callers.replies.got == [(pipes.NOT_GONE, False)] and callers.process is process
    callers.close()
    assert callers.process is process and not process.ended.is_set()
    assert callers.end() is True and callers.process is None and process.calls.count("kill") == 4
    assert callers.end() is True and process.calls.count("kill") == 4  # there is none any more


@pytest.mark.parametrize("held", ["kill", "wait"])
def test_a_start_and_a_callers_own_end_are_not_held_up_while_a_caller_is_ended(held):
    """Neither start() nor wait() needs the lock for ending, and it is not held together with theirs for long. So they
    get through while another thread is ending the caller, and no two threads can wait for each other."""
    process = MadeUpProcess(held)
    callers = with_a_caller(process, Replies(process))
    ending = threading.Thread(target=callers.close, daemon=True)
    ending.start()
    assert process.reached.wait(ENOUGH)
    others = [threading.Thread(target=callers.start, args=(2, b""), daemon=True),
              threading.Thread(target=callers.wait, args=(1, process, b""), daemon=True)]
    for thread in others:
        thread.start()
    for thread in others:
        thread.join(ENOUGH)
    through = not any(thread.is_alive() for thread in others)
    process.let_go.set()
    ending.join(ENOUGH)
    assert through and not ending.is_alive()
    assert callers.attempt == 1 and callers.process is None and callers.replies.got == []  # none started, none answered
