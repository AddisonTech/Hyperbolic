"""The launcher's own main() as a process, for the tests, with a made up run in place of tools/run_lane4.py and made up
callers in place of the real one, and of the stand in when MADE_UP_ANSWERS is there. MADE_UP_FOLDER, MADE_UP_ANSWERS
and MADE_UP_DATE say how.

    python annex96_lane4_made_up_launcher.py prove
    python annex96_lane4_made_up_launcher.py paid development 1 1
"""

import datetime
import os
import socket
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[0] / "annex96"))

import lane4_launcher as launcher  # noqa: E402


def refuse(*args, **kwargs):
    os._exit(77)  # the launcher tried to use the network


for name in ("connect", "connect_ex", "sendto"):
    setattr(socket.socket, name, refuse)
socket.create_connection = socket.getaddrinfo = refuse

folder, answers = os.environ["MADE_UP_FOLDER"], os.environ.get("MADE_UP_ANSWERS", "1").split(",")


def made_up_caller(attempt):
    return [sys.executable, "-I", "-B", str(HERE / "annex96_lane4_made_up_caller.py"), folder, str(attempt),
            answers[min(attempt, len(answers)) - 1]]


launcher.RUN = HERE / "annex96_lane4_made_up_run.py"
launcher.CALLER = Path("there is no such file")
launcher.real_caller = made_up_caller
if "MADE_UP_ANSWERS" in os.environ:  # else the stand in is the real one
    launcher.stand_in = lambda: made_up_caller
launcher.ends_callers_when_killed = lambda: True
launcher.today = lambda: datetime.date.fromisoformat(os.environ.get("MADE_UP_DATE", "2027-01-01"))
if __name__ == "__main__":
    sys.exit(launcher.main(sys.argv[1:]))
