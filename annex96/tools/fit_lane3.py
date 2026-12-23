"""Fits lane 3's models to the January run logs, and checks them on days they have not seen (lane3_design.md, c, d, e).

    python annex96/tools/fit_lane3.py

Reads run logs only. No simulator, no model file, no data file. Writes two files of calculated numbers, with no rows
of data and no target values:

  lane3_model_check.json   everything fitted on days 1 to 21, tested on days 22 to 31
  lane3_parameters.json    the final fit, on all of January

A row is one home in one hour of one run. Rows whose numbers all repeat another run's in that hour count once.
"""

from __future__ import annotations

import hashlib
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "tools")]

import harness  # noqa: E402
import lane3  # noqa: E402
from january_checks import rounded  # noqa: E402
from mpc import HORIZON, Law  # noqa: E402
from scorer import HOURS  # noqa: E402

CHECK = HERE / "lane3_model_check.json"
SAME_AS_LANE_2 = 53  # this tuning run is the official lane 2 run again
OLD_LOGS = ["lane1_a", "lane2_a"] + [f"lane2_tuning_{i:02d}" for i in range(1, 61) if i != SAME_AS_LANE_2]
NEW_LOGS = [f"lane3_identification_{i}" for i in range(1, 5)]
WORKERS = 7
STEPS = 744
FIT_STEPS = 21 * HOURS  # days 1 to 21
BLOCKS = ((0, 10 * HOURS), (10 * HOURS, 21 * HOURS), (21 * HOURS, STEPS))
AHEAD = (1, 6, 24)
RIDGE = 1e-6
PERCENTILE = 95
EFFICIENCY_POINTS, POWER_POINTS = 11, 21
COLUMNS = {"indoor": "indoor_c", "heat": "obs_heating_demand", "electricity": "obs_heating_electricity_consumption",
           "charge": "battery_soc", "moved": "battery_kwh", "action": "battery_action_applied",
           "setpoint": "heating_setpoint_c", "request": "shown_thermostat_heating", "other": "other_load_kwh",
           "solar": "solar_generation_kwh", "outdoor": "obs_" + lane3.OUTDOOR, "sun": "obs_" + lane3.SUN,
           **{f"{n}_{lead}": f"obs_{name}_predicted_{i}" for n, name in (("outdoor", lane3.OUTDOOR), ("sun", lane3.SUN))
              for i, lead in enumerate(lane3.LEADS, 1)}}
SHARED = ("other", "solar", "setpoint", "outdoor", "sun")  # the same in every run


