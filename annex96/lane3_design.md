# Lane 3 and lane 5: design

Written on 2026-12-23, before any code for lane 3 or lane 5 exists and before any run of either. It covers Gate 5, second part, in `PREREG.md`. Lane 4 is not part of it.

Numbers marked "estimate" have not been measured. Numbers from the January logs come from days 1 to 21 only (see "Analyses made for this design"), so days 22 to 31 are still unseen by every choice of model below.

Amended the same day after review by two reviewers, still before any code or run. What changed is listed under "Changes after review". The text below is the amended design.

**Amended a second time after tuning runs 1 and 2 had been made and inspected.** Part f, how a new plan is accepted, was changed because of what run 2 showed. See "Change made after inspecting run 2".

## In short

- Each hour, lane 3 plans the next 24 hours of battery and heating for all 25 homes together, sends the first hour, and plans again.
- The plan is a linear program, solved four times an hour with fixed limits. Between solves the home models are rolled forward again, so the same code works for lane 3's linear models and for the simulator's neural networks in lane 5.
- Lane 3 starts every plan from what the thermostat would do. It moves away from that only where its own model, less a margin for that home's own model error, says the home stays comfortable.
- A home whose model is not good enough for that gets exactly the thermostat's heating. Its battery is still used.

New files:

| File | Holds |
|---|---|
| `mpc.py` | the optimizer, the heating floor and the fallback. Used by both lanes |
| `lane3.py` | lane 3's fitted models and forecasts, and the lane |
| `lane5.py` | lane 5's information wrapped in the same interface, and the lane |
| `tools/fit_lane3.py` | the fit and the model check |
| `lane3_parameters.json`, `lane3_model_check.json` | calculated numbers only |
| `lane3_identification.json`, `tools/identify_lane3.py` | the identification runs |
| `tools/tune_lane3.py`, `lane3_tuning.json` | the tuning |

## a. The objective

Symbols, for a decision at step `t`: `k = 1..K` are the hours ahead, `K = min(24, last step - t)`. `h` is a home. All energy is kWh in the hour.

```
n[h,k] = other[h,k] + heat[h,k] + charge[h,k] - discharge[h,k] - solar[h,k]     home's net electricity
y[k]   = sum over h of max(n[h,k], 0)                                           floored neighborhood load
r[k]   = the target of the day that hour k is in
x[k]   = (y[k] - r[k]) / r[k]                                                   relative gap

J =   sum over days d in the horizon of  w[d] * (n[d] / 24) * sqrt(m[d] + 0.05^2)       tracking
    + sum over h,k of  p_heat[k] * | heat[h,k] - thermostat_heat[h,k] |                moving heat has a price
    - sum over h of  p_store * energy left in battery h at hour K                      stored energy has a value
    + 0.5 * sum over h,k of  C outside L[h,k] to U[h,k]                                comfort, a soft limit (see b)
    + a very small price on battery throughput

counted hours of day d = its hours already past in this run + its hours inside the horizon
n[d]      = how many hours are counted
m[d]      = mean of x^2 over the counted hours: the past ones as observed, the rest as in the plan being valued
w[d]      = 1 when the target of day d is released, tomorrow_weight when it is not
g[d]      = 1 / (2 * sqrt(m[d] + 0.05^2))
p_heat[k] = g0 * 2 * heat_price / (24 * r)      p_store = g0 * 2 * stored_value / (24 * r), both at that hour's r
g0        = g of that hour's day for the thermostat path with idle batteries, worked out once each hour
```

**A day that reaches past the horizon.** Only its counted hours enter `m[d]`, and it counts for `n[d] / 24` of a day. Nothing is assumed about its other hours. The rule is the same in both lanes and needs nothing past the horizon. The horizon never touches more than two days.

In words: make the floored neighborhood load follow the target, in percent of the target, without moving heat for a gain too small to matter and without emptying the batteries just because the horizon ends.

