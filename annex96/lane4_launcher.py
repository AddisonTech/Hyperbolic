"""Lane 4's launcher: the one command a lane 4 run is started with (PREREG.md, "Lane 4, design", How the model is called).

    python annex96/lane4_launcher.py prove                       the registered proof, with the stand in
    python annex96/lane4_launcher.py two_days                    the check on the first two days, with the stand in
    python annex96/lane4_launcher.py paid development 1 1        a paid run: kind, run number, prompt number

It starts the run, tools/run_lane4.py with the same words, and stays until the run ends. For every attempt the run asks
for it starts one caller, hands it the bytes the run sent and hands the run the bytes the caller wrote. It looks into
neither, starts nothing twice and opens no network connection.

**The key.** This is the only process that takes HYPERBOLIC_ANTHROPIC_KEY from the environment it was started in.

  1. take_the_key() moves it out of this process's environment into one variable. That comes before anything is started
  2. the run gets this process's environment, which no longer has it
  3. each real caller gets an environment of its own, made in callers_environment(): the key and what Python needs to
     start. Nothing else ever gets the key: no command line, no file, no pipe and no message
  4. for a stand in the key is thrown away unread

**Who ends with whom.** A caller has ended before its answer is handed on. It is ended when the run gives its attempt
up, when the run ends and when the launcher ends. When an attempt is given up the run is told that its caller is gone,
once the system says that the process has ended, or that this cannot be shown. Then no other caller is started. One
thread at a time ends a caller, from start to finish, and any other that comes to end one waits for it, so the launcher
does not return while a caller is still being ended. On Windows the launcher puts itself, and with that everything it
starts, into a job that the system ends with it. So nothing it started outlives it, even if it is killed. Other systems
have no such job here, so a paid run is refused on them. The run also stops by itself once its pipe is closed.

This file imports nothing of the simulator or the harness.
"""

from __future__ import annotations

import datetime
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable, Mapping, Sequence

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import lane4_pipes as pipes  # noqa: E402

KEY = "HYPERBOLIC_ANTHROPIC_KEY"
FIRST_PAID_DAY = datetime.date(2027, 1, 1)
NEEDED_BY_THE_SYSTEM = ("SYSTEMROOT",)  # without it Python does not start on Windows
RUN = HERE / "tools" / "run_lane4.py"
CALLER, STAND_IN = HERE / "lane4_caller.py", HERE / "lane4_stand_in.py"
PAID, WITH_A_STAND_IN = "paid", ("prove", "two_days")
TIME_TO_CLOSE = 30  # seconds a run gets to close its files after Ctrl+C


def today() -> datetime.date:
    """The earlier of the date here and in UTC."""
    return min(datetime.date.today(), datetime.datetime.now(datetime.timezone.utc).date())


# The key and the environments

def names_of_the_key() -> list[str]:
    return [name for name in list(os.environ) if name.upper() == KEY]


def drop_the_key() -> None:
    """Take the key out of this process's environment without reading it."""
    for name in names_of_the_key():
        del os.environ[name]


def take_the_key() -> str:
    """Move the key out of this process's environment. An error names the variable and never says what is in it."""
    key = os.environ.get(KEY, "")
    drop_the_key()
    if not key:
        raise SystemExit(f"{KEY} is missing. A paid run needs it in the launcher's environment")
    if not all("!" <= c <= "~" for c in key):
        raise SystemExit(f"{KEY} has a space, a line break or another character that no key has")
    return key


def callers_environment(key: str | None = None) -> dict[str, str]:
    """Everything a caller is started with. A stand in gets no key."""
    needed = {name: os.environ[name] for name in NEEDED_BY_THE_SYSTEM if name in list(os.environ)}
    return needed if key is None else {**needed, KEY: key}


# The callers' commands

def real_caller(attempt: int) -> list[str]:
    """-I keeps Python from using PYTHON variables, the user's own packages and the caller's folder. -B keeps it from
    writing files. The stand in's third flag, -S, would hide the installed packages, and with them the HTTP package."""
    return [sys.executable, "-I", "-B", str(CALLER)]


