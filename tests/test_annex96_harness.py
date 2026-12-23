"""The harness rules and the log, on a fake simulator. The exercise's simulator and data are not needed."""

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "annex96"), str(Path(__file__).parent)]

import harness as hs  # noqa: E402
from annex96_fakes import FakeEnv, FakeHome, FakeThermostat  # noqa: E402
from lane1 import Lane1  # noqa: E402


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    monkeypatch.setattr(hs, "installed_packages", lambda: {"made-up": "1.0"})
    monkeypatch.setattr(hs, "code_state", lambda: ("c" * 40, True))
    monkeypatch.setattr(hs, "build_thermostat", FakeThermostat)


class Probe:
    """Keeps everything it is shown and asks for the same actions every hour."""

    lane, needs_thermostat, settings = 2, True, {"made_up": 1.5}

    def __init__(self, battery=0.0, heating=0.2, change=None):
        self.battery, self.heating, self.change, self.seen = battery, heating, change, []

    def start(self, info):
        self.info = info

    def act(self, shown):
        self.seen.append(shown)
        if self.change:
            self.change(shown, self.info)
        return hs.Decision({h: self.battery for h in self.info.homes}, {h: self.heating for h in self.info.homes})


def run(controller, tmp_path, env=None, name="run.jsonl", **kwargs):
    env = env or FakeEnv()
    return hs.run(controller, tmp_path / name, start=lambda: env, **kwargs), env


def test_a_target_is_released_at_the_last_step_of_the_day_before(tmp_path):
    probe = Probe()
    run(probe, tmp_path, FakeEnv(days=3))
    shown = [s.targets for s in probe.seen]
    assert [s.step for s in probe.seen] == list(range(71))  # nobody is asked at the last step
    assert all(t == {1: 10.0} for t in shown[:23])
    assert all(t == {1: 10.0, 2: 20.0} for t in shown[23:47])
    assert all(t == {1: 10.0, 2: 20.0, 3: 30.0} for t in shown[47:])


def test_the_last_step_has_no_next_target():
    with pytest.raises(ValueError, match="no next hour"):
        hs.released_targets([10.0] * 24, 23)


def plain(value):
    """True if the value and everything in it is a plain number, string, None, dict or tuple."""
    if isinstance(value, dict):
        return all(plain(k) and plain(v) for k, v in value.items())
    if isinstance(value, tuple):
        return all(plain(v) for v in value)
    return value is None or type(value) in (int, float, str)


def test_a_controller_gets_plain_data_and_not_the_environment(tmp_path):
    probe = Probe()
    run(probe, tmp_path)
    assert plain(vars(probe.info)) and probe.info.lane_5_information is None
    assert all(plain(vars(s)) for s in probe.seen)
    assert set(vars(probe.seen[0])) == {"step", "observations", "targets", "thermostat"}
    assert not any("target" in name for s in probe.seen for o in s.observations.values() for name in o)


def test_a_controller_cannot_change_the_run_through_what_it_is_shown(tmp_path):
    def vandal(shown, info):
        for o in shown.observations.values():
            o.update(net_electricity_consumption=1e6, electrical_storage_soc=9.0)
        shown.targets[31] = 1.0
        shown.thermostat.clear()
        for e in info.equipment.values():
            e["battery_kwh"] = 1.0

    a, _ = run(Probe(battery=-0.25), tmp_path, name="a")
    b, _ = run(Probe(battery=-0.25, change=vandal), tmp_path, name="b")
    assert a["sha256"] == b["sha256"]