**How it lines up with the deciding number.** A day's CV-RMSE is 100 times the square root of `m[d]` once all 24 hours are counted. The deciding number is the mean of those over the days. So the tracking term is the deciding number for the days in view, with the hours already scored today counted in. A linear program cannot hold the square root, so inside it each hour costs `g[d] * w[d] * x[k]^2 / 24`, which is the slope of the tracking term at the current plan. The square root bends downward, so that stand in never undercounts a change. The 0.05 keeps the slope finite on a very good day. The floor at zero is inside `y`, as in the scorer.

**Where it does not line up.** The prices and the comfort term are not in the deciding number. Inside the linear program the square is replaced by straight pieces that meet it at gaps of 0, 2.5, 5, 10, 20, 40 and 100 percent. Plans are compared with each other on `J` itself, never on the linear program's own value.

`heat_price` and `stored_value` read as gaps. A heat price of 0.03 means that moving 1 kWh of heating is worth it only while the gap it closes is over 3 percent of the target.

## b. The constraints

- **Equipment.** Heating from 0 to the heat pump's rated kW. Battery within `harness.battery_limit`, within what its power curve allows at its charge, and between its lowest allowed charge and full. All sizes are read from `RunInfo` at the start of the run.
- **Warm up.** Heating that lands in steps 1 to 14 is not the controller's. Until then only batteries are planned, and heating is taken as the latest hour's (lane 5: the real delivered heating).
- **Zero export envelope.** The harness limits a discharge to the home's net load, without its battery, in the latest observation. The plan obeys that limit in every hour: in hour 1 with the observed value, later with the planned net load of the hour before. It also never discharges past the planned net load of the hour itself. Before the action is sent it goes through `harness.envelope` itself, so the harness has nothing left to cut. Requested and applied battery actions are compared in the log, and any difference is counted.
- **One battery action.** A plan holds one signed number per home and hour, charge or discharge. The linear program has two (`charge` and `discharge`), and its small throughput price does not rule out using both in one hour. So its answer is turned into the signed difference first, and charge and electricity are then worked out again from that, hour by hour, with the battery model and every limit above. Only plans rebuilt this way are ever valued, kept or sent.
- **Heating floor.** One function in `mpc.py`, used by both lanes: at an indoor temperature below 20 C the heating sent is never less than what the thermostat asks for. It is applied to the action after the solve, so it holds whatever the solver returned, and it is a constraint in the later hours of the plan wherever the plan is below 20 C. For those hours the thermostat's request is worked out from its law (see c).
- **Comfort.** The condition is measured against lane 1, which lane 3 cannot see. In its place each plan uses the thermostat path: where the home's temperature would go from here, by lane 3's own model, if heating were left to the thermostat. With `T0[k]` for that path:

```
lowest allowed   L[k] = min(20 + max(margin_low  * low_error[h,k],  0.1), T0[k])
highest allowed  U[k] = max(24 - max(margin_high * high_error[h,k], 0.1), T0[k])
```

  A home inside the band has to stay inside it. A home the thermostat would leave cold may be warmed, up to the top of the band less the margin. No home is planned colder, on the cold side, or hotter, on the hot side, than the thermostat would leave it. The errors are the home's own model errors (see c). The thermostat path always satisfies these limits, so there is always a plan that does.

  These limits are **soft**. A temperature outside them costs 0.5 per C and hour. That is far more than closing a gap can earn (at a gap of 40 percent, about 0.01 per kWh), so it should be rare, but it is a price and not a prohibition: a small violation can still be chosen when a plan that avoids it exists. The price counts degrees and the comfort condition counts hours, so a plan a hair past 20 or 24 C would cost a full hour and almost nothing in `J`. The fixed buffer of 0.1 C is there for that: the margin is never less than 0.1 C, whatever the error size, in both lanes. No better protection was found: a strict rule would make lane 5 refuse good plans over tiny differences between its network and the slopes the program is given.

  **Predicted violations are logged apart from measured comfort.** The log gets five columns after the existing ones: the home hours and the degree hours by which the plan sent is outside `L` and `U`, the home hours it is outside 20 to 24 C where the thermostat path is not, the homes held to the thermostat, and the simplex iterations. Measured comfort is worked out from the observed temperatures alone.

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

