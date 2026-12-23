# Lane 3 and lane 5: design

Written on 2026-12-23, before any code for lane 3 or lane 5 exists and before any run of either. It covers Gate 5, second part, in `PREREG.md`. Lane 4 is not part of it.

Numbers marked "estimate" have not been measured. Numbers from the January logs come from days 1 to 21 only (see "Analyses made for this design"), so days 22 to 31 are still unseen by every choice of model below.

## In short

- Each hour, lane 3 plans the next 24 hours of battery and heating for all 25 homes together, sends the first hour, and plans again.
- The plan is a linear program, solved four times an hour with fixed limits. Between solves the home models are rolled forward again, so the same code works for lane 3's linear models and for the simulator's neural networks in lane 5.
- Lane 3 starts every plan from what the thermostat would do. It moves away from that only where its own model, less a margin for that home's own model error, says the home stays comfortable.
- A home whose model is not good enough for that gets exactly the thermostat's heating. Its battery is still used.

New files, on approval:

| File | Holds |
|---|---|
| `mpc.py` | the optimizer, the heating floor and the fallback. Used by both lanes |
| `lane3.py` | lane 3's fitted models and forecasts, and the lane |
| `lane5.py` | lane 5's information wrapped in the same interface, and the lane |
| `tools/fit_lane3.py` | the fit and the model check |
| `lane3_parameters.json`, `lane3_model_check.json` | calculated numbers only |
| `lane3_identification.json`, `tools/identify_lane3.py` | the identification runs, if approved |
| `tools/tune_lane3.py`, `lane3_tuning.json` | the tuning |

## a. The objective

Symbols, for a decision at step `t`: `k = 1..K` are the hours ahead, `K = min(24, last step - t)`. `h` is a home. All energy is kWh in the hour.

```
n[h,k] = other[h,k] + heat[h,k] + charge[h,k] - discharge[h,k] - solar[h,k]     home's net electricity
y[k]   = sum over h of max(n[h,k], 0)                                           floored neighborhood load
r[k]   = the target of the day that hour k is in
x[k]   = (y[k] - r[k]) / r[k]                                                   relative gap

J =   sum over k of  g[d(k)] * w[k] * x[k]^2 / 24                               tracking
    + sum over h,k of  p_heat[k] * | heat[h,k] - thermostat_heat[h,k] |         moving heat has a price
    - sum over h of  p_store * energy left in battery h at hour K               stored energy has a value
    + 0.5 * sum over h,k of  C outside the allowed temperatures                 last resort only
    + a very small price on battery throughput                                  no charging and discharging at once

g[d]      = 1 / (2 * sqrt(m[d] + 0.05^2))
m[d]      = mean over day d's 24 hours of x^2: the hours already past as observed, the rest as in the current plan
w[k]      = 1 where the target is released, tomorrow_weight where it is not
p_heat[k] = g * 2 * heat_price / (24 * r)      p_store = g * 2 * stored_value / (24 * r), both at that hour's g and r
```

In words: make the floored neighborhood load follow the target, in percent of the target, without moving heat for a gain too small to matter and without emptying the batteries just because the horizon ends.

**How it lines up with the deciding number.** A day's CV-RMSE is 100 times the square root of `m[d]`. The deciding number is the mean of those over the days. The slope of a square root is `1 / (2 sqrt(m))`, which is what `g[d]` is. So one step of `J` is one step of the deciding number, with the hours already scored today counted in. The 0.05 keeps the weight finite on a very good day. The floor at zero is inside `y`, as in the scorer.

**Where it does not line up.** The prices and the comfort term are not in the deciding number. The square is replaced by straight pieces that meet it at gaps of 0, 2.5, 5, 10, 20, 40 and 100 percent, so that each solve is a linear program. Plans are still compared with each other on the exact square.

`heat_price` and `stored_value` read as gaps. A heat price of 0.03 means that moving 1 kWh of heating is worth it only while the gap it closes is over 3 percent of the target.

## b. The constraints

