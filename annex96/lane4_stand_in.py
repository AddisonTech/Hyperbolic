"""A stand in for lane 4's model caller, for the offline proofs. It is no model: it gives the answer it was told to give.

    python -I -S -B lane4_stand_in.py ANSWER TOKENS_IN TOKENS_OUT

ANSWER is a branch number or a name from ANSWERS. The token counts are made up numbers, or "none" for a reply that
comes without a usage report.

It is sent on its standard input exactly what a caller is sent (lane4_advisor.py, request) and writes one JSON object
with the two fields "reply" and "usage". A reason it gives names the SHA-256 of the prompt and of the input block as
they arrived here, so that every logged reply shows which bytes were delivered.

It opens no file, reads nothing from its environment and uses no network.
"""

import hashlib
import json
import sys
import time

FAR_PAST_ANY_LIMIT = 3600  # seconds
ANSWERS = {  # name to the text of the reply, given a good reason
    "no_reply": lambda why: None,
    "not_json": lambda why: "branch 1",
    "not_an_object": lambda why: json.dumps([1, why]),
    "missing_branch": lambda why: json.dumps({"reason": why}),
    "missing_reason": lambda why: json.dumps({"branch": 1}),
    "additional_field": lambda why: json.dumps({"branch": 1, "reason": why, "heat_price": 0.01}),
    "duplicate_key": lambda why: '{"branch": 1, "branch": 1, "reason": %s}' % json.dumps(why),
    "branch_0": lambda why: json.dumps({"branch": 0, "reason": why}),
    "branch_28": lambda why: json.dumps({"branch": 28, "reason": why}),
    "branch_negative": lambda why: json.dumps({"branch": -1, "reason": why}),
    "branch_fraction": lambda why: json.dumps({"branch": 1.5, "reason": why}),
    "branch_with_a_point": lambda why: '{"branch": 1.0, "reason": %s}' % json.dumps(why),
    "branch_as_text": lambda why: json.dumps({"branch": "1", "reason": why}),
    "branch_boolean": lambda why: json.dumps({"branch": True, "reason": why}),
    "branch_null": lambda why: json.dumps({"branch": None, "reason": why}),
    "reason_empty": lambda why: json.dumps({"branch": 1, "reason": ""}),
    "reason_white_space": lambda why: json.dumps({"branch": 1, "reason": " \t "}),
    "reason_two_lines": lambda why: json.dumps({"branch": 1, "reason": "one\ntwo"}),
    "reason_201_characters": lambda why: json.dumps({"branch": 1, "reason": "x" * 201}),
    "reason_not_text": lambda why: json.dumps({"branch": 1, "reason": 1}),
    "text_before": lambda why: "Here it is: " + json.dumps({"branch": 1, "reason": why}),
    "text_after": lambda why: json.dumps({"branch": 1, "reason": why}) + " Done.",
    "code_fence": lambda why: "```json\n" + json.dumps({"branch": 1, "reason": why}) + "\n```",
}
SILENT, SLOW = "silent", "slow"  # ends without a word, and runs past the time limit


def main(answer: str, tokens_in: str, tokens_out: str) -> int:
    sent = sys.stdin.buffer
    first = json.loads(sent.readline())
    prompt, block = sent.read(first["prompt_bytes"]), sent.read(first["input_bytes"])
    if sorted(first) != ["input_bytes", "model_settings", "prompt_bytes"] or sent.read():
        return 2  # it was sent something else than the interface allows
    if answer == SLOW:
        time.sleep(FAR_PAST_ANY_LIMIT)
    if answer == SILENT:
        return 0
    why = f"stand in, prompt {hashlib.sha256(prompt).hexdigest()} input {hashlib.sha256(block).hexdigest()}"
    reply = ANSWERS[answer](why) if answer in ANSWERS else json.dumps({"branch": int(answer), "reason": why})
    usage = None if "none" in (tokens_in, tokens_out) else {"tokens_in": int(tokens_in), "tokens_out": int(tokens_out)}
    sys.stdout.write(json.dumps({"reply": reply, "usage": usage}))
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
