"""How a lane 4 run and its launcher talk: two pipes, one each way, and only requests and replies in them.

    run to launcher     ASK       attempt n: the exact bytes for a caller's standard input
                        GIVE_UP   attempt n: the time limit was reached. Its caller is to be ended
    launcher to run     REPLY     attempt n: the caller's exit code and the exact bytes of its standard output
                        NO_START  attempt n: the caller could not be started, and the name of the error
                        GONE      attempt n was given up, and its caller has ended
                        NOT_GONE  attempt n was given up, and it cannot be shown that its caller has ended

A message is a head of fixed size (HEAD: kind, attempt, exit code, length) and then that many bytes. Attempts are
numbered 1, 2, 3 and so on over a run. The number is what keeps an answer with its attempt: the run drops a reply that
is for another attempt than the one it is waiting for.

**The time limit** (PREREG.md, Amendment 2, The time limit). `clock` only goes forward. An attempt's time begins right
before its request is handed to the thread that writes, so a pipe that takes nothing is bounded too. The thread that
reads stamps a message once its last byte is here, before it is queued. The stamp decides whether a reply was in time,
and not the moment somebody looks at it.

**On a timeout** the run has CONFIRMATION seconds from declaring it, the sending of GIVE_UP included, to receive GONE
for that same attempt. Only then may another attempt be made. A reply that was stamped in time and is found only now is
held until then, and finding it gives no more time. If the request cannot be written within the limit, if no GONE comes
or if NOT_GONE does, attempt() raises CannotGoOn, and so does every later one.

This file starts no process and reads no environment. The run's side is Launcher. The other side is lane4_launcher.py.
"""

from __future__ import annotations

import os
import queue
import struct
import threading
import time
from dataclasses import dataclass

HEAD = struct.Struct(">cqqQ")
ASK, GIVE_UP, REPLY, NO_START, GONE, NOT_GONE = b"A", b"G", b"R", b"N", b"E", b"U"
CONFIRMATION = 10  # seconds from declaring a timeout to the confirmation that the caller is gone
A_MOMENT = 0.1  # seconds: how long the run waits before it looks whether Ctrl+C was pressed
clock = time.perf_counter  # it only goes forward. time.monotonic does too, but on Windows in steps of 16 milliseconds


class LauncherGone(RuntimeError):
    """The other end of the pipes is closed. A run does not go on without its launcher."""


class CannotGoOn(RuntimeError):
    """A request could not be written in time, or a caller is not shown to be gone. No further attempt is made."""


@dataclass(frozen=True)
class Message:
    kind: bytes
    attempt: int
    exit_code: int = 0
    content: bytes = b""


def write(pipe, message: Message) -> None:
    data = memoryview(HEAD.pack(message.kind, message.attempt, message.exit_code, len(message.content))
                      + message.content)
    while data:
        data = data[pipe.write(data):]


def exactly(pipe, count: int) -> bytes:
    """That many bytes, or fewer if the pipe ends first."""
    parts = []
    while count:
        part = pipe.read(count)
        if not part:
            break
        parts.append(part)
        count -= len(part)
    return b"".join(parts)


def read(pipe) -> Message | None:
    """The next message, or None when the other end is closed. A message that breaks off counts as closed too."""
    head = exactly(pipe, HEAD.size)
    if len(head) < HEAD.size:
        return None
    kind, attempt, exit_code, length = HEAD.unpack(head)
    content = exactly(pipe, length)
    return Message(kind, attempt, exit_code, content) if len(content) == length else None


def inherited(number: int, writing: bool):
    """A pipe end that was handed to this process when it was started, by the number it was given on the command line.
    It is not handed on to any process started from here."""
    if os.name == "nt":
        import msvcrt

        os.set_handle_inheritable(number, False)
        number = msvcrt.open_osfhandle(number, os.O_WRONLY if writing else os.O_RDONLY)
    else:
        os.set_inheritable(number, False)
    return open(number, "wb" if writing else "rb", buffering=0)