- **Equipment.** Heating from 0 to the heat pump's rated kW. Battery within `harness.battery_limit`, within what its power curve allows at its charge, and between its lowest allowed charge and full. All sizes are read from `RunInfo` at the start of the run.
- **Warm up.** Heating that lands in steps 1 to 14 is not the controller's. Until then only batteries are planned, and heating is taken as the latest hour's (lane 5: the real delivered heating).
- **Zero export envelope.** The harness limits a discharge to the home's net load, without its battery, in the latest observation. The plan obeys that limit in every hour: in hour 1 with the observed value, later with the planned net load of the hour before. It also never discharges past the planned net load of the hour itself. Before the action is sent it goes through `harness.envelope` itself, so the harness has nothing left to cut. Requested and applied battery actions are compared in the log, and any difference is counted.
- **Heating floor.** One function in `mpc.py`, used by both lanes: at an indoor temperature below 20 C the heating sent is never less than what the thermostat asks for. It is applied to the action after the solve, so it holds whatever the solver returned, and it is a constraint in the later hours of the plan wherever the plan is below 20 C. For those hours the thermostat's request is worked out from its law (see c).
- **Comfort.** The condition is measured against lane 1, which lane 3 cannot see. In its place each plan uses the thermostat path: where the home's temperature would go from here, by lane 3's own model, if heating were left to the thermostat. With `T0[k]` for that path:

```
lowest allowed   L[k] = min(20 + margin_low  * low_error[h,k],  T0[k])
highest allowed  U[k] = max(24 - margin_high * high_error[h,k], T0[k])
```

  A home inside the band has to stay inside it. A home the thermostat would leave cold may be warmed, up to the top of the band less the margin. No home is planned colder, on the cold side, or hotter, on the hot side, than the thermostat would leave it. The errors are the home's own model errors (see c). The thermostat path always satisfies these limits, so there is always a plan. Temperatures outside `L` and `U` are allowed at a price so high that they are used only when nothing else is possible.

**This does not guarantee the measured condition.** The floor and the limits work on predicted temperatures, hour by hour, from wherever this run has brought the home. The condition counts observed hours over the month against a different run. A model error, a home that lane 3 has made warmer than it was under lane 1, or the thermostat reacting to that, can each cost hours. Lane 2 had the same floor and failed the condition in 50 of its 60 tuning runs. Whether lane 3 meets the condition is known only from the log.

## c. The home model

**Temperature.** One linear equation per home, in C and kWh:

```
T[k] = a1 T[k-1] + a2 T[k-2] + a3 T[k-3]
     + b0 Q[k] + b1 Q[k-1] + b2 Q[k-2]           Q: heat delivered, kWh
     + c0 O[k] + c1 O[k-1] + c2 O[k-2]           O: outdoor temperature, C
     + d0 S[k] + d1 S[k-1] + d2 S[k-2]           S: direct sun, kW/m2
     + e + v[k]
```

13 parameters a home, fitted by least squares on one hour predictions with a small fixed ridge. No target, no future observation, no calendar. `v[k]` is not a parameter. It is half the mean one hour error the model has made in this run at that hour of the day, over the last 7 days, and it is zero until there is a day to average. That is this run's own past observations used as state. The 13 parameters never change in a run.

How it was chosen, fitted on days 1 to 14 and tested on days 15 to 21, all 62 logs, mean absolute error in C, median home and worst home:

| Form | 1 hour | 6 hours | 24 hours |
|---|---|---|---|
| Temperature stays as it is | 1.55, 6.78 | 1.54, 3.52 | 1.44, 4.22 |
| 1 past hour | 0.55, 1.52 | 0.74, 1.76 | 0.76, 1.70 |
| 3 past hours | 0.34, 1.09 | 0.57, 1.70 | 0.69, 1.96 |
| **3 past hours and `v` (chosen)** | 0.32, 1.11 | 0.57, 1.71 | 0.64, 1.97 |
| 3 past hours and smooth hour of day terms | 0.31, 1.09 | 0.48, 1.69 | 0.60, 1.95 |
| 13 past hours and smooth hour of day terms | 0.30, 1.03 | 0.51, 1.60 | 0.60, 2.29 |

