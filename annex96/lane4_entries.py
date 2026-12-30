"""The dated entries of PREREG.md that lane 4's commands act on (PREREG.md, "Amendment 2", Tripwire, A run that is cut
off, and A development run that cannot reach the model).

Three things need an entry before the ledger lets anything go on: clearing a trip, starting a run again that was cut off
before its first mark, and starting a development run again that could not reach the model. Each of them needs an entry
of its own, written after what it is about, that says these things on lines of its own, word for word up to the colon:

    a trip                    - **Tripped attempts:** 12
                              - **Finding:** what was found
                              - **Reason to go on:** why paid attempts may be made again

    a run that was cut off    - **Run cut off:** the run's name in the ledger
                              - **Cause:** crash of the process, or loss of power, or failure of the machine
                              - **What happened:** what is known, and how

    a run that could not      - **Run cut off:** the run's name in the ledger
    reach the model           - **Cause:** fault in the infrastructure, or fault in the configuration
                              - **Fault:** what it was
                              - **Corrected by:** what corrected it

**What the code verifies**

  - the heading is in PREREG.md exactly once, as "### YYYY-MM-DD: ..."
  - the entry comes after everything that was in PREREG.md when the thing happened. The ledger keeps the length and the
    hash of the file as it was then, and the file has to begin with exactly those bytes. So an entry that was there
    before is refused, one of the same day included, and so is a file that was changed anywhere but at its end
  - its date is not before the day the thing happened
  - it is committed: the tree is clean
  - it has each of its lines once, with something on it. The attempts or the run it names are the ones in the ledger,
    and the cause is one of those listed
  - for a trip only: the whole entry, from its heading up to the next dated entry, is in annex96/PREREG.md at PUBLISHED,
    the last state of origin/main that this repository has recorded. Line ends do not count as a difference. If that
    cannot be read, nothing is cleared. Only git on this machine is asked, and nothing is fetched. **The local record
    can be out of date**: it says what origin/main was when this repository last pushed or fetched, and not what it is

**What only a person can review**

  - whether what the entry says is true: that the finding explains the trip, that the crash was one, that nobody stopped
    the run by hand, that the fault was there and is corrected
  - whether the reason is good enough
  - whether the commit with the entry has been pushed, for a run that is started again. For a trip, whether origin/main
    is still what the local record says
"""

from __future__ import annotations

import datetime
import hashlib
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

import harness
from runner import Refused

PREREG = Path(__file__).resolve().parent / "PREREG.md"
REPO = PREREG.parents[1]
PUBLISHED = "refs/remotes/origin/main"  # the local record of it
HEADING = re.compile(r"### ((\d{4}-\d{2}-\d{2}): \S.*)")
LINE = re.compile(r"- \*\*([^*:]+):\*\*(.*)")
ATTEMPTS, FINDING, REASON = "Tripped attempts", "Finding", "Reason to go on"
RUN, CAUSE, HAPPENED = "Run cut off", "Cause", "What happened"
FAULT, CORRECTED = "Fault", "Corrected by"
CRASHES = ("crash of the process", "loss of power", "failure of the machine")
FAULTS = ("fault in the infrastructure", "fault in the configuration")


@dataclass(frozen=True)
class Entry:
    heading: str
    date: datetime.date
    said: Mapping[str, str]
    sha256: str  # of the whole entry with its heading


def prereg() -> bytes:
    """The file with LF line ends, whatever the checkout did to it."""
    return PREREG.read_bytes().replace(b"\r\n", b"\n")


def published() -> bytes:
    """The file at PUBLISHED, as git has it here. No protocol is allowed, so git cannot fetch what is missing."""
    return subprocess.run(
        ["git", "-C", str(REPO), "-c", "protocol.allow=never", "--no-replace-objects", "cat-file", "blob",
         f"{PUBLISHED}:annex96/PREREG.md"], capture_output=True, check=True, timeout=60).stdout


def whole_entry(text: bytes, heading: str) -> str | None:
    """Everything from this heading up to the next dated one, or None if it is not there exactly once. The empty lines
    before the next one are not part of it."""
    lines = text.decode("utf-8").replace("\r\n", "\n").split("\n")
    dated = [n for n, line in enumerate(lines) if HEADING.fullmatch(line)] + [len(lines)]
    found = [(n, after) for n, after in zip(dated, dated[1:]) if lines[n] == f"### {heading}"]
    return "\n".join(lines[slice(*found[0])]).rstrip("\n") if len(found) == 1 else None


