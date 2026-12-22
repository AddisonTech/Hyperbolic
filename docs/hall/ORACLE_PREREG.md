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
