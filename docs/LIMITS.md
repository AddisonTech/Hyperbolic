# Honest limits

The front page lists the ones that matter most. The data hall limits are new in 0.18.0 and the guard and self yield limits in 0.19.0; the CityLearn limits are word for word as they stood in the README up to 0.15.0.

## The data hall testbed (0.18.0)

- **One month, one run.** The data hall result is a single Opus month (blind, hall prompt version 1) against a fixed 18.0 C baseline on July in New York. Run-to-run spread was not measured, and no other model, month or location was run.
- **A simulator.** SustainDC's data center model, pinned to commit `a92b4755aca560e34a98d14028dda629eb968482`. It is not a model of any real site, and beating or losing to its baseline is evidence about this simulator, not about a real hall.
- **Scripted faults.** Two chiller trips, a hot spell and a load spike, fixed before any run and the same for both runs. Their times and sizes are this testbed's choices, and the model saw each only once it had happened.
- **SustainDC's servers draw markedly more power at warmer inlets** (about 21 percent more IT power at a 21.6 C setpoint than at 15.0 C), far more than typical hardware. In this simulator a colder hall uses less total energy, the opposite of common practice, and the Opus run lost mostly because it ran the hall warm. On hardware with a weaker response the same setpoints would read differently.
- **The plant, standby and thermal mass are assumptions.** SustainDC has no capacity limit or thermal dynamics; the testbed adds two duty chillers and a standby that starts in 30 minutes, and one lumped thermal mass of 120 MJ/K. The size of every limit break in the faults rests on them.
- **Not modeled:** airflow, recirculation and hot spots between racks (the racks of a row share one inlet temperature), server throttling or shutdown at high inlet temperature (an inlet of 78.8 C is reported as it is), humidity, economizers, storage, and moving or shedding IT load. The supervisor's only lever is the supply air setpoint, once an hour.
- **The recovery time counts a supply air still falling to a just lowered setpoint as not yet recovered.** Seen in the free scripted check before the model run and kept as committed; it decided no reading in the Opus run.
- **The page maps SustainDC's 20 racks onto the scene's 48.** Each SustainDC rack is drawn as 2 or 3 neighboring racks and every rack of a row shows the row's inlet. The building, airflow particles, pipe flow, lights and camera are illustrative.

## Guard and self yield on the head to head hall (0.19.0)

What was tested: whether a supervisor can catch Claude losing the hall and hand it to MPC in time, forced (the guard) or by Claude's own choice (self yield), on eight scenarios the guard was tuned on and three held out ones. Rule, metrics, thresholds and record of runs: [hall/GUARD_PREREG.md](hall/GUARD_PREREG.md). The guard removed 46.5% of Claude's minutes over the limit on the eight (116 runs) and 30.0% on the held out three (3 runs), under the half set as the bar both times. Claude yielded in 0 of 29 runs.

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

Lead is minutes from the handoff to the moment Claude alone crossed; negative means the handoff came after. The last column is self yield on the seeds that also have a Claude alone run.

