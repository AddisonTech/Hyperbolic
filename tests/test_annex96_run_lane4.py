"""The tool for lane 4's offline checks: the replay, the first days and the proof, on made up homes. No simulator."""

import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(ROOT / "annex96" / "tools"), str(Path(__file__).parent)]

import annex96_hindsight_fakes as made_up  # noqa: E402
import harness  # noqa: E402
import lane4_spending as sp  # noqa: E402
import run_lane4 as tool  # noqa: E402
from annex96_lane4_fakes import THREE_DAYS, launcher, patch_the_harness  # noqa: E402
from lane4_advisor import StandIn  # noqa: E402
from lane3 import FROZEN, Lane3  # noqa: E402
from runner import Refused  # noqa: E402


@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    """Lane 3's own log of the made up month, and the proof against it."""
    folder = tmp_path_factory.mktemp("proof")
    with pytest.MonkeyPatch.context() as patch:
        patch_the_harness(patch)
        env, parameters = made_up.make()
        path = harness.run(Lane3(parameters, **FROZEN), folder / "lane3_a.jsonl", official=True, start=lambda: env)["path"]
        official = path, hashlib.sha256(path.read_bytes()).hexdigest()
        patch.setattr(tool.run_hindsight, "official", lambda lane: official)
        found = tool.prove("proof", launcher(), lambda: made_up.make()[0], parameters, folder, THREE_DAYS)
    return {"folder": folder, "official": official, "parameters": parameters, "found": found,
            "log": harness.read_log(path)}


@pytest.fixture(autouse=True)
def no_simulator(monkeypatch, ran):
    patch_the_harness(monkeypatch)
    monkeypatch.setattr(tool.run_hindsight, "official", lambda lane: ran["official"])


def test_a_stand_in_that_answers_branch_1_gives_lane_3s_log(ran):
    found = ran["found"]
    assert found["passed"] is True and found["official_log"]["passed"] is True and found["advisor_log"] == []
    assert found["official_log"]["fields_that_differ"] == []
    assert found["official_log"]["sha256_under_the_official_first_line"] == ran["official"][1]
    assert found["checks"]["scheduled_decisions"] == 3 and found["checks"]["fallbacks"] == 0


def test_the_proof_uses_the_forced_runs_comparison_as_it_is():
    text = (ROOT / "annex96" / "tools" / "run_lane4.py").read_text(encoding="utf-8")
    assert "run_hindsight.against_the_official_log(made[\"path\"], reference, sha)" in text
    assert "MAY_DIFFER" not in text and "isclose" not in text and "round(" not in text


def test_another_branch_does_not_pass(ran, tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "StandIn", lambda: StandIn((1, 9)))
    found = tool.prove("proof", launcher((1, 9)), lambda: made_up.make()[0], ran["parameters"], tmp_path, THREE_DAYS)
    assert found["passed"] is False and found["official_log"]["passed"] is False
    assert any("branch 1" in w for w in found["advisor_log"])


def test_a_fallback_to_branch_1_does_not_pass_for_the_stand_ins_answer(ran, tmp_path, monkeypatch):
    monkeypatch.setattr(tool, "StandIn", lambda: StandIn((1, "code_fence", "silent", 1)))
    found = tool.prove("proof", launcher((1, "code_fence", "silent", 1)), lambda: made_up.make()[0], ran["parameters"], tmp_path, THREE_DAYS)
    assert found["official_log"]["passed"] is True and found["passed"] is False  # the rows are the same all the same


def test_the_proof_needs_a_clean_tree_and_no_command_starts_with_the_key(monkeypatch):
    monkeypatch.setattr(harness, "code_state", lambda: ("0" * 40, False))
    monkeypatch.setattr(tool, "prove", lambda *a, **k: pytest.fail("the proof was run"))
    with pytest.raises(SystemExit, match="commit first"):
        tool.prove_command(None)
    monkeypatch.setenv("HYPERBOLIC_ANTHROPIC_KEY", "x")
    for command in (["replay"], ["prompts"], ["two_days"], ["prove"], ["paid", "development", "1", "1"],
                    ["clear_trip", "x"], ["allow_restart", "x", "x"], ["recover", "x"], ["input_size"]):
        with pytest.raises(Refused, match="without it"):
            tool.main(command)


@pytest.mark.parametrize("command", [["two_days"], ["prove"], ["paid", "development", "1", "1"]])
def test_what_asks_a_caller_is_only_started_by_the_launcher(monkeypatch, command):
    for name in ("prove", "first_days", "paid"):
        monkeypatch.setattr(tool, name, lambda *a, **k: pytest.fail("it was started"))
    with pytest.raises(SystemExit, match=f"lane4_launcher.py {command[0]}"):
        tool.main(command)


