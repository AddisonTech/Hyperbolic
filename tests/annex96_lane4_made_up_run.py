"""A made up run as a process of its own, started by the launcher as the real one is. No simulator and no network.

MADE_UP_RUN says what it does:

    month        the proof's own code on three made up days, with the stand in
    paid_month   the paid command's own code on three made up days, with made up prompts and callers and a ledger in
                 the test's folder
    command      the tool's own main() with the words and the pipes it was given. Only what would run the simulator is
                 replaced, by one attempt
    ask          asks for as many attempts as MADE_UP_LIMITS has time limits, and writes down what it got
    die          asks for one attempt and ends itself without a word while the caller is at work
    after        asks for one attempt, then stays until something ends it
"""

import datetime
import hashlib
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "annex96"), str(HERE.parent / "annex96" / "tools"), str(HERE)]

import lane4_pipes as pipes  # noqa: E402

FOLDER, WHAT = Path(os.environ["MADE_UP_FOLDER"]), os.environ["MADE_UP_RUN"]


def refuse(*args, **kwargs):
    os._exit(78)  # the run tried to use the network


def close_the_network():
    for name in ("connect", "connect_ex", "sendto"):
        setattr(socket.socket, name, refuse)
    socket.create_connection = socket.getaddrinfo = socket.gethostbyname = refuse


def note(name, value):
    part = FOLDER / f"{name}.part"
    part.write_text(json.dumps(value))
    os.replace(part, FOLDER / f"{name}.json")


def month(launcher, paid):
    import annex96_hindsight_fakes as made_up
    import pytest
    from annex96_lane4_fakes import patch_the_harness

    import harness
    import lane4_prompts
    import lane4_spending as sp
    import run_lane4 as tool
    from lane3 import FROZEN, Lane3

    patch_the_harness(pytest.MonkeyPatch())
    close_the_network()
    env, parameters = made_up.make()
    sp.PAID = FOLDER / "paid" / "ledger.jsonl"
    if paid:
        sp.SCHEDULED["development"] = 3
        sp.first_date = lambda: datetime.date(2027, 1, 1)
        lane4_prompts.SHARED, lane4_prompts.GUIDANCE = "Made up.\n", {n: f"Guidance {n}." for n in range(1, 6)}
        made = tool.paid(launcher, "development", 1, 1, start=lambda: env, parameters=parameters)
        return {"log": str(made["path"]), "checks": made["checks"]}
    path = harness.run(Lane3(parameters, **FROZEN), FOLDER / "lane3_a.jsonl", official=True, start=lambda: env)["path"]
    tool.run_hindsight.official = lambda lane: (path, hashlib.sha256(path.read_bytes()).hexdigest())
    return tool.prove("proof", launcher, lambda: made_up.make()[0], parameters, FOLDER,
                      {**sp.SCHEDULED, "development": 3})


def command():
    import pytest
    from annex96_lane4_fakes import patch_the_harness

    import run_lane4 as tool

    patch_the_harness(pytest.MonkeyPatch())
    close_the_network()

    def one_attempt(*given):
        launcher = next(x for x in given if isinstance(x, pipes.Launcher))
        came = launcher.attempt(b"request 1", 60)
        note("found", [[x for x in given if x is not launcher], came.content.decode()])
        return {"passed": True, "code_commit": None, "clean_tree": True, "checks": {}}

    tool.prove = tool.paid = one_attempt
    return tool.main()


def main():
    close_the_network()
    if WHAT == "command":
        return command()
    replies, requests = map(int, sys.argv[-2:])
    launcher = pipes.Launcher(pipes.inherited(replies, False), pipes.inherited(requests, True))
    note("run", {"pid": os.getpid(), "environment": sorted(os.environ), "command": [sys.executable, *sys.argv]})
    if WHAT in ("month", "paid_month"):
        note("found", month(launcher, WHAT == "paid_month"))
        print("a line of the run's own output")
    elif WHAT == "ask":
        got = []
        for n, limit in enumerate(os.environ["MADE_UP_LIMITS"].split(","), 1):
            came = launcher.attempt(b"request %d" % n, float(limit))
            got.append(None if came is None else [came.attempt, came.exit_code, came.content.decode()])
        note("found", got)
    elif WHAT == "die":
        threading.Thread(target=launcher.attempt, args=(b"request 1", 600), daemon=True).start()
        for _ in range(1200):
            if (FOLDER / "caller_1.json").exists():
                break
            time.sleep(0.05)
        os._exit(5)
    elif WHAT == "after":
        launcher.attempt(b"request 1", 600)
        time.sleep(3600)
    return 0


if __name__ == "__main__":
    sys.exit(main())
