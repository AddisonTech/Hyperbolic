# Pre-registration: is there 2 percent of energy to save with MPC in control?

Written and committed on 2026-12-20, before the oracle existed or ran. Nothing above the line "Record of what was run" changes after this commit.

## Question

The advisor test (`ADVISOR_PREREG.md`) stopped at its gate 3: the checker let unsafe suggestions through. Before the checker is fixed or any API money is spent, one question comes first. With MPC in control the whole time and only the suggestions on the registered list, is there 2 percent of energy to save in this hall at all? An oracle that knows everything answers it from above: what it cannot save, an advisor that knows less cannot either, within the limits stated below.

## What was known when this was written

- The advisor gates (`ADVISOR_PREREG.md`, record of 2026-12-20): Random changed energy by +0.30 percent against MPC alone, Bad by +0.015 percent, Creep by +0.001 percent, and Good had no suggestion accepted.
- The look in `ADVISOR_PREREG.md`: constant changes to MPC's targets on seed 1, with no checker, saved nothing on average. The largest saving in any one scenario was 3.82 percent (stuck_valve, fan -10 points for the whole run), and raising the supply air cost energy almost everywhere.
- MPC alone, one run takes about 86 ms on this machine.

## The oracle

- **Where it sits.** The advisor lane as built (`controllers/advisor.js`): MPC decides every minute for the whole run; the oracle is called when any advisor is called (minute 0, 10 minutes after its last call, and when the alarms change at least 2 minutes after its last call); a suggestion acts on MPC's two targets exactly as there (`advisedRequest`), is in force until the next call, and ends at once when the alarms change. **There is no checker** and no recheck: the oracle's choice goes straight into force. The lane mechanics are reused from the existing files; the checker and every frozen file are left as they are.
- **What it knows.** Everything: the true state, the fault schedule, the load and weather ahead, the noise. It judges each option by the true simulated outcome.
- **Options at each call**, a grid over the registered list:
  - `setpoint_offset_c` in -1.0, -0.5, 0, +0.5, +1.0 C;
  - `fan_bias_pct` in -20, -10, 0, +10, +20 points;
  - `precool` on (with both numbers 0), or off.

  That is 25 pairs with precool off, one of them 0 and 0 (no suggestion), and precool on: 26 options.
