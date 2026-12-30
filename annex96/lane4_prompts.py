"""The texts of lane 4's five prompts, as PREREG.md registers them in "Lane 4, the five prompt texts, the input size and
what was built", with the bytes and the hash of each. No character of them is changed here, and none is edited after its
first run.

A full text is SHARED followed by one prompt's guidance, with nothing in between and nothing after. So the shared part
is the same bytes in all five by the way they are put together. SHARED ends with an empty line, and each guidance with
one line end. A hash is the SHA-256 of a text in UTF-8.

    python annex96/tools/run_lane4.py prompts        prints the hashes, or what is missing

The texts are kept in a Python file because Python reads a line break in one as LF whatever the checkout did to the
file, so a text has the same hash on every machine. A line in them is as long as it is registered.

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
SHARED = """You advise the controller of 25 homes with heat pumps, batteries and solar. The daily target is flat, in kWh per hour for all homes combined. When the target is released, choose one branch for that day. A branch sets three parameters. The controller replans hourly up to 24 hours ahead. No later target is known.

Hourly load is the sum of max(0, net load) across homes. A gap is (load - target) / target. Score is the monthly mean of daily CV-RMSE against the target. Lower is better. For each home, total hours below 20 C or above 24 C for the month must be at most 7 more than for that home in lane 1, an unseen thermostat baseline with idle batteries.

The user message is JSON with data for this choice and this run's completed days. A held home uses thermostat heating for the rest of the run. Its battery is still planned. A surprise hold starts if the home is more than 5 C warmer than predicted an hour earlier.

Return only one JSON object with exactly two fields, each once. "branch" must be an integer from 1 to 27. "reason" must be a nonblank single-line string of at most 200 characters. No code fence. Thinking and reply share 2,800 output tokens, so be brief.

"""
GUIDANCE = {
    1: """Guidance: No strategy is given. Pick the branch expected to track the coming day best while keeping comfort.
""",
    2: """Guidance: Stay on branch 1 unless the data gives a specific reason to move, and name that reason.
""",
    3: """Guidance: Weigh what the pick leaves for later: stored energy, homes still free, holds that cannot be undone, the forecasts, and whether a gain today costs flexibility. Stay inside the registered horizon and assume no target that has not been released.
""",
    4: """Guidance: Check each home's hours above 24 C and below 20 C separately. Give particular attention to recent increases in overheating and repeated increases in the same homes. Favor settings expected to limit further comfort deterioration, then favor tracking. The advisor cannot see lane 1's results. Observed discomfort is an indicator of risk and does not establish the registered relative comfort condition.
""",
    5: """Guidance: Compare earlier picks and their outcomes on days with similar weather, target and held homes. Favor branches that tracked better with acceptable comfort on comparable days. When evidence is thin, favor branch 1.
""",
}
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