The hour of day terms are a little better. They are left out so that nothing in the model is tied to the clock or the calendar. In that fit every home's model is stable (largest eigenvalue 0.94), and 1 kWh of heat raises every home, by 0.36 to 1.01 C in the hour. If the final fit breaks either rule in a home, that home gets the thermostat's heating.

**Heat pump.** `Q = COP x electricity`, `1 / COP` linear in outdoor temperature, two parameters a home. The logs fit this form to better than 0.001 percent. Electricity is the action times the rated kW.

**Battery.** Standby loss, efficiency as a curve of power over rated power (11 points), and highest power as a curve of charge (21 points), all as fractions, per home, applied to the sizes in `RunInfo`. Fitted on days 1 to 14 and rolled 24 hours over days 15 to 21, the charge is off by 0.01 percent of capacity in the median home and 0.05 in the worst.

**Thermostat.** The controller is shown the current request. Later hours need its law: proportional and integral with a dead band and a limit on the sum. Its four numbers are recovered from the logged requests. Replayed on days 1 to 21, it gives every logged request exactly, in all 62 logs.

**Fitted on** `lane1_a`, `lane2_a`, `lane2_tuning_01` to `_60` without `_53`, and the identification runs if approved. Other lane 1 files are the same run again, and run 53 is the same run as `lane2_a`.

**Homes the model predicts badly.** The five homes with rises of 10 to 24 C in one hour have oversized heat pumps, and a linear model gets much of the rise but not all of it. Days 15 to 21, C:

| Home | Mean error 1, 6, 24 h | 95 percent of hours are less than this above the prediction, 1 h, 6 h |
|---|---|---|
| 245723 | 0.74, 1.71, 1.97 | 2.04, 3.66 |
| 481052 | 1.11, 1.36, 1.38 | 3.11, 4.18 |
| 525859 | 0.57, 0.94, 0.97 | 1.57, 2.33 |
| 376570 | 0.67, 0.74, 0.73 | 1.15, 1.38 |
| 20199 | 0.41, 0.65, 0.67 | 1.14, 1.67 |

What lane 3 does about it names no home:

1. **Margins from each home's own error.** `high_error[h,k]` is the 95th percentile of actual above predicted `k` hours ahead, `low_error[h,k]` the same for actual below predicted. They come from blocks the model was not fitted on (days 1 to 10, 11 to 21 and 22 to 31, each predicted by a fit on the other two) and are frozen in the parameter file.
2. **No room, no planned heating.** If the two margins 6 hours ahead leave nothing of the 4 C band, the home gets exactly the thermostat's request all run, to the last bit. By the table that is 481052 at a margin of 1, and probably 245723.
3. **A surprise ends it.** If a home's temperature comes out more than `surprise_c` above the one hour prediction, it gets exactly the thermostat's request for the rest of the run. This is lane 2's jump rule, measured against a prediction, so a rise the model expected does not count.

## d. The model check

- **Split.** Days 1 to 21 for fitting, days 22 to 31 for testing, across all logs at once. In a fitting row the predicted hour and every past hour it uses are at step 503 or earlier. Scaling, ridge, battery curves, COP, thermostat numbers and the next day slope all come from those days only.
- **Test starts.** Every hour from step 504 to step 719, the same starts for all horizons, so that 24 hours ahead stays inside January. The state at the start is what had been observed by then.
- **Rolled forward.** Temperature and battery charge 1, 6 and 24 hours ahead, each step on the model's own last step. Nothing observed after the start is used.
- **Two tables, kept apart.** (1) *Recorded inputs*: outdoor temperature and sun as they happened. (2) *Forecasts only*: outdoor temperature and sun as in e. In both, the actions are the logged ones, because a controller knows its own. Table 2 also gives the errors for other load and solar, per home and for the neighborhood.
- **Reported.** For each home and horizon: mean absolute error, root mean square error and 95th percentile. Then the median and the worst home. Given for all logs, for lane 1 alone, and for the identification runs alone when the fit has not seen them.
- **Final fit.** The same steps on all of January, then frozen. The check's numbers are kept in `lane3_model_check.json` and are not updated by the final fit.
- The form of the model will not be changed after the check without saying so in the record.