def stand_in(answers: Sequence = (1,), usage: tuple[int, int] | None = (1000, 100)) -> Callable[[int], list[str]]:
    """The stand in's command for each attempt. The last of the answers is repeated from then on."""
    counts = ("none", "none") if usage is None else map(str, usage)
    start = [sys.executable, "-I", "-S", "-B", str(STAND_IN)]
    end = list(counts)
    return lambda attempt: [*start, str(answers[min(attempt, len(answers)) - 1]), *end]


# The callers

class Callers:
    """One caller for each attempt, and never two at a time. A thread that ends one holds `ending` from start to finish
    and takes `lock` inside it, never the other way round."""

    def __init__(self, command: Callable[[int], Sequence[str]], environment: Mapping[str, str], replies):
        self.command, self.environment, self.replies = command, dict(environment), replies
        self.lock, self.ending = threading.Lock(), threading.Lock()
        self.attempt, self.process, self.closed = 0, None, False

    def start(self, attempt: int, sent: bytes) -> None:
        with self.lock:
            if self.closed:
                return
            if attempt != self.attempt + 1 or self.process is not None:
                raise ValueError("the run asked for an attempt out of turn")
            self.attempt = attempt
            try:
                process = self.process = subprocess.Popen(
                    self.command(attempt), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    env=self.environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError as error:
                pipes.write(self.replies, pipes.Message(pipes.NO_START, attempt, 0, type(error).__name__.encode()))
                return
        threading.Thread(target=self.wait, args=(attempt, process, sent), daemon=True).start()

    def wait(self, attempt: int, process, sent: bytes) -> None:
        """Hand the caller its bytes, wait until it has ended, and hand on what it wrote, unless it was given up."""
        written, _ = process.communicate(sent)
        with self.lock:
            if self.process is not process:
                return
            self.process = None
            try:
                pipes.write(self.replies, pipes.Message(pipes.REPLY, attempt, process.returncode, written))
            except (OSError, ValueError):
                pass  # the run is gone, and the launcher is about to see it

    def end(self) -> bool:
        """End the caller at work, if there is one. True once the system says that it has ended. One that cannot be
        shown to have ended keeps its place, so that no other is started. If another thread is ending one, this waits
        until it has finished, and then goes by what is true by then."""
        with self.ending:
            with self.lock:
                process, self.process = self.process, None
            if process is None:
                return True
            try:
                process.kill()
                process.wait(pipes.CONFIRMATION)
                return True
            except (OSError, subprocess.TimeoutExpired):
                with self.lock:
                    self.process = process
                return False

    def give_up(self, attempt: int) -> None:
        """End the caller of the attempt at hand, and tell the run whether it is gone. If it has ended by itself in
        the meantime its answer is on its way already, and it is gone too."""
        if attempt != self.attempt:
            raise ValueError("the run gave up an attempt that is not at hand")
        kind = pipes.GONE if self.end() else pipes.NOT_GONE
        with self.lock:
            pipes.write(self.replies, pipes.Message(kind, attempt))

    def close(self) -> None:
        """End the caller at work and never start another."""
        with self.lock:
            self.closed = True
        self.end()


def serve(requests, callers: Callers) -> None:
    """Do what the run asks for until it closes its pipe. If it asks for anything else it gets no more answers."""
    try:
        while True:
            message = pipes.read(requests)
            if message is None:
                break
            if message.kind == pipes.ASK:
                callers.start(message.attempt, message.content)
            elif message.kind == pipes.GIVE_UP:
                callers.give_up(message.attempt)
            else:
                raise ValueError("the run sent something that is no request")
    except (OSError, ValueError) as error:
        print(f"the launcher stops: {error}", file=sys.stderr)
    finally:
        callers.close()
        callers.replies.close()


# The run

def end_everything_with_this_process() -> None:
    """Windows: put this process into a new job that ends all its processes when its last handle is closed. Only this
    process has a handle, so that is when this process ends, however it ends. What it starts is in the job from its
    first moment on."""
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64), ("flags", wintypes.DWORD),
                    ("smallest", ctypes.c_size_t), ("largest", ctypes.c_size_t), ("processes", wintypes.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD)]

    class Extended(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", ctypes.c_uint64 * 6), ("process_memory", ctypes.c_size_t),
                    ("job_memory", ctypes.c_size_t), ("process_peak", ctypes.c_size_t), ("job_peak", ctypes.c_size_t)]

    KILL_ON_JOB_CLOSE, EXTENDED_LIMITS = 0x2000, 9
    system = ctypes.WinDLL("kernel32", use_last_error=True)
    system.CreateJobObjectW.restype = system.GetCurrentProcess.restype = wintypes.HANDLE
    system.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    system.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    system.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    limits = Extended()
    limits.basic.flags = KILL_ON_JOB_CLOSE
    job = system.CreateJobObjectW(None, None)  # the handle is not inherited, and stays open on purpose
    if not (job and system.SetInformationJobObject(job, EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits))
            and system.AssignProcessToJobObject(job, system.GetCurrentProcess())):
        raise SystemExit(f"no job for the launcher, Windows error {ctypes.get_last_error()}")