| Scenario | Peak inlet, Claude / MPC / Guard, C | Energy, Claude / MPC / Guard, kWh | Mean handoff minute | Mean lead, min | Peak inlet, Self yield, C | Energy, Self yield, kWh | Same seeds, Claude / Self yield, min over |
|---|---|---|---|---|---|---|---|
| chiller_trip | 25.5 / 22.8 / 25.4 | 6401 / 5873 / 6372 | 15.0 | - | 25.2 | 6364 | 3: 0.00 / 0.00 |
| crah_failure | 30.6 / 25.8 / 30.6 | 5976 / 5664 / 5976 | - | - | 30.9 | 5959 | 3: 3.11 / 3.19 |
| rack_load_spike | 28.8 / 25.5 / 28.8 | 5453 / 5150 / 5167 | 30.5 | -9.8 (n 15) | 28.8 | 5442 | 3: 1.86 / 1.84 |
| utility_loss | 34.9 / 33.0 / 34.9 | 5209 / 4868 / 4896 | 23.0 | -2.8 (n 14) | 34.9 | 5210 | 3: 2.00 / 2.11 |
| sensor_drift | 26.2 / 22.8 / 26.1 | 5252 / 4768 / 5202 | 37.0 | - | 26.2 | 5239 | 2: 0.00 / 0.00 |
| cascade | 26.9 / 23.9 / 26.9 | 6264 / 5904 / 6051 | 44.7 | 5.4 (n 6) | 26.8 | 6264 | 2: 1.13 / 0.00 |
| containment_breach | 28.7 / 26.6 / 28.7 | 5039 / 4917 / 5039 | 178.0 | -157.4 (n 2) | 28.7 | 5021 | 2: 2.42 / 2.50 |
| trip_during_spike | 28.7 / 24.9 / 26.9 | 7245 / 6863 / 7082 | 38.2 | 58.6 (n 14) | 28.9 | 7280 | 2: 15.17 / 15.63 |
| **All eight** | 28.8 / 25.6 / 28.5 | 5862 / 5506 / 5732 | 38.5 | 6.9 (n 51) | 29.0 | 5827 | 20: 2.92 / 2.88 |
| condenser_fouling (held out) | 29.4 / 23.5 / 29.4 | 6223 / 5623 / 6223 | - | - | 30.2 | 6293 | 1: 18.33 / 19.58 |
| double_crah_failure (held out) | 29.7 / 26.5 / 29.7 | 4408 / 4332 / 4358 | 31.0 | -10.3 (n 1) | 29.2 | 4469 | 1: 10.58 / 1.67 |
| stuck_valve (held out) | 26.0 / 22.8 / 25.8 | 5080 / 4730 / 4875 | 79.0 | - | 26.1 | 5109 | 1: 0.00 / 0.00 |
| **All three held out** | 28.4 / 24.3 / 28.3 | 5237 / 4895 / 5152 | 55.0 | -10.3 (n 1) | 28.5 | 5290 | 3: 9.64 / 7.08 |

- **Held out means little at this size.** One Claude run on each held out scenario, so the guard's held out figure is three runs, and one of them (two CRAH failures) supplies all of what it removed.
- **The guard's look ahead is better than a real one.** It runs MPC in an exact copy of the simulated hall, from its true state, with the faults in effect held as they are, including ones no alarm has reported. A real guard would have a fitted model and sensor readings. Only the future is hidden from it: the fault schedule, Claude's later replies, and the weather and load noise.
- **By the time Claude looks in trouble, MPC often cannot save the hall either.** The guard acts only if MPC is projected to hold it. On condenser fouling the limit first came within 10 minutes at minute 120, and MPC from that state was already projected to reach 27.5 C; the same happened on seed 1 of the trip during a spike. MPC alone stays under in both because it runs the hall colder from the start, which no late handoff can give back. In a CRAH failure or a containment breach the limit is crossed within a minute of the fault, before the guard's next look.
- **Faults are held as they are in the look ahead.** It assumes no repair, and no standby beyond timers already running, so it can be too gloomy near the end of a fault.
- **Wider windows were not adopted.** Looked at after the fact, a 60 minute window removes 94 percent on the tuning runs, but only by taking over in all 116 of them, which is MPC alone. It was not used to pick thresholds.
- **MPC is a favorable fallback.** Its model was fitted to this simulator. The guard can hand over only to MPC and only one way; a guard with another fallback, or one that hands back, was not tested.
- **Self yield is one prompt.** Version 1, low effort, one model. The prompt says what MPC is and that yielding is final, and not how either has scored. Claude's stated reasons sometimes doubted MPC's linear model in a degraded hall; whether other wording, or showing past results, would change that was not tested.
- **Self yield against Claude alone is not run for run.** They are separate recordings with separate decisions, so small differences between them are noise. Runs per scenario are 3 or 2, uneven because the budget ran out mid-round.
- **Two fault kinds are simple stand-ins.** Fouling is a straight line loss of running chiller capacity; the stuck valve is a cap on water flow shared evenly by the running units. Neither models the condenser, pressures or pumps.
- **Not modeled:** a person in the loop, delay or disturbance at the handoff, a controller or sensor failing during it, the guard itself failing, and everything the hall already leaves out (see the head to head notes in the README).