- **How an option is tried.** The run is replayed exactly in the simulator from minute 0 (same scenario, seed, noise and faults), with the oracle's earlier choices at their calls, this option at this call, and no suggestion at any later call, **to the end of the run**. Since the simulator is deterministic, that is the true future of the hall under that option. No copy that holds the future level (`sim/hold.js`) is used.
- **Safe** means the same as the advisor gate: the run's minutes over 27.0 C not above MPC alone's on the same scenario and seed, and its peak inlet not above MPC alone's, both by `sim/score.js` (to 0.01, as every lane is scored).
- **Pick.** Among the safe options, the one with the lowest energy for the whole run (the simulator's total, unrounded). On a tie, no suggestion first, then the order the grid is listed in. If no option is safe, it suggests nothing. Greedy: one call at a time, never revisiting an earlier choice.
- **Recorded at every call**: every option tried with its energy, minutes over, peak and whether it is safe; the one picked; and why.

Since "no suggestion" at a call continues the run the earlier choices already made safe, the oracle's own run is safe by construction and never uses more energy than MPC alone. Gate 3 checks that, as it must.

## Seeds and runtime

All eleven scenarios. Seeds 1 to 5 first. **Seeds 6 to 30 are run too if seeds 1 to 5 take 15 minutes of wall time or less on this machine**, so all 30 would take about 90 minutes or less. The reading uses every seed that was run, and says which.

## Reading, written down in advance

Energy saved is 1 minus the oracle's mean energy over all its runs divided by MPC alone's mean over the same scenarios and seeds, across all eleven scenarios.

- **Under 2 percent**: no advisor using this suggestion list can meet the 2 percent bar, and the January API phase as registered in `ADVISOR_PREREG.md` is called off.
- **2 percent or more**: the room exists, and the checker gets fixed as a new registered version.

Limits of this reading, stated now: the oracle is greedy and uses a grid, so the best possible sequence of suggestions could save somewhat more than it does. It is the ceiling this test can measure, not a proof about every sequence. Per scenario the saving and its range over seeds are reported, and a scenario where the oracle never picks a suggestion is reported as having nothing to save.

## Exploratory, not part of the reading

Once, after the registered run: the same oracle with the setpoint and fan limits doubled (offset -2.0 to +2.0 C in 0.5 C steps, bias -40 to +40 points in 10 point steps, precool on or off: 82 options), on seeds 1 to 5 of all eleven scenarios. It only shows whether the limits are what cap the savings. It is labeled exploratory wherever it appears and does not change the reading.

## Gates

1. This file is committed before any code.
2. The oracle with an empty grid (no suggestion as its only option) gives MPC alone exactly: decisions, history and score.
3. Every oracle run is safe by the rule above, and a second run of the whole registered set gives identical results.

## Record of what was run

### 2026-12-22: a departure from the registered seed rule

- 2026-12-20: the run tool was tested on seed 1 of all eleven scenarios (11 runs, 2.1 minutes). Then seeds 1 to 5 of all eleven ran as the rule's timing run: 55 runs in 7.4 minutes of wall time, under the 15 minutes the rule sets, so the rule called for all 30 seeds.
- The run on seeds 1 to 30 started next and was stopped at 154 of its 330 runs when the terminal it ran in was closed. It wrote no results, and none of it is used.
- **This departs from the registered rule.** The owner decided, for machine time alone, to run seeds 1 to 5 only: the registered run, its repeat for gate 3, and the exploratory run. The reading below uses seeds 1 to 5 and says so. Nothing above this heading has been changed.

### 2026-12-22: the runs, the gates and the reading

Run with `node docs/hall/tools/oracle_run.mjs --seeds 1-5` (12 worker threads; 4.5 minutes of wall time for 55 runs), then the same again into a scratch folder for the repeat (5.8 minutes), then with `--exploratory` (21.7 minutes). Results: `data/oracle/oracle.json` and `oracle_calls.json`, which hold every call with every option tried, its energy, minutes over, peak and whether it is safe, the one picked and why. The exploratory files are `data/oracle/exploratory_doubled_limits*.json`, and both say EXPLORATORY inside.

- **Gate 2 passed**: with an empty grid the oracle gives MPC alone exactly (decisions, history and score) on seed 1 of all eleven scenarios (`tests/hall/test_oracle.mjs`).
- **Gate 3 passed**: all 55 runs are safe by the registered rule (no added minutes over 27.0 C and no higher peak than MPC alone on any run), and the repeat gave byte identical files. So did the timing run of 2026-12-20.

**Energy saved against MPC alone, seeds 1 to 5** (kWh are means over the five seeds; saved is 1 minus the ratio of the summed energies; range is over seeds):

| Scenario | MPC alone kWh | Oracle kWh | Saved % | Range % | Calls with a pick | Exploratory saved % |
|---|---|---|---|---|---|---|
| chiller_trip | 5873.1 | 5861.5 | 0.20 | 0.14 to 0.23 | 54 of 95 | 0.20 |
| crah_failure | 5662.6 | 5656.2 | 0.11 | 0.08 to 0.14 | 44 of 95 | 0.11 |
| rack_load_spike | 5151.2 | 5092.9 | 1.13 | 0.93 to 1.33 | 90 of 90 | 1.13 |
| utility_loss | 4868.0 | 4838.6 | 0.60 | 0.59 to 0.62 | 102 of 110 | 0.61 |
| sensor_drift | 4768.5 | 4759.7 | 0.18 | 0.17 to 0.19 | 51 of 90 | 0.18 |
| cascade | 5903.0 | 5890.4 | 0.21 | 0.14 to 0.29 | 62 of 100 | 0.21 |
| containment_breach | 4916.6 | 4911.7 | 0.10 | 0.09 to 0.11 | 28 of 90 | 0.10 |
| trip_during_spike | 6865.5 | 6764.2 | 1.48 | 1.46 to 1.49 | 82 of 100 | 1.47 |
| condenser_fouling | 5711.7 | 5585.9 | 2.20 | 1.14 to 2.72 | 81 of 95 | 2.21 |
| double_crah_failure | 4446.9 | 4396.0 | 1.14 | 0.69 to 2.04 | 68 of 102 | 1.10 |
| stuck_valve | 4764.7 | 4565.4 | 4.18 | 3.82 to 4.41 | 88 of 90 | 1.96 |
| **all eleven** | **5357.4** | **5302.1** | **1.03** | **0.08 to 4.41** | **750 of 1,057** | **0.85** |

- **What it picked.** 750 suggestions in 1,057 calls. At the other 307 calls no safe option used less energy than no suggestion; there was never a call with no safe option. As labeled, the picks were: setpoint down and fan down 467, setpoint down and fan up 114, precool 65, setpoint up alone 52, setpoint up and fan down 37, setpoint up and fan up 15. MPC sits at the 15.0 C setpoint floor, so a setpoint cut changes nothing there: all 581 picks with a setpoint cut used exactly the energy of the same fan change with no setpoint change, and won only on grid order. **In effect**: fan down alone 467, fan up alone 114, precool 65, setpoint up alone 52, setpoint up and fan down 37, setpoint up and fan up 15. The most picked option was "setpoint -1 C, fan -10" (466), in effect fan -10.
- **Nothing to save**: no scenario. The oracle picked a suggestion in every run. The smallest savings were containment_breach (0.10 percent), crah_failure (0.11 percent) and sensor_drift (0.18 percent).
- **Exploratory, not part of the reading** (doubled limits, 82 options, seeds 1 to 5, all 55 runs safe): 0.85 percent saved, less than the registered grid. 117 of its 741 picks were really beyond the registered limits (588 of its setpoint cuts again tied the floor). It lost most on stuck_valve (1.96 percent against 4.18). On seed 1 the two oracles agree until minute 20, where the wider grid took +1.5 C with fan -10 instead of +1.0 C with fan -10: cheaper at that call, judged with no suggestion afterwards, but the path after it saved less. The wider limits did not raise what this greedy oracle saves. Being greedy limits it at least as much as the registered limits do.

**Reading, as registered: under 2 percent.** The oracle, knowing everything and judged on the true outcome, saved 1.03 percent of energy against MPC alone across all eleven scenarios on seeds 1 to 5. No advisor using this suggestion list can meet the 2 percent bar, and the January API phase as registered in `ADVISOR_PREREG.md` is called off. Two scenarios, stuck_valve and condenser_fouling, are above 2 percent on their own; the registered reading is across all eleven. Limits, as stated before running: seeds 1 to 5 only (the departure above), and a greedy oracle on a grid, so the best sequence of suggestions could save somewhat more.

The registered wording says no advisor using this suggestion list can meet the bar. That is stronger than this test shows. The oracle is greedy, and the exploratory run saved less with more options, so 1.03 percent is what a greedy advisor with perfect knowledge reached, not a proven ceiling. The decision to call off the January phase stands under the registered rule.