class Launcher:
    """The launcher as the run sees it. One thread writes and one reads, so neither can hold up the run's own clock."""

    def __init__(self, replies, requests):
        self.replies, self.requests = replies, requests  # unbuffered: a buffer's lock could stop the run from ending
        self.attempts, self.gone, self.why_not = 0, False, None
        self.arrived, self.to_send = queue.Queue(), queue.Queue()
        self.listener = threading.Thread(target=self.listen, daemon=True)
        self.writer = threading.Thread(target=self.write, daemon=True)
        self.listener.start()
        self.writer.start()

    # The two threads

    def listen(self) -> None:
        try:
            while True:
                message = read(self.replies)
                came = clock()  # its last byte is here
                if message is None:
                    break
                self.arrived.put((came, message))
        except (OSError, ValueError):
            pass
        self.gone = True
        self.arrived.put((clock(), None))

    def write(self) -> None:
        while True:
            message, written = self.to_send.get()
            if message is None:
                break
            try:
                write(self.requests, message)
            except (OSError, ValueError):
                self.gone = True
                self.arrived.put((clock(), None))
                break
            written.at = clock()
            written.set()

    # What the run does

    def check(self) -> None:
        if self.gone:
            raise LauncherGone("the launcher is gone, so the run stops")

    def send(self, message: Message) -> threading.Event:
        """Hand a message to the thread that writes. The event is set once all of it is in the pipe, `at` this time."""
        written = threading.Event()
        self.to_send.put((message, written))
        return written

    def stop(self, why: str) -> None:
        self.why_not = f"attempt {self.attempts}: {why}"
        raise CannotGoOn(self.why_not)

    def next(self, end: float):
        """The next thing that arrived and when, or None once `end` has passed and nothing is waiting."""
        while True:
            left = end - clock()
            try:
                return self.arrived.get(timeout=min(left, A_MOMENT)) if left > 0 else self.arrived.get_nowait()
            except queue.Empty:
                if left <= 0:
                    return None

    def attempt(self, sent: bytes, limit: float) -> Message | None:
        """One attempt: a REPLY or a NO_START that arrived within the limit, or None if none did. Once GIVE_UP is being
        sent either is returned only if the caller is confirmed to be gone. CannotGoOn if no further attempt may be
        made."""
        if self.why_not:
            raise CannotGoOn(self.why_not)
        self.check()
        self.attempts += 1
        end = clock() + limit
        written = self.send(Message(ASK, self.attempts, content=sent))
        while True:
            found = self.next(end)
            if found is None:
                break
            came, message = found
            if message is None:
                self.gone = True
                self.check()
            if self.answers(message, came, end):
                return message
        if not written.is_set() or written.at > end:
            self.stop("the request could not be written within the limit")
        return self.give_up(end)

    def answers(self, message: Message, came: float, end: float) -> bool:
        """Whether this is the answer to the attempt at hand, and arrived in time."""
        return message.attempt == self.attempts and message.kind in (REPLY, NO_START) and came <= end

    def give_up(self, end: float) -> Message | None:
        """The limit has passed. Whatever else arrives, the run waits for GONE for this attempt until CONFIRMATION
        seconds after now. An answer that arrived within the limit and is only seen now is held, and returned then."""
        until, held = clock() + CONFIRMATION, None
        self.send(Message(GIVE_UP, self.attempts))
        while True:
            found = self.next(until)
            if found is None:
                self.stop(f"no confirmation within {CONFIRMATION} seconds that its caller is gone")
            came, message = found
            if message is None:
                self.gone = True
                self.stop("the launcher went before it confirmed that the caller is gone")
            if self.answers(message, came, end):
                held = message
            if message.attempt != self.attempts:
                continue
            if message.kind == NOT_GONE:
                self.stop("the launcher cannot show that its caller is gone")
            if message.kind == GONE and came <= until:
                return held

    def close(self) -> None:
        """No more attempts. The launcher sees it and closes its own end, and only then can this one be closed. A pipe
        that a write is stuck in cannot be closed, and stays open until this process ends."""
        self.to_send.put((None, None))
        self.writer.join(1)
        if self.writer.is_alive():
            return
        self.requests.close()
        self.listener.join(10)
        if not self.listener.is_alive():
            self.replies.close()