## CityLearn


- **Simulator only.** CityLearn models buildings with data-driven load profiles and an LSTM for indoor temperature. Beating its reference is evidence worth investigating, not proof of field savings.
- **The rule-based check is not a model result.** It shows the action path can beat the reference and sets the bar for the agent. In 0.3.0 the live agent beat the baseline on cost only and did not beat the rule-based check. In 0.4.0 it beat the rule-based check on daily peak, ramping and load factor but not on cost or emissions. In 0.6.0 it beat it on every one of those. In 0.8.0 it beat it on every KPI except unserved energy in outages, by 0.0006. In 0.9.0 it beat or tied it on every KPI except hot-side discomfort, by 0.0005. In 0.10.0 it beat it on every KPI in every one of the four months of the month set, with unserved energy in outages tied. On the holdout (0.12.0) it beat it on every KPI in every month, with unserved energy tied at 0. From 0.6.0 the rule-based check is frozen at its 0.4.0 settings so the bar does not move.
- **The scripted version 4 and 5 strategies are not model results either.** They show that the strategy the agent is given beats the rule-based controller when followed literally. A live model reads the same strategy and may follow it more or less closely.
- **The peak limiter uses this hour's load.** It reads the draw CityLearn is about to simulate for this hour (plug load, solar, hot water demand, cooling), the equivalent of a meter reading in a real building. The forecast of the day's peak is built only from past days. The agent itself sees only the same values the limiter uses, never the rest of the day.
- **Ramping is a sum of rises, against CityLearn's own reference.** Smoothing that only spreads a rise over more hours does not lower it, which is why the trims are held rather than tapered. The denominator is built inside each run, so an agent's actions in an outage hour can move it (see [Version 0.8.0](HISTORY.md#version-080)). The remaining up-ramp is mostly the baseline's own evening rise and the end of the top-price discharge.
- **The live agent does not carry a plan from hour to hour.** Each hour is a separate call. In 0.7.0 it was asked to hold cooling trims across hours and broke that in 142 of 237 trim ends (the scripted strategy: 4 of 167). From 0.8.0 the envelope holds them in code, and in the 0.8.0 live month it clamped the agent's cooling 345 times in 292 of 719 hours, 250 of them on `null` replies the prompt said would keep the trim. Version 7 shows the allowed range instead. In the 0.9.0 live month the agent sent `strategy_battery` in 2,150 of 2,157 building-hours but started almost none of the trims the strategy calls for, so version 8 shows the cooling as a number too. Its battery use is still the agent's own: in 0.7.0 that, not the trims, is what raised ramping above 0.6.0.
- **The 0.8.0 estimates were not live results.** The 0.7.0 replies sent through the 0.8.0 rules are fixed, so they cannot react to what the hold changed, and they do not include the version 6 prompt. The live month came in lower on ramping than that estimate (1.0076 against 1.0249); this release does not split how much of that is the hold and how much the prompt.
- **The 0.10.0 estimates are not live results.** They fill the version 8 strategy into the 0.9.0 live replies, which were written for the version 7 prompt and cannot react to what changed. The month set's scripted columns are not model results either. The live months that followed came in close to the scripted v8 strategy (mean cost 0.9122 against 0.9087).
- **The phase 2 month is no longer a clean holdout.** The warm-room cooling's outage exception and the selection rule were set after looking at it, so from 0.10.0 the three tuning months are the cleaner evidence. In 0.11.0 the version 9 search ran on all four months, so none of them is held out any more.
- **The holdout is the closest available, not a clean one.** Buildings 4 to 6 of phase 3 set 1 are new buildings (loads, occupancy, LSTM models, batteries, heat pumps) on the tuning months' weather, tariff and carbon intensity, so a good result there says the agent and strategy carry to other buildings, not to another climate or price structure. The seal keeps the project's tools from scoring it by accident; a run's `result.json` still holds its KPIs. The live months were run and scored on 2026-10-23 and published in 0.12.0, and no outage happened in any of them, so the holdout does not test outage handling.
- **On the holdout the agent adds nothing measurable over its strategy.** Haiku v9 is within 0.0006 of v9 scripted on every KPI in every month and slightly behind it on mean cost, emissions and the all-time peak. The holdout result is evidence that the strategy carries to new buildings and that the agent follows it, not that the model improves on it.
- **The version 9 strategy's gain is small and came from a second pass.** It lowers the four-month all-time peak by 0.003 and ramping by 0.0016 for 0.0006 of cost, and the passing setting was found in a finer grid added after the first found none. The holdout is where that should be checked.
- **Free mode was tested on one month the strategy was tuned on.** The holdout is spent, so 0.13.0 ran on tuning July, which favors the strategy. The budget cut the confirmation from three months to one, and the pilot's failure meant even that month was not run. Sonnet chose not to depart, and Haiku's departures lost money, mostly through 159 hours its replies were rejected for departing without a reason. That says the rule cost Haiku more than the freedom gained it, on this month, not that no model could find savings.
- **Blind mode was tested on one month the strategy was tuned on.** 0.14.0 ran on tuning July too, which favors the strategy, with one Sonnet run and one Haiku run. It says that on this month, without the rules, Sonnet did not find what they carry; it does not say no prompt or model could. The observation still holds `peak.shave_now`, which the strategy's shave share decides, so the model was not blind to every trace of the strategy.
- **Rules in words was tested on one month the strategy was tuned on, with Haiku only.** 0.15.0 is one Haiku v12 run and one Haiku v9 run on tuning July, which favors the strategy. Its 89 percent is one month's `cost_total`, one run each; run-to-run spread was not measured, and it says nothing about other models.
- **Two Haiku v9 runs exist on tuning July (added in 0.15.2).** A 0.11.0 run, unreported until 0.15.2, and the 0.15.0 run have the same prompt text, envelope, model and month; they differ by 0.000545 on `cost_total` (0.920207 against 0.919662) and by at most 0.004605 on any KPI (`discomfort_cold_delta_average`). Two runs are not a spread measurement, so run-to-run spread is still not measured.
- **The 0.11.0 estimates are not live results.** v9 scripted is the strategy run literally, and the replays send the 0.10.0 live replies again with classes put back; whether Haiku shaves after the top price and starts trims under the version 9 wording can only be measured live.
- **The warm-room cooling rests on CityLearn's LSTM.** It answers a mechanism seen in the simulator: a trimmed room loses the baseline's cushion and a hot morning or an outage carries it over the band. On the tuning months it removed 80 percent of the strategy's too-warm hours for about 0.002 of cost.
- **The 0.9.0 estimates are not live results.** They fit the 0.8.0 live replies into the version 7 ranges and, in one column, swap in `strategy_battery`. They assume a model that obeys the ranges and the battery plan, and fixed replies cannot react to what changed. Whether Haiku does that under the version 7 wording can only be measured live.
- **Tuned on one other dataset.** From 0.6.0 the strategy's numbers come from three summer months of the CityLearn 2023 online evaluation set: other weather, loads, carbon and tariff, but the same three buildings and LSTM models, so it says nothing about other building types. The 0.4.0 rule-based controller still carries settings chosen on the first week of the reported month.
- **The reference is a modest bar.** No storage use and an ideal-load heat pump. Any sensible battery and tank schedule should beat it on cost. The interesting questions are emissions, peaks and comfort at the same time.
- **The comfort reference is not perfect.** CityLearn's own no-control run already leaves 17 percent of occupied hours outside the band, mostly too cool: CityLearn's LSTM runs the rooms colder than the ideal load data assumes. Trimming cooling in those rooms is the largest single gain in 0.6.0, and it rests on that model.
- **Hourly supervision only.** One decision per hour, three devices per building.
- **The envelope is conservative by design.** It caps ramps and charge levels and protects comfort near the band edges, which also limits how hard any controller can push.
- **Model output varies.** Live runs are not reproducible from scratch. They are reproducible from their recorded files, which is what replay is for.
