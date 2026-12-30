"""Lane 4's model caller (PREREG.md, "Lane 4, design", How the model is called): one request to the model, and out.

    python -I -B lane4_caller.py

Only lane4_launcher.py starts it, once for every attempt. It is sent on its standard input what every caller is sent:
one line of JSON with the model settings and the two lengths, then the prompt text, then the input block. It checks all
of that before anything is sent on, and ends with exit code 2 and no request if any of it is wrong. Then it makes one
HTTPS POST to ADDRESS, and writes one JSON object to its standard output:

    reply        the text of the answer's text blocks, joined in order, or null
    usage        {"tokens_in", "tokens_out"} as the provider reports them, or null
    stop_reason  the provider's stop reason, or null

Everything that goes wrong with the request gives nulls, and never a word about what it was.

The key comes from the environment this process was started with. It goes into one request header and nowhere else. An
error of the HTTP package can carry a header's value in its message, so none is ever passed on or printed.

This file opens no file, reads nothing else from its environment and imports nothing of the simulator or the harness.
Python and the HTTP package open their own module and certificate files.
"""

import datetime
import json
import os
import sys

import requests
from requests.adapters import HTTPAdapter

ADDRESS = "https://api.anthropic.com/v1/messages"
KEY = "HYPERBOLIC_ANTHROPIC_KEY"
VERSION = "2023-06-01"
MODEL_SETTINGS = {"model": "claude-opus-5-6", "inference": {"max_tokens": 2800, "effort": "medium"}}
INPUT_LIMIT = 13_000  # bytes: the prompt text plus the input block
FIRST_PAID_DAY = datetime.date(2027, 1, 1)
PATIENCE = 120  # seconds to connect, and between two parts of the answer. The run's own limit of 120 comes first
REFUSED = 2


def today() -> datetime.date:
    """The earlier of the date here and in UTC."""
    return min(datetime.date.today(), datetime.datetime.now(datetime.timezone.utc).date())


def once(pairs: list) -> dict:
    if len({name for name, _ in pairs}) != len(pairs):
        raise ValueError
    return dict(pairs)


def read_request(sent) -> tuple:
    """The model settings, the prompt text and the input block, or a ValueError. It never says what was wrong."""
    line = sent.readline()
    first = json.loads(line.decode("ascii"), object_pairs_hook=once)
    if not line.endswith(b"\n") or type(first) is not dict or set(first) != {
            "model_settings", "prompt_bytes", "input_bytes"}:
        raise ValueError
    lengths = first["prompt_bytes"], first["input_bytes"]
    if any(type(n) is not int or n < 0 for n in lengths) or sum(lengths) > INPUT_LIMIT:
        raise ValueError
    if json.dumps(first["model_settings"], sort_keys=True) != json.dumps(MODEL_SETTINGS, sort_keys=True):
        raise ValueError
    prompt, block = (sent.read(n) for n in lengths)
    if (len(prompt), len(block)) != lengths or sent.read(1):
        raise ValueError
    return first["model_settings"], prompt.decode("utf-8"), block.decode("ascii")


def body(model_settings: dict, prompt: str, block: str) -> bytes:
    """The request's body, from what was sent and nothing else."""
    inference = model_settings["inference"]
    return json.dumps({
        "model": model_settings["model"],
        "max_tokens": inference["max_tokens"],
        "output_config": {"effort": inference["effort"]},
        "system": prompt,
        "messages": [{"role": "user", "content": block}],
    }, separators=(",", ":")).encode("ascii")


def send(key: str, data: bytes) -> tuple:
    """The one request of this process: the status and the body of what came back."""
    with requests.Session() as session:
        session.trust_env = False  # no proxy, no netrc and no certificate setting from the environment
        session.headers.clear()  # none of the package's own headers
        session.mount("https://", HTTPAdapter(max_retries=0))
        response = session.post(
            ADDRESS, data=data, timeout=PATIENCE, verify=True, allow_redirects=False,
            headers={"x-api-key": key, "anthropic-version": VERSION, "content-type": "application/json"})
        return response.status_code, response.content


def text_of(said: dict):
    """The text blocks, joined. Thinking blocks are left out. None if there is no text block."""
    blocks = said.get("content")
    if not isinstance(blocks, list) or not all(isinstance(b, dict) for b in blocks):
        return None
    texts = [b.get("text") for b in blocks if b.get("type") == "text"]
    return "".join(texts) if texts and all(isinstance(t, str) for t in texts) else None


def usage_of(said: dict):
    """The tokens as reported. Input that was written to a cache or read from one counts as input."""
    usage = said.get("usage")
    if not isinstance(usage, dict):
        return None
    cached = [usage.get(name) for name in ("cache_creation_input_tokens", "cache_read_input_tokens")]
    counts = [usage.get("input_tokens"), usage.get("output_tokens"), *(0 if n is None else n for n in cached)]
    if any(type(n) is not int or n < 0 for n in counts):
        return None
    return {"tokens_in": counts[0] + counts[2] + counts[3], "tokens_out": counts[1]}


def answer(status: int, content: bytes) -> dict:
    said = json.loads(content) if status == 200 else None
    if not isinstance(said, dict):
        return {"reply": None, "usage": None, "stop_reason": None}
    stop = said.get("stop_reason")
    return {"reply": text_of(said), "usage": usage_of(said), "stop_reason": stop if isinstance(stop, str) else None}


def main() -> int:
    if today() < FIRST_PAID_DAY:
        return REFUSED
    try:
        data = body(*read_request(sys.stdin.buffer))
    except (ValueError, RecursionError):
        return REFUSED
    key = os.environ.get(KEY)
    if not key:
        return REFUSED
    try:
        found = answer(*send(key, data))
    except Exception:  # whatever it was: its text could hold the key, so it ends here
        found = answer(0, b"")
    sys.stdout.write(json.dumps(found))
    return 0


if __name__ == "__main__":
    sys.exit(main())