def read(name: str) -> dict:
    """The columns a fit needs, hours x homes.

    The last hour shows a controller nothing, so its observations are missing. Its heat pump electricity and outdoor
    temperature are in the log's own columns. It is hour 24, when there is no sun."""
    path = harness.RUNS / f"{name}.jsonl"
    log = harness.read_log(path)
    homes = log["header"]["homes"]
    out = {k: np.array([np.nan if r[c] is None else r[c] for r in log["home_rows"]], float).reshape(-1, len(homes))
           for k, c in COLUMNS.items()}
    own = {c: np.array([r[c] for r in log["home_rows"][-len(homes):]], float) for c in ("heat_pump_kwh", "outdoor_c")}
    out["electricity"][-1], out["outdoor"][-1] = own["heat_pump_kwh"], own["outdoor_c"]
    if out["sun"][HOURS - 1:-1:HOURS].any():
        raise SystemExit("there is sun in hour 24")
    out["sun"][-1] = 0.0
    return {"name": name, "homes": homes, "equipment": log["header"]["equipment"], "series": out,
            "target": np.array(log["target_kwh"]), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


class Data:
    """Every log as arrays: runs x hours x homes. Weather, loads, setpoints and targets once, since all runs share
    them. That is checked."""

    def __init__(self, logs: list[dict]):
        first = logs[0]
        if any(x["homes"] != first["homes"] or x["equipment"] != first["equipment"] for x in logs):
            raise SystemExit("the logs differ in homes or equipment")
        if len({x["sha256"] for x in logs}) != len(logs):
            raise SystemExit("one log is listed twice")
        self.names, self.homes = [x["name"] for x in logs], first["homes"]
        self.sha256 = {x["name"]: x["sha256"] for x in logs}
        for k in COLUMNS:
            setattr(self, k, np.stack([x["series"][k] for x in logs]))
        for k in SHARED + tuple(k for k in COLUMNS if k[-1].isdigit()):
            table = getattr(self, k)
            if not np.array_equal(table, np.broadcast_to(table[:1], table.shape), equal_nan=True):
                raise SystemExit(f"{k} differs between runs")
            setattr(self, k, table[0])
        if any(not np.array_equal(x["target"], first["target"]) for x in logs):
            raise SystemExit("the targets differ between runs")
        self.target = first["target"][::HOURS]
        self.outdoor, self.sun = self.outdoor[:, 0], self.sun[:, 0]
        self.forecasts = {n: {lead: getattr(self, f"{n}_{lead}")[:, 0] for lead in lane3.LEADS}
                          for n in ("outdoor", "sun")}
        self.size = {k: np.array([first["equipment"][h][k] for h in self.homes])
                     for k in first["equipment"][self.homes[0]]}
        # The last hour's heat from its electricity, by the exact law of each heat pump, fitted on days 1 to 21.
        for i in range(len(self.homes)):
            used, given = self.electricity[:, :FIT_STEPS, i], self.heat[:, :FIT_STEPS, i]
            law = fit_cop(np.broadcast_to(self.outdoor[:FIT_STEPS], used.shape).ravel(), used.ravel(), given.ravel())
            self.heat[:, -1, i] = self.electricity[:, -1, i] / (law[0] + law[1] * self.outdoor[-1])

    def runs(self, names: list[str]) -> np.ndarray:
        return np.array([self.names.index(n) for n in names])


def distinct(*columns: np.ndarray) -> np.ndarray:
    """Which rows to keep so that rows with the same numbers count once."""
    _, first = np.unique(np.column_stack(columns), axis=0, return_index=True)
    return np.sort(first)


def fit_cop(warm: np.ndarray, used: np.ndarray, given: np.ndarray) -> np.ndarray:
    """1 / COP as a constant and a slope on outdoor temperature."""
    keep = distinct(warm, used, given)
    keep = keep[used[keep] > 0.05]
    return np.linalg.lstsq(np.column_stack([np.ones(len(keep)), warm[keep]]), used[keep] / given[keep], rcond=None)[0]


def smooth_curve(place: np.ndarray, value: np.ndarray, points: int, usual: float) -> np.ndarray:
    """The curve through `points` even points from 0 to 1 that fits best. Points with no data lean on their
    neighbors, and a little on `usual`."""
    at = np.clip(place, 0, 1) * (points - 1)
    left = np.minimum(at.astype(int), points - 2)
    rows = np.zeros((len(place), points))
    rows[np.arange(len(place)), left], rows[np.arange(len(place)), left + 1] = 1 - (at - left), at - left
    join = 0.05 * np.diff(np.eye(points), axis=0)
    lean = 1e-4 * np.eye(points)
    return np.linalg.lstsq(np.vstack([rows, join, lean]),
                           np.concatenate([value, np.zeros(points - 1), np.full(points, 1e-4 * usual)]), rcond=None)[0]


def fit_thermostat(d: Data, runs: np.ndarray, last: int) -> dict:
    """The law's four numbers, from requests alone. Then every logged request is replayed as a check."""
    error = (d.setpoint - d.indoor[runs])[:, :min(last, STEPS - 1)]
    request = d.request[runs][:, :min(last, STEPS - 1)]
    after_rest = np.abs(error[:, :-1]) < 0.3  # surely inside the dead band, so the sum starts again
    e, u = error[:, 1:][after_rest], request[:, 1:][after_rest]
    # Inside the band nothing is ever asked for, so any error with a request is outside it. No request after a clear
    # one, with the home still cold, can only mean that the error is inside it.
    clear = (request[:, :-1] > 0.15) & (request[:, 1:] == 0) & (error[:, 1:] > 0)
    inside = max(e[(u == 0) & (e > 0)].max(), error[:, 1:][clear].max(initial=0.0))
    dead_band = round((inside + error[(request > 0) & (error > 0)].min()) / 2, 3)
    asking = (u > 0) & (u < 1)
    first = np.median(u[asking] / e[asking])  # kp + ki. The median, since the sum's limit binds in a few hours
    # Over 2 C cold for 11 hours: the sum is at its upper limit, even if it started at the lower one.
    long = np.stack([error[:, i:error.shape[1] - 10 + i] for i in range(11)])
    full = (long > 2).all(0)
    e, u = error[:, 10:][full], request[:, 10:][full]
    e, u = e[u < 1], u[u < 1]
    kp, top = np.linalg.lstsq(np.column_stack([e, np.ones(e.size)]), u, rcond=None)[0]  # kp and ki x limit
    kp, ki = round(float(kp), 6), round(float(first - kp), 6)
    out = {"kp": kp, "ki": ki, "dead_band": float(dead_band), "sum_limit": round(float(top) / ki, 4)}
    law, total, worst = Law(**out), np.zeros(error[:, 0].shape), 0.0
    for t in range(error.shape[1]):
        total, again = law.advance(total, error[:, t])
        worst = max(worst, float(np.abs(again - request[:, t]).max()))
    if worst > 1e-6:
        raise SystemExit(f"the thermostat's law is off by {worst}: {out}")
    return out


def fit_home(d: Data, runs: np.ndarray, i: int, allowed: np.ndarray) -> dict:
    """One home's temperature equation, heat pump and battery. `allowed`: the steps that may be used. A row is used
    only if every hour in it is allowed."""
    lags = lane3.LAGS
    t = np.array([t for t in range(lane3.FIRST_MODELLED_STEP, STEPS - 1) if allowed[t - lags:t + 1].all()])
    indoor, heat = d.indoor[runs][:, :, i], d.heat[runs][:, :, i]
    columns = [indoor[:, t - 1 - j] for j in range(lags)] + [heat[:, t - j] for j in range(lags)]
    weather = [d.outdoor[t - j] for j in range(lags)] + [d.sun[t - j] / 1000 for j in range(lags)] + [np.ones(len(t))]
    columns += [np.broadcast_to(x, columns[0].shape) for x in weather]
    x, y = np.stack(columns, -1).reshape(-1, len(columns)), indoor[:, t].ravel()
    keep = distinct(np.tile(t, len(runs)), x, y)
    x, y = x[keep], y[keep]
    scale = x.std(0)
    scale[-1] = 1.0
    z = x / scale
    w = np.linalg.solve(z.T @ z + RIDGE * len(y) * np.eye(z.shape[1]), z.T @ y) / scale
    rolled = np.zeros((lags, lags))
    rolled[0], rolled[1:, :-1] = w[:lags], np.eye(lags - 1)
    steady = w[lags:2 * lags].sum() / (1 - w[:lags].sum())

    hours = np.flatnonzero(allowed[:STEPS - 1])
    used, given = d.electricity[runs][:, hours, i].ravel(), heat[:, hours].ravel()
    warm = np.tile(d.outdoor[hours], len(runs))
    inverse_cop = fit_cop(warm, used, given)

    size, power = d.size["battery_kwh"][i], d.size["battery_kw"][i]
    lowest = 1 - d.size["battery_depth_of_discharge"][i]
    t = np.array([t for t in range(1, STEPS) if allowed[t - 1] and allowed[t]])
    before, after, moved, asked = (v.ravel() for v in (
        d.charge[runs][:, t - 1, i], d.charge[runs][:, t, i], d.moved[runs][:, t, i],
        d.action[runs][:, t - 1, i] * size))
    keep = distinct(before, after, moved, asked)
    before, after, moved, asked = before[keep], after[keep], moved[keep], asked[keep]
    idle = (np.abs(moved) < 1e-7) & (before > 0.05)
    loss = 1 - float(np.median(after[idle] / before[idle]))
    kept, whole = before * (1 - loss), np.abs(moved - asked) < 1e-4
    put, taken = whole & (moved > 0.05) & (after < 0.999), whole & (moved < -0.05) & (after > 1e-3)
    stored = (after - kept) * size
    efficiency = np.concatenate([stored[put] / moved[put], moved[taken] / stored[taken]])
    share = np.abs(np.concatenate([moved[put], moved[taken]])) / power
    # Cut short by the power curve, and not by a battery that is full or at its lowest charge.
    cut = ~whole & (np.abs(moved) > 0.02) & np.where(moved > 0, size * (1 - kept) - moved > 0.005 * size,
                                                     after > lowest + 0.02)
    most = smooth_curve(kept[cut], np.abs(moved[cut]) / power, POWER_POINTS, 0.9)
    return {
        "indoor": w[:lags].tolist(), "heat": w[lags:2 * lags].tolist(), "outdoor": w[2 * lags:3 * lags].tolist(),
        "sun": w[3 * lags:4 * lags].tolist(), "constant": float(w[-1]), "inverse_cop": inverse_cop.tolist(),
        "standby_loss": loss,
        "efficiency_by_power": smooth_curve(share, efficiency, EFFICIENCY_POINTS, 0.95).tolist(),
        "power_by_charge": np.clip(most, 0, 1).tolist(),
        "largest_eigenvalue": float(np.abs(np.linalg.eigvals(rolled)).max()), "steady_c_per_kwh": float(steady),
        "usable": bool(np.abs(np.linalg.eigvals(rolled)).max() < 1 and w[lags] > 0 and steady > 0),
        "error_high_c": [0.0] * HORIZON, "error_low_c": [0.0] * HORIZON,
    }


def fit(d: Data, runs: np.ndarray, allowed: np.ndarray) -> dict:
    """Everything lane 3 needs apart from its error sizes, from the allowed steps only."""
    last = int(np.flatnonzero(allowed).max()) + 1
    days = [day for day in range(STEPS // HOURS) if allowed[day * HOURS:(day + 1) * HOURS].all()]
    pairs = [(a, a + 1) for a in days if a + 1 in days]
    mean = d.outdoor.reshape(-1, HOURS)
    warmer = np.array([np.nanmean(mean[b]) - np.nanmean(mean[a]) for a, b in pairs])
    change = np.array([d.target[b] - d.target[a] for a, b in pairs])
    hours = np.flatnonzero(allowed[:STEPS - 1])
    sunny = d.sun[hours, None] / 1000 * d.size["solar_kw"]
    return {
        "thermostat": fit_thermostat(d, runs, last) if allowed[:last].all() else None,
        "target_slope": float(warmer @ change / (warmer @ warmer)),
        "solar_ratio": float((sunny * d.solar[hours]).sum() / (sunny ** 2).sum()),
        "homes": {h: fit_home(d, runs, i, allowed) for i, h in enumerate(d.homes)},
    }


def rolled(d: Data, runs: np.ndarray, parameters: dict, starts: np.ndarray, forecasts_only: bool) -> np.ndarray:
    """Predicted less observed indoor temperature: starts x runs x homes x hours ahead. Rolled on its own output, with
    the logged heating."""
    m = lane3.Models(parameters, d.homes)
    indoor, heat = d.indoor[runs], d.heat[runs]
    errors = np.zeros_like(indoor)
    for t in range(lane3.FIRST_MODELLED_STEP, int(starts.max()) + 1):
        errors[:, t] = indoor[:, t] - m.expected_now(indoor, heat, d.outdoor, d.sun, t)
    out = np.empty((len(starts), len(runs), len(d.homes), HORIZON))
    for n, now in enumerate(starts):
        if forecasts_only:
            outdoor, sun = (lane3.ahead(getattr(d, w), d.forecasts[w], now, HORIZON) for w in ("outdoor", "sun"))
        else:
            outdoor, sun = d.outdoor[now + 1:now + 1 + HORIZON], d.sun[now + 1:now + 1 + HORIZON]
        fixed = (m.weather_part(np.append(d.outdoor[now - 1:now + 1], outdoor), np.append(d.sun[now - 1:now + 1], sun))
                 + lane3.expected_error(errors, now, HORIZON))
        model = lane3.Temperature(m, indoor, heat, fixed, now)
        state = model.start()
        for k in range(HORIZON):
            state, value = model.step(state, k, heat[:, now + 1 + k])
            out[n, :, :, k] = value - indoor[:, now + 1 + k]
    return out


def rolled_battery(d: Data, runs: np.ndarray, parameters: dict, starts: np.ndarray) -> np.ndarray:
    """Predicted less observed charge, in percent of capacity, with the logged actions."""
    size = d.size
    battery = lane3.Battery(lane3.Models(parameters, d.homes), size["battery_kwh"], size["battery_kw"],
                            1 - size["battery_depth_of_discharge"])
    out = np.empty((len(starts), len(runs), len(d.homes), HORIZON))
    for n, now in enumerate(starts):
        state = battery.at(d.charge[runs, now])
        for k in range(HORIZON):
            state, charge, _ = battery.step(state, d.action[runs, now + k] * size["battery_kwh"])
            out[n, :, :, k] = (charge - d.charge[runs, now + 1 + k]) * 100
    return out


def once(errors: np.ndarray, observed: np.ndarray, starts: np.ndarray) -> list[np.ndarray]:
    """For each home, rows x hours ahead, with runs that repeat each other from a start counted once."""
    out = []
    for i in range(errors.shape[2]):
        rows = []
        for n, now in enumerate(starts):
            e = errors[n, :, i]
            rows.append(e[distinct(e, observed[:, now:now + 1 + HORIZON, i])])
        out.append(np.concatenate(rows))
    return out


def table(rows: list[np.ndarray], homes: list[str]) -> dict:
    """Mean absolute, root mean square and 95th percentile error for each home and horizon, the median and the worst."""
    out = {}
    for k in AHEAD:
        by_home = {h: {"mean_absolute": float(np.abs(r[:, k - 1]).mean()),
                       "root_mean_square": float(np.sqrt((r[:, k - 1] ** 2).mean())),
                       "percentile_95": float(np.percentile(np.abs(r[:, k - 1]), 95)), "rows": len(r)}
                   for h, r in zip(homes, rows)}
        size = {h: v["mean_absolute"] for h, v in by_home.items()}
        out[f"{k}_hours_ahead"] = {
            "median_home": {m: float(np.median([v[m] for v in by_home.values()]))
                            for m in ("mean_absolute", "root_mean_square", "percentile_95")},
            "worst_home": {"home": max(size, key=size.__getitem__), **by_home[max(size, key=size.__getitem__)]},
            "homes": by_home}
    return out


def error_sizes(d: Data, runs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """How far above and below the prediction each home comes out, 95th percentile by hours ahead. Each block of days
    is predicted by a fit on the other two."""
    parts = [[] for _ in d.homes]
    for first, last in BLOCKS:
        allowed = np.ones(STEPS, bool)
        allowed[first:last] = False
        parameters = {"homes": {h: fit_home(d, runs, i, allowed) for i, h in enumerate(d.homes)}}
        starts = np.arange(max(first, lane3.FIRST_MODELLED_STEP), min(last, STEPS - 1) - HORIZON)
        for part, rows in zip(parts, once(rolled(d, runs, parameters, starts, False), d.indoor[runs], starts)):
            part.append(rows)
    rows = [np.concatenate(p) for p in parts]
    return (np.array([np.maximum(np.percentile(-r, PERCENTILE, axis=0), 0) for r in rows]),
            np.array([np.maximum(np.percentile(r, PERCENTILE, axis=0), 0) for r in rows]))


def forecast_errors(d: Data, parameters: dict, starts: np.ndarray) -> dict:
    """Other load, solar and setpoints as lane 3 guesses them. kWh and C."""
    rows = {k: [] for k in ("other_load_kwh", "solar_kwh", "setpoint_c")}
    for now in starts:
        sun = lane3.ahead(d.sun, d.forecasts["sun"], now, HORIZON)
        seen = slice(now + 1, now + 1 + HORIZON)
        rows["other_load_kwh"].append(lane3.expected_other_load(d.other, now, HORIZON) - d.other[seen].T)
        rows["solar_kwh"].append(lane3.expected_solar(d.solar, d.sun, sun, d.size["solar_kw"],
                                                      parameters["solar_ratio"], now) - d.solar[seen].T)
        rows["setpoint_c"].append(lane3.expected_setpoint(d.setpoint, now, HORIZON) - d.setpoint[seen].T)
    out = {}
    for name, errors in rows.items():
        errors = np.stack(errors)
        out[name] = table([errors[:, i] for i in range(len(d.homes))], d.homes)
        if name != "setpoint_c":
            total = errors.sum(1)
            out[name]["neighborhood"] = {
                f"{k}_hours_ahead": {"mean_absolute": float(np.abs(total[:, k - 1]).mean()),
                                     "root_mean_square": float(np.sqrt((total[:, k - 1] ** 2).mean()))} for k in AHEAD}
    return out


def target_errors(d: Data, slope: float) -> dict:
    """The next day's target as lane 3 estimates it, for the targets of days 22 to 31. Percent of the real one."""
    guess, same = {}, []
    for day in range(21, 31):  # the day the estimate is made on, 1 is the first
        real = d.target[day]
        same.append((d.target[day - 1] / real - 1) * 100)
        for hour in range(HOURS - 1):  # at the last hour of the day it is released
            now = (day - 1) * HOURS + hour
            outdoor = lane3.ahead(d.outdoor, d.forecasts["outdoor"], now, HORIZON)
            targets = {x: float(d.target[x - 1]) for x in range(1, day + 1)}
            out, released = lane3.expected_targets(targets, d.outdoor, outdoor, slope, now)
            guess.setdefault(hour + 1, []).append((out[~released][0] / real - 1) * 100)

    def summary(errors):
        return {"mean_absolute_percent": float(np.abs(errors).mean()), "worst_percent": float(np.abs(errors).max())}

    return {"targets": len(same), "all_hours": summary([e for v in guess.values() for e in v]),
            "by_hour_of_day_made": {str(h): summary(guess[h]) for h in (1, 7, 13, 19, 23)},
            "keeping_today": summary(same)}


def check(d: Data) -> dict:
    """The model check. Every number it uses is fitted on days 1 to 21."""
    allowed = np.arange(STEPS) < FIT_STEPS
    starts = np.arange(FIT_STEPS, STEPS - HORIZON)
    old, new, every = d.runs(OLD_LOGS), d.runs(NEW_LOGS), d.runs(OLD_LOGS + NEW_LOGS)
    with_new, without = fit(d, every, allowed), fit(d, old, allowed)
    out = {"fitted_on": "days 1 to 21", "tested_on": "days 22 to 31", "starts": len(starts),
           "logs_in_the_fit": len(every), "thermostat": with_new["thermostat"]}
    groups = {"all_logs": (with_new, every), "lane_1_alone": (with_new, d.runs(["lane1_a"])),
              "identification_runs": (with_new, new), "identification_runs_when_not_in_the_fit": (without, new),
              "other_logs_when_identification_runs_not_in_the_fit": (without, old)}
    for way, forecasts_only in (("recorded_inputs", False), ("forecasts_only", True)):
        out[way] = {"indoor_c": {
            name: table(once(rolled(d, runs, p, starts, forecasts_only), d.indoor[runs], starts), d.homes)
            for name, (p, runs) in groups.items()}}
    # A battery has no weather or load among its inputs, so both ways are the same roll.
    battery = table(once(rolled_battery(d, every, with_new, starts), d.charge[every], starts), d.homes)
    out["recorded_inputs"]["battery_charge_percent"] = out["forecasts_only"]["battery_charge_percent"] = battery
    out["forecasts_only"].update(forecast_errors(d, with_new, starts))
    out["forecasts_only"]["next_day_target"] = target_errors(d, with_new["target_slope"])
    return out


def load() -> Data:
    names = OLD_LOGS + NEW_LOGS
    missing = [n for n in names if not (harness.RUNS / f"{n}.jsonl").exists()]
    if missing:
        raise SystemExit(f"missing logs: {', '.join(missing)}")
    with ProcessPoolExecutor(max_workers=WORKERS) as pool:
        return Data(list(pool.map(read, names)))


def main() -> int:
    d = load()
    content = check(d)
    CHECK.write_bytes((json.dumps(rounded(content), indent=1) + "\n").encode())
    every = d.runs(OLD_LOGS + NEW_LOGS)
    final = fit(d, every, np.ones(STEPS, bool))
    high, low = error_sizes(d, every)
    for i, h in enumerate(d.homes):
        final["homes"][h]["error_high_c"], final["homes"][h]["error_low_c"] = high[i].tolist(), low[i].tolist()
    final = {"fitted_on": "January, days 1 to 31", "logs_sha256": d.sha256, **final}
    lane3.PARAMETERS.write_bytes((json.dumps(final, indent=1) + "\n").encode())
    print(f"wrote {CHECK.name} and {lane3.PARAMETERS.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