How it was chosen, fitted on days 1 to 14 and tested on days 15 to 21, all 62 logs (run 53 was still in, and repeats were not yet removed), mean absolute error in C, median home and worst home:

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

**Fitted on** `lane1_a`, `lane2_a`, `lane2_tuning_01` to `_60` without `_53`, and the four identification runs. That is 61 logs before the identification runs. Other lane 1 files are the same run again, and run 53 is the same run as `lane2_a`.

**Repeats get no extra weight.** Different runs also share stretches: a home that lane 2 never touched has lane 1's series again. So for each home and hour, a fitting row whose numbers are all the same as another run's counts once. The same goes for the error sizes below and the averages in the model check.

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
2. **No room, no planned heating.** If the two margins 6 hours ahead, buffer included, leave nothing of the 4 C band, the home gets exactly the thermostat's request all run, to the last bit. By the table that is 481052 at a margin of 1, and probably 245723.
3. **A surprise ends it.** If a home's temperature comes out more than `surprise_c` above the one hour prediction, it gets exactly the thermostat's request for the rest of the run. This is lane 2's jump rule, measured against a prediction, so a rise the model expected does not count.

## d. The model check

- **Split.** Days 1 to 21 for fitting, days 22 to 31 for testing, across all logs at once. In a fitting row the predicted hour and every past hour it uses are at step 503 or earlier. Scaling, ridge, battery curves, COP, thermostat numbers and the next day slope all come from those days only.
- **Test starts.** Every hour from step 504 to step 719, the same starts for all horizons, so that 24 hours ahead stays inside January. The state at the start is what had been observed by then.
- **Rolled forward.** Temperature and battery charge 1, 6 and 24 hours ahead, each step on the model's own last step. Nothing observed after the start is used.
- **Two tables, kept apart.** (1) *Recorded inputs*: outdoor temperature and sun as they happened. (2) *Forecasts only*: outdoor temperature and sun as in e. In both, the actions are the logged ones, because a controller knows its own. Table 2 also gives the errors for other load and solar, per home and for the neighborhood.
- **Next day's target.** The estimator in e, with its slope from days 1 to 21, for the targets of days 22 to 31: mean absolute and worst error in percent, by the hour it is made. Beside it, the error of keeping today's target.
- **Reported.** For each home and horizon: mean absolute error, root mean square error and 95th percentile. Then the median and the worst home. Given for all logs, for lane 1 alone, and for the identification runs alone when the fit has not seen them.
- **Final fit.** The same steps on all of January, then frozen. The check's numbers are kept in `lane3_model_check.json` and are not updated by the final fit.
- The form of the model will not be changed after the check without saying so in the record.

## e. Other load, solar, weather and the next target

All of these use only what has been shown in this run, apart from two fitted numbers: the slope for the next day's target and the solar ratio for the first day.

- **Weather.** The three forecasts look 6, 12 and 24 hours ahead. Hour `t + k` was forecast exactly by the one issued at `t + k - 6`, `- 12` or `- 24`, so each hour uses the shortest of these that is already issued. Nothing is interpolated, except in the first day of a run, where the earlier forecasts do not exist. Errors on days 1 to 21 for 1 to 6, 7 to 12 and 13 to 24 hours ahead: 0.15, 0.33, 0.69 C and 1.3, 2.8, 4.9 W/m2.
- **Other load.** The mean over the last 7 days at that hour, with the hours on either side counted at half weight. The first day uses the mean of the hours so far.
- **Solar.** As lane 2: what the home's panels made at that hour on the day, of the last 10, whose direct sun was closest to the forecast. Two smoother versions were no better. In the first day of a run there is no such day yet, so solar is rated kW times forecast direct sun times one ratio fitted from the logs.
- **Heating setpoint.** The thermostat's law needs it for the later hours. It is the same hour's setpoint of the day before, or the current one in the first day. Off by 0.39 C on average on days 8 to 21.
- **Next day's target.** It is released at the last step of the day before. Until then: today's released target, plus a fitted slope times the difference in outdoor temperature between tomorrow's forecast hours inside the horizon and the same hours today. One slope, kWh per C, fitted on the change from day to day. Leaving out each day in turn, it is off by 14 to 16 percent, where simply keeping today's target is off by 32. Those hours count with `tomorrow_weight`. The estimate is never less than a quarter of today's released target, so it cannot be zero or negative. On days 1 to 21 no target fell below 0.53 of the day before. A released target that is not positive stops the run, as it does in the scorer.