## e. Other load, solar, weather and the next target

All four use only what has been shown in this run, apart from one fitted slope.

- **Weather.** The three forecasts look 6, 12 and 24 hours ahead. Hour `t + k` was forecast exactly by the one issued at `t + k - 6`, `- 12` or `- 24`, so each hour uses the shortest of these that is already issued. Nothing is interpolated, except in the first day of a run, where the earlier forecasts do not exist. Errors on days 1 to 21 for 1 to 6, 7 to 12 and 13 to 24 hours ahead: 0.15, 0.33, 0.69 C and 1.3, 2.8, 4.9 W/m2.
- **Other load.** The mean over the last 7 days at that hour, with the hours on either side counted at half weight. The first day uses the mean of the hours so far.
- **Solar.** As lane 2: what the home's panels made at that hour on the day, of the last 10, whose direct sun was closest to the forecast. Two smoother versions were no better.
- **Next day's target.** It is released at the last step of the day before. Until then: today's released target, plus a fitted slope times the difference in outdoor temperature between tomorrow's forecast hours inside the horizon and the same hours today. One slope, kWh per C, fitted on the change from day to day. Leaving out each day in turn, it is off by 14 to 16 percent, where simply keeping today's target is off by 32. Those hours count with `tomorrow_weight`. This is a rule for a number the lane has not been given. No home, load, solar or battery model sees a target.

**What this cannot do.** An action lands an hour after it is chosen. One hour ahead, the neighborhood's other load is off by 7.4 kWh (root mean square), mostly hot water. That is 8 percent of lane 1's average hourly load. No lane 3 setting can remove it, and lane 5 does not have it. So a good part of the gap between lanes 3 and 5 will be load that cannot be predicted, not poor control.

## f. The solver

`scipy.optimize.linprog`, method `highs-ds` (dual simplex, one thread), from scipy 1.13.1. Nothing else is needed but numpy.

Each hour:

1. Two starting plans: the thermostat path with idle batteries, and last hour's plan moved on by one hour. The better one by `J` is the current plan.
2. Two passes. In each pass:
   - Roll the models along the current plan. Get the slopes by small fixed changes: each hour's heating in turn for temperature, and charge and power for the battery.
   - **First linear program.** Whether a home is in surplus in an hour is left loose: its floored load may lie anywhere under the straight line between its lowest and highest possible net load.
   - Fix each home and hour as drawing or in surplus, by the sign of its net load in that answer.
   - **Second linear program.** The same with those fixed, so the floored load is exact.
   - Try the full step to that answer, half and a quarter of it. Roll the models along each, and keep the best by the exact `J`. If none beats the current plan, keep the current plan.
3. Take hour 1, apply the floor and `harness.envelope`, send it.

Fixed limits: 2 passes, 4 linear programs, at most 20,000 simplex iterations each. No time limit is set and no clock is read by the lane except to fill `solve_seconds`, which goes to the timing file.

**Failure.** If any of the four does not end as solved, if the solver raises an error, or if any number in the plan is not finite, the whole hour gets the thermostat's request in every home and idle batteries. `solve_status` is `ok`, `fallback: solver`, `fallback: error` or `fallback: not finite`. A plan that keeps the thermostat path because nothing beat it is `ok`.

## g. The tunable numbers

| Name | Values to try | Meaning |
|---|---|---|
| `margin_high` | 0.5, 1.0, 1.5 | times the home's own error, kept free below 24 C |
| `margin_low` | 0.5, 1.0, 1.5 | times the home's own error, kept free above 20 C |
| `surprise_c` | 3, 5, 8 | a miss above this, in C, ends planned heating in that home |
| `heat_price` | 0.01, 0.03, 0.06 | smallest gap worth moving heat for |
| `stored_value` | 0, 0.03, 0.08 | value of energy left at the horizon, as a gap |
| `tomorrow_weight` | 0.25, 0.5, 1.0 | weight of hours whose target is not released |

