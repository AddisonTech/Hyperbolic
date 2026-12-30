"""The texts of lane 4's five prompts (PREREG.md, "Lane 4, design", The five prompts). NONE OF THEM IS WRITTEN YET.

A full text is SHARED followed by one prompt's guidance, with nothing in between and nothing after. So the shared part
is the same bytes in all five by the way they are put together. If a line break belongs between the two, SHARED ends in
it. A hash is the SHA-256 of a text in UTF-8.

    python annex96/tools/run_lane4.py prompts        prints the hashes, or what is missing

The texts are kept in a Python file because Python reads a line break in one as LF whatever the checkout did to the
file, so a text has the same hash on every machine.

While any of the six texts is missing there is no full text at all, not even of the prompts that are written, and a
paid run does not start.
"""

from __future__ import annotations

import hashlib

from runner import Refused

NAMES = {1: "Plain", 2: "Anchored", 3: "Look ahead", 4: "Comfort first", 5: "Adaptive"}
SHARED = None
GUIDANCE = {1: None, 2: None, 3: None, 4: None, 5: None}


def missing() -> list[str]:
    """The texts that are not there, or are there and empty."""
    texts = {"the shared part": SHARED, **{f"the guidance of prompt {n}": GUIDANCE.get(n) for n in NAMES}}
    return [name for name, text in texts.items() if not isinstance(text, str) or not text.strip()]


def full_text(number: int) -> str:
    """The whole text of a prompt. Refused unless all five are complete."""
    if missing():
        raise Refused(f"lane 4's prompts are not complete: {', '.join(missing())}")
    if type(number) is not int or number not in NAMES:
        raise Refused("lane 4 has prompts 1 to 5")
    return SHARED + GUIDANCE[number]


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def part_hashes(number: int) -> dict:
    """The hashes of the two parts of a prompt, for the first line of its logs."""
    full_text(number)
    return {"prompt_shared_sha256": sha256(SHARED), "prompt_guidance_sha256": sha256(GUIDANCE[number])}


def hashes() -> dict:
    """The hash of the shared part, of each guidance and of each full text."""
    full = {n: sha256(full_text(n)) for n in NAMES}
    return {"shared": sha256(SHARED), "guidance": {n: sha256(GUIDANCE[n]) for n in NAMES}, "full": full}