def test_the_replay_of_a_log_gives_the_inputs_of_the_run_itself(ran):
    replayed = tool.replay(ran["log"], ran["parameters"])
    live = {r["step"]: r["input_block"].encode() for r in tool.decisions(ran["folder"] / "proof.jsonl")}
    assert replayed["blocks"] == live and list(live) == [0, 23, 47]
    assert replayed["held_homes_that_differ"] == [] and replayed["hours_with_held_homes_compared"] == 71
    assert tool.against_the_scorer(replayed["blocks"], ran["log"]) == {
        "completed_days": 2, "home_days": 4, "differences": []}


def test_the_replay_uses_only_what_was_shown(ran):
    log = copy.deepcopy(ran["log"])
    for row in log["home_rows"]:
        for column in ("indoor_c", "outdoor_c", "battery_soc", "net_kwh", "net_floored_kwh", "heat_pump_kwh"):
            row[column] = -99.0  # what the simulator had
    for row in log["hour_rows"]:
        row["floored_kwh"] = row["signed_kwh"] = -99.0
    assert tool.replay(log, ran["parameters"])["blocks"] == tool.replay(ran["log"], ran["parameters"])["blocks"]


def test_the_last_hour_was_shown_to_nobody(ran):
    assert tool.terminal_hour(ran["log"]) == {"step": 71, "homes_with_an_observation": 0, "last_observed_step": 70}


def test_a_day_that_is_not_the_scorers_is_found(ran):
    blocks = tool.replay(ran["log"], ran["parameters"])["blocks"]

    def changed(change):
        said = json.loads(blocks[47])
        change(said)
        return tool.against_the_scorer({**blocks, 47: json.dumps(said).encode()}, ran["log"])["differences"]

    at, own = tool.HISTORY_COLUMNS.index, tool.HOME_COLUMNS.index
    assert "CV-RMSE of day 1" in changed(lambda s: s["history"][0].__setitem__(at("cv_rmse_percent"), 1.0))[0]
    assert "all homes" in changed(lambda s: s["history"][1].__setitem__(at("home_hours_above_24_c"), 99))[0]
    assert "so_far" in changed(lambda s: s["homes"][0].__setitem__(own("hours_below_20_c_so_far"), 99))[0]
    assert "last_completed" in changed(lambda s: s["homes"][1].__setitem__(own("hours_above_24_c_last_completed_day"), 99))[0]
    assert "history" in changed(lambda s: s["history"].pop())[0]


def test_the_first_days_keep_the_whole_horizon_and_stop_before_the_next_step(ran, tmp_path):
    env = made_up.make()[0]
    own = tool.branch_1(launcher(), tmp_path / "ledger.jsonl", THREE_DAYS)
    path = tool.first_days(own, tmp_path / "a.jsonl", 47, lambda: env, ran["parameters"])
    assert env.time_step == 47 and len(env.landed) == 47
    assert json.loads(tool.run_hindsight.split(path)[0])["steps"] == 72
    count = 48 * 3
    assert tool.rows_that_differ(path, ran["official"][0], count) == {"rows": count, "expected": count, "different": []}
    assert tool.not_branch_1_every_time(tool.decisions(path), [0, 23, 47]) == []
    assert own.purse.run is None and own.purse.states == {"a": sp.BETWEEN}  # broken off right after its last decision
    assert own.purse.runs["a"]["cut"]["cause"] == "error: Stopped"
    own.purse.close()


def test_one_other_byte_in_the_first_days_is_found(ran, tmp_path):
    path = tmp_path / "a.jsonl"
    lines = ran["official"][0].read_bytes().splitlines(keepends=True)[:145]
    lines[7] = lines[7].replace(b"0", b"1", 1)
    path.write_bytes(b"".join(lines))
    assert tool.rows_that_differ(path, ran["official"][0], 144)["different"] == [7]


def test_what_the_caller_was_sent_is_checked_against_the_log(ran):
    good = tool.decisions(ran["folder"] / "proof.jsonl")
    assert tool.not_branch_1_every_time(good, [0, 23, 47]) == []
    assert "other bytes" in tool.not_branch_1_every_time([{**good[0], "input_block": "{}"}, *good[1:]], [0, 23, 47])[0]
    assert "not exactly one call" in tool.not_branch_1_every_time(good[:-1], [0, 23, 47])[0]


def test_the_costs_of_a_stand_in_are_marked_as_simulated_and_kept_apart(ran):
    first = json.loads((ran["folder"] / "ledger.jsonl").read_text().splitlines()[0])
    assert first["stand_in"] is True and "simulated" in first["ledger"]
    assert tool.STAND_IN.parent.name == "lane4_stand_in"