def need_published(heading: str) -> None:
    """Refused unless the whole entry is in the local record of origin/main."""
    try:
        there = whole_entry(published(), heading)
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        raise Refused(f"PREREG.md at {PUBLISHED} cannot be read here, so the entry is not shown to be in it") from None
    if there is None or there != whole_entry(prereg(), heading):
        raise Refused(f"the entry is not in PREREG.md at {PUBLISHED} with the same heading and text. That is the local "
                      "record of origin/main, and it can be out of date")


def as_it_is_now() -> dict:
    """What the ledger keeps, so that a later entry can be told from an earlier one. Nulls if the file cannot be read:
    whatever has to be written down is written down all the same, and no entry fits it."""
    try:
        text = prereg()
    except OSError:
        return {"prereg_bytes": None, "prereg_sha256": None}
    return {"prereg_bytes": len(text), "prereg_sha256": hashlib.sha256(text).hexdigest()}


def find(heading: str, since: Mapping, day: str, labels: Sequence[str]) -> Entry:
    """The entry with this heading, or Refused. `since` is as_it_is_now() from when the thing happened, and `day` its
    date."""
    text, before = prereg(), since.get("prereg_bytes")
    lines = text.decode("utf-8").split("\n")
    at = [n for n, line in enumerate(lines) if line == f"### {heading}" and HEADING.fullmatch(line)]
    if len(at) != 1:
        raise Refused("PREREG.md has no entry with this heading, or more than one")
    if type(before) is not int or hashlib.sha256(text[:before]).hexdigest() != since.get("prereg_sha256"):
        raise Refused("PREREG.md does not begin with what it was when this happened, so no entry can be told to be later")
    if len("\n".join(lines[:at[0]]).encode("utf-8")) < before:
        raise Refused("this entry was in PREREG.md already when it happened")
    try:
        date = datetime.date.fromisoformat(heading[:10])
    except ValueError:
        raise Refused("the entry's heading has no date") from None
    if date < datetime.date.fromisoformat(day):
        raise Refused(f"the entry is dated before {day}, the day it is about")
    if not harness.code_state()[1]:
        raise Refused("the tree is not clean. The entry has to be committed first")
    end = next((n for n in range(at[0] + 1, len(lines)) if re.match(r"#{1,3} ", lines[n])), len(lines))
    said = {}
    for line in lines[at[0] + 1:end]:
        found = LINE.fullmatch(line)
        if found and found[1] in labels:
            if found[1] in said:
                raise Refused(f"the entry says \"{found[1]}\" twice")
            said[found[1]] = found[2].strip()
    missing = [label for label in labels if not said.get(label)]
    if missing:
        raise Refused(f"the entry does not say: {', '.join(missing)}")
    whole = "\n".join(lines[at[0]:end]).encode("utf-8")
    return Entry(heading, date, said, hashlib.sha256(whole).hexdigest())


def for_a_trip(heading: str, since: Mapping, day: str, attempts: Sequence[int]) -> Entry:
    entry = find(heading, since, day, (ATTEMPTS, FINDING, REASON))
    if not re.fullmatch(r"\d+(, \d+)*", entry.said[ATTEMPTS]) or [
            int(n) for n in entry.said[ATTEMPTS].split(", ")] != list(attempts):
        raise Refused(f"the entry does not name exactly the attempts that tripped the ledger: "
                      f"{', '.join(map(str, attempts))}")
    need_published(heading)
    return entry


def for_a_restart(heading: str, since: Mapping, day: str, run: str, reached_nobody: bool) -> Entry:
    """`reached_nobody`: the run stopped because its first call and the retry did not reach the model."""
    allowed = FAULTS if reached_nobody else CRASHES
    entry = find(heading, since, day, (RUN, CAUSE, *((FAULT, CORRECTED) if reached_nobody else (HAPPENED,))))
    if entry.said[RUN].strip("`") != run:
        raise Refused(f"the entry is about another run than {run}")
    if entry.said[CAUSE] not in allowed:
        raise Refused(f"the cause that allows this run to be started again is one of: {', '.join(allowed)}")
    return entry