**The list: 59 runs.** Batteries only, the middle setting, each number moved alone to its low and high value (12), a balanced set of 27 and a balanced set of 18 (standard three level arrays). Any repeat is dropped, not replaced. Batteries only sets both margins to 100, so rule 2 in c applies to every home. It is run first and alone. Its temperatures and heating have to be lane 1's exactly, or nothing else is run. It also means at least one setting should meet the comfort condition.

**Fixed, not tuned:** horizon 24 hours. Passes, programs and iteration limit as in f. Steps 1, 1/2, 1/4. Break points of the square. 0.05 in the day weight. Comfort price 0.5 per C and hour. Battery throughput price 0.001 of the tracking price. 95th percentile. The 6 hours in rule 2. Three past hours, ridge 1e-6, 7 days and one half for `v`. 7 days for other load, 10 for solar. Slope steps of 5 percent of rated heat pump power, 1 percent of battery capacity and 5 percent of battery power.

## h. Lane 5

**What `lane_5_information` returns.** `None` unless the controller is lane 5. For lane 5, one object built once, after the reset and before step 0. It holds copies only, no reference to the environment, a building or a device:

- for every hour of the run: outdoor temperature, direct sun, other load, solar generation, heating setpoint, and the target
- for every hour, the other inputs of the simulator's temperature model: diffuse sun, cooling demand, occupants, day type, month and hour, scaled by the simulator's own code
- the heating delivered in steps 1 to 14
- for each home, deep copies of its temperature network with its running memory, its heat pump and its battery

The optimizer is handed only the part inside its horizon. The information covers what the simulator uses to turn a home's actions into its indoor temperature and its electricity, and nothing about any other lane.

**The same optimizer.** Both lanes call one function in `mpc.py` with the same settings. It asks for five things: the forecasts, a temperature roll, a battery step, the heat pump's COP, and the model's error sizes. Lane 3 answers from its fits, lane 5 from the object above. The heating floor, the thermostat law and the fallback are shared.

**Lane 5's error sizes are zero.** `high_error` and `low_error` describe how wrong a lane's own models are, so they are information, not settings. The simulator's own models are not wrong, so lane 5 plans up to 20 and 24 C, and rules 2 and 3 in c never apply to it. `margin_high` and `margin_low` keep lane 3's frozen values and multiply zero. The other reading is to give lane 5 lane 3's error sizes. That would make lane 5 carry margins for errors it does not have and make the gap smaller.

**Keeping step with the run.** Lane 5's copies start at step 0 and are moved forward each hour with the actions it sent. They are never read again from the live simulator. Each hour their temperature and charge are compared with what the lane is shown. A difference over 0.000001 stops the run.

**Proof that the models are the simulator's.**
1. Each copy is of the simulator's own class, imported from the pinned source, and its weights have the same hash as the weights in the January model file, whose own hash is in `january_manifest.json`.
2. The replay you asked for in 6b: started at the first hour, fed the logged actions of the official lane 1 and lane 2 runs and carried forward only on its own state, every home's temperature and charge in every hour within 0.000001.

**Proof that trying candidates changes nothing.** A fingerprint of the live simulator: a hash over every array and number reachable from each building (network weights, its memory and its input window, battery charge, efficiency and capacity history, all electricity series, clocks) and over the random states of Python, numpy and torch. It is taken before and after a full lane 5 decision and has to be equal. A second test does the same with the copies used as the run's own state: trials work on copies of those copies. A fake version of both tests runs without the simulator.

## i. Identification runs: 4 asked for

The 62 logs hold two policies, and lane 2 never added more than 0.6 of rated power or cut more than half the request. An optimizer will do both, and will hold them for several hours. A model that has never seen that may be wrong exactly where the plan goes. These runs are not scored and no setting is chosen from them.

| Run | Heating | Battery | Seed |
|---|---|---|---|
| 1 | thermostat plus a random part of the power left, in blocks of 1 to 6 hours, half of the blocks at zero | random within its limits, blocks of 1 to 4 hours | 1 |
| 2 | the same | the same | 2 |
| 3 | thermostat times a random factor from 0 to 1 in blocks of 1 to 6 hours, half of the blocks at one | the same | 3 |
| 4 | blocks of either kind | the same | 4 |