def start_the_run(command: Sequence[str], replies: int, requests: int):
    """Start the run with its two pipe ends and this process's own output. The two are the only extra things it is
    handed, and their numbers are the last two words of its command line."""
    if os.name == "nt":
        import msvcrt

        numbers = [msvcrt.get_osfhandle(end) for end in (replies, requests)]
        for number in numbers:
            os.set_handle_inheritable(number, True)
        how = {"startupinfo": subprocess.STARTUPINFO(lpAttributeList={"handle_list": numbers})}
    else:
        numbers = [replies, requests]
        how = {"pass_fds": numbers}
    return subprocess.Popen([*command, "--pipes", *map(str, numbers)], stdin=subprocess.DEVNULL, env=dict(os.environ),
                            **how)


def launch(command: Sequence[str], caller: Callable[[int], Sequence[str]], environment: Mapping[str, str]) -> int:
    """Start the run, serve it until it ends, and return its exit code."""
    if names_of_the_key():
        raise SystemExit(f"{KEY} is still in the launcher's environment")
    if os.name == "nt":
        end_everything_with_this_process()
    replies_out, replies_in = os.pipe()
    requests_out, requests_in = os.pipe()
    run = start_the_run(command, replies_out, requests_in)
    os.close(replies_out)
    os.close(requests_in)
    callers = Callers(caller, environment, open(replies_in, "wb", buffering=0))
    threading.Thread(target=serve, args=(open(requests_out, "rb", buffering=0), callers), daemon=True).start()
    try:
        return run.wait()
    except KeyboardInterrupt:  # the run got it too
        callers.close()
        try:
            return run.wait(TIME_TO_CLOSE)
        except subprocess.TimeoutExpired:
            return 1
    finally:
        callers.close()
        if run.poll() is None:
            run.kill()
            run.wait()


def ends_callers_when_killed() -> bool:
    return os.name == "nt"


def main(arguments: Sequence[str]) -> int:
    command = [sys.executable, str(RUN), *arguments]
    if arguments and arguments[0] in WITH_A_STAND_IN:
        drop_the_key()
        return launch(command, stand_in(), callers_environment())
    if not arguments or arguments[0] != PAID:
        raise SystemExit(f"what to start: {PAID}, {' or '.join(WITH_A_STAND_IN)}")
    if today() < FIRST_PAID_DAY:
        raise SystemExit(f"no paid call is made before {FIRST_PAID_DAY}")
    if not ends_callers_when_killed():
        raise SystemExit("a paid run is only made on Windows, where a caller cannot outlive the launcher")
    key = take_the_key()
    return launch(command, real_caller, callers_environment(key))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