**This estimator is the only permitted exception to the rule against targets as model inputs.** In a run it uses only released targets and forecasts already issued. No home, load, solar or battery model sees a target.

**What this cannot do.** An action lands an hour after it is chosen. One hour ahead, the neighborhood's other load is off by 7.4 kWh (root mean square), mostly hot water. That is 8 percent of lane 1's average hourly load. No lane 3 setting can remove it, and lane 5 does not have it. So a good part of the gap between lanes 3 and 5 will be load that cannot be predicted, not poor control.

## f. The solver

`scipy.optimize.linprog`, method `highs-ds` (dual simplex, one thread), from scipy 1.13.1. Nothing else is needed but numpy.

Each hour:

1. Two starting plans: the thermostat path with idle batteries, and last hour's plan moved on by one hour, both rebuilt with the models as below. The better one by `J` is the current plan.
2. Two passes. In each pass:
   - Roll the models along the current plan. Get the slopes by small fixed changes: each hour's heating in turn for temperature, and the battery's efficiency at the power in use.
   - **First linear program.** Whether a home is in surplus in an hour is left loose: its floored load may lie anywhere under the straight line between its lowest and highest possible net load.
   - Fix each home and hour as drawing or in surplus, by the sign of its net load in that answer.
   - **Second linear program.** The same with those fixed, so the floored load matches the plan.
   - Turn that answer into a better plan by the acceptance rule below. **Every candidate is rebuilt first**: signed battery actions, limits, floor, temperatures, battery charge, and the floored neighborhood load from the electricity that results. It is judged by `J`. No number from either linear program takes part in this choice, so load that the first program only imagined cannot win. The current plan is a candidate throughout and stays unless something beats it.
3. Take hour 1, apply the floor and `harness.envelope`, send it.

**The acceptance rule.** The program's answer is a target for every home's heating and battery. In each pass, with "the plan" always meaning the latest accepted one:

1. **Batteries.** The full step to the target, half and a quarter, for all batteries together, with heating left as it is. The best replaces the plan if its `J` is lower.
2. **Heating, home by home.** For one home at a time: the full step, half and a quarter of that home's heating, with everything else as in the plan. The best replaces the plan if the `J` of the **whole neighborhood** is lower. Each home is visited once a pass.
3. **Both together, as before.** The full step, half and a quarter of heating and batteries in all homes, from the plan the pass started with. The best replaces the plan if its `J` is lower than what steps 1 and 2 reached.

- **Order of the homes.** By how much each home's own best step lowers `J` when tried alone on the plan that step 1 left, largest first. Homes with exactly the same gain go in the order in which the harness lists them. No home is named and none has a priority.
- **Ties.** A candidate has to lower `J` by more than 1e-12, so on a tie the plan stays. Between steps with the same `J` the longer one wins.
- **Limits.** Every candidate comes out of the same rebuild, so the equipment limits, the envelope, the floor and the battery's own limits hold in all of them. The rebuild treats each home separately, and only the load adds them up. That is why one home can be exchanged without changing another.
- **What is counted.** `solve_status` says only whether the solver did its work. Whether anything was accepted is logged separately, for each hour: battery steps, heating steps (one for each home) and joint steps accepted, passes that accepted nothing, and the reason for each refusal. A refused candidate is the best of its three steps, and its reason is the part of `J` that got worse by the most: comfort, tracking or prices. `no change` means the rebuild gave the plan back or no part got worse. A joint step that is better than the plan the pass began with but not better than steps 1 and 2 is `beaten`.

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