def test_the_envelope_leaves_out_the_batterys_own_part():
    equipment = {"battery_kwh": 10.0, "battery_kw": 5.0}

    def applied(asked, net, battery):
        return hs.envelope(asked, {"net_electricity_consumption": net,
                                   "electrical_storage_electricity_consumption": battery}, equipment)

    assert applied(-0.4, 5.0, 0.0) == -0.4  # 4 kWh against a load of 5
    assert applied(-0.4, 3.0, 0.0) == -0.3  # cut to the load
    assert applied(-0.4, 4.0, 3.0) == pytest.approx(-0.1)  # charging 3 on a load of 1: only 1 can go back out
    assert applied(-0.4, 1.0, -2.0) == pytest.approx(-0.3)  # discharging 2 on a load of 3
    assert applied(-0.4, -2.0, 0.0) == 0.0  # a home in surplus
    assert applied(-0.9, 9.0, 0.0) == -0.5  # rated power
    assert applied(0.9, -2.0, 0.0) == 0.5 and applied(0.2, 0.0, 0.0) == 0.2  # charging is not the envelope's business
    assert hs.envelope(-1.0, {"net_electricity_consumption": 1.0, "electrical_storage_electricity_consumption": 0.0},
                       {"battery_kwh": 0.0, "battery_kw": 0.0}) == 0.0


def test_the_envelope_is_applied_to_every_home_and_both_actions_are_kept(tmp_path):
    result, env = run(Probe(battery=-0.25, heating=1.5), tmp_path)
    rows = hs.read_log(result["path"])["home_rows"]
    cut = 0
    for r in rows[:-2]:
        load = max(r["obs_net_electricity_consumption"] - r["obs_electrical_storage_electricity_consumption"], 0.0)
        assert r["battery_action_requested"] == -0.25 and r["heating_action_requested"] == 1.5
        assert r["battery_action_applied"] == pytest.approx(-min(0.25, load / 10.0)) and r["heating_action_applied"] == 1.0
        cut += r["battery_action_applied"] > -0.25
    assert cut > 0
    assert [a for hour in env.landed for a in hour] == [
        [r["battery_action_applied"], r["heating_action_applied"]] for r in rows[:-2]]


def test_the_first_hour_is_the_same_whatever_the_controller_does(tmp_path):
    first = []
    for n, probe in enumerate((Probe(), Probe(battery=0.25, heating=1.0))):
        log = hs.read_log(run(probe, tmp_path, name=str(n))[0]["path"])
        skip = [c for c in log["home_rows"][0] if "action" in c]
        first.append(([{k: v for k, v in r.items() if k not in skip} for r in log["home_rows"][:2]],
                      log["hour_rows"][0]))
        assert log["hour_rows"][1] != first[0][1]
    assert first[0] == first[1]
    # It is scored: 48 hours, the first included.
    assert hs.score_from_log(tmp_path / "0")["scored_hours"] == 48


def test_the_same_run_gives_the_same_bytes_and_a_log_is_never_overwritten(tmp_path):
    a, _ = run(Lane1(), tmp_path, name="a")
    b, _ = run(Lane1(), tmp_path, name="b")
    assert (tmp_path / "a").read_bytes() == (tmp_path / "b").read_bytes()
    assert a["sha256"] == hashlib.sha256((tmp_path / "b").read_bytes()).hexdigest() == b["sha256"]
    with pytest.raises(FileExistsError):
        run(Lane1(), tmp_path, name="a")


def test_the_score_from_the_log_is_the_live_score(tmp_path):
    result, _ = run(Probe(battery=0.1, heating=0.37), tmp_path, official=True)
    assert hs.score_from_log(result["path"]) == result["score"]
    log = hs.read_log(result["path"])
    assert log["run"] == result["run"] and log["setpoint_c"] == result["setpoint_c"]


def test_lane_1_is_the_thermostat_with_an_idle_battery(tmp_path):
    result, _ = run(Lane1(), tmp_path)
    log = hs.read_log(result["path"])
    assert all(r["battery_action_requested"] == r["battery_action_applied"] == r["battery_kwh"] == 0.0
               and r["heating_action_applied"] == r["shown_thermostat_heating"] for r in log["home_rows"][:-2])
    assert log["header"]["settings"]["kp"] == 0.01 and log["header"]["settings"]["ki"] == 0.05


