"""Lane 4's input block: what is in it, how it is written, and what cannot reach it. Made up hours only."""

import ast
import builtins
import hashlib
import io
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(Path(__file__).parent)]

import harness  # noqa: E402
import hindsight as hs  # noqa: E402
import lane3  # noqa: E402
import lane4_input as li  # noqa: E402
import scorer  # noqa: E402
from annex96_lane4_fakes import NAMES, hours, information  # noqa: E402

HELD = li.Held(1, 0, 1)
STEPS = (0, 23, 47)


def blocks(change=None, branches=(1, 1, 1), days=3, info=None):
    """Every input block of a made up run."""
    builder, out = li.InputBuilder(info or information(days=days)), {}
    for shown in hours(days=days, change=change):
        builder.take(shown)
        if shown.step == 0 or shown.step % 24 == 23:
            out[shown.step] = builder.block(HELD)
            builder.chose(branches[len(out) - 1])
    return out


def table(block, name):
    """A table of a block, as one dict a row."""
    said = json.loads(block)
    columns = said[{"forecasts": "forecast_columns", "homes": "home_columns", "branches": "branch_columns",
                    "history": "history_columns"}[name]]
    return [dict(zip(columns, row)) for row in said[name]]


# How it is written

def test_the_same_inputs_give_the_same_bytes_and_the_hash_is_over_them():
    one, two = blocks(), blocks()
    assert one == two and list(one) == list(STEPS)
    for block in one.values():
        assert type(block) is bytes and li.digest(block) == hashlib.sha256(block).hexdigest()
        assert block.isascii() and block.endswith(b"\n}\n") and b"\r" not in block
        assert list(json.loads(block)) == list(li.CONTENTS)


def test_every_row_of_a_table_has_its_own_line_and_nothing_is_rounded():
    block = blocks()[47]
    lines, said = block.decode().split("\n"), json.loads(block)
    for name in li.TABLES:
        for row in said[name]:
            assert sum(line.rstrip(",") == json.dumps(row, separators=(",", ":")) for line in lines) >= 1
    assert len(said["history"]) == 2 and block.index(b'"history":[') < block.index(b"\n[", block.index(b'"history":['))
    third = blocks(lambda step, seen, targets: [o.update(electrical_storage_soc=1 / 3) for o in seen.values()])[0]
    assert b"0.3333333333333333," in third


def test_a_number_that_is_not_finite_is_an_error():
    with pytest.raises(ValueError):
        blocks(lambda step, seen, targets: seen[NAMES[0]].update(electrical_storage_soc=math.nan))


def test_other_contents_or_another_order_are_an_error():
    with pytest.raises(ValueError, match="registered contents"):
        li.serialize({"day": 1})


# What is in it

def test_homes_are_numbered_in_order_and_no_dataset_number_is_in_the_block():
    for block in blocks().values():
        assert [r["home"] for r in table(block, "homes")] == [1, 2]
        assert not any(part in block for part in (b"resstock", b"amy2018", b"112208", b"4421"))


def test_the_branches_are_stage_as_in_their_order_and_as_registered():
    rows = table(blocks()[0], "branches")
    assert [{k: v for k, v in r.items() if k != "branch"} for r in rows] == [
        {k: b[k] for k in ("heat_price", "stored_value", "tomorrow_weight")} for b in hs.branches("A")]
    text = (ROOT / "annex96" / "PREREG.md").read_text(encoding="utf-8")
    written = re.findall(r"^\| (\d+) \| ([\d.]+) \| ([\d.]+) \| ([\d.]+) \|$", text[text.index("#### Permitted choices"):],
                         re.M)
    assert [tuple(r.values()) for r in rows] == [(int(n), *map(float, v)) for n, *v in written] and len(rows) == 27


def test_what_each_setting_does_is_word_for_word_from_the_design():
    text = (ROOT / "annex96" / "lane3_design.md").read_text(encoding="utf-8")
    said = json.loads(blocks()[0])["settings"]
    assert tuple(said) == li.CHOSEN_BY_THE_ADVISOR
    for name, meaning in said.items():
        assert re.search(rf"^\| `{name}` \| [^|]+ \| {re.escape(meaning)} \|$", text, re.M)


def test_the_target_is_the_coming_days():
    assert [json.loads(b)["coming_day_target_kwh_per_hour"] for b in blocks().values()] == [10.0, 20.0, 30.0]


