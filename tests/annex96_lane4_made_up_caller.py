"""A made up caller for lane 4's launcher tests. It has no network code. It takes no key or MADE_UP_KEY, and ends with exit
code 3 and without a word if it is given any other. Then it writes down what it was started with and what it was sent,
writes MARKER to its error output, and does what it is told:

    python -I -B annex96_lane4_made_up_caller.py FOLDER ATTEMPT WHAT

WHAT is a branch number, "slow", which never answers, or "two_lines", a reply that breaks a rule.
"""

import hashlib
import json
import os
import sys
import time

KEY = "HYPERBOLIC_ANTHROPIC_KEY"
MADE_UP_KEY = "made-up-key-for-the-tests-0123456789"
MARKER = "MARKER-ON-THE-ERROR-OUTPUT"
ANOTHER_KEY = 3


def main(folder, attempt, what):
    key = os.environ.get(KEY)
    if key not in (None, MADE_UP_KEY):
        return ANOTHER_KEY
    sent = sys.stdin.buffer.read()
    about = {"pid": os.getpid(), "environment": sorted(os.environ), "sent": hashlib.sha256(sent).hexdigest(),
             "command": [sys.executable, *sys.argv], "flags": [sys.flags.isolated, sys.flags.dont_write_bytecode],
             "key": None if key is None else "the made up one"}
    path = os.path.join(folder, f"caller_{attempt}.json")
    with open(path + ".part", "w") as file:
        json.dump(about, file)
    os.replace(path + ".part", path)
    print(MARKER, file=sys.stderr)  # what a caller writes there is thrown away unread
    if what == "slow":
        time.sleep(3600)
    reply = {"branch": 1, "reason": "a\nb"} if what == "two_lines" else {"branch": int(what), "reason": f"attempt {attempt}"}
    print(json.dumps({"reply": json.dumps(reply), "usage": {"tokens_in": 10, "tokens_out": 2800},
                      "stop_reason": "max_tokens", "http_status": 200, "failure": None}))
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