**The list: 59 runs.** Batteries only, the middle setting, each number moved alone to its low and high value (12), a balanced set of 27 and a balanced set of 18 (standard three level arrays). With the usual labels two rows of the 18 repeat other settings, so the levels of its last column are relabeled. That keeps it balanced and gives 59 different settings. The list is committed in `lane3_tuning.json` before any lane 3 run with a setting. Batteries only sets both margins to 100, so rule 2 in c applies to every home. Since the second amendment it is also an explicit switch, `batteries_only`, in the shared optimizer: every home is held to its thermostat whatever the margins and the error sizes are. Margins alone would not do it in lane 5, whose error sizes are zero. It is run first and alone. Its temperatures and heating have to be lane 1's exactly, or nothing else is run. It also means at least one setting should meet the comfort condition. The middle setting is run second and alone, and is the timed run of step 4d. Both are recorded as their runs in the list, so the total stays at 59.

**Fixed, not tuned:** horizon 24 hours. Passes, programs and iteration limit as in f. Steps 1, 1/2, 1/4. Break points of the square. 0.05 in the day weight. Comfort price 0.5 per C and hour. **Buffer 0.1 C inside the band, in both lanes.** Least estimated target, a quarter of today's. Battery throughput price 0.001 of the tracking price. 95th percentile. The 6 hours in rule 2. Three past hours, ridge 1e-6, 7 days and one half for `v`. 7 days for other load, 10 for solar. Slope steps of 5 percent of rated heat pump power. Battery efficiency taken at the planned power, or at half of rated power where the plan is under 5 percent of it.

## h. Lane 5

**What `lane_5_information` returns.** `None` unless the controller is lane 5. For lane 5, one object built once, after the reset and before step 0. It holds copies only, no reference to the environment, a building or a device:

- for every hour of the run: outdoor temperature, direct sun, other load, solar generation, heating setpoint, and the target
- for every hour, the other inputs of the simulator's temperature model: diffuse sun, cooling demand, occupants, day type, month and hour, scaled by the simulator's own code
- the heating delivered in steps 1 to 14
- for each home, deep copies of its temperature network with its running memory, its heat pump and its battery

The optimizer is handed only the part inside its horizon. The information covers what the simulator uses to turn a home's actions into its indoor temperature and its electricity, and nothing about any other lane.

**The same optimizer.** Both lanes call one function in `mpc.py` with the same settings. It asks for five things: the forecasts, a temperature roll, a battery step, the heat pump's COP, and the model's error sizes. Lane 3 answers from its fits, lane 5 from the object above. The heating floor, the thermostat law and the fallback are shared.

**Lane 5's error sizes are zero.** `high_error` and `low_error` describe how wrong a lane's own models are, so they are information, not settings. The simulator's own models are not wrong, so lane 5 plans up to 20 and 24 C, less the same 0.1 C buffer, and rules 2 and 3 in c never apply to it. The uncertainty formula, the frozen multipliers and the buffer are the same in both lanes, and no setting of the optimizer differs. The zero is supplied only once the replay check below has passed. Until then lane 5 does not run. The other reading is to give lane 5 lane 3's error sizes. That would make lane 5 carry margins for errors it does not have and make the gap smaller.

**Keeping step with the run.** Lane 5's copies start at step 0 and are moved forward each hour with the actions it sent. They are never read again from the live simulator. Each hour their temperature and charge are compared with what the lane is shown. A difference over 0.000001 stops the run.

**Proof that the models are the simulator's.**
1. Each copy is of the simulator's own class, imported from the pinned source, and its weights have the same hash as the weights in the January model file, whose own hash is in `january_manifest.json`.
2. The replay you asked for in 6b: started at the first hour, fed the logged actions of the official lane 1 and lane 2 runs and carried forward only on its own state, every home's temperature and charge in every hour within 0.000001.

**Proof that trying candidates changes nothing.** A fingerprint of the live simulator: a hash over every array and number reachable from each building (network weights, its memory and its input window, battery charge, efficiency and capacity history, all electricity series, clocks) and over the random states of Python, numpy and torch. It is taken before and after a full lane 5 decision and has to be equal. A second test does the same with the copies used as the run's own state: trials work on copies of those copies. A fake version of both tests runs without the simulator.

