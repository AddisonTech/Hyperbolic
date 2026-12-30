"""How a lane 4 run and its launcher talk: two pipes, one each way, and only requests and replies in them.

    run to launcher     ASK       attempt n: the exact bytes for a caller's standard input
                        GIVE_UP   attempt n: the time limit was reached. Its caller is to be ended
    launcher to run     REPLY     attempt n: the caller's exit code and the exact bytes of its standard output
                        NO_START  attempt n: the caller could not be started, and the name of the error

A message is a head of fixed size (HEAD: kind, attempt, exit code, length) and then that many bytes. Attempts are
numbered 1, 2, 3 and so on over a run. The number is what keeps an answer with its attempt: the run drops a reply that
is for another attempt than the one it is waiting for.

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
ASK, GIVE_UP, REPLY, NO_START = b"A", b"G", b"R", b"N"


class LauncherGone(RuntimeError):
    """The other end of the pipes is closed. A run does not go on without its launcher."""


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
    """The launcher as the run sees it."""

    def __init__(self, replies, requests):
        self.replies, self.requests = replies, requests  # unbuffered: a buffer's lock could stop the run from ending
        self.attempts, self.gone, self.arrived = 0, False, queue.Queue()
        self.listener = threading.Thread(target=self.listen, daemon=True)
        self.listener.start()

    def listen(self) -> None:
        try:
            while True:
                message = read(self.replies)
                if message is None:
                    break
                self.arrived.put(message)
        except (OSError, ValueError):
            pass
        self.gone = True
        self.arrived.put(None)

    def check(self) -> None:
        if self.gone:
            raise LauncherGone("the launcher is gone, so the run stops")

    def send(self, message: Message) -> None:
        try:
            write(self.requests, message)
        except (OSError, ValueError):
            self.gone = True
            self.check()

    def attempt(self, sent: bytes, limit: float) -> Message | None:
        """One attempt: a REPLY or a NO_START, or None once the limit is reached and the attempt has been given up."""
        self.check()
        self.attempts += 1
        end = time.monotonic() + limit
        self.send(Message(ASK, self.attempts, content=sent))
        while True:
            try:
                message = self.arrived.get(timeout=max(end - time.monotonic(), 0))
            except queue.Empty:
                self.send(Message(GIVE_UP, self.attempts))
                return None
            if message is None:
                self.gone = True
                self.check()
            if message.attempt == self.attempts:
                return message

    def close(self) -> None:
        """No more attempts. The launcher sees it and closes its own end, and only then can this one be closed."""
        self.requests.close()
        self.listener.join(10)
        self.replies.close()
