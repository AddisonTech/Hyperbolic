"""How large lane 4's input block can get (PREREG.md, "Amendment 2", The size of the prompts). Made up numbers only: no
exercise data, no log and no simulator. The blocks are written by lane4_input.py as it is.

    python annex96/tools/run_lane4.py input_size

Two kinds of figures come out, and they are not the same thing.

**bound() is a shown upper bound**, for BUILDINGS homes and a month of DAYS days. The text around the numbers is fixed.
So a block is at its longest when it has every row it can have and every number in it is as long as it can be:

  - rows: HORIZON forecasts, one for every home, one for every branch and one for every completed day. A later day has
    all the rows of an earlier one and more. The first day is looked at by itself, since its last completed day is null
  - a float is at most 24 characters. Python writes the shortest text that reads back the same, which has at most 17
    digits: a sign, the digits, a point and an exponent of up to five characters. Without an exponent it is shorter.
    A number that is not finite is an error and no block
  - whole numbers: a home's number, held homes and hours ahead cannot pass 25, 25 and 24. A branch cannot pass 27. A
    home has at most 24 hours below 20 C or above 24 C in a day, and at most one for every step so far. All homes have
    at most 25 times 24 in a day
  - the homes that gained hours above 24 C: all of them

**tried() is only the largest of the cases that were tried**: made up months that go through the input builder hour by
hour. "as long as a float can be" uses numbers that no building has, to see whether the bound can be reached. "digits
like measured ones" uses numbers of an ordinary size with every digit they can have. Neither says what a real run gives.
"""

from __future__ import annotations

import harness
from hindsight import decision_steps
from lane3 import LEADS, OUTDOOR, SUN
from lane4_input import (BRANCHES, CHOSEN_BY_THE_ADVISOR, FORECAST_COLUMNS, HISTORY_COLUMNS, HOME_COLUMNS, MEANINGS,
                         SIZES, Held, InputBuilder, serialize)
from lane4_settings import INPUT_LIMIT, PROMPT_LIMIT
from mpc import HORIZON
from scorer import HOURS

BUILDINGS, DAYS = 25, 31
LONGEST_FLOAT = -2.2250738585072014e-308  # 24 characters
CASES = {  # name: outdoor, sun, target, one home's net load, state of charge and equipment sizes
    "as long as a float can be": (-1.2345678901234567e-100, -1.2345678901234567e-100, -1.2345678901234567e-100,
                                  1.2345678901234567e+50, -1.2345678901234567e-100, -1.2345678901234567e-100),
    "digits like measured ones": (-12.345678901234567, 1234.5678901234567, 123.45678901234568, 12.345678901234567,
                                  0.12345678901234568, 12.345678901234567)}


def on_day(day: int) -> bytes:
    """The longest block there can be on a day, whatever the numbers in it are."""
    long, done, all_homes = LONGEST_FLOAT, day - 1, list(range(1, BUILDINGS + 1))
    steps = decision_steps(day)[0] + 1  # taken in so far
    last = [min(HOURS, steps)] * 2 if done else [None, None]
    return serialize({
        "coming_day_target_kwh_per_hour": long,
        "forecast_columns": FORECAST_COLUMNS, "forecasts": [[k, long, long] for k in range(1, HORIZON + 1)],
        "homes_held_by_margins": BUILDINGS, "homes_held_by_surprise": BUILDINGS, "homes_free": BUILDINGS,
        "home_columns": HOME_COLUMNS,
        "homes": [[i, *[long] * len(SIZES), long, steps, steps, *last] for i in all_homes],
        "settings": MEANINGS, "branch_columns": ("branch", *CHOSEN_BY_THE_ADVISOR),
        "branches": [[n, *(b[s] for s in CHOSEN_BY_THE_ADVISOR)] for n, b in enumerate(BRANCHES, 1)],
        "history_columns": HISTORY_COLUMNS,
        "history": [[long, long, long, long, BUILDINGS, BUILDINGS, BUILDINGS, len(BRANCHES), long, BUILDINGS * HOURS,
                     BUILDINGS * HOURS, all_homes] for _ in range(done)]})


def bound() -> int:
    """Bytes. No block of a month can be longer."""
    return max(len(on_day(day)) for day in range(1, DAYS + 1))


def tried(name: str) -> list[int]:
    """The bytes of every day's block in one made up month. In every hour half of the homes are too cold and half are
    too hot, the other way round in the next, so that both counts get long and every home gains hours above 24 C."""
    outdoor, sun, target, load, charge, size = CASES[name]
    homes = tuple(f"home {n}" for n in range(BUILDINGS))
    info = harness.RunInfo(homes, DAYS * HOURS, {h: dict.fromkeys(SIZES, size) for h in homes})
    builder, sizes, days = InputBuilder(info), [], {decision_steps(day)[0] for day in range(1, DAYS + 1)}
    forecasts = {f"{what}_predicted_{n}": value for what, value in ((OUTDOOR, outdoor), (SUN, sun))
                 for n in range(1, len(LEADS) + 1)}
    for step in range(max(days) + 1):
        seen = {h: {"indoor_dry_bulb_temperature": 0.0 if (step + n) % 2 else 40.0, "net_electricity_consumption": load,
                    "electrical_storage_soc": charge, OUTDOOR: outdoor, **forecasts} for n, h in enumerate(homes)}
        builder.take(harness.Shown(step, seen, harness.released_targets([target] * info.steps, step)))
        if step in days:
            sizes.append(len(builder.block(Held(BUILDINGS, BUILDINGS, BUILDINGS))))
            builder.chose(len(BRANCHES))
    return sizes


def report() -> dict:
    most, cases = bound(), {name: max(tried(name)) for name in CASES}
    return {
        "homes": BUILDINGS, "days": DAYS, "shown_upper_bound_bytes": most, "largest_case_tried_bytes": max(cases.values()),
        "cases_tried_bytes": cases, "prompt_limit_bytes": PROMPT_LIMIT, "input_limit_bytes": INPUT_LIMIT,
        "left_for_the_block_bytes": INPUT_LIMIT - PROMPT_LIMIT,
        "bound_plus_the_longest_prompt_bytes": most + PROMPT_LIMIT,
        "it_fits_whatever_the_numbers_are": most + PROMPT_LIMIT <= INPUT_LIMIT}
