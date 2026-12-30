"""The texts of lane 4's five prompts (PREREG.md, "Lane 4, design", The five prompts). NONE OF THEM IS WRITTEN YET.

A full text is SHARED followed by one prompt's guidance, with nothing in between and nothing after. So the shared part
is the same bytes in all five by the way they are put together. If a line break belongs between the two, SHARED ends in
it. A hash is the SHA-256 of a text in UTF-8.

    python annex96/tools/run_lane4.py prompts        prints the hashes, or what is missing

The texts are kept in a Python file because Python reads a line break in one as LF whatever the checkout did to the
file, so a text has the same hash on every machine.

While any of the six texts is missing there is no full text at all, not even of the prompts that are written, and a
paid run does not start. A full text of more than 2,500 bytes in UTF-8 is refused as well.

SELECTED is the prompt that is measured: its number and the SHA-256 of its full text. It is None until the selection is
registered in PREREG.md, and until then no measurement run starts. Afterwards every measurement run has to match both.
"""

from __future__ import annotations

import hashlib

from lane4_settings import PROMPT_LIMIT
from runner import Refused

NAMES = {1: "Plain", 2: "Anchored", 3: "Look ahead", 4: "Comfort first", 5: "Adaptive"}
SHARED = None
GUIDANCE = {1: None, 2: None, 3: None, 4: None, 5: None}
SELECTED = None  # (number, SHA-256 of the full text), once PREREG.md has it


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
    text = SHARED + GUIDANCE[number]
    size = len(text.encode("utf-8"))
    if size > PROMPT_LIMIT:
        raise Refused(f"prompt {number} has {size} bytes, over the limit of {PROMPT_LIMIT} for a full text")
    return text


def all_sha256() -> str:
    """One hash for all five full texts, which are fixed together at the first development attempt."""
    return sha256("".join(sha256(full_text(n)) for n in NAMES))


def check_selected(number: int, digest: str) -> None:
    """Refuse a measurement run with anything but the registered prompt, by its number and by its hash."""
    if SELECTED is None:
        raise Refused("no prompt has been selected, so there is no measurement run")
    if (number, digest) != tuple(SELECTED):
        raise Refused(f"a measurement run has the selected prompt {SELECTED[0]} with its registered hash, and no other")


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