def test_every_log_has_the_same_shape(tmp_path):
    result, _ = run(Probe(), tmp_path, run_number=3)
    lines = [json.loads(line) for line in result["path"].read_text().splitlines()]
    header = lines[0]
    assert (header["lane"], header["run"], header["code_commit"], header["clean_tree"]) == (2, 3, "c" * 40, True)
    assert header["settings"] == {"made_up": 1.5} and header["equipment"]["b"]["battery_charge_at_start"] == 0.5
    assert len(lines) == 1 + 48 * 3
    assert {len(r) for r in lines[1:] if len(r) == len(header["hour_columns"])} == {27}
    hour = dict(zip(header["hour_columns"], lines[3]))
    assert hour["target_days_shown"] == "1-1" and hour["target_kwh"] == 10.0
    assert all(hour[c] is None for c in hs.EVENT_COLUMNS)  # there, and empty for lanes without them
    last = dict(zip(header["home_columns"], lines[-2]))
    assert last["battery_action_applied"] is None and last["obs_hour"] is None and last["net_kwh"] is not None


def test_events_reach_the_log_and_solve_times_only_the_timing_file(tmp_path):
    class Solver(Probe):
        def __init__(self, seconds):
            super().__init__()
            self.seconds = seconds

        def act(self, shown):
            d = super().act(shown)
            return hs.Decision(d.battery, d.heating, {"solve_status": "optimal"}, self.seconds)

    fast, slow = (run(Solver(s), tmp_path, name=f"{s}.jsonl")[0] for s in (0.25, 7.5))
    rows = hs.read_log(fast["path"])["hour_rows"]
    assert rows[0]["solve_status"] == "optimal" and rows[-1]["solve_status"] is None
    # The clock does not touch the log. It is all in the file beside it, one row an hour.
    assert fast["sha256"] == slow["sha256"] and "seconds" not in fast["path"].read_text()
    header, *times = [json.loads(line) for line in (tmp_path / "7.5.timing.jsonl").read_text().splitlines()]
    assert header == {"log": "7.5.jsonl", "columns": ["step", "solve_seconds"]}
    assert times == [[t, 7.5] for t in range(47)] + [[47, None]]


@pytest.mark.parametrize("battery, heating, message", [
    (float("nan"), 0.0, "battery: an action is not a finite number"),
    (0.0, float("inf"), "heating: an action is not a finite number"),
])
def test_a_broken_action_stops_the_run(tmp_path, battery, heating, message):
    with pytest.raises(ValueError, match=message):
        run(Probe(battery, heating), tmp_path)


def test_a_missing_home_stops_the_run():
    with pytest.raises(ValueError, match="not for exactly the 2 homes"):
        hs.checked({"a": 0.0}, ("a", "b"), "battery")


def test_official_runs_need_a_clean_tree(tmp_path, monkeypatch):
    monkeypatch.setattr(hs, "code_state", lambda: ("c" * 40, False))
    with pytest.raises(hs.runner.Refused, match="clean tree"):
        run(Lane1(), tmp_path, official=True)
    result, _ = run(Lane1(), tmp_path)
    assert result["clean_tree"] is False and hs.read_log(result["path"])["header"]["clean_tree"] is False


def test_logs_stay_outside_the_repository():
    with pytest.raises(hs.runner.Refused, match="outside the repository"):
        hs.run(Lane1(), ROOT / "annex96" / "log.jsonl", start=FakeEnv)
    assert not (ROOT / "annex96" / "log.jsonl").exists()


def test_packages_have_to_be_the_listed_ones(tmp_path, monkeypatch):
    monkeypatch.undo()
    found = {d.metadata["Name"]: d.version for d in hs.importlib.metadata.distributions()}
    listing = tmp_path / "environment.txt"
    listing.write_text("\n".join(f"{n}=={v}" for n, v in found.items() if n.lower() not in ("pip", "wheel", "setuptools")))
    hs.installed_packages(listing)
    listing.write_text(listing.read_text().replace("==", "==0.", 1))
    with pytest.raises(hs.runner.Refused, match="differ from environment.txt"):
        hs.installed_packages(listing)


def test_parts_that_do_not_add_up_stop_the_run():
    home = FakeHome("a", 24)
    home.net_electricity_consumption[0] += 0.5
    with pytest.raises(RuntimeError, match="add up"):
        hs.home_state(home, 0)