**One diagnostic run, declared now and made later.** It is not a lane. It uses lane 3's fitted models, error sizes and frozen settings, with lane 5's real future in place of the forecasts and estimates, through the same optimizer. It is run once, after lane 3 is frozen, logged as `diagnostic_real_future`, and never counted as lane 3 or lane 5. It is reported beside the spending gate and changes nothing: not the gate, not any setting. It shows how much of the gap between lanes 3 and 5 is knowing the future and how much is knowing the homes.

## i. Identification runs: 4

The 61 logs hold two policies, and lane 2 never added more than 0.6 of rated power or cut more than half the request. An optimizer will do both, and will hold them for several hours. A model that has never seen that may be wrong exactly where the plan goes. These runs are not scored and no setting is chosen from them.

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

10. For the amendment: four ways to guess the next setpoint (days 8 to 21), the lowest target relative to the day before, the solar ratio and how many runs repeat each other (days 1 to 21).

## Changes after review

The four readings asked about were approved: the next day's target rule, `v` as state, zero model error for lane 5, and four identification runs. The review asked for these changes, all made above:

1. A day that reaches past the horizon has one fixed rule, and an estimated target has a lower limit (a, e). The tracking term is now written as the square root itself, with `g` as its slope inside the program, so that all plans in an hour are valued by the same function.
2. One signed battery action per home and hour, rebuilt before a plan is valued (b, f).
3. The floored load of every plan compared is rebuilt from the models (f).
4. The comfort limits are described as soft, predicted violations are logged separately, and there is a fixed buffer of 0.1 C (b, g).
5. The target estimator is named as the only exception, and its error on days 22 to 31 joins the model check (d, e).
6. Same formula, multipliers and buffer in both lanes, and zero error only after the replay has passed (h).
7. 61 logs, and repeats count once (c).
8. The tuning list is committed first, then batteries only and the middle setting are run (g).
9. One diagnostic run (h).

Added by me while amending, because the first version left them out: how later setpoints are guessed, and solar in the first day of a run (e). `n[h,k]` in a is a home's net electricity and `n[d]` a count of hours.

## Change made after inspecting run 2

This was changed after seeing a result. Runs 1 and 2 were made at commits `1994d59` and `acd9707` with the first acceptance rule. They stay as they are: settings, results, logs and commits.

**What run 2 showed.** The middle setting, free to move heat, scored 20.00. Batteries only had scored 15.94. More freedom gave a worse result.

**Why.** The first rule had one step length for everything: heating and batteries, all 25 homes. The program holds the floor's request fixed, but when heat moves, a home that is below 20 C can be given more by the floor in the rebuilt plan. In one or two homes that went past the upper limit, and the comfort price of those homes refused the step for the whole neighborhood, batteries included. The plan then stayed what it had been an hour before. Replayed from the log, 51 percent of the passes in hours 550 to 594 accepted nothing. In every one of those the battery part alone would have lowered `J`. The log said `ok`, because the solver had not failed.

**What changes.** Only the acceptance rule in f, the switch in g and the counts in the log. The objective, the limits, the models, their parameters, the solver, its limits, the tunable numbers, their values and the list of 59 settings do not change. Lanes 3 and 5 share the new rule as they shared the old one.

**How the rule was chosen.** In a scratch copy, with no simulator run: in 90 logged hours of run 2, from the same plans. The mean planned gap for the next hour in the worst stretches (from hours 290, 553 and 583) went from 0.27, 0.25 and 0.35 to 0.03, 0.03 and 0.06. A second battery step after the heating was tried and left out, since it lowered `J` by less than 0.003 on average.

**The runs.** The total stays at 60.
- Run 1 stays eligible if the corrected optimizer, fed run 1's log offline, gives its battery and heating actions exactly in all 743 decisions. If any differs, work stops there.
- Run 2 stays recorded and can not be the setting kept.
- Settings 2 to 59 are run with the corrected optimizer: 58 runs, which makes 60. Each keeps its number in the list, has its own record, and its log is named `lane3_tuning_NN_corrected`. The record names the commit of the optimizer.
- The middle setting is run first and alone. Then work stops for review.
- Any further change to the optimizer needs approval, and its reruns come out of the 60.
