"""A made up caller for lane 4's launcher tests. It has no network code. It writes down what it was started with and what
it was sent, and then does what it is told:

    python -I -B annex96_lane4_made_up_caller.py FOLDER ATTEMPT WHAT

WHAT is a branch number, "slow", which never answers, or "two_lines", a reply that breaks a rule.
"""

import hashlib
import json
import os
import sys
import time

KEY = "HYPERBOLIC_ANTHROPIC_KEY"


def main(folder, attempt, what):
    sent = sys.stdin.buffer.read()
    key = os.environ.get(KEY)
    about = {"pid": os.getpid(), "environment": sorted(os.environ), "sent": hashlib.sha256(sent).hexdigest(),
             "command": [sys.executable, *sys.argv], "flags": [sys.flags.isolated, sys.flags.dont_write_bytecode],
             "key": None if key is None else hashlib.sha256(key.encode()).hexdigest()}
    path = os.path.join(folder, f"caller_{attempt}.json")
    with open(path + ".part", "w") as file:
        json.dump(about, file)
    os.replace(path + ".part", path)
    print(f"the key is {key}", file=sys.stderr)  # what a caller writes there is thrown away unread
    if what == "slow":
        time.sleep(3600)
    reply = {"branch": 1, "reason": "a\nb"} if what == "two_lines" else {"branch": int(what), "reason": f"attempt {attempt}"}
    print(json.dumps({"reply": json.dumps(reply), "usage": {"tokens_in": 10, "tokens_out": 2800},
                      "stop_reason": "max_tokens"}))


main(*sys.argv[1:])