def test_each_hour_of_the_horizon_has_the_latest_forecast_issued_for_it_and_no_other():
    made = blocks()
    assert [r["hours_ahead"] for r in table(made[0], "forecasts")] == [6, 12, 24]  # nobody has forecast the others yet
    for step in (23, 47):
        rows = table(made[step], "forecasts")
        assert [r["hours_ahead"] for r in rows] == list(range(1, 25))
        leads = [6 if k <= 6 else 12 if k <= 12 else 24 for k in range(1, 25)]
        assert [r["outdoor_c"] for r in rows] == [-100.0 + step + k + n / 100 for k, n in zip(range(1, 25), leads)]
        shown = hours()[:step + 1]
        seen = np.array([s.observations[NAMES[0]][lane3.OUTDOOR] for s in shown])
        issued = {lead: np.array([s.observations[NAMES[0]][f"{lane3.OUTDOOR}_predicted_{i}"] for s in shown])
                  for i, lead in enumerate(lane3.LEADS, 1)}
        assert [r["outdoor_c"] for r in rows] == lane3.ahead(seen, issued, step, 24).tolist()  # as lane 3 reads them


def test_no_forecast_is_for_an_hour_after_the_run():
    rows = table(blocks(days=2)[23], "forecasts")
    assert [r["hours_ahead"] for r in rows] == list(range(1, 25))
    builder = li.InputBuilder(harness.RunInfo(NAMES, 30, information().equipment))
    for shown in hours()[:24]:
        builder.take(shown)
        if shown.step == 0:
            builder.block(HELD)
            builder.chose(1)
    assert [r["hours_ahead"] for r in table(builder.block(HELD), "forecasts")] == list(range(1, 7))


def test_hours_outside_the_band_are_counted_per_home_so_far_and_for_the_last_completed_day():
    def change(step, seen, targets):
        first, second = (seen[n] for n in NAMES)
        first["indoor_dry_bulb_temperature"] = {0: 19.99, 5: 24.01, 23: 24.5, 24: 19.0, 46: 25.0, 47: 25.0}.get(step, 20.0)
        second["indoor_dry_bulb_temperature"] = 24.0  # the limits themselves are inside

    made = blocks(change)
    columns = li.HOME_COLUMNS[-4:]
    assert [tuple(table(made[s], "homes")[0][c] for c in columns) for s in STEPS] == [
        (1, 0, None, None), (1, 2, 1, 2), (2, 4, 1, 2)]
    assert [tuple(table(made[s], "homes")[1][c] for c in columns) for s in STEPS] == [
        (0, 0, None, None), (0, 0, 0, 0), (0, 0, 0, 0)]
    history = table(made[47], "history")
    assert [r["home_hours_below_20_c"] for r in history] == [1, 1]
    assert [r["home_hours_above_24_c"] for r in history] == [2, 2]
    assert [r["homes_that_gained_hours_above_24_c"] for r in history] == [[1], [1]]


def test_sizes_and_stored_energy_are_as_they_were_given():
    row = table(blocks(lambda step, seen, targets: seen[NAMES[1]].update(electrical_storage_soc=step / 100))[23], "homes")[1]
    assert {k: row[k] for k in li.SIZES} == {"battery_kwh": 11.0, "battery_kw": 2.5, "heat_pump_kw": 4.0, "solar_kw": 5.0}
    assert row["battery_charge_fraction"] == 0.23


def test_a_line_of_history_is_what_the_scorer_and_the_run_say():
    made = blocks(branches=(7, 12, 1))
    assert json.loads(made[0])["history"] == [] and len(json.loads(made[23])["history"]) == 1
    for day, (line, branch) in enumerate(zip(table(made[47], "history"), (7, 12))):
        shown = hours()[day * 24:(day + 1) * 24]
        load = [math.fsum(max(o["net_electricity_consumption"], 0) for o in s.observations.values()) for s in shown]
        outdoor = [s.observations[NAMES[0]][lane3.OUTDOOR] for s in shown]
        assert line["cv_rmse_percent"] == scorer.cv_rmse(load, [10.0 * (day + 1)] * 24)
        assert (line["outdoor_c_lowest"], line["outdoor_c_highest"]) == (min(outdoor), max(outdoor))
        assert line["outdoor_c_mean"] == math.fsum(outdoor) / 24
        assert line["target_kwh_per_hour"] == 10.0 * (day + 1) and line["branch"] == branch
        assert (line["homes_held_by_margins"], line["homes_held_by_surprise"], line["homes_free"]) == (1, 0, 1)


def test_a_home_in_surplus_does_not_help_another_in_the_history():
    made = blocks(lambda step, seen, targets: seen[NAMES[0]].update(net_electricity_consumption=-50.0))
    load = [2.0 + t % 5 for t in range(24)]
    assert table(made[23], "history")[0]["cv_rmse_percent"] == scorer.cv_rmse(load, [10.0] * 24)


