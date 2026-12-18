# Hyperbolic

**A month of building ops in an hour.**

[![CI](https://github.com/AddisonTech/Hyperbolic/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/AddisonTech/Hyperbolic/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-0.19.0-informational.svg)](CHANGELOG.md)
[![Live viewer](https://img.shields.io/badge/viewer-live-8b7ff0.svg)](https://addisontech.github.io/Hyperbolic/)

Claude makes the hourly supervisory calls on cooling, batteries and hot water for a simulated district in [CityLearn](https://github.com/citylearn-project/CityLearn), and a deterministic safety envelope checks every move before it reaches the building. Every result is scored by CityLearn's own KPI evaluation.

## A small model with the engineering beat a big model without it.

![Where the savings come from: cost saved against the no-control baseline on tuning July. Haiku with no rules 0.7 percent, Sonnet with no rules 5.4 percent, Haiku with the rules in words 7.2 percent, Haiku with the rules computed in code 8.0 percent, the v9 strategy scripted 8.0 percent.](docs/assets/ladder.png)

With no rules, Haiku cut cost by 0.7 percent and Sonnet by 5.4 percent. With the strategy's rules in words, Haiku cut it by 7.2 percent. With the rules computed in code and handed over as an action, Haiku cut it by 8.0 percent, level with the scripted strategy's 8.0 percent.

This is one tuning month, one run per prompt, on a month the strategy's numbers were chosen on; the numbers come from `hyperbolic months` and the recorded runs ([0.14.0](docs/HISTORY.md#version-0140-blind-mode), [0.15.0](docs/HISTORY.md#version-0150-rules-in-words)).

The biggest model did not find it on its own either. With no rules, Opus cut cost by 6.1 percent, 24.9 percent of the way from Sonnet's 5.4 to the scripted strategy's 8.0, the reading pre-registered as partial ([0.16.0](CHANGELOG.md#0160-2026-11-15)). The top model did worse on cost: with no rules, Fable cut it by 4.5 percent, below Opus and Sonnet, while flattening the load more than any run, the strategy included (ramping 0.651 against its 0.968, all-time peak 0.718 against 0.844). Read on cost, as pre-registered, it is no better than Opus ([0.17.0](CHANGELOG.md#0170-2026-11-26)):

| Tuning July | cost_total | cost saved | matches the v9 rules (all three devices) |
|---|---|---|---|
| Haiku, no rules | 0.992758 | 0.7% | 38.3% |
| Sonnet, no rules | 0.945797 | 5.4% | 37.8% |
| Opus, no rules (0.16.0) | 0.939348 | 6.1% | 38.1% |
| **Fable, no rules (0.17.0)** | **0.955448** | **4.5%** | **16.2%** |
| Haiku, rules in words | 0.927926 | 7.2% | |
| Haiku, rules computed in code | 0.919662 | 8.0% | |
| Sonnet, free to override the rules | 0.920084 | 8.0% | |
| v9 scripted | 0.919906 | 8.0% | |

## A data hall with faults: Claude lost to a fixed setpoint.

A second testbed ([docs/DATAHALL.md](docs/DATAHALL.md)): [SustainDC](https://github.com/HewlettPackard/dc-rl)'s data hall in New York for July, pinned to one commit, with two chiller trips, a hot spell and a load spike scripted the same for every run. Opus, blind, set the supply air every hour against a fixed 18.0 C baseline, under a score committed before either run ([0.18.0](CHANGELOG.md#0180-2026-12-02)):

| July, 744 hours | Baseline, 18.0 C | Opus, blind |
|---|---|---|
| Total facility energy | 1,089.6 MWh | 1,205.5 MWh (+10.64%) |
| Hours over the 27.0 C inlet limit | 3.5 | 8.0 |
| Hottest rack inlet | 47.1 C | 78.8 C |
| Faults handled worse than the baseline | | 4 of 4 |

Opus ran the hall warm, 21.5 to 21.6 C in 730 hours, the common practice for saving cooling. In SustainDC the servers draw more power at warmer inlets, so that used more energy, and it left no margin when the chillers tripped. One month, one run, on a simulator with scripted faults; spend $2.99.

## Holdout

Mean of three months (June, July and August, 2,205 hours) on Buildings 4, 5 and 6 of `citylearn_challenge_2023_phase_3_1`, which nothing was tuned on, scored once:

| CityLearn KPI (district) | baseline | 0.4.0 rule-based | Haiku v9 |
|---|---|---|---|
| cost_total | 1.0000 | 0.9731 | **0.9231** |
| carbon_emissions_total | 1.0000 | 0.9984 | **0.9544** |
| discomfort_proportion | 0.1294 | 0.1296 | **0.0279** |
| all_time_peak_average | 1.0000 | 0.9933 | **0.8902** |

Haiku v9 beats the baseline and the rule-based controller on every KPI in every month (unserved energy in outages tied at 0), and it stays within 0.0006 of its own scripted strategy without beating it overall: it is slightly behind on mean cost, emissions and the all-time peak. Every month and KPI: [docs/HOLDOUT_RESULTS.md](docs/HOLDOUT_RESULTS.md).

## Watch it run

![The replay viewer playing tuning July at 60x: the price strip and timeline, running cost, emissions and discomfort, indoor temperature, district grid draw and battery charge, and the agent's reason for each hour.](docs/assets/viewer.gif)

The live viewer replays the 0.15.0 Haiku v9 run on tuning July against the no-control baseline, hour by hour: [addisontech.github.io/Hyperbolic](https://addisontech.github.io/Hyperbolic/). To run one live on your own machine, see [Watch it live](docs/DESIGN.md#watch-it-live).

[Data Hall Live](https://addisontech.github.io/Hyperbolic/hall/) replays the 0.18.0 data hall month in 3D, with rack inlets, load, chillers, faults and alarms from the run and the baseline beside it, and the 0.16.0 Opus blind CityLearn run's real decisions and savings in an illustrative hall.

### Head to head

The Head to head mode on [Data Hall Live](https://addisontech.github.io/Hyperbolic/hall/) runs 2 to 4 controllers side by side on one clock, each in its own 3D hall, through the same scripted fault at the same minute, with a scoreboard (peak inlet, minutes above 27.0 C, energy, time to recover), trend charts, each lane's early warnings and recovery estimates, and per-scenario statistics.

- **Simulator.** A deterministic JavaScript hall in [docs/hall/sim](docs/hall/sim) (4 rows of 12 racks, 4 CRAHs, 2 duty chillers and a standby, an airflow zone grid), calibrated to the recorded SustainDC month and shared by the page and the Node tools.
- **Controllers.** Rule based, PID and MPC run live in the browser. Claude (claude-opus-5-5 setting supply air and fan speed every 2 minutes) and Hybrid (a PID loop every minute with Claude as supervisor every 10 minutes and on alarms) are recorded: every reply was saved, and the page replays the replies through the same prompt code, safety envelope and simulator, which reproduce each recorded result exactly. Claude never saw the fault schedule.
- **Faults.** Eight scenarios in [docs/hall/faults](docs/hall/faults): chiller trip, CRAH failure, rack load spike, utility loss, sensor drift, a cascade, a containment breach and a trip during a spike. Three more, held out from tuning the guard below, are in [docs/hall/faults_heldout](docs/hall/faults_heldout): condenser fouling, two CRAH failures 10 minutes apart and a stuck chilled water valve.
- **Inspector and recovery estimate.** A Why panel shows each lane's decision at the current minute (the rule that fired, PID terms, the MPC prediction and costs, or Claude's reply exactly as recorded), and a run exports as JSON or CSV. The page's recovery estimate uses only what the lane could know at that minute; over these five lanes and every seed of the eight scenarios its mean absolute error is 0.12 min (n 757) against 42.61 min (n 827) for the monitor estimate kept in the scores, though most of its estimates come once the hall is near its target (30 were made while it was still above).
- **Recording cost.** $79.87 of an $80 cap in API spend: 12,649 calls plus 1 test call, no retries, no invalid replies, for 116 Claude and 113 Hybrid runs ([spend.json](docs/hall/data/spend.json)).
- **Results.** MPC had the lowest mean peak inlet in seven of eight scenarios (rule based was lower on the rack load spike). Hybrid had a lower mean peak than Claude alone in seven of eight (not the utility loss), but both went above 27.0 C where MPC did not, for example a mean 14.1 (Claude) and 12.1 (Hybrid) minutes against 0 in the trip during a spike.

### Can a supervisor catch Claude losing in time?
Mostly not. Two versions, with the metrics, the rule and the split into tuning and held out scenarios [committed before any run](docs/hall/GUARD_PREREG.md):
- **Guard.** Claude's recorded decisions drive the hall. Once a minute a guard reads the projected time to the limit and runs MPC forward from the same state; when Claude is projected over 27.0 C within 10 minutes and MPC is not, live MPC takes over for the rest of the run. It removed 46.5% of Claude's minutes over the limit on the eight tuning scenarios and 30.0% on the three held out ones. The bar was half, so **it failed on both**. It made no run worse on minutes, but it took over too late in fast faults (34 of 62 handoffs), missed 27 runs, and took over 11 runs that were never over. It lost to plain MPC wherever Claude went over: by the time Claude looked in trouble, MPC from the same state often could not hold the hall either.
- **Self yield.** Claude could hand the hall to MPC at any decision. **It never did**, in 29 runs and 2,610 decisions, including runs where it was over the limit and MPC alone was not.

| Scenario | Claude runs | Claude, min over | MPC, min over | Guard, min over | Removed | Handoffs | False | Missed | Too late | Self yields | Self yield, min over |
|---|---|---|---|---|---|---|---|---|---|---|---|
| chiller_trip | 16 | 0.00 | 0.00 | 0.00 | never over | 1 | 1 | 0 | 0 | 0 of 3 | 0.00 |
| crah_failure | 15 | 2.96 | 0.00 | 2.96 | 0.0% | 0 | 0 | 15 | 0 | 0 of 3 | 3.19 |
| rack_load_spike | 15 | 1.80 | 0.00 | 1.80 | 0.0% | 15 | 0 | 0 | 15 | 0 of 3 | 1.84 |
| utility_loss | 14 | 2.01 | 1.42 | 2.01 | 0.0% | 14 | 0 | 0 | 14 | 0 of 3 | 2.11 |
| sensor_drift | 14 | 0.00 | 0.00 | 0.00 | never over | 2 | 2 | 0 | 0 | 0 of 2 | 0.00 |
| cascade | 14 | 0.74 | 0.00 | 0.34 | 53.6% | 14 | 8 | 0 | 2 | 0 of 2 | 0.00 |
| containment_breach | 14 | 2.46 | 0.00 | 2.46 | 0.0% | 2 | 0 | 12 | 2 | 0 of 2 | 2.50 |
| trip_during_spike | 14 | 14.06 | 0.00 | 3.11 | 77.8% | 14 | 0 | 0 | 1 | 0 of 2 | 15.63 |
| **All eight** | 116 | 2.94 | 0.17 | 1.57 | **46.5%** | 62 | 11 | 27 | 34 | 0 of 20 | 2.88 |
| condenser_fouling (held out) | 1 | 18.33 | 0.00 | 18.33 | 0.0% | 0 | 0 | 1 | 0 | 0 of 3 | 23.97 |
| double_crah_failure (held out) | 1 | 10.58 | 0.00 | 1.92 | 81.8% | 1 | 0 | 0 | 1 | 0 of 3 | 17.03 |
| stuck_valve (held out) | 1 | 0.00 | 0.00 | 0.00 | never over | 1 | 1 | 0 | 0 | 0 of 3 | 0.00 |
| **All three held out** | 3 | 9.64 | 0.00 | 6.75 | **30.0%** | 2 | 1 | 1 | 1 | 0 of 9 | 13.67 |

Mean minutes above 27.0 C per run; too late means at or after the moment Claude alone crossed. The held out rows rest on one Claude run and 3 self yield runs each. Recording cost $17.73 of an $18 cap ([spend_guard.json](docs/hall/data/spend_guard.json)). Peak inlets, energy and lead times: [docs/LIMITS.md](docs/LIMITS.md#guard-and-self-yield-on-the-head-to-head-hall-0190).

## How it works

```mermaid
flowchart LR
    A["CityLearn<br/>observations and forecasts"] --> B["Model<br/>one action per device<br/>per building"]
    B --> C["Safety envelope<br/>clamp or fallback"]
    C --> D["CityLearn<br/>simulates the hour"]
    D --> E["CityLearn<br/>scores the month"]
    C -.-> F["Run log and replay"]
```

### Why it is built this way

- **Deterministic code does the safety work.** The model never acts on the simulator directly. Plain Python checks every value against hard limits first.
- **The model only makes the supervisory call.** One action per device per building, once an hour. Everything below that is CityLearn's physics.
- **Every decision is logged and replayable.** Each run folder holds the full request, the raw reply, tokens, cost, every clamp and fallback with its reason, and every simulator state and outcome. `hyperbolic replay` re-runs the whole thing with zero model calls and zero simulator calls and checks it reproduces exactly.
- **Results are graded honestly.** KPIs come from `CityLearnEnv.evaluate()` on an official challenge dataset. The viewer states a loss as plainly as a win.
- **Nothing outside the machine.** Version 0.1.0 targeted the hosted BOPTEST service, which stopped starting tests. CityLearn runs locally and the dataset ships with the repository, so a run needs no server and no download.

## How this was tested

- **Pass or fail rules committed before the runs.** The acceptance rule or readings for 0.11.0, 0.13.0, 0.14.0, 0.15.0, 0.16.0 and 0.17.0 were written into the [CHANGELOG](CHANGELOG.md) and committed before the runs they judge.
- **Holdout sealed and scored once.** Its files are pinned by sha256 in [HOLDOUT.md](HOLDOUT.md), the tools refuse it without `--holdout-final`, and it was scored once, in 0.12.0.
- **Every hour replays exactly with zero model calls.** `hyperbolic replay` re-runs a recorded run from its files with no model or simulator calls and fails if any decision or action differs.
- **Total API spend for 0.13.0 to 0.15.0: $11.9488**, the sum of the nine recorded runs' costs ($11.948801), under the $15.00 cap. The release notes round each run first and give $11.9487.
- **API spend for 0.16.0: $10.8659**, the cost check and the Opus month ($10.865866), under its $25.00 hard stop, which the runner enforces before every call.
- **API spend for 0.17.0: $21.1552**, a test call, the cost check and the Fable month ($21.155238), under its $50.00 hard stop, enforced the same way.

## Run it

Python 3.10, 3.11 or 3.12 (CityLearn 3.0.2 needs numpy below 2, which has no Python 3.13 wheels).

CityLearn is installed with `--no-deps`. Its published pins (scikit-learn 1.2.2, openstudio, torchvision, doe_xstock) are only needed by optional features and would force a source build on Python 3.12. Hyperbolic's own dependencies are the packages CityLearn's simulation core imports.

### Windows (PowerShell, with a virtual environment)

```powershell
cd C:\path\to\Hyperbolic
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install --no-deps CityLearn==3.0.2
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m pytest -q

.\.venv\Scripts\python -m hyperbolic run --scripted --hours 24   # 24 hour dry run of the rule-based controller, no API calls
.\.venv\Scripts\python -m hyperbolic run --model haiku --budget 2.00   # key from HYPERBOLIC_ANTHROPIC_KEY or TRIAGE_ANTHROPIC_KEY
.\.venv\Scripts\python -m hyperbolic compare     # KPI table, rebuilds docs\data\viewer.json and viewer.js
```

### macOS or Linux

```bash
python -m pip install --no-deps CityLearn==3.0.2
python -m pip install -e ".[dev]"
export HYPERBOLIC_ANTHROPIC_KEY="your key"
python -m hyperbolic run && python -m hyperbolic compare
```

### Commands

| Command | What it does |
|---|---|
| `hyperbolic baseline` | Runs CityLearn's no-control reference. `--month` as for `run`. |
| `hyperbolic run` | Runs the supervisor through the envelope. `--model sonnet`, `--budget 5`, `--hours 24` for a short run, `--month tuning-06`, `tuning-07` or `tuning-08` for a month of the tuning set instead of the phase 2 month (`phase2`, the default), `--scripted` for the 0.4.0 rule-based controller with no API calls (prompt version 3 and the 0.4.0 envelope), `--scripted --prompt-version 4` or `5` for the version 4 or 5 strategy executed literally, `--scripted --prompt-version 6` for the version 5 strategy with the 0.8.0 trim hold, `--scripted --prompt-version 7`, `8` or `9` for the version 7, 8 or 9 strategy kept inside the envelope's ranges, `--inject-faults` with `--scripted` to exercise clamps and fallback, `--prompt-version 1` to `8` for the 0.2.0, 0.3.0, 0.4.0, 0.6.0, 0.7.0, 0.8.0, 0.9.0 or 0.10.0 prompt. `--month holdout-06`, `holdout-07` or `holdout-08` records a run on the sealed holdout without printing its KPIs (see [HOLDOUT.md](HOLDOUT.md)). Runs of two days or more need hours + 1 to be a whole number of days (for example 167 or 719), a limit of CityLearn 3.0.2's outage model. |
| `hyperbolic months` | Runs the baseline, the 0.4.0 rule-based controller and the scripted v7, v8 and v9 strategies on every month of the month set (the phase 2 month and the three tuning months), in parallel with no model calls, and prints each KPI per month and the mean. `--controllers`, `--months`, `--run RUN` (repeatable) to show a finished run at the month it was recorded on, `--out` for JSON. `--holdout-final --months holdout-06 holdout-07 holdout-08` is the one final scoring of the sealed holdout, on its own; without the flag a holdout month or run is refused. |
| `hyperbolic replay RUN_DIR` | Re-runs a saved run from its files with zero model or simulator calls and reports whether every decision and action matches. Exit code 1 if not. |
| `hyperbolic compare` | Pairs the latest baseline (from `runs/` or the committed `results/`) with the latest agent run (a live run wins over a scripted one), prints the KPIs and writes the viewer data. `--pair BASELINE AGENT` to choose, `--out` to write the viewer data elsewhere, `--against RUN` (repeatable) to print another finished run of the same length beside them, for example the rule-based controller; the viewer data is unchanged. A pair on the holdout is refused without `--holdout-final`. |
| `hyperbolic serve` | Live mode in the browser on 127.0.0.1 (see [Watch it live](docs/DESIGN.md#watch-it-live)). `--port 8765`, `--no-browser`. |

`python -m hyperbolic` works the same as `hyperbolic`. A full episode simulates in about 7 seconds; a live run takes as long as 719 model calls.

## Limits

- **Simulator only.** Beating CityLearn's reference is evidence worth investigating, not proof of field savings.
- **The reference is a modest bar.** No storage use and an ideal-load heat pump; any sensible battery schedule should beat it on cost.
- **On the holdout the agent adds nothing measurable over its strategy.** Haiku v9 is within 0.0006 of v9 scripted on every KPI and slightly behind it on mean cost, emissions and the all-time peak.
- **The experiments ran on one tuning month, with single runs.** 0.13.0 to 0.17.0 ran on tuning July, a month the strategy was tuned on, which favors it, and run-to-run spread was not measured.
- **Hourly supervision only.** One decision per hour, three devices per building.
- **The data hall is one month, one run, on a simulator, with scripted faults.** SustainDC's servers respond to inlet temperature far more than typical hardware, and its plant, standby and thermal mass are this testbed's assumptions.
- **Head to head is a simplified hall with small recorded samples.** Rule based, PID and MPC have 30 seeds per scenario; Claude has 14 to 16 recorded runs and Hybrid 13 to 18, uneven across scenarios because the budget ran out mid-round. The zone model is a coarse stand-in for real airflow, and every lane runs the same simulator, not a real site. The guard looks ahead in an exact copy of that simulator, which no real guard would have, and still failed its bar.

Every limit, with what each experiment does and does not show: [docs/LIMITS.md](docs/LIMITS.md).

## More

- [docs/HISTORY.md](docs/HISTORY.md): every release's results, from the first live run that tied the baseline.
- [docs/DESIGN.md](docs/DESIGN.md): the dataset, the baseline, what the agent sees, tuning, the safety envelope, model access and budget, the viewers and the tests.
- [docs/DATAHALL.md](docs/DATAHALL.md): the data hall testbed, what SustainDC models, what the testbed adds and what is not modeled.
- [HOLDOUT.md](HOLDOUT.md): the sealed holdout and its hashes.
- [CHANGELOG.md](CHANGELOG.md): every release, with each rule as it was committed before its runs.

**This is a simulator project.** Nothing here connects to a real building, BAS, or customer system.

## Credits and license

MIT, see `LICENSE`.

CityLearn is developed by the Intelligent Environments Laboratory and contributors and is distributed under the MIT license. The dataset in `hyperbolic/data/citylearn_challenge_2023_phase_2_local_evaluation` is copied unchanged from the CityLearn repository (tag v3.0.2); its license is in `hyperbolic/data/CITYLEARN_LICENSE.txt`. The tuning dataset in `scripts/tuning_data/citylearn_challenge_2023_phase_2_online_evaluation_1` and the holdout dataset in `holdout/citylearn_challenge_2023_phase_3_1` are copied unchanged from the same repository and tag, under the same license. Hyperbolic is not affiliated with the CityLearn project.

SustainDC (HewlettPackard/dc-rl, MIT license, Copyright (c) 2024 Hewlett Packard Enterprise) is not copied into this repository: `hyperbolic hall fetch` downloads the files the data hall testbed uses from commit `a92b4755aca560e34a98d14028dda629eb968482` into a cache folder and checks each against its recorded sha256. Its weather manager uses PsychroLib (MIT).