Each home has its own random sequence. The heating floor applies in all four. They are listed in `lane3_identification.json` and committed before the first is made. The days 1 to 21 and 22 to 31 split applies to them like any other log. In the model check they are used twice: first as a test of a fit that has not seen them, which shows how the model does away from the policies it was fitted on, then in the fit.

Without them lane 3 can still be built. The check would then say nothing about large or long changes in heating.

## j. The cost

The machine: 12 cores, 14 logical processors, 31.5 GB of memory. No simulator run was made for this section. The solve times are from made up problems of the planned size and shape. The network time is from a network of the same shape with random weights.

| | Lane 3 | Lane 5 |
|---|---|---|
| Variables in one linear program | about 5,100 | the same |
| Constraints | about 3,500 to 4,100 | the same |
| Nonzero coefficients | about 40,000 | the same |
| Time for one program, measured on five made up problems | 0.05 to 0.13 s, 1,300 to 1,700 iterations | the same |
| Programs an hour | 4 | 4 |
| Home model evaluations an hour (one home, one hour) | about 35,000, done as arrays | the same, in about 3,000 network calls of 1.2 ms or less |
| Time for one decision, estimate | 0.5 to 1 s | 4 to 5 s |
| **One January run, estimate** | **8 to 15 minutes** | **50 to 65 minutes** |

- **Why it is practical.** The program is sparse, dual simplex solves it in about 1,500 steps, and scipy already includes the solver. The neural networks never go inside the solver. They only supply slopes, and one call prices 25 candidate plans.
- **What could be wrong.** Real problems can take more iterations than made up ones. That is what the timed run in step 4d and the 24 steps in step 6d are for.
- **Memory.** The program itself is under 10 MB. The simulator's own use has not been measured. Lane 2 was tuned with 7 runs at once on this machine. The timed run will record the peak.
- **Runs at once: 7,** as in lane 2's tuning, one thread each. With 7 at once a lane 2 run took about 95 seconds instead of about 70.
- **Tuning, estimate:** 59 runs in 10 rounds, the first alone, 2 to 3.5 hours. Each run is recorded as it finishes. A stopped session picks up at the first run not recorded.

## Analyses made for this design

All read the existing logs or the simulator's source. No simulator run, no model file or data file opened. The schema of the January copies was read to see what the temperature networks take as inputs. No number from it is used in lane 3.

1. Every log's header, columns and sizes. The columns `obs__`, `obs_a` and eight more like them are names without values and are ignored. Heating mode is 3 (heating allowed) in every hour of January. Whole month, lane 1 log only.
2. Heat pump, thermostat and battery laws. Days 1 to 21, battery fitted on days 1 to 14.
3. Nine forms of the temperature model and five ways of using past errors, fitted on days 1 to 14, tested on 15 to 21.
4. How often a home's one hour rise is 3, 5 and 8 C above the prediction. Days 1 to 21. This is where the values for `surprise_c` come from.
5. Fourteen ways to predict other load and three for solar. Days 8 to 21.
6. Forecast errors by hours ahead, the change in target from day to day and its relation to outdoor temperature. Days 1 to 21.
7. The gap to the target by hour of the day in lanes 1 and 2, and homes in surplus by hour. Days 1 to 21.
8. That `lane2_a` and tuning run 53 are the same run. Whole month, equality only.
9. Solve and network timings on made up numbers.

`january_results.json` and `lane2_tuning.json`, which cover the whole month, were read as asked. They set nothing here except the comparison with lane 2's method.

## For review

Four readings I have chosen and would like confirmed:

1. **The next day's target rule** uses the released target and one slope fitted on January's targets. I read 2d as covering the models and 2f as allowing a rule.
2. **`v`, the correction from this run's own past errors,** is state, not a refit.
3. **Lane 5's model error sizes are zero,** so its margins are zero.
4. **Four identification runs.**