def test_every_step_is_taken_once_and_in_order_and_every_day_has_one_branch():
    shown, builder = hours(), li.InputBuilder(information())
    builder.take(shown[0])
    for wrong in (shown[0], shown[2]):
        with pytest.raises(ValueError, match="after step 0"):
            builder.take(wrong)
    with pytest.raises(ValueError, match="waiting"):
        builder.chose(1)
    builder.block(HELD)
    with pytest.raises(ValueError, match="exactly one branch"):
        builder.block(HELD)
    builder.chose(1)
    with pytest.raises(ValueError, match="waiting"):
        builder.chose(2)


# The information boundary

@pytest.mark.parametrize("decision", STEPS)
def test_observations_after_the_decision_step_and_targets_not_released_cannot_change_the_block(decision):
    def later(step, seen, targets):
        if step > decision:
            for o in seen.values():
                o.update({k: 77.0 for k in o})
            targets.update({d: 99.0 for d in targets if d > decision // 24 + 2})

    assert blocks(later)[decision] == blocks()[decision]
    assert all(later_block != plain for s, later_block, plain in zip(STEPS, blocks(later).values(), blocks().values())
               if s > decision)


def test_a_target_is_in_the_block_only_from_its_release_on():
    def third_day(step, seen, targets):
        targets.update({d: 99.0 for d in targets if d == 3})

    one, other = blocks(), blocks(third_day)
    assert [one[s] == other[s] for s in STEPS] == [True, True, False]
    assert json.loads(other[47])["coming_day_target_kwh_per_hour"] == 99.0


@pytest.mark.parametrize("name", [lane3.OUTDOOR, lane3.SUN])
def test_a_registered_forecast_is_available_as_soon_as_it_is_issued(name):
    def issued_at_23(step, seen, targets):
        if step == 23:
            for o in seen.values():
                o[f"{name}_predicted_1"] = 55.0

    one, other = blocks(), blocks(issued_at_23)
    assert one[0] == other[0] and one[23] != other[23]
    assert table(other[23], "forecasts")[5]["outdoor_c" if name == lane3.OUTDOOR else "direct_sun_w_per_m2"] == 55.0


def test_synthetic_holdout_rows_cannot_change_the_block():
    """The run ends at step 29 and the made up month goes on. At step 23 the 12 and 24 hour forecasts that are shown
    already describe hours after the run, and the block leaves those out."""
    def run_of_30_hours(holdout):
        builder = li.InputBuilder(harness.RunInfo(NAMES, 30, information().equipment))
        for shown in hours()[:24]:
            for o in shown.observations.values():
                for i, lead in enumerate(lane3.LEADS, 1):
                    if shown.step + lead >= 30:
                        o[f"{lane3.OUTDOOR}_predicted_{i}"] = o[f"{lane3.SUN}_predicted_{i}"] = holdout
            builder.take(shown)
            if shown.step == 0:
                builder.block(HELD)
                builder.chose(1)
        return builder.block(HELD)

    block = run_of_30_hours(-41.5)
    assert block == run_of_30_hours(17.25) and b"-41.5" not in block
    assert [r["hours_ahead"] for r in table(block, "forecasts")] == list(range(1, 7))


def test_files_with_holdout_rows_or_other_lanes_results_are_never_opened(tmp_path, monkeypatch):
    before = blocks()
    monkeypatch.setattr(harness, "RUNS", tmp_path)
    for text in ("one", "two"):
        for name in ("february.csv", "january_results.json", "lane1_a.jsonl", "lane3_a.jsonl"):
            (tmp_path / name).write_text(text)
        with monkeypatch.context() as patch:
            for owner, call in ((builtins, "open"), (io, "open"), (Path, "read_text"), (Path, "read_bytes")):
                patch.setattr(owner, call, lambda *a, **k: pytest.fail("the builder opened a file"))
            now = blocks()
        assert now == before


def test_the_builder_can_reach_neither_a_file_nor_the_simulator():
    text = (ROOT / "annex96" / "lane4_input.py").read_text(encoding="utf-8")
    found = {}
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            found.update({a.name: None for a in node.names})
        elif isinstance(node, ast.ImportFrom):
            found[node.module] = {a.name for a in node.names}
    assert set(found) == {"__future__", "hashlib", "json", "math", "dataclasses", "typing", "harness", "hindsight",
                          "lane3", "mpc", "scorer"}
    assert found["harness"] == {"day_of"} and found["hindsight"] == {"branches"}
    assert found["lane3"] == {"LEADS", "OUTDOOR", "SUN"} and found["mpc"] == {"HORIZON"}
    assert not any(word in text for word in ("open(", "read_text", "read_bytes", "lane_5_information", "environ"))
