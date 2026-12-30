# Pre-registration: does AI add anything over MPC on the Annex 96 Common Exercise?

Written on 2026-12-22, before any controller or scorer for this exercise existed and before the simulator was run on any month. Nothing above the line "Record of what was run" changes after this commit. What can only come from January is fixed in a dated addendum below that line, before February is opened, by procedures written here.

## Question

[IEA EBC Annex 96 Common Exercise 1](https://github.com/kkaspar10/annex96_common_exercise_1) (commit `28ab31e`) gives every participant the same 25 homes, each with solar, a battery and a heat pump. The job is to make the neighborhood's combined electricity demand follow a flat target for each day while the homes stay comfortable.

The main question: **does a language model advising an MPC track the target measurably better than the same MPC alone, on a month neither was tuned on?**

Two more come with it. How much does each step of conventional engineering buy, from the baseline to rules to MPC? And how much room does better information show is left?

## What this is and is not

- This is an independent run. The exercise's own timeline has passed, so this is not a submission.
- The repository ships no scoring code, so the scorer is written here from the README's formulas. These numbers are not directly comparable to the participating groups' results.
- Vermont only: January to train, February to test. Texas is not covered here. Its README names August and September while its notebook and target file use June and July.

## What was known when this was written

From the repository's instructions and source at that commit, and from January data only:

- The repository carries its own CityLearn (2.3.1). Steps are hourly. January is steps 0 to 743 and February is 744 to 1415.
- Each home takes two actions an hour: battery and heating heat pump. The homes are neural network models.
- The target file holds one value per hour, constant within a day. The README defines it as the daily average of the baseline's combined load. It is not among the observations a controller is given by default.
- The outdoor temperature forecasts match what happened 6, 12 and 24 hours later (mean error 0.15, 0.32 and 0.67 C in January). The solar forecasts have not been checked yet.
- Nothing in the code computes NMBE, CV-RMSE or comfort exceedance hours.
- The Vermont dataset has no price or carbon data.
- In the first home's January data the heating setpoint ranges from 17.2 to 24.0 C. The README's comfort band is 20 to 24 C.
- Battery and heat pump sizes are worked out from the month being simulated. February's will not be the same size as January's. By how much is not known. Solar size is fixed per home in the dataset.
- Each home's solar generation is produced by the simulator from the yearly weather file, not read from the home's data file. That file is the real 2018 weather: its January rows match the hourly weather file on all 744 hours. So it holds February's real weather and is holdout data.
- The simulator moves the clock forward and then applies the actions, so an action chosen at one hour lands in the next.
- A home's net electricity is a signed sum. Nothing stops it going negative, and the neighborhood total adds the signed values.
- The simulator reads each data file whole, whatever month is being simulated.
- Batteries appear to start empty. That gets confirmed on the first January run.
- "Baseline" is described three ways: the README (solar, no battery, deadband thermostat, no export), the quickstart notebook (a battery rule controller) and a second notebook (a PI temperature controller).

What has been looked at outside January: once, on 2026-12-22, the target file was read across the whole year to count the hours that have a target in each month (January 744, February 672, March 1). Counts only. No February value from any file has been viewed, and no month has been simulated.

## Lanes

| Lane | Controller | What it answers |
|---|---|---|
| 1 | README baseline | What happens with no flexibility |
| 2 | Rule based | What plain engineering gets |
| 3 | MPC | What conventional optimization gets |
| 4 | AI assisted MPC | Whether AI adds anything on top |
| 5 | Perfect information MPC | How much room is left with everything known |

- **Lane 1** is the README's description: solar, battery idle, thermostat control. Gate 4 decides which of the repository's thermostat controllers that is.
- **Lane 2** is hand written rules with no optimizer.
- **Lane 3** optimizes over a horizon using its own models of the homes, fitted on January data.
- **Lane 4** is lane 3 with a language model called on a fixed schedule. The model can change only a registered list of the MPC's settings. It never commands a home directly.
- **Lane 5** is lane 3's optimizer given two things lane 3 does not have: the real future (weather, loads, solar, targets) and the simulator's own home models. It is a perfect information and model benchmark. The gap between lanes 5 and 3 is the combined worth of both, and this design cannot split it between them. It is not a contestant and not a mathematical bound, since an optimizer can miss the best answer even with perfect information.

## Same information for lanes 1 to 4

- The observations the dataset turns on for each home.
- The built in forecasts and nothing else about the future.
- Equipment sizes, read from the simulator at the start of each run. Nothing is hardcoded from January.
- The target: a day's target is released at the last step of the day before, which is the step whose action lands in that day's first hour. The first day's target is known at the start.
- Not allowed: real future values, the simulator's own home models, or anything from February before the scoring run.
- The first hour of any run happens before an action can land. It is identical in every lane and is scored.

## Zero export

The exercise says solar cannot be exported.

- Every lane runs behind the same envelope. It limits a home's battery discharge to that home's net load in the latest observation. Because actions land an hour late, this works from an estimate and cannot be a guarantee.
- The scorer floors each home's net electricity at zero before adding the homes up, so one home's surplus never cancels another's demand.
- The scorer reports the surplus in home hours and in kWh, split into solar the controller could not have stopped and battery discharge it could have.

## Scoring

Hourly, with `y` the floored neighborhood total and `y_ref` the target:

- For each day, from its 24 hours: `NMBE = mean(y - y_ref) / mean(y_ref) x 100` and `CV-RMSE = sqrt(mean((y - y_ref)^2)) / mean(y_ref) x 100`, as the README defines them.
- **The deciding number is the mean of February's daily CV-RMSE values.** Lower is better.
- Reported with it: every daily value, the median, the worst day and the daily NMBE values.
- Also reported for every lane: peak demand and when it happened, daily peak to valley ratio (a day whose lowest hour is zero is recorded as undefined, and those days are counted), load factor, ramping, the change in total energy against lane 1, each home's share of the battery and heat pump activity, and each battery's charge at the start and end.
- Cost and emissions are not reported. The dataset has no price or carbon data, and none will be invented.

## Comfort

An hour counts against a home when its indoor temperature is outside 20 to 24 C. Hours are counted per home, for every lane, lane 1 included. The share of all home hours outside the band is reported too, as the exercise asks.

A lane meets the comfort condition only if **no home** has more than 7 such hours in the month beyond what it has under lane 1. That is about 1 percent of the month. A controller cannot give up a few homes to help the rest.

## What counts as a win

Lane A beats lane B when all three hold:

1. A's deciding number is lower than B's by more than the margin.
2. A's daily CV-RMSE is lower than B's on at least 19 of the 28 February days.
3. A meets the comfort condition.

**The margin** is 5 percent of B's deciding number. When lane 4 is one of the two, the margin is that or lane 4's January spread, whichever is larger. The spread is the highest minus the lowest deciding number across lane 4's January measurement runs. Those are fresh runs of the final frozen lane 4 configuration. Tuning runs do not count. The number of runs is fixed before the spread is measured, is at least three, and is the same number lane 4 gets in February. Every measurement run is included.

**The day count**: 19 or more of 28 would happen by coin flip under 5 percent of the time if the days were independent. They are not fully independent, since weather carries over from day to day, so this is a guard against one freak day and not a formal test.

- Lanes 1, 2, 3 and 5 are deterministic and run once.
- Lane 4 runs a number of times fixed in the addendum. Every run is reported. Its deciding number and its daily values are the means over its runs, and the comfort condition has to hold in every run.
- If a call to the language model times out or returns something invalid, it is retried once. If that fails too, the MPC runs on its plain lane 3 settings until the next scheduled call. Every such event is counted and reported per run. No run is thrown out for it.

## Spending gate

Lane 4 is the only lane that costs money. Before any is spent, lane 5 is compared with lane 3 on **January only**.

- `Improvement = (CV3 - CV5) / CV3 x 100`, where CV3 and CV5 are the January means of daily CV-RMSE for lanes 3 and 5.
- If the improvement is 10 or more, lane 4 is built and tuned on January.
- If not, lane 4 is not run. The results will say "not tested, for cost". That is a spending decision. It is not evidence that AI cannot help.

## Protecting February

- Development uses January only copies of the data: the home files, the target file and the hourly weather file, cut to their 744 January rows.
- The copies are made by a script that reads the January rows of each source file and stops. They are checked row for row against those same rows.
- The yearly weather file is holdout data, and the simulator needs a full year of it to produce solar. The development copy keeps the January rows and overwrites every later row with January's rows repeated.
- The original files are not loaded by the simulator before the scoring run, since it reads each file whole. They stay outside the development folder until then.
- The code refuses to simulate any step past 743 unless it is started as the final scoring run.
- February is scored once, in one session, from a commit named in the addendum. A rerun happens only after a crash and is written down here.

## Fixed in the addendum, before February

1. The January numbers the margin rule needs: each lane's January deciding number and, if lane 4 runs, its January spread.
2. Lane 4's model, prompt, schedule, list of settings it may change, number of runs (at least three) and spending cap.
3. The commit that February is scored from.

Nothing in the addendum is a free choice about what counts as a win. Those rules are above.

The addendum is committed, pushed and sent to the person who suggested this exercise before February is run.

## Limits, stated now

- One climate and one test month.
- February's equipment differs in size from January's. If a lane does worse in February, weather and hardware cannot be separated. Both months' sizes are reported after scoring, and nothing is claimed about generalization beyond what they show.
- The scorer is written by the same person who writes the controllers.
- The homes are neural network models of homes, not homes.
- The last January day's 24 hour forecasts describe February 1. That comes with the dataset.

## Gates

1. This file is committed and pushed before any code for this exercise.
2. The scorer passes hand built test cases before any controller is scored.
3. The January only copies match the January rows of the source files row for row.
4. Baseline check: lane 1's January daily averages reproduce the January target file to within 1 percent on every day. Each candidate thermostat controller is tried, with and without the zero floor. The README's deadband thermostat with the per home zero floor is lane 1 if it passes. Any other passing setup needs a written reason and a dated public amendment to this file before work goes on. If none passes, development stops, the gap is investigated and written down here, and any change to the baseline is a dated public amendment. Runs without the floor are for diagnosis only. The scoring definition does not change.
5. Lanes 1, 2, 3 and 5 are run on January and the spending gate is read.
6. The addendum is committed, pushed and sent.
7. February is scored once. In that same session January is also run from the original files and compared with the development January: equipment sizes and every hourly load. A mismatch is reported with the results. If it changes the baseline check, the spending decision or the win margin, the conclusions that depend on it are reported as inconclusive. February is not used to retune or to repeat the experiment.

## Record of what was run

### 2026-12-22: environment and source

- Python 3.9.13 for Windows from the official NuGet package, in its own folder. On Windows it is the only Python version for which every requirement of the exercise has a package. All of them installed, none was left out. The ones that matter to the simulation: numpy 1.26.4, pandas 2.3.3, torch 2.8.0, gymnasium 0.28.1, scikit-learn 1.2.2, NREL-PySAM 8.0.0. The full list is in `environment.txt`. The exercise does not pin PySAM, which produces the solar, or torch, so these are what installed on this date.
- Exercise repository at commit `28ab31e88f9f4e1559bca7be3aaae8c918a20f83`, simulator code unmodified. The simulator is imported from `annex96_source/citylearn/__init__.py`, version 2.3.1. No citylearn package is installed.
- The simulator's two sizing catalogs were downloaded once from intelligent-environments-lab/CityLearn at tag v2.3.1 (URLs in `catalog_manifest.json`). The same two files in the exercise repository are identical.
  - `battery_choices.yaml`: SHA-256 `2271531b7b032c700db2a785e9426b7194eb41030721ef3d2d616f3c0eb19d40`
  - `lbl-tracking_the_sun-res-pv.csv`: SHA-256 `05a3f248a7250c47fac432b845b398b1605a65aaeecf43f16f62948cc06f3ce8`
- `runner.py` refuses data in the source folder, any step past 743 without the final scoring flag, data that does not match the January manifest, and any network use. The refusals are tested. In both January runs a step to 744 was also tried and refused. The final scoring flag has not been used to start the simulator.
- Before the copies were made, the dataset's `schema.json` was opened directly in the source folder, along with the first 744 rows of some files. The schema holds settings, including each home model's yearly minimum and maximum input values, and no hourly data. No February value was viewed.

### 2026-12-22: Gate 2, passed

`scorer.py` passes its hand worked cases in `tests/test_annex96_scorer.py`. It was committed in `b8a6e9d` before any simulator output existed.

### 2026-12-22: Gate 3, passed

The January copies were made by `tools/make_january_copies.py`. All 20,832 copied rows (744 in each of 28 files) match the source rows, and `schema.json` and the 25 model files are identical. Manifest: `january_manifest.json`, SHA-256 `d2b2f6ef6e633451180d681c15b12782b8f91923b33a794b548975f67618a9b9` (LF line endings).

### 2026-12-22: Gate 4, failed

No candidate reproduces the January target, with or without the zero floor. There is no lane 1 yet and development stops here. Errors are each day's average load against that day's target.

| Controller, shipped defaults, battery idle | Zero floor | Days within 1% | Worst day | Mean absolute error | Mean error | Days above / below |
|---|---|---|---|---|---|---|
| TemperatureBasedRBC | yes | 4 of 31 | +39.8% (day 12) | 13.9% | +3.9% | 19 / 12 |
| TemperatureBasedRBC | no | 1 of 31 | +37.8% (day 12) | 15.4% | -6.7% | 10 / 21 |
| PITemperatureController | yes | 2 of 31 | +36.0% (day 12) | 13.8% | +5.7% | 18 / 13 |
| PITemperatureController | no | 1 of 31 | +34.2% (day 12) | 14.1% | -3.2% | 13 / 18 |

- With the zero floor both controllers run above the target on average, without it both run below. The daily errors go both ways, so no single offset explains the gap.
- Comparing with the day before or after makes the match worse, so the gap is not a shifted calendar.
- Checked in both runs: 25 separate agents, each home with its own temperature, its own setpoint and, for the PI controller, its own integral. Every heating action matches one worked out separately from that home's own readings. No battery moved any energy in any hour. A second run gave identical results.
- Diagnostic only, not a candidate: the simulator's own series without storage has 1 of 31 days within 1 percent under TemperatureBasedRBC (mean absolute error 15.4 percent) and 1 of 31 days within 1 percent under PITemperatureController (mean absolute error 14.1 percent). With idle batteries it is the same as the load without the floor.
- The cause has not been investigated yet. Nothing was tuned. All daily values are in `january_checks.json`.

### 2026-12-22: January facts

- Batteries start empty, in all 25 homes.
- The three solar forecast columns look 6, 12 and 24 hours ahead. Against what happened, direct sun is off by 1.5, 3.4 and 6.0 W/m2 on average, where January's mean is 127. An hour either way and the error is above 50.
- Heating actions have no effect in steps 1 to 14. The home models need that much history first, and until then the simulator delivers the heating in the data file. By the simulator's code, battery actions are not held back this way. No battery has been moved yet to confirm it.
- Sizes worked out from January:

| Home | Battery kWh | Battery kW | Heat pump kW |
|---|---|---|---|
| 112208 | 37.8 | 2.88 | 19.5 |
| 147002 | 21.0 | 3.84 | 26.4 |
| 179247 | 16.0 | 3.32 | 6.3 |
| 199613 | 32.4 | 2.88 | 19.5 |
| 20199 | 40.0 | 2.50 | 28.7 |
| 216895 | 16.5 | 1.61 | 7.4 |
| 223581 | 16.2 | 2.88 | 8.1 |
| 245723 | 38.5 | 1.28 | 26.8 |
| 247942 | 13.5 | 3.30 | 7.7 |
| 319918 | 14.4 | 7.68 | 7.8 |
| 376570 | 32.4 | 2.88 | 20.3 |
| 408344 | 25.0 | 2.50 | 7.7 |
| 409896 | 16.2 | 2.88 | 12.7 |
| 411001 | 13.5 | 3.30 | 12.0 |
| 425540 | 21.0 | 1.28 | 16.4 |
| 4421 | 14.4 | 7.68 | 16.5 |
| 460412 | 16.0 | 3.32 | 16.2 |
| 467125 | 22.2 | 7.07 | 12.6 |
| 481052 | 35.0 | 2.50 | 18.8 |
| 485614 | 31.5 | 1.28 | 9.8 |
| 498771 | 14.4 | 7.68 | 9.6 |
| 525859 | 15.0 | 2.50 | 12.0 |
| 538628 | 10.5 | 3.84 | 6.7 |
| 76701 | 16.0 | 3.32 | 8.3 |
| 88386 | 24.0 | 3.32 | 11.1 |

### 2026-12-22: Amendment 1, why Gate 4 failed and how the work goes on

Numbers are from `tools/lane1_check.py`, run on the January copies on this machine. A second run gave an identical file. Everything is in `lane1_january.json`.

#### Finding

- The January target was produced by the organizers' own baseline run, committed to the exercise repository on 2025-12-10 (commit `309b49d`). Its floored January load matches the target on all 31 days. The largest difference is 0.000004 percent.
- That run used PITemperatureController with kp 0.01 and ki 0.05 (`deploy_model.py` line 233 in that commit, `utilities/deploy_model.py` line 233 at the pinned commit) and moved no battery energy. Gate 4 tried the shipped defaults, kp 0.2 and ki 0.005.
- That run's solar, estimated from its generation, was about 125 kW across the 25 homes. The shipped setup has 241 kW. Solar sizing changed on 2026-01-19 (commits `3d9e44f` and `ea9fac7`). The Vermont target file has no later commit.
- The measured numbers are below. "This run" is PITemperatureController with kp 0.01 and ki 0.05 on the shipped setup, battery idle. Its batteries moved no energy, and every heating action matches one worked out separately for that home. The two swaps are diagnostic calculations using recorded loads, not simulations.

| January, 25 homes, 744 hours | Result |
|---|---|
| **Daily average load against the target** | |
| Organizers' run, floored | 31 of 31 days within 1% |
| This run, floored | 0 of 31 days within 1%, mean error -7.22%, worst -12.02% (day 24), all 31 days below |
| This run, without the floor | 0 of 31 days within 1%, mean error -12.74%, worst -45.84% (day 28), all 31 days below |
| Swap: this run's load with the organizers' solar, floored | 30 of 31 days within 1%, mean absolute error 0.15%, worst +1.45% (day 26) |
| Swap: the organizers' load with this run's solar, floored | 0 of 31 days within 1%, mean absolute error 7.25%, worst -12.26% (day 24), all 31 days below |
| **Score of this run** | |
| Deciding number (mean daily CV-RMSE) | 35.83 |
| **The two runs side by side** | |
| Battery energy moved, organizers' run and this run | 0 kWh and 0 kWh |
| Solar size, organizers' run (estimated) and this run | 124.8 kW and 241.0 kW |
| Mean hourly heating difference per home, organizers' run minus this run | -0.0717 kWh in home 245723, within 0.00001 kWh in the other 24 |
| Largest heating difference in any one hour | 14.76 kWh in home 245723, 0.0035 kWh in the other 24 |
| **Comfort in this run** | |
| Home hours below 20 C, above 24 C, in the band | 73.5%, 1.6%, 24.8% |
| Hours outside the band per home | median 583, from 275 to 744 |
| Hours below 20 C per home | median 583, worst 744, 5 homes below 20 C for all 744 hours |
| Degree hours below 20 C per home | median 1,213, worst 3,300 (home 425540) |
| Degree hours above 24 C per home | median 0, worst 340 (home 245723) |
| Coldest indoor temperature | 7.2 C |
| Home hours more than 1 C below the home's own heating setpoint | 51.4% |
| Of the 9,802 home hours with a setpoint of 20 C or more, share below 20 C | 52.5% |
| **Homes whose comfort condition is nonbinding** | |
| Lane 1 hours outside the band plus 7 reach the 744 scored hours | 7 of 25 homes (28%) |
| Their lane 1 hours outside the band | 744 in homes 179247, 319918, 425540, 460412 and 76701, 741 in home 467125, 738 in home 409896 |

- The last gap of about 1 percent (up to 1.45 percent, on day 26) is not explained. The organizers' run covered January and February in one run, so equipment sized from both months is a possible cause. Not tested, because it would need February data.
- What the comparison does show is that the gap comes from one home. In home 245723 the two runs' heating agrees to within 0.01 kWh in every hour until step 232, on day 10, and then moves apart. In the other 24 homes it agrees all month. A difference in heat pump size would be expected to show from the start and in more homes. A small numerical difference that grows would fit better, but that has not been tested either.

#### Decisions

- Gate 4 stays failed. Work goes on under this amendment.
- The simulator, dataset and target stay as shipped at `28ab31e`. This supports comparability with others using the repository. It does not guarantee it, since their scoring is not known.
- Lane 1 is PITemperatureController with kp 0.01 and ki 0.05, other settings default, battery idle. Reason: it is the controller that produced the target.
- Lane 1 does not reproduce the target on the shipped setup. Every lane is scored against the same target, so lanes compare fairly with each other. A lane's distance from the target includes this offset, and February's offset is not known.
- The comfort condition and every winning criterion are unchanged. The condition measures how long a home is outside the band, not how far. Under lane 1, 73.5 percent of January home hours are below 20 C. For the 7 nonbinding homes the condition cannot reject any controller, because lane 1's hours plus the allowance of 7 already reach the whole month. These are January counts. February's are not known.
- Supplementary reporting, which changes no winning criterion. Every lane's report will give:
  - the share of home hours below 20 C, above 24 C and in the band
  - hours outside the band per home
  - hours below 20 C per home: median, worst, and how many homes are below 20 C in every hour
  - degree hours below 20 C and above 24 C per home
  - the coldest indoor temperature
  - the share of home hours more than 1 C below the home's own heating setpoint
  - of the home hours with a setpoint of 20 C or more, the share below 20 C
  - the change in each of these against lane 1
  - the largest increase in discomfort degree hours for any single home against lane 1
- Every official run, February included, is made on this machine with the packages in `environment.txt`. The same code on a second machine gave a different January deciding number for the default PI controller (41.71 here, 42.52 there).

#### Disclosures

- On 2026-12-22 the organizers' run files (`outputs` folder in commit `309b49d`) were read on a second machine, the first 744 rows of each file, by a reader that stops there. Those files also hold February rows. No February value was kept or viewed. Those files are off limits from here on.
- On that second machine, exploratory January runs were made of both thermostat controllers, with default and organizers' gains, battery idle and on its default schedule, plus two checks that are not evidence: the December sizing code on January copies, and one solar multiplier fitted to the target. None was used to choose anything except to confirm the organizers' gains.
- The evidence file holds the January rows of the organizers' run (25 homes, 744 hours). It is not in this repository. Its SHA-256 is `04ad7d84f18a9f23f779a4271f71e57f3fba0b9c2a8b691e37f7c39e8ece887f`.

### 2026-12-22: Gate 5, first part, lanes 1 and 2 on January

Gate 5 is not finished until lanes 3 and 5 are run. The spending gate has not been read. Every number for lanes 1 and 2 is in `january_results.json`, worked out from the hourly logs. The logs stay outside this repository.

#### What was built

- `harness.py` runs every lane. It is the only code a lane needs to reach the simulator. It gives a controller plain data, releases each day's target at the last step of the day before, applies the zero export envelope, and logs every home and hour. The score rebuilt from a log is the score of the live run.
- Solve times go to a separate file beside each log, because clock times differ from run to run. The log keeps the solve status. The check that two runs give identical bytes covers the log only.
- **How the envelope sentence is read.** "That home's net load in the latest observation" is taken as the home's load less its solar, without the battery's own part, for every lane. Reason: the meter reading includes what the battery just did. After an hour of charging it is higher than what the home needs, and a limit taken from it would let the battery discharge into a surplus. After an hour of discharging it is lower, and the limit would stop a discharge the home can use.

#### Lane 1

It came out the same through the harness: every number in `lane1_january.json` is reproduced, the deciding number is 35.83, and two official runs gave identical logs.

#### Lane 2, tuning

- Lane 2 is hand written rules with six tunable numbers and no optimizer. How it estimates the next hour's load was chosen by comparing options on lane 1's January log.
- **First 40 runs: none met the comfort condition.** Their deciding numbers ran from 12.44 to 19.84. The worst home had from 20 to 73 more hours outside the band than under lane 1, where 7 are allowed. Only five homes ever failed (20199, 245723, 376570, 481052 and 525859), between 2 and 5 of them in each run.
- **Why.** Mostly added heat pushed them above 24 C. That side was the larger one in 144 of the 156 failures, and every run had a failing home with more than 7 extra hours above 24 C. These five homes also have the largest one hour temperature rises under lane 1, from 10.1 to 23.6 C. No other home rises more than 8.4 C.
- **The jump rule was designed after seeing those January failures.** Once a home's indoor temperature has risen more than a set number of degrees in one hour, it gets no added heat for the rest of the run. The rule uses only that home's own temperatures in that run, and names no home. The limits to try were picked by looking at when homes first jump in the first 40 logs. The limit took the place of the largest share of heating that easing can take away, now fixed at 0.5, so there are still six numbers.
- **I raised the tuning limit from 40 to 60 runs** after seeing the first 40, to try the new rule. The 20 added settings were committed before any of them was run. The rule for the setting kept did not change. All 60 runs are in `lane2_tuning.json`.
- One of the 20 was batteries only, with heating exactly what the thermostat asks for. Its indoor temperatures and heating were exactly lane 1's in every home and hour. Its deciding number is 20.89.
- 10 of the 20 met the comfort condition, batteries only included. The kept setting, run 53, has the lowest deciding number among them. The message of commit `0eccf73` says 9, which is a miscount.

#### Lane 2, result

| January | Lane 1 | Lane 2 |
|---|---|---|
| Deciding number (mean daily CV-RMSE) | 35.83 | 15.59 |
| Median day, worst day | 35.37, 58.34 | 13.74, 32.94 |
| Comfort condition | reference | met, worst home 7 extra hours (home 245723) |
| Home hours below 20 C, above 24 C, in the band | 73.5%, 1.6%, 24.8% | 68.7%, 3.0%, 28.3% |
| Coldest indoor temperature | 7.2 C | 6.0 C |
| Largest increase in discomfort degree hours in a home | reference | 50.6 (home 223581) |
| Total energy, floored | 68,788 kWh | 72,195 kWh (+5.0%) |
| Surplus from battery discharge | 0 kWh | 99 kWh in 358 home hours |

- Two official runs gave identical logs.
- **Lane 2 meets the comfort condition with nothing to spare.** Its worst home is at the limit of 7 extra hours. The same setting with half the added heat (run 52) fails, with 21 extra hours in a home. So the pass depends on details of January, and lane 2 may not meet the condition in February.

#### Forecast check

Mean absolute error of the built in forecasts, using only pairs where both hours are in January. It changed no controller.

| Hours ahead | Pairs | Outdoor temperature | Direct sun | Diffuse sun (not shown to controllers) |
|---|---|---|---|---|
| 6 | 738 | 0.15 C | 1.5 W/m2 | 0.3 W/m2 |
| 12 | 732 | 0.32 C | 3.4 W/m2 | 0.8 W/m2 |
| 24 | 720 | 0.67 C | 6.0 W/m2 | 1.4 W/m2 |

### 2026-12-23: Gate 5, lane 3's tuning and freeze

Lane 3 is frozen at setting 53. Lane 5 is not built, no diagnostic run has been made, and the spending gate has not been read. The design is in `lane3_design.md`, the model check in `lane3_model_check.json`, and every tuning run in `lane3_tuning.json`.

#### The optimizer was corrected after a result had been seen

- 59 settings were listed and committed before any of them was run. Run 1 was batteries only. Its temperatures and heating were exactly lane 1's in every home and hour, and its deciding number is 15.94. Run 2 was the middle setting. It was free to move heat as well, and it did worse: 20.00.
- **Why.** The optimizer took one step for the heating and the batteries of all homes together. When one or two homes would have gone past their comfort limit, the step was refused for the whole neighborhood, batteries included.
- **The correction.** Battery steps and heating steps are accepted separately, and heating one home at a time. Every plan is still rebuilt with the models and has to lower the same objective for the whole neighborhood. The objective, the models, the limits, the six numbers and the list of settings did not change. The new rule was tried on 90 logged hours of run 2, without a simulator run, before it was written into the design. The design was amended and committed before the code was changed.
- **Run 1 stayed eligible.** Fed run 1's log without the simulator, the corrected optimizer gave its battery and heating actions exactly in all 743 decisions.
- **The original run 2 could not be kept.** It was made with an optimizer that is no longer used. It stays recorded as it was. Settings 2 to 59 were then run with the corrected optimizer, the middle one first and alone. It gave 11.85.
- That makes 60 runs, the same number lane 2 received.

#### Tuning

- 59 runs were eligible: run 1 and the 58 with the corrected optimizer. **50 meet the comfort condition.** The nine settings that fail are 3, 17, 19, 20, 22, 23, 28, 43 and 44, with 9 to 20 extra hours in their worst home, where 7 are allowed.
- **Kept: setting 53,** by lane 2's rule, unchanged: the lowest January deciding number among the runs that meet the comfort condition. `margin_high` 0.5, `margin_low` 1.5, `surprise_c` 5, `heat_price` 0.03, `stored_value` 0, `tomorrow_weight` 1.0. It is also the lowest of all 59.
- In the 58 runs no solve failed, the fallback was never used and the harness cut no battery request.
- Lane 2's kept run and lane 3's kept setting are both numbered 53. That is a coincidence. They are different lists.

| January | Lane 1 | Lane 2 | Lane 3, setting 53 |
|---|---|---|---|
| Deciding number (mean daily CV-RMSE) | 35.83 | 15.59 | 11.44 |
| Comfort condition | reference | met, worst home 7 extra hours | met, no home has extra hours |
| Home hours above 24 C | 306 | 560 | 680 |
| Heat pump energy | 60,075 kWh | 61,932 kWh (+3.1%) | 62,223 kWh (+3.6%) |
| Total energy, floored | 68,788 kWh | 72,195 kWh (+5.0%) | 73,872 kWh (+7.4%) |

These are from the tuning run of setting 53. The official runs of lane 3 have not been made.

#### What this does not show

- **The lead is small and the month is the same.** Setting 53 leads setting 47 by 0.03. It was the best of 59 on the same January that lane 3's models were fitted on. So 11.44 is likely to flatter lane 3 compared with a month it has not seen.
- **It comes from the riskiest part of the list.** In the two balanced sets, settings 15 to 59, only 8 of the 15 runs with `margin_high` at 0.5 meet the comfort condition, against 14 of 15 at 1.0 and 15 of 15 at 1.5. Setting 16 differs from it only in `margin_low` and meets the condition with 6 extra hours. So lane 3 may not meet the condition in February.
- **More hours are too warm.** Hours above 24 C are 680 against lane 1's 306. The condition is met because each home has no more hours outside the band in total: the added heat takes away at least as many cold hours as it adds warm ones.
- It uses more energy than lane 1: 3.6 percent more in the heat pumps and 7.4 percent more in floored load.

### 2026-12-23: Gate 5, second part, lane 5, the official January runs and the spending gate

**Spending gate: 46.8 percent, so lane 4 is to be built, in a later session.** CV3 is 11.439599024245714 and CV5 is 6.085813671269456. The improvement is 46.800463387127046 percent, and 10 or more was needed. The number alone decides. It was read from the unrounded official scores. Every number is in `january_results.json`. The proofs are in `lane5_proof.json`.

#### Lane 5 and its proofs

- Lane 5 is lane 3's optimizer with its frozen settings, given the real future and copies of the simulator's own home models, with error sizes of zero. Nothing in it was tuned. It reads only its planning horizon, and nothing after January 31. No other lane receives its information. `mpc.py` and `lane3.py` did not change.
- **Replay.** Lane 5's copies were fed the recorded actions of lanes 1 and 2 from the first hour on, and never refreshed. Indoor temperature and charge came out the same in all 25 homes and 744 hours. The largest difference is 0.0 in both lanes.
- **Trial plans.** All 2,799 plans the optimizer tried in the first 40 decisions were carried out on copies of the simulator. Temperature, charge and battery electricity were the same in every one of the 24 hours ahead: 0.0. Identical heating gave identical temperatures in 231,827 home hours.
- **Isolation.** Trying plans changed neither the simulator, nor lane 5's own copies, nor the random states.
- **The whole month.** In both official runs the copies were compared with the simulator in every home and all 744 hours, the last one included. The largest difference is 0.0.

#### What the proofs found, all of it fixed before any full run

- **Cooling cap.** The simulator gives its network the cooling that was delivered, capped at the unit's power. Lane 5's copies were given the demand. The first replay was off by up to 0.0000076 C, above its limit of 0.000001, and failed.
- **Battery, first hour.** Where a limit cuts a battery's energy, the simulator takes the efficiency from what was asked. The optimizer sends what moved. The charge planned for the first hour was off by up to 0.0013.
- **Trial plans in batches.** Lane 5 was first built with batched trial plans. They differed from the simulator by up to 0.0000095 C one hour ahead and 0.000034 C at 24 hours. The cause was shown to be 32 bit rounding: in 64 bits the difference between batched and single plans falls to about 0.00000000000001 C. Small as it is, it changed an action by more than 0.001 in 13 of 40 tested decisions. Batched plans were replaced by the simulator's exact steps, and there is no switch back.

#### Departure from the design

Lane 5 also gets the data file's indoor temperatures for hours 0 to 13. The simulator uses them until its networks take over. The list in `lane3_design.md` does not name this. The design file is unchanged.

#### The runs

- All nine runs, the diagnostic run and two of each lane, started from one clean commit, `fa224b3`. No code changed between or after them.
- The two logs of each lane are identical.
- Lanes 1 and 2 repeat every number recorded in the first part. Lane 3 repeats the log of tuning run 53 in every number.
- No solve failed, the fallback was never used and the harness cut no battery request in lanes 3 and 5.
- The two lane 5 runs took 6,323 and 6,383 seconds, side by side: about 1 hour 46 minutes.

| January | Lane 1 | Lane 2 | Lane 3 | Lane 5 |
|---|---|---|---|---|
| Deciding number (mean daily CV-RMSE) | 35.83 | 15.59 | 11.44 | 6.09 |
| Median day, worst day | 35.37, 58.34 | 13.74, 32.94 | 10.55, 26.61 | 5.57, 25.88 |
| Comfort condition | reference | met, worst home 7 extra hours | met, no home has extra hours | met, worst homes 3 extra hours (245723 and 525859) |
| Home hours above 24 C | 306 | 560 | 680 | 333 |
| Home hours below 20 C | 13,680 | 12,772 | 12,633 | 12,862 |
| Coldest indoor temperature | 7.2 C | 6.0 C | 6.5 C | -3.1 C |
| Heat pump energy | 60,075 kWh | 61,932 kWh (+3.1%) | 62,223 kWh (+3.6%) | 60,445 kWh (+0.6%) |
| Total energy, floored | 68,788 kWh | 72,195 kWh (+5.0%) | 73,872 kWh (+7.4%) | 72,314 kWh (+5.1%) |

#### The diagnostic run, which is not a lane

Lane 3's fitted models, frozen settings, error margins and safeguards, with only the future replaced by the real one. It was run once, as declared, and is logged as `diagnostic_real_future`. It touched no tuning, no selection and no gate.

- Its deciding number is 3.69. That is lower than lane 5's 6.09, and it is lower on 22 of the 31 days.
- **It does not meet the comfort condition.** Two homes have more than 7 extra hours: 223581 with 18 and 88386 with 8.
- It has 674 home hours above 24 C, 61,689 kWh in the heat pumps (+2.7%) and 73,480 kWh in total (+6.8%).

#### What this does not show

- **Lane 5 is not the best that can be done.** The diagnostic run tracks the target better with simpler models, though it fails on comfort. So perfect information in this optimizer is not a ceiling, and 46.8 percent is not the most that lane 3 could gain. Why lane 5 does worse was not tested. One difference that may matter: with error sizes of zero lane 5 holds no home to its thermostat, while the diagnostic run holds 8 of 25 on average.
- **It does not show that AI will help.** The gate says that lane 4 is worth its cost to test. Lane 4 will not have the real future, and with lane 3's own models the real future alone took the number from 11.44 to 3.69.
- **The comfort condition counts hours and not depth.** Under lane 5, home 376570 fell from 20.8 C to -3.1 C in one hour. The thermostat itself asked for no heat in that hour, and the optimizer's comfort limit follows the thermostat's path, so the plan was not charged for it. A real house does not cool like that. It is how the simulator's network for that home behaves.
- This is January, the month lane 3 was tuned on. February has not been opened.

### 2026-12-23: Gate 5, second part, corrections to the record of lane 5's proofs

A review found that the entry above says more about lane 5's proofs than they had shown, and that one of them could no longer be repeated. **No lane result, frozen setting or spending gate number changed.** No lane was run again. `lane5.py`, `mpc.py`, `lane3.py`, `harness.py` and `january_results.json` are unchanged. Only the proof tool, its tests and `lane5_proof.json` changed. The replay and the stretch were run again, both from the clean commit `6e424f6`, and both passed. Every difference that was 0.0 before is still 0.0.

#### How many trial plans were compared

The entry above says that temperature, charge and battery electricity were the same for all 2,799 plans. That holds for temperature only. The 2,000 plans that measure slopes have no battery path, so there is nothing to compare for the battery. The tool now counts what it compares:

| Compared in all 24 hours ahead | Plans | Largest difference |
|---|---|---|
| Indoor temperature | 2,799 | 0.0 |
| Battery charge | 799 | 0.0 |
| Battery electricity, plan rounded to 32 bits | 799 | 0.0 |
| Battery electricity, plan not rounded | 799 | 0.0000002384185791015625 kWh |

- The 799 are the 759 candidates and the 40 thermostat paths.
- **Trial plans are carried out for the first of the two stretch runs only.** This was so before as well. The two runs' logs are identical.

#### Battery electricity was compared after rounding

- The tool rounds the plan's battery electricity to 32 bits before it compares. The entry above did not say so. The 0.0 for battery electricity is the difference after that rounding.
- Without the rounding the largest difference is 2.384185791015625e-07 kWh. This is a new measurement. It is reported beside the other and decides nothing.
- **Cause.** The simulator stores battery electricity in 32 bits, and the plan holds it in 64. Rounded to 32 bits, every plan is the simulator's number exactly, so all of the difference is that rounding. The largest is exactly 2 to the power of -22, the most that rounding to 32 bits can take from a number between 4 and 8.

#### The last sent plan was not compared

- In each stretch run the tool stopped at step 40 before it compared the plan sent by the 40th decision with what happened. So 39 sent plans were compared in each run, not 40.
- The tool now compares all 40 in each run, and stops with an error if any is missing. The largest difference is 0.0 in temperature and in charge.
- Apart from the header, the log of the new stretch is the same as that of the one before.

#### The replay could not be repeated

- The replay checked its two logs, those of lanes 1 and 2 of the first part, against the hashes in `january_results.json`. That file now holds the hashes of the official runs of the second part, so the tool refused the logs.
- The hashes of the first part's logs are now written in the tool, where the results file cannot overwrite them. The logs are the same ones as before. The replay was run again: 0.0 in all 25 homes and 744 hours, for both lanes.

The two records that the new ones replaced are kept in `lane5_proof.json` under `earlier`. All earlier logs are kept.

### 2026-12-24: January hindsight diagnostic, declared before it is run

Written before any part of it was run. It measures how much room daily changes to lane 3's settings have on January. **It is not a lane.** It changes no lane result, no frozen setting, no gate and no winning rule, and lane 3 stays frozen at setting 53 whatever it shows. Its only use is to decide which settings go on lane 4's registered list, by the rule below.

#### What is run

- Each day, every candidate setting is run for that day from the same starting state. One is chosen, its state carries into the next day, and the rest are thrown away.
- What carries over: the simulator with all its homes, the thermostat with its running sum, the last observations, and lane 3's whole state, including the day's gaps, the previous plan and the homes held by a surprise. A surprise hold is never cleared.
- Inside a branch the controller is lane 3 exactly: its models, forecasts, error sizes and safeguards. The optimizer is given no real future. The only hindsight is in choosing between branches after the day has been seen.
- **The boundary.** Steps count from 0. Day D's setting is used from step 24D-25, whose action lands in the day's first hour and at which its target is released, through step 24D-2. For day 1 that is steps 0 to 22.
- **Surprises at the boundary.** At step 24D-25 the controller is shown the last hour of day D-1. So day D's `surprise_c` judges that hour, and day D's own last hour is judged by the setting of day D+1. Earlier hours are never judged again.
- **Stage A, 27 branches:** `heat_price` 0.03, 0.01, 0.06 by `stored_value` 0, 0.03, 0.08 by `tomorrow_weight` 1.0, 0.5, 0.25. `margin_high` stays at 0.5, `margin_low` at 1.5 and `surprise_c` at 5.
- **Stage B, 81 branches:** stage A's list with `surprise_c` at 5, then 8, then 3.
- **Branch order:** as listed, with `heat_price` changing slowest and `tomorrow_weight` fastest within each value of `surprise_c`. Branch 1 is setting 53, in every day of both stages.
- **Both stages are run whatever stage A shows.** There is a review between them, for correctness only. Nothing about stage B changes because of stage A's result. If the review finds an error, the error, its correction and whatever is run again are written down here.

#### How a day's branch is chosen

1. For each home: its hours outside 20 to 24 C from hour 0 through the end of the day, less lane 1's for the same home and hours, from lane 1's official log. A branch is out if any home is more than 7 over.
2. Among the rest, the lowest CV-RMSE for that day wins, compared unrounded.
3. An exact tie goes to the first in the branch order, so to setting 53 if it is among the tied.
4. If every branch is out: the one whose worst home is over by the fewest hours, then the lowest CV-RMSE for the day, then rule 3. The day is marked and the run goes on.

#### Proofs, before either stage counts

All of them are made in full for each stage, with that stage's branches.

- **Forced run.** Setting 53 is chosen every day while every other branch is still run and thrown away. Every row has to be the same as in lane 3's official log. That log's hash covers its first line, which names the commit it was run from. So the new rows are hashed under the official first line, and the hash has to be the one in `january_results.json`. The other fields of the first line that should agree are compared one by one.
- **The comfort rule on a known path.** Lane 3's own official run is out under rule 1 on days 22 and 23, when home 88386 has 8 extra hours to date. The forced run has to show setting 53 as out on exactly those two days and on no other.
- **Day 31.** Every target in view is released on that day, so `tomorrow_weight` can have no effect. Branches that differ only in `tomorrow_weight` have to tie exactly on day 31, in the forced run and in the stage.
- **Starting state.** Its fingerprint, and that of the random states, is the same before the day's branches are run and after they are thrown away, every day and in every process, in the forced run and in the stage.
- **At the same time or one after another.** The forced run's branches are run again one after another, in processes that carry lane 3 from hour 0 and are handed nothing. Every branch has to give the same rows on every day.
- **The chosen schedule.** After a stage, its daily settings are run once from start to finish through the unchanged harness, with no copying. The rows have to be the same as the stage's.
- If any proof fails, the stage does not count, it neither passes nor fails, and work stops. The branch scores of the forced run are kept in its log and are not a finding.

#### The rule for lane 4's list of settings

It decides that list and nothing else. It is not a new spending gate and it changes no winning rule.

**A stage passes** if its deciding number is more than 5 percent below lane 3's 11.439599024245714, compared unrounded, and it meets the registered monthly comfort condition. The deciding number has to be **below 10.867619073033428**.

| Stage A | Stage B | Lane 4's list |
|---|---|---|
| passes | either way | `heat_price`, `stored_value`, `tomorrow_weight` |
| fails | passes | `heat_price`, `stored_value`, `tomorrow_weight`, `surprise_c` |
| fails | fails | `heat_price`, `stored_value`, `tomorrow_weight` |

- If neither passes, lane 4 goes ahead under the original spending gate, with this diagnostic's limits written down beside it.
- So the three settings are on the list in every case. What the diagnostic decides is whether `surprise_c` joins them.
- If stage A passes, stage B is reported and does not change the list.

#### Fixed runs, for reference only

- After stage A, its other settings are each run as one fixed setting for the whole month, through the unchanged harness. Two of the 27 were run in tuning, settings 22 and 53, so that is 25 runs.
- If stage A fails and stage B passes, the same is done for the rest of stage B's 81. Of those 54, three were run in tuning, settings 21, 23 and 44, so that is 51 runs. Otherwise they are not run.
- They show how much of a stage's gain one better fixed setting would give without any daily change.
- **The best one is reported twice,** among all of a stage's settings, those already run in tuning included:
  - the lowest deciding number among those that meet the registered monthly comfort condition
  - the lowest deciding number among those that are never out under rule 1, at the end of any of the 31 days. This is the comfort rule to date that the stages use. If none qualifies, that is reported
- **None of them can ever become lane 3's setting.** They are not tuning, do not count among lane 3's 60 runs, are not added to `lane3_tuning.json`, and change neither the result of a stage nor lane 4's list. Every one is reported.

#### What is reported

- For each day: the setting chosen, its CV-RMSE beside lane 3's, every branch's CV-RMSE and whether it was out, the worst home's extra hours to date, homes held by margins and by surprise, and whether rule 4 was used.
- For the month: the deciding number, its change in percent against lane 3's, whether the stage passes, days better than lane 3 out of 31, how often each setting was chosen, days rule 4 was used, and the comfort condition by the registered monthly rule.
- What happened to setting 53, in counts that add up to 31 days:
  - chosen
  - lost on tracking: not out, but another branch had a lower CV-RMSE
  - out under the comfort rule, while at least one other branch was not
  - every branch out, and another one chosen by rule 4
- For the days it was out, also whether its CV-RMSE was lower than the chosen branch's.
- The fixed runs: each one's deciding number, its comfort condition for the month and the days it was out under rule 1, beside the stage's.

#### Known before it was run

- Lane 3's own official run meets the registered comfort condition, which counts the whole month, although it is out under rule 1 on two days.
- The five settings already run in tuning, all for the whole month:

| Setting | `surprise_c` | `heat_price` | `stored_value` | `tomorrow_weight` | Deciding number | Comfort condition |
|---|---|---|---|---|---|---|
| 53 | 5 | 0.03 | 0 | 1.0 | 11.44 | met |
| 22 | 5 | 0.01 | 0.03 | 0.5 | 11.59 | not met |
| 21 | 3 | 0.06 | 0.03 | 1.0 | 14.64 | met |
| 23 | 8 | 0.03 | 0.03 | 0.25 | 11.59 | not met |
| 44 | 8 | 0.06 | 0.08 | 0.5 | 11.89 | not met |

- On day 31 rule 1 is the same as the registered monthly condition. So a stage can fail on comfort only if rule 4 is used on that day.
- Lowering `surprise_c` partway through the month can only add homes that are held, and they stay held. Raising it later releases none. So stage B can end worse than stage A although it has more to choose from.

#### What it cannot show

- It is a greedy choice made in hindsight. It is evidence of what daily changes to these settings can reach. It is not an upper bound, since a choice that gives up today to help tomorrow is never tried. So a stage that fails does not show that there is no room.
- The best of many branches, picked after the day is known, is partly luck. A controller that has to choose beforehand cannot count on the same gain. So a stage that passes does not show that lane 4 will win.
- A gain does not have to come from changing settings from day to day. One other fixed setting could give part of it. The fixed runs measure that for the settings they cover.
- Rule 1 is stricter than the registered comfort condition, which counts the whole month. Later days could have made up for earlier hours.
- The 5 percent here decides lane 4's list and nothing else. The registered margin for lane 4 is 5 percent or lane 4's January spread, whichever is larger.
- It speaks to a daily schedule only, and to January, the month lane 3 was tuned on.

### 2026-12-29: January hindsight diagnostic, results

Both stages were run under the declaration of 2026-12-24. The numbers are from `january_hindsight.json`. Branches are numbered in the declared order, which is not the numbering of lane 3's settings. Branch 1 is setting 53. Branches 28 to 54 are branches 1 to 27 with `surprise_c` at 8, and branches 55 to 81 are the same with it at 3.

#### Proofs

- **Both stages' proofs passed,** stage A's from commit `f1da8ae` and stage B's from commit `de9bbfd`. Both stages count.
- **Forced run.** Under the official first line its hash is the official one in both stages, and no field that should agree differs. Setting 53 was out on days 22 and 23 and on no other. Day 1 was the same as in tuning runs 22 and 53 in stage A and 21, 22, 23, 44 and 53 in stage B.
- **One after another.** 837 branch days in stage A and 2,511 in stage B, 0 different in both.
- **Starting state and day 31.** The starting states were unchanged and the declared ties on day 31 held, in the forced runs and in the stages.
- **The chosen schedule.** Run straight through, it gave the same rows in both stages. Every choice was also worked out a second time from the records: 31 days in each stage, no mismatch.
- **An earlier attempt at stage A's proofs stopped.** It was made from commit `9da3451`. The recorded reason is "the processes do not start from the same state". That check comes before day 1 is run. The attempt is kept in the record under `earlier`.
- **The correction.** Commit `b03a281` gives the cause: while it is built, the simulator draws values from Python's random generator for devices that no home has and for the other loads' device, and these differed from process to process. It says that no result depends on them. The generator is now seeded before every build. Commit `f1da8ae` makes a failed start check record what differs. The proofs were then run from that commit and passed.
- **The review between the stages.** Stage A's record was reviewed for correctness before stage B was run. The review found no error and led to no changes to stage B. The recorded code hash is the same for both stages.

#### Stage A, 27 branches

- **Deciding number:** 11.064513914175587. Lane 3's is 11.439599024245714, so the change is -3.2788309212163136 percent.
- **It does not pass.** It had to be below 10.867619073033428.
- **Days better than lane 3:** 25 of 31.
- **Comfort condition:** met. The worst home has 2 extra hours, where 7 are allowed.
- **Days rule 4 was used:** 2, days 9 and 28.
- **How often each setting was chosen:** branch 1, 5 days; branches 17 and 27, 3 days each; branches 2, 7, 12, 24 and 26, 2 days each; branches 5, 6, 8, 10, 13, 15, 18, 19, 20 and 21, 1 day each. The other 9 were never chosen.
- **Setting 53:** chosen on 5 days, lost on tracking on 19, out under the comfort rule on 5, every branch out and another one chosen on 2. 5 + 19 + 5 + 2 = 31.
- **On the 7 days setting 53 was out,** its CV-RMSE was lower than the chosen branch's on 2, days 10 and 29. It was not lower on the other 5, days 6, 9, 25, 26 and 28.

#### Stage A's fixed runs

25 runs were made, from commit `88250d0`. Branches 1 and 14 are tuning run 53 and tuning run 22. The best of the 27, reported both ways:

- **By the registered monthly comfort condition:** branch 1, setting 53, with 11.439599024245714. It is the lowest of the 12 that meet the condition.
- **Never out under rule 1 on any of the 31 days:** branch 11, `heat_price` 0.01, `stored_value` 0, `tomorrow_weight` 0.5, with 11.553598941542054. It is the lowest of the 7 that are never out.

Stage A's own deciding number is 11.064513914175587. `surprise_c` is 5 in all 27.

| Branch | `heat_price` | `stored_value` | `tomorrow_weight` | Deciding number | Comfort condition, worst home's extra hours | Days out under rule 1 |
|---|---|---|---|---|---|---|
| 1 | 0.03 | 0 | 1.0 | 11.439599024245714 | met, 0 | 22, 23 |
| 2 | 0.03 | 0 | 0.5 | 11.50090146953218 | not met, 11 | 13 to 25, 28 to 31 |
| 3 | 0.03 | 0 | 0.25 | 11.533070505103165 | not met, 10 | 29 to 31 |
| 4 | 0.03 | 0.03 | 1.0 | 11.781046689528042 | met, 7 | none |
| 5 | 0.03 | 0.03 | 0.5 | 11.839291289084239 | not met, 9 | 9 to 15, 28 to 31 |
| 6 | 0.03 | 0.03 | 0.25 | 11.737334081907063 | met, 4 | 9, 13 to 29 |
| 7 | 0.03 | 0.08 | 1.0 | 11.776636697503951 | not met, 12 | 26 to 31 |
| 8 | 0.03 | 0.08 | 0.5 | 11.884175824980778 | not met, 19 | 7, 26 to 31 |
| 9 | 0.03 | 0.08 | 0.25 | 11.672025114330863 | not met, 9 | 28 to 31 |
| 10 | 0.01 | 0 | 1.0 | 11.656853363792203 | not met, 11 | 24, 31 |
| 11 | 0.01 | 0 | 0.5 | 11.553598941542054 | met, 0 | none |
| 12 | 0.01 | 0 | 0.25 | 11.432464734180131 | not met, 32 | 14 to 31 |
| 13 | 0.01 | 0.03 | 1.0 | 11.624236789641282 | not met, 11 | 31 |
| 14 | 0.01 | 0.03 | 0.5 | 11.592208654022219 | not met, 20 | 8, 26 to 31 |
| 15 | 0.01 | 0.03 | 0.25 | 11.80134947467546 | met, 5 | none |
| 16 | 0.01 | 0.08 | 1.0 | 11.675192953415255 | met, 0 | none |
| 17 | 0.01 | 0.08 | 0.5 | 11.941347576399263 | met, 4 | none |
| 18 | 0.01 | 0.08 | 0.25 | 11.721588226003863 | not met, 8 | 31 |
| 19 | 0.06 | 0 | 1.0 | 11.718919635976954 | met, 4 | none |
| 20 | 0.06 | 0 | 0.5 | 11.938091680955544 | met, 0 | none |
| 21 | 0.06 | 0 | 0.25 | 11.77407414856399 | met, 5 | 7, 13 to 15, 18 to 29 |
| 22 | 0.06 | 0.03 | 1.0 | 11.8193125456383 | not met, 13 | 22 to 31 |
| 23 | 0.06 | 0.03 | 0.5 | 11.833251426359348 | not met, 12 | 14, 15, 21 to 31 |
| 24 | 0.06 | 0.03 | 0.25 | 11.82197413868686 | not met, 12 | 5, 7 to 31 |
| 25 | 0.06 | 0.08 | 1.0 | 11.654452198671349 | met, 2 | 2 to 5, 7 to 10, 12 to 15 |
| 26 | 0.06 | 0.08 | 0.5 | 12.059345103367516 | met, 1 | 21 to 24 |
| 27 | 0.06 | 0.08 | 0.25 | 12.010256627534556 | not met, 15 | 5, 7 to 19, 21 to 31 |

#### Stage B, 81 branches

- **Deciding number:** 13.016188141891348. Lane 3's is 11.439599024245714, so the change is 13.781856464585207 percent.
- **It does not pass.** It had to be below 10.867619073033428.
- **Days better than lane 3:** 12 of 31.
- **Comfort condition:** met. The worst home has 4 extra hours, where 7 are allowed.
- **Days rule 4 was used:** 0.
- **How often each setting was chosen:** branch 12, 6 days; branches 10 and 13, 3 days each; branches 2 and 26, 2 days each; branches 1, 8, 9, 11, 14, 16, 17, 18, 19, 22, 40, 46, 59, 62 and 78, 1 day each. The other 61 were never chosen.
- **Setting 53:** chosen on 1 day, lost on tracking on 30, out under the comfort rule on 0, every branch out and another one chosen on 0. 1 + 30 + 0 + 0 = 31.
- **Setting 53 was out on no day,** so there is no such day on which to compare its CV-RMSE with the chosen branch's.

#### Stage B's fixed runs

Not made. The declared rule is that the rest of stage B's 81 are run as fixed settings only if stage A fails and stage B passes. Stage B did not pass.

#### The rule for lane 4's list

- **Both stages fail, so lane 4's list is `heat_price`, `stored_value` and `tomorrow_weight`.** `surprise_c` is not on it.
- Lane 4 goes ahead under the original spending gate, with this diagnostic's limits written down beside it.

#### Three observations

These observations do not establish why stage B ended worse than stage A.

- **Stage B ended worse than stage A, although its 81 branches include stage A's 27.** Stage A's deciding number is 11.064513914175587 and stage B's is 13.016188141891348. Stage B's is 17.6390417405985 percent higher: (13.016188141891348 - 11.064513914175587) / 11.064513914175587 x 100.
- **Most of stage B's choices were exact ties.** Four counts, kept apart:
  - days with an exact tie for the best value: 24, days 5 to 8, 10 to 15, 17 to 21 and 23 to 31
  - of those, days other than day 31, the only day for which ties were declared: 23
  - days on which `surprise_c` 5 was chosen: 26, every day but 1, 2, 4, 9 and 22
  - days on which `surprise_c` 5 was the only best value: 2, days 3 and 16
  - On the 23 days the tied branches differ only in `surprise_c`. On day 31, 9 branches tied: they differ in `surprise_c` and also in `tomorrow_weight`, and the second is the tie declared for that day.
  - Rule 3 broke every tie. `surprise_c` 5 comes first in the branch order and was among the tied each time, so it was chosen on all 24. **The count of 26 days therefore overstates any preference for 5.**
- **Homes held by surprise.** In stage B the count is 8 for day 3 and 17 for day 4. For day 31 it is 7 in stage A and 19 in stage B. This fits what was written under "Known before it was run": lowering `surprise_c` partway can only add homes that are held, and they stay held, so stage B can end worse than stage A. That this is the cause is not established.

#### Limits

A stage that fails does not show that there is no room. This was a greedy choice made in hindsight, over these settings, one day at a time, on January only.

#### Where the evidence is

The numerical results and daily records are in `january_hindsight.json`. The commits below establish the history of the proofs, corrections and results. Both stages, their passed proofs and the 25 fixed runs were made with the same code, whose hash is `f2695b839790c84d8e47bfddf5fe4f389e2feb11c773552ea708c36de6b88974`. The stopped attempt's is `28ad83e3c75103e1d784a97bfe15befde1b7c30b1df59da492c201146a6d8412`.

| Recorded | Commit | Run from |
|---|---|---|
| Stage A's stopped proof attempt | `be7e79f` | `9da3451` |
| Stage A's passed proofs | `5097ff4` | `f1da8ae` |
| Stage A's result | `88250d0` | `5097ff4` |
| Stage A's fixed runs | `de9bbfd` | `88250d0` |
| Stage B's passed proofs | `93a5242` | `de9bbfd` |
| Stage B's result | `0d130fa` | `93a5242` |

The forced runs' logs are `stage_a_f1da8ae_forced.jsonl` and `stage_b_de9bbfd_forced.jsonl`. For these the record gives the hash of the rows under the official first line, the same for both: `7e403127ed30e354f0691eac429d76e00da6ec618f1ef9a5a01223f52961f297`. The other logs, with the SHA-256 of each file:

| Log | SHA-256 |
|---|---|
| `stage_a_5097ff4.jsonl` | `666b8b80dfd18c724847cd146affcec9b54fa1feacaa198160775b8bd6c0ab92` |
| `stage_a_5097ff4.branches.jsonl` | `9ae7392d8ad43b56bab1505cb47b1e22c2b17b7ca32838d27cc84e73d05a42a5` |
| `stage_a_5097ff4_straight.jsonl` | `aaf3dbae7501b6007e4e394d03082cd80f93f451a12fa57200954272dbafef7a` |
| `stage_b_93a5242.jsonl` | `8bf97e2e1516941ad36f2e0f9b0aeb32c6f100bcfba40717623cc01e53da5435` |
| `stage_b_93a5242.branches.jsonl` | `a32d4b534d5e1d27d7ca80daaabcafbc805c3041a52f2716e908271d1710afaa` |
| `stage_b_93a5242_straight.jsonl` | `a2ea255beb0a5b66324405118cf9a4fb6d0a012b00630cba5f33899582f080bc` |
| `lane3_tuning_53_corrected.jsonl` | `364b32e23f1423fff6bebcf980a25574bbd5f1415d796207a3482e0161ca0946` |
| `fixed_02_88250d0.jsonl` | `f084c0fa6f835da126dcbb257b254514517db9ebbd73944de8ca890660fb5c1a` |
| `fixed_03_88250d0.jsonl` | `967e83560c6b9a528e44270dfad7be04b44ff8631ec50fc8c424ca3389599b86` |
| `fixed_04_88250d0.jsonl` | `75925557af19b3e45b865a4c74044bb516374cd6341122c8732dff2638b38c81` |
| `fixed_05_88250d0.jsonl` | `b4bce67bff799c1ef37a254d15138a0c06bb3b9c0c70369f8902676e575ddcba` |
| `fixed_06_88250d0.jsonl` | `d70e1373e0993c35dc93914994aae3bd1fcf0446fe2fa0a12efe03b3516952d4` |
| `fixed_07_88250d0.jsonl` | `0c8acb60b6b09b0f050fc966b45ea0615af1c973fdbba5aac8470d754a322ee4` |
| `fixed_08_88250d0.jsonl` | `b33b2041c165691034ba3917fd6944400be0e0f11b1338fcee39dfddf8dc8f2b` |
| `fixed_09_88250d0.jsonl` | `1c472d44f283c3bfaedd81e6989455824c22f16bf1306770fbe2c5a6be53f609` |
| `fixed_10_88250d0.jsonl` | `8795f57461a9aec696772ce1bfbd6a5ab0653647164c4e32b597dbb053a6f2f0` |
| `fixed_11_88250d0.jsonl` | `9f16ab1f690a0ab2108f214b64d6a110f500acaf38058a82d544d1b2f63dc593` |
| `fixed_12_88250d0.jsonl` | `476d42b3d8000125705fa920d1f2db18dc452746b23488481aa52c0c69e55254` |
| `fixed_13_88250d0.jsonl` | `eb7008b4e7a6e82705293ddea37d68120ebdf5cae2351c8085b8ab5e9d6b81f0` |
| `lane3_tuning_22_corrected.jsonl` | `885912d4579e1af3cd2711ad88941f7ee9be2df98d8992dc002720e18ca996e0` |
| `fixed_15_88250d0.jsonl` | `cbfe8e622c7b1f3c132aa46b1ba8edc5435410627dd11bb5dc36bac8a5503403` |
| `fixed_16_88250d0.jsonl` | `ba782240b10acb8962fccb1e202686fd8bcbc226047a9fee0ac02d1aeba846d3` |
| `fixed_17_88250d0.jsonl` | `6bc3343611f94f0d80e6bca7e15eeffe9833dc18141e3b32640a2902832bc08b` |
| `fixed_18_88250d0.jsonl` | `13084aa7b6b3674ac9729319cb96a6640e4af426964d32bab3c618147726d4d4` |
| `fixed_19_88250d0.jsonl` | `2fa93bd4f09c221972b23a759f3eeb8af214ac6eaf338c7f3e48272816d723a0` |
| `fixed_20_88250d0.jsonl` | `b029cdfc9c9cc62aa784431a99f71d8bd2b75dcedb0ae59e308f8800213801f8` |
| `fixed_21_88250d0.jsonl` | `d467f0194c18304547b5efef2d9946c32319b3e41e1d4fc30b55d14ad8c8e9c8` |
| `fixed_22_88250d0.jsonl` | `419245aa72ba687e9ff2ebd0641838f567547e8c7bc9639c1504270eb6aa72ad` |
| `fixed_23_88250d0.jsonl` | `feb325099dc2edd97bbea7c945e3cf2ce7cd943c270ee159edaa824550529378` |
| `fixed_24_88250d0.jsonl` | `db7286a5d73aacf3584f29b64daf5faa1dc2e882dd989880933f83027b61dbc6` |
| `fixed_25_88250d0.jsonl` | `547f26dec0646700b2a83d432f6afd644b3703c4810cb217436195fa73e8385e` |
| `fixed_26_88250d0.jsonl` | `45c485daead82b40cbc170b8932f808069a4dcdba2e08e608518968f7c405a12` |
| `fixed_27_88250d0.jsonl` | `e7b89a6c1178b5f1e488e48bac4d04236ae6ff2bdc4009b02dfa6b2cf7693643` |

### 2026-12-29: Lane 4, design

Written before any lane 4 code exists and before any lane 4 model call.

- **Locked now:** the schedule, the permitted choices, the output, the inputs, how the model is called, the records, the guidance of the five prompts, development, selection, measurement, the spending rules and the proofs.
- **Locked before the first paid call:** the five complete prompt texts, the model identifier and its prices, and the limits on tokens in and out with the maximum cost of one attempt.
- **Locked at the first development run:** the exact identifier and the inference settings.
- **Locked after development:** what is listed under "Locked later".

#### Already registered and unchanged

- Lane 4's definition: under "Lanes".
- The information lanes 1 to 4 share: under "Same information for lanes 1 to 4".
- The winning rule, the margin, the spread, and the retry and fallback rule: under "What counts as a win".
- The list of settings, `heat_price`, `stored_value` and `tomorrow_weight`: under "The rule for lane 4's list" in the results of the January hindsight diagnostic. That diagnostic's limits are under "Limits" in the same entry and under "What it cannot show" in its declaration.

#### Schedule

- The advisor is called once for each day, when that day's target is released. That is the day boundary the hindsight diagnostic used: step 24D-25 for day D, and step 0 for day 1.
- That is 31 calls in a January run and 28 in a February run.
- Its choice holds for that whole day.

#### Permitted choices

Stage A's 27 branches, in the declared order. Branch 1 is setting 53.

| Branch | `heat_price` | `stored_value` | `tomorrow_weight` |
|---|---|---|---|
| 1 | 0.03 | 0 | 1.0 |
| 2 | 0.03 | 0 | 0.5 |
| 3 | 0.03 | 0 | 0.25 |
| 4 | 0.03 | 0.03 | 1.0 |
| 5 | 0.03 | 0.03 | 0.5 |
| 6 | 0.03 | 0.03 | 0.25 |
| 7 | 0.03 | 0.08 | 1.0 |
| 8 | 0.03 | 0.08 | 0.5 |
| 9 | 0.03 | 0.08 | 0.25 |
| 10 | 0.01 | 0 | 1.0 |
| 11 | 0.01 | 0 | 0.5 |
| 12 | 0.01 | 0 | 0.25 |
| 13 | 0.01 | 0.03 | 1.0 |
| 14 | 0.01 | 0.03 | 0.5 |
| 15 | 0.01 | 0.03 | 0.25 |
| 16 | 0.01 | 0.08 | 1.0 |
| 17 | 0.01 | 0.08 | 0.5 |
| 18 | 0.01 | 0.08 | 0.25 |
| 19 | 0.06 | 0 | 1.0 |
| 20 | 0.06 | 0 | 0.5 |
| 21 | 0.06 | 0 | 0.25 |
| 22 | 0.06 | 0.03 | 1.0 |
| 23 | 0.06 | 0.03 | 0.5 |
| 24 | 0.06 | 0.03 | 0.25 |
| 25 | 0.06 | 0.08 | 1.0 |
| 26 | 0.06 | 0.08 | 0.5 |
| 27 | 0.06 | 0.08 | 0.25 |

- `margin_high` 0.5, `margin_low` 1.5 and `surprise_c` 5 never change.
- The MPC is lane 3's, frozen.
- The advisor never commands a home.

#### Output

A JSON object with exactly two fields:

- `branch`: a whole number from 1 to 27.
- `reason`: one line of text of at most 200 characters. It is logged and has no effect on control. It is a stated justification and not proof of how the model reasoned.

A reply is invalid if it has any of these:

- a missing or an additional field
- a duplicate key
- a branch that is not a whole number from 1 to 27. A boolean or a number written as text does not count as one
- an empty reason, or a reason of white space only
- a reason of more than one line or over 200 characters
- any text outside the JSON object, a code fence included

White space around the JSON object is ignored.

A call times out after 120 seconds, applied to each attempt separately. Invalid replies and timeouts follow the registered rule: one retry, then branch 1 until the next scheduled call. Each one is counted and reported per run.

#### Inputs

All five prompts get the same input schema, built by the same rules, only from what lanes 1 to 3 may see. The values differ between runs, because each run's choices change its own state.

- the coming day's released target
- the built in forecasts inside the horizon
- equipment sizes as read at the start of the run
- the state at decision time: for each home, hours below 20 C and hours above 24 C, each given so far in this run and for the most recently completed day; the number of homes held by margins, held by surprise and still free; and stored energy as the observations give it. Held and free counts are taken after the latest available observation has been judged and before the new choice.
- the 27 branches with their values, and one plain sentence on what each of the three settings does, taken from `lane3_design.md`
- history: one line for every completed day of this run, with an outdoor temperature summary, the target's size, free and held home counts at decision time, the branch chosen, that day's CV-RMSE, that day's home hours below 20 C and above 24 C over all homes, and the homes that gained hours above 24 C that day

Not included:

- real future values
- the simulator's home models
- anything from February before the scoring run
- any number from another lane's run of the same month, lane 1's or lane 3's
- any table of January results, from fixed runs or hindsight choices

Homes are numbered 1 to 25, in the simulator's order. The dataset's own home numbers are not given. The advisor cannot see lane 1's results. Hours below 20 C and above 24 C are observed signals of risk. They are not the registered comfort condition, which is applied against lane 1 after the run.

History starts empty in every run. Nothing passes between development runs, measurement runs or months.

#### The five prompts

Only the guidance differs.

| Prompt | Name | Guidance | What it tests |
|---|---|---|---|
| 1 | Plain | No strategy is given. Pick the branch expected to track the coming day best while keeping comfort. | Whether the model can find useful settings from the information alone |
| 2 | Anchored | Stay on branch 1 unless the data gives a specific reason to move, and name that reason. | Whether selective departures from the frozen setting help |
| 3 | Look ahead | Weigh what the pick leaves for later: stored energy, homes still free, holds that cannot be undone, the forecasts, and whether a gain today costs flexibility. Stay inside the registered horizon and assume no target that has not been released. | Whether considering later consequences improves the month |
| 4 | Comfort first | Check each home's hours above 24 C and below 20 C separately. Give particular attention to recent increases in overheating and repeated increases in the same homes. Favor settings expected to limit further comfort deterioration, then favor tracking. The advisor cannot see lane 1's results. Observed discomfort is an indicator of risk and does not establish the registered relative comfort condition. | Whether protecting comfort preserves useful control |
| 5 | Adaptive | Compare earlier picks and their outcomes on days with similar weather, target and held homes. Favor branches that tracked better with acceptable comfort on comparable days. When evidence is thin, favor branch 1. | Whether recent experience improves later picks |

- **No floor is claimed for prompt 2.** One departure can affect later states, because holds are permanent.
- The five complete prompt texts are committed and hashed before the first paid call. None is edited after its first run.

#### Model

- Claude Opus 5.6, identifier `claude-opus-5-6`, as planned today. This is provisional.
- The identifier and its prices are confirmed from the provider's own documentation and written here before the first paid call.
- The exact identifier and the inference settings are fixed at the first development run and recorded in every log. They are the same for every development and measurement run in both months.
- A change forced before that run is written here, dated, before any call.

#### How the model is called

- The model call is made by a separate caller process. It is sent only the prompt text, the input block and the fixed model settings. It returns only the reply and the usage the provider reports.
- The run's own process keeps its network closed, as in lanes 1 to 3. It never holds the API key.
- The caller reads the key from its own environment. The key is never written to a log, a record or the repository.
- The run is started with the key removed from its environment, so the key reaches the caller by a route that does not pass through the run.
- The caller starts with an explicitly restricted environment containing only its credential and required operating system variables. Automatic use of environment proxy settings and user authentication files is disabled. TLS certificate verification remains enabled.
- The caller uses only packages already listed in `environment.txt`. No provider client library is used.
- The run's process applies the 120 second limit to the caller and checks the reply. Only a valid branch number reaches the controller.

#### Records

- The hourly log is written exactly as lane 3 writes it, with the AI columns left empty, so it can be compared by whole rows.
- The model identifier and the inference settings are written in the settings field of the hourly log's first line and in the advisor's log. The rows are compared whole. The fields of the first line are compared one by one, except lane, run, official, code_commit, clean_tree and settings, which may differ.
- The advisor has its own log, recording every scheduled decision, every attempted call, every retry, and every fallback, including decisions where no call was made.
- Each record holds the run, the day and the decision step; the prompt number and hash; the full input block and its hash; the reply as received, if there was one; whether it was valid, and if not, why; the branch used and the reason given; tokens in and out as reported; the cost charged; and what is left under the cap and the reserve.
- The logged hash covers the exact serialized input block delivered to the caller.
- Advisor logs stay outside the repository with the other run logs. Their hashes are recorded the way earlier entries record run logs.

#### Development

- Five prompts, two full January runs each: ten runs.
- Order: the first run of prompts 1 to 5 in that order, then the second run of prompts 1 to 5 in that order.
- Every run is recorded and reported, the unsuccessful ones included.
- Development runs do not count toward the spread.

#### Selection

Declared before any development run. All values are compared unrounded.

1. Eligible are the prompts that meet the registered comfort condition in every compared run.
2. Among the eligible, the lowest mean January deciding number is kept. A tie goes to the lower prompt number.
3. If none is eligible: the smallest worst comfort exceedance across the compared runs, then the lowest mean deciding number, then the lower prompt number. That none was eligible is reported with the choice.
4. If the second round cannot be completed, all five are compared on their first runs only. Completed second runs are reported separately.
5. If the first round cannot be completed, development stops and is reported. No prompt is selected and lane 4 is not measured.

#### Measurement

Three fresh January runs of the frozen configuration for the spread, and three February runs, as registered. Three is the registered minimum, chosen for cost.

#### Spending

**A hard cap of 75 US dollars** on all lane 4 model calls, development and measurement, both months.

The plan is 487 scheduled calls with at most one retry each: 310 in development, 93 in the January measurement and 84 in February. Today's estimate, which is only an estimate: about 8 cents a scheduled call, at 4 and 20 dollars per million tokens in and out. That is about 39 dollars for every scheduled call, and about 78 if every one were retried.

Before the token limits are fixed, an affordability check is worked out and reported:

| With every scheduled call retried | Attempts | Most that one attempt can cost under the cap |
|---|---|---|
| Measurement alone | 354 | 75 / 354 dollars, about 21.2 cents |
| One complete development round and all measurement runs | 664 | 75 / 664 dollars, about 11.3 cents |
| The whole plan | 974 | 75 / 974 dollars, about 7.7 cents |

**The maximum cost of one attempt can be at most 75 / 664 dollars.** The other two rows are for reference.

Rules:

- Every attempt has enforced limits on tokens in and tokens out. The limits, and the maximum cost of one attempt that follows from them, are fixed and written here before the first paid call, once the stand in harness shows the size of the real inputs.
- The harness adds up the cost from the usage each reply reports and enforces the cap itself, whatever any projection says.
- An attempt whose usage is not reported, such as a timeout, is charged at the maximum cost of one attempt.
- **The reserve** covers all measurement attempts still to come after the one proposed, each scheduled call counted twice for its retry, at the maximum cost of one attempt. Before any measurement run that is 354 attempts. An unused retry is released from the reserve when its scheduled call succeeds.
- Before every attempt, retries included, the amount already charged, plus the maximum cost of the proposed attempt, plus the reserve for all remaining measurement attempts after that attempt, must not exceed the cap. If it would, the attempt is not made.
- A development run starts only if its own worst case, 62 attempts at the maximum cost, also fits with the reserve. If it does not, that run and all later development runs are not made, and rules 4 and 5 under "Selection" apply.
- If an attempt is refused during a run, the advisor falls back to branch 1 for the rest of that run. It is logged as a fallback and reported.
- The caller makes no retries of its own, and automatic retries in its HTTP package are turned off. The only retry is the registered one.
- No paid call is made before 2027-01-01.

#### Proofs with a stand in model

All of them are required before the first paid call.

- A stand in that always answers branch 1 reproduces lane 3's official January log exactly, by the same comparison the forced run used. The hourly rows are compared whole. The advisor's log is separate and is not part of that comparison.
- Every kind of invalid reply listed under "Output" is rejected.
- Missing, malformed and timed out replies trigger the registered retry and fallback.
- The advisor cannot change anything but the three settings.
- Every decision, retry, fallback and cost is recorded, and the cap and the reserve are enforced before every attempt.
- **The information boundary holds.** Using January data and synthetic test fixtures only, changes to unavailable future observations, synthetic holdout rows and other lanes' results cannot change the advisor's input at decision time. Registered forecasts and released targets remain available. No actual holdout data is touched.
- **The caller's interface is limited.** The caller is sent only the prompt text, the input block and the fixed model settings, and the bytes it is sent match the logged input block. Its code opens no file, reads nothing from its environment but the key, and imports nothing from the simulator or the harness. A test checks each of these. This proof covers the caller's own file. It does not cover Python or the HTTP package, which open their own module and certificate files.

#### Locked later

- **Before January measurement:** the selected prompt and its hash, the model and inference settings, the final implementation commit and the proof results.
- **After January measurement:** the resulting spread.
- The addendum is completed, committed, pushed and sent before February, as registered.

#### What this entry does not change

Lanes 1, 2, 3 and 5, the winning rule, the margin, the spending gate and February's protections.

#### Limits

- Choosing among five prompts by January score is tuning on the month lane 3 was tuned on.
- If lane 4 does not win, that shows this advisor design on these three settings did not. It does not show that a language model cannot help.
- Hours above 24 C and below 20 C are signals the advisor can see. They are not a substitute for the registered comfort condition.
- The caller runs under the same account as the run. Its isolation rests on its interface and its code, not on the operating system.
- The run's network is closed inside its own Python process. That does not reach the caller, and it is not a firewall.

### 2026-12-29: Lane 4, offline harness and stand in proof

This is the record of lane 4's offline harness and of the proofs made with a stand in, which is no model. No model was called and nothing was spent.

#### The code

Commit `9be276b180cb781f282450001e62bc70ff3095b5`.

- **Six files under `annex96`:** `lane4.py`, `lane4_advisor.py`, `lane4_input.py`, `lane4_spending.py`, `lane4_stand_in.py` and `tools/run_lane4.py`.
- **Five test files under `tests`, with 188 tests:** `test_annex96_lane4.py` (32), `test_annex96_lane4_advisor.py` (91), `test_annex96_lane4_input.py` (24), `test_annex96_lane4_spending.py` (28) and `test_annex96_run_lane4.py` (13). They share the made up homes and callers in `annex96_lane4_fakes.py`.
- No existing file was changed.
- The real caller is not written yet.

#### The registered proof: branch 1 reproduces lane 3's official January log

**Passed.** It was run once, on 2026-12-29, from that commit on a clean tree, with `against_the_official_log()` as it is. It took 5 minutes and 57 seconds.

- **Rows.** All 19,344 hourly data rows are byte for byte identical to those of lane 3's official log.
- **Hashes.** The rows are identical. The two complete files have different hashes, because their first lines differ in the permitted fields.

| What is hashed | SHA-256 |
|---|---|
| The proof's own hourly log, as a file | `b5ccebba39e5f82e99e61c047337430ef2681726b08a0b89a1d40ea5861c9084` |
| The proof's rows under the official log's first line | `7e403127ed30e354f0691eac429d76e00da6ec618f1ef9a5a01223f52961f297` |
| Lane 3's official log, as a file | `7e403127ed30e354f0691eac429d76e00da6ec618f1ef9a5a01223f52961f297` |

- **First line.** Both have the same 17 fields. The 11 outside the permitted six are identical. The six:

| Field | Official log | Proof |
|---|---|---|
| `lane` | 3 | `not_a_lane_stand_in_advisor` |
| `run` | 1 | 1, the same |
| `official` | true | false |
| `code_commit` | `fa224b317e19da9b325accde2567a87a49907f69` | `9be276b180cb781f282450001e62bc70ff3095b5` |
| `clean_tree` | true | true, the same |
| `settings` | lane 3's frozen settings | the settings the advisor cannot change, and the stand in's description |

- **Inside `settings`:**
  - the same in both: `margin_high` 0.5, `margin_low` 1.5, `surprise_c` 5.0 and `batteries_only` false
  - only in the official log: `heat_price` 0.03, `stored_value` 0.0 and `tomorrow_weight` 1.0
  - only in the proof: `model` `stand_in_not_a_model`, `inference` empty, `prompt` 0, `prompt_sha256` `34b98564bad156ec97a75c82e64c044220915cbf329f512b90a388cfce49ace4`, `time_limit_seconds` 120, `run_kind` `development`, `run_number` 1, `stand_in` true and `stand_in_answers` with the one answer 1
- **Decisions.** 31, at step 0 and every 24 steps from 23 to 719. 31 calls and 31 valid replies. 0 retries, 0 invalid replies, 0 timeouts, 0 refused attempts and 0 fallbacks. The advisor's log has 62 records after its first line, one call and one decision for each day. The controller was called for a decision 743 times, at steps 0 to 742.
- **Bytes.** For all 31 calls, the bytes the stand in received match the logged input block.
- **Money.** 0.0465 dollars for this proof alone. It is simulated, with a made up maximum and made up prices. Nothing real was spent and no paid ledger exists.

#### What the proof establishes and what it does not

- It establishes that the whole advisory layer changes nothing in the simulation when branch 1 is chosen on every day of January.
- It establishes nothing about whether a language model improves performance, and nothing about February.

#### The seven proofs

These are the proofs listed under "Proofs with a stand in model" in the design entry, in that order. The test files are under `tests`.

| Proof | Status | Where it is shown |
|---|---|---|
| Branch 1 on every day reproduces lane 3's official January log | shown | the run above, and `test_annex96_run_lane4.py` on made up homes |
| Every kind of invalid reply is rejected | shown | `test_annex96_lane4_advisor.py` |
| Missing, malformed and timed out replies trigger the retry and the fallback | shown | `test_annex96_lane4_advisor.py` and `test_annex96_lane4.py` |
| The advisor cannot change anything but the three settings | shown | `test_annex96_lane4.py` |
| Every decision, retry, fallback and cost is recorded, and the cap and the reserve are enforced before every attempt | shown | `test_annex96_lane4_advisor.py` and `test_annex96_lane4_spending.py` |
| The information boundary holds | shown | `test_annex96_lane4_input.py` and `test_annex96_lane4.py` |
| The caller's interface is limited | **shown only in part** | `test_annex96_lane4_advisor.py` and the run above |

**The proof about the caller's interface is shown only in part.** The tests show that the request contains only the prompt text, the input block, the fixed model settings and the lengths of the two text parts. The stand in receives its prescribed answer and simulated token counts separately as test instructions. The bytes delivered match the logged input block on all 31 calls. The tests also check the stand in's own file. The corresponding checks on the real caller wait until it exists and are required before the first paid call.

#### Two checks made before the proof

These are checks and not proofs.

Both were made before the code was committed. The two day logs record commit `b4ee8fa6e8950aa589807830ec3c7495d99e22a4` and `clean_tree` false. The first two days were run twice, with the same rows, and those two runs are the 0.0090 dollars in the ledger before the proof. The replay's 31 block hashes equal those in the proof's advisor log.

- **The replay of lane 3's official log through the input builder.**
  - It gave 31 input blocks of 3,166 to 8,378 bytes, with a median of 6,238. These are bytes. They are not token counts and not worst case bounds.
  - There was no difference against the scorer over 30 completed days and 750 home days, and none in the held homes over 743 hours.
  - The last hour's actual observations are in no input block. The final decision is made at step 719, with 30 completed days of history.
- **The first two days on the simulator, with the full January horizon.** 1,248 rows, identical to those of lane 3's official log.

#### Readings taken where the registered text left a case open

Three with a consequence:

- **The input block gives no date, day number or run length.** The history has one line for each completed day, so the days can be counted. Consequence: the advisor has no explicit sign of the final day.
- **What each of the three settings does is given word for word from the table in `lane3_design.md`.** Consequence: the advisor is given phrases, where the design entry says "one plain sentence".
- **The history shows the branch that controlled the homes.** Consequence: after a fallback that is branch 1, with no mark in the block. The advisor's log keeps whether a branch was chosen or imposed.

The others:

- Each of the next 24 hours gets the forecast with the shortest lead already issued. Hours with no forecast yet are left out.
- Equipment sizes are battery kWh and kW, heat pump kW and solar kW. Stored energy is the state of charge as observed.
- Nothing in the block is rounded.
- Only the three registered counts are given. A home held by both margins and surprise counts under margins. A home with an unusable model is not counted as free.
- "Homes that gained hours above 24 C" means homes with at least one such hour that day.
- The outdoor summary is the lowest, mean and highest observed.
- A branch written as 1.0 is invalid. Any line break in the reason is invalid. Only JSON white space is ignored around the object.
- Reported usage that costs more than the maximum is charged in full. Malformed usage is charged at the maximum.
- Each attempt is charged at the maximum before it is made, so an attempt that is cut off stays charged.
- An unfinished measurement run stays in the reserve in full.
- Every record of the advisor's log carries the full input block, and a refused attempt has a record of its own.

#### Where the evidence is

The files are with the other run logs, outside the repository, in `annex96_runs/lane4_stand_in`.

| File | Bytes | SHA-256 |
|---|---|---|
| `proof_9be276b.jsonl`, the hourly log | 12,758,869 | `b5ccebba39e5f82e99e61c047337430ef2681726b08a0b89a1d40ea5861c9084` |
| `proof_9be276b.timing.jsonl`, the timing file | 18,781 | `22771cf26fbe9e72b19956c4b06fe13aad1660819f80b24902daa9714dcb63bd` |
| `proof_9be276b.advisor.jsonl`, the advisor's log | 443,880 | `e2c2114bf5c35686f2f5978239c531af6aad0a0e0d5eb2125a025f8bedd89fa1` |
| `proof_9be276b.check.json`, the check file | 595 | `41d16163c16f402697cf2e1ab1d4ab4e103145d2423567640d5248a52aa45b6a` |

The stand in's ledger, `ledger.jsonl`, before and after this proof:

| Ledger | Bytes | SHA-256 | Simulated charges |
|---|---|---|---|
| Before | 1,604 | `e12d78055dded5955c59e45cec2e282ac0a395c045fbb33799bfa628251bb446` | 0.0090 dollars |
| After | 7,728 | `37b849b5ad2cc292a85b88630101103bf0d073ac9b5885cf0db08284aaded88f` | 0.0555 dollars |

The ledger is cumulative. Its earlier 1,604 bytes are unchanged at the front, and the difference of 0.0465 dollars is this proof. Later activity with a stand in will change its hash.

#### What still waits before the first paid call

- The real caller, and the proof about its own file.
- How the key reaches the caller. The harness as built starts the caller from the run, with an environment the run builds. That fits the stand in only.
- The limits on tokens in and out and the maximum cost of one attempt, set so that one attempt cannot cost more than that maximum.
- The five prompt texts and their hashes, and the confirmed model identifier and prices.
- The ledger marks a run finished at the last step, before the last rows of the hourly log are written. This is looked at before any paid measurement run.

#### What this entry does not change

Lanes 1, 2, 3 and 5, the design entry, the winning rule, the margin, the spending gate and February's protections.

### 2026-12-30: Lane 4, clarification of what the caller returns

The design entry of 2026-12-29 says the caller "returns only the reply and the usage the provider reports". The caller also returns three observations. None of them changes a rule.

- **The stop reason:** as the provider gives it, or null.
- **The HTTP status:** the status of the response as an integer, or null when there was no response.
- **The kind of failure:** one word from a fixed list, or null when nothing failed.
  - The provider's own error types: `invalid_request_error`, `authentication_error`, `billing_error`, `permission_error`, `not_found_error`, `conflict_error`, `request_too_large`, `rate_limit_error`, `api_error`, `timeout_error` and `overloaded_error`.
  - The caller's own words: `no_response_timeout`, `connection_failed`, `tls_failed`, `unreadable_response` and `other`.
  - A provider error type outside the eleven listed above is `other`, even if it matches a word reserved for the caller.

The caller returns only the reply, the reported usage and these three observations. No provider error message, raw response body, header or request identifier leaves the caller.

All three are recorded in the advisor's log. Each run reports the number of attempts whose stop reason is `max_tokens`. A retry counts as an attempt of its own.

The rules under "Output" alone decide whether a reply is valid. A valid reply at the output limit counts. An invalid or missing reply follows the registered retry and fallback like any other, with the one exception under "A development run that cannot reach the model" in the amendment below.

Why:

- With this model, thinking counts toward the output limit. The stop reason shows which attempts reached it.
- The amendment below lets a development run be started again after a fault that kept it from reaching the model, once the fault is identified. Without the status and the kind of failure, every fault looks the same.

The caller was built with the stop reason on 2026-12-30, before this entry was committed. The other two are not built yet. No lane 4 model call has been made.

### 2026-12-30: Amendment 2, lane 4's spending, time limit and runs that are cut off

Written before any lane 4 model call and before February is opened. It changes the input limit, how the 75 dollars are enforced, when the reserve is released, and what happens to a run that is cut off. Every earlier rule holds wherever this entry does not change it.

#### Model and settings

- The identifier is `claude-opus-5-6`, as planned.
- The prices checked on 2026-12-30 are 4 dollars per million tokens in and 20 dollars per million tokens out.
- Thinking is adaptive and always on. The request sets effort to `medium` and `max_tokens` to 2800. The output limit holds the thinking and the reply together, and the reported output tokens are counted once.
- The full prompt is sent as the system prompt and the input block as one user message, with API version `2023-06-01`. No tools, no streaming, no prompt caching and no temperature are asked for.
- Neither the caller nor its HTTP package retries a request.

The identifier, the settings and the prices are confirmed again before the first paid attempt. A change that is needed is written here, dated, before that attempt. The identifier, the inference settings, the prompts and the limits are fixed at the first development attempt, an attempt of a run that is later cut off included. They are the same in both months. A change that would break the registered accounting or the comparison stops all paid calls until a dated entry reviews it.

The provider's pages checked on 2026-12-30: the [model overview](https://platform.claude.com/docs/en/models/overview), the [pricing](https://platform.claude.com/docs/en/about-claude/pricing), the [token counting](https://platform.claude.com/docs/en/build-with-claude/token-counting) and the [errors](https://platform.claude.com/docs/en/api/errors).

#### Spending and the input limit

The budget stays 75 dollars for all of lane 4: development, measurement, failed attempts and runs that are cut off, in both months.

The design entry calls this a hard cap on all lane 4 model calls and requires an enforced limit on tokens in. Neither can be enforced as written. The request has no setting that enforces this experiment's input token limit. The provider documents no guaranteed bound from the counted bytes to billable input tokens. This entry replaces them with a limit in bytes and a check in the ledger before every attempt. **What the provider charges can be more than 75 dollars if the assumption below is wrong.** No limit at the provider and no comparison with the provider's bills is part of this.

- **The input limit.** The run counts the bytes of the exact prompt and input block together, in UTF-8. Above 13,000 it refuses the attempt before a charge is written down or a caller is started. The caller checks the lengths again before it sends. A refusal is logged and branch 1 holds for the rest of the run.
- **The assumption.** For the reservation only, at most one billable input token is assumed for every counted byte. The provider does not guarantee this. Its token counting gives estimates, and no token counting call is made.
- **The reservation.** (13,000 x 4 + 2,800 x 20) / 1,000,000 = 0.108 dollars for one attempt. That is under 75 / 664 dollars.
  - One development round of five prompts and all six measurement runs are at most 664 attempts with retries, or 71.712 dollars reserved, before any restart.
  - Both development rounds and all measurement runs could be 974 attempts, or 105.192 dollars at that rate. The second round is made only if it can be afforded.
- **The check before every attempt.** What is already charged, plus 0.108 dollars for this attempt, plus the reserve for the measurement attempts still to come, is at most 75 dollars. The reserve and the release of unused retries are as in the design entry, with the two marks below. A development run starts only if all its 62 possible attempts fit with the reserve. The same checks apply on every restart. No restart resets what was spent.
- **Settling.** The reservation is written down before the request goes out. It is settled from the reported tokens: input, cache creation input and cache read input summed once at the input price, and output at the output price. With no usable usage report the full reservation stays charged. This is careful accounting under the assumption. It does not show what was billed.
- **A crash before settling** leaves the reservation charged. An overrun in that attempt can stay unseen. A ledger that cannot be read, or whose last line is not whole, is refused. All earlier records are kept.

If 2,800 tokens are not enough for the thinking and the reply, some replies may be cut off before they are complete. Invalid replies follow the registered retry and fallback. The number of attempts that reached the output limit is reported for every run.

#### Tripwire

A settled charge above 0.108 dollars, or reported input tokens above the counted bytes, trips the ledger. The full charge is written down even where it is above the reservation. A ledger that is opened again works the trip out from the same settling record.

- A valid reply of the attempt that tripped counts for its day. If that reply is invalid, no further paid attempt is made and branch 1 holds.
- Every later decision of the run uses branch 1. The first refused attempt, if one was due, and every later decision without a call are logged.
- No run begins while the trip stands.

Only a separate command clears the trip. The ledger records the date of the trip and the attempts. Clearing needs a dated entry here, published after the trip and dated on or after its day, that names the attempts, says what was found and gives the reason to go on. The ledger records that entry and those attempts. Clearing removes no charge and does not get past the budget check.

#### The size of the prompts

- Each full prompt is at most 2,500 bytes in UTF-8: the shared part, the guidance and everything between them. That leaves 10,500 bytes for the input block.
- Before the first paid call this record holds all five full texts, the hashes of the shared part, of each guidance and of each full text, and the analysis of the input block's size.
- The analysis uses made up boundary cases, with no exercise data and no simulator. It covers the longest history, all 25 homes listed where a line can list them, the widths of the numbers and what the serialization adds. It says which figure is a shown upper bound and which is only the largest case tried.
- If that bound plus the longest prompt is above 13,000 bytes, the prompts are shortened before they are fixed, or the open risk is written here before going on. The refusal at run time stays in every case.

#### The time limit

- The run uses a clock that only goes forward. The 120 seconds of an attempt begin immediately before the run attempts its first write to the launcher, even if no byte gets through. They include the transfer through the pipes, the start of the caller and the arrival of the whole reply.
- The run's receiving thread stamps a reply when its last byte has arrived, before it is queued. A reply for the attempt at hand that arrived at or before the limit is in time, even if it is handled later. A later one does not count. Part of a reply is not a reply.
- Every retry has 120 seconds of its own.
- **On a timeout** the caller is ended, and the launcher confirms to the run that it is gone before another attempt is made. The run allows 10 seconds from declaring the timeout to receive confirmation for that same attempt. Those 10 seconds include sending the cancellation and are separate from the 120.
- **The run stops** if the request cannot be written within the limit, if the confirmation does not come, or if it cannot be shown that the caller is gone. No further attempt is made while that is open. The evidence is kept.
- A run that stops this way is a run cut off before its first mark, and the rules for that below decide. The stop alone does not allow a restart. It takes precedence over the first-decision exception below, even if it occurs on the retry.
- A reply is never used for another attempt than its own.

#### Two marks for a run

Every interruption is recorded: the cause, the run, what its attempts were charged and what evidence is left. The original logs stay as they are. A file that replaces one, or a record of a recovery, can be told apart from the original.

1. **`decisions_finished`** is written only when the last scheduled decision is made and its record is safely on disk. The run leaves the measurement reserve at this mark. Until then a measurement run that is cut off stays in the reserve in full.
2. **`run_complete`** is written only when both logs are closed and checked, both hashes are recorded, and the recorded code commit and the clean tree have been checked again. If that check fails, the mark is not written and the difference is reported.

#### A run that is cut off

**Between the marks.** The run can be finished only by a recovery without the model. The model is never asked to decide a day again.

- The recorded branches and fallbacks are applied with the original code and settings.
- It counts only with exactly one record for every scheduled decision, in order, the same hash for every input block built again, and every whole hourly row that survived identical to the recovered one.
- The run's identity, its prompt hash and its code version are checked. A broken last line is kept as evidence.
- The recovery is written apart from the original. The ledger and the report record its link to the original run, the hashes and how the checks came out.
- A recovery that passes counts once. One that fails loses the run, and nothing replaces it.
- A stop by hand between the marks never allows a new paid run. In development and in January measurement it still needs the same recovery, since every decision is already made.
- In February a recovery is made only after a documented crash, under the registered rules of the scoring session. No other interruption in February allows a rerun.

**Before the first mark.**

- A documented crash of the process, loss of power or failure of the machine allows the same numbered run to be started again with the same configuration. The cause is written here before the restart.
- The evidence and the charges of the run that was cut off are kept. What it produced is not used for selection or measurement.
- This holds for development and for measurement.
- A stop by hand, by accident or on purpose, gives no right to a restart. An interruption that cannot be explained is not taken to be a crash.
- No run that finished is made again because of its result.

#### A development run that cannot reach the model

This is one narrow exception to the ordinary fallback, in development only. It does not widen February's crash rule and gives a measurement run no further attempts.

- If the first scheduled call of a development run and its retry were both made, and each returned neither a reply nor a usable usage report, the run stops before either mark. Both charges and all evidence are kept.
- A refusal to make an attempt does not count as one. A reply, an invalid one included, or a usable usage report on either attempt rules the exception out.
- The two attempts alone do not show the cause. The run is started again only after a dated entry here names a fault in the infrastructure or the configuration and what corrected it. It keeps its run number and the fixed settings. Nothing restarts by itself.
- If no such cause can be shown, the round is incomplete.
- Missing replies in measurement follow the registered retry and fallback.

#### Order, selection and incomplete results

- Development runs are made in the registered order. Each is settled, complete or recovered, before the next begins.
- If a development run is lost, is stopped by hand before its first mark or cannot be started again under these rules, development stops. Rules 4 and 5 under "Selection" apply: an incomplete first round gives no selected prompt and no lane 4 measurement, and an incomplete second round leaves the selection to the complete first round. What there is of the second round is reported apart.
- Before January measurement this record holds the selected prompt's number and the SHA-256 of its full text, the model and settings, the final implementation commit and the results of the proofs. Every measurement run needs both that number and that hash.
- All complete measurement runs are counted. With fewer than three that qualify in either month, lane 4's comparison is reported as inconclusive. Without the January spread lane 4 does not go on to February. No other run takes a missing one's place, and the January spread is not estimated from fewer than three.

#### What rests on the code and not on the operating system

- Paid runs are made on Windows only, where the system ends every process the launcher started when the launcher ends.
- The caller and the simulation run under the same account. What separates them is their interfaces and the reviewed code. No firewall and no sandbox of the operating system is claimed.

#### Due before the first paid call

- The amended rules are tested offline, and the registered stand in proof is run again from the reviewed implementation commit. The launcher, the caller, the test results and the proof are recorded here. All of this is still to come.
- What runs from `distutils-precedence.pth` and `pywin32.pth` when the caller is started with `-I -B` is looked at and recorded. So are the source of the pinned certificates and the four headers the HTTP package adds: `Host`, `Content-Length`, `Accept-Encoding` and `User-Agent`.
- The real caller is started offline with the real interpreter and flags, only what the system needs in its environment, no key and no input. It has to end with exit code 2 and nothing on its standard output or its error output. This checks the start and the imports only. Before January the refusal can come before the input is read. The connection to the provider stays unchecked.
- The made up caller of the tests takes no key or a made up one only. It refuses any other value without printing it, and uses a fixed marker to show that error output is thrown away.

#### What this entry does not change

February's one session and its protections, the addendum due before February, the winning rule, the permitted branches, the spending gate, the date of the first paid call, and lanes 1, 2, 3 and 5.

### 2026-12-30: Lane 4, clarification of the checks under Amendment 2

Written before the first paid attempt in lane 4. The stand in has its own ledger. Its development runs remain outside the rules on order and restarts.

#### The end of development and the selected prompt

The first measurement run entered in the ledger closes development, even if that run is cut off before its first mark. No development run can begin or be started again after that. The order of the two rounds and rules 4 and 5 under "Selection" still apply.

Before January measurement the selected prompt's number and the SHA-256 of its full text are recorded here. Every measurement run is checked against both. The ledger also keeps the pair from the start of the first measurement run, even if it is cut off. Every later measurement run in either month, a restart included, must match that pair. A different pair is refused. A ledger in which measurement runs disagree on either part is refused when read.

#### The entry that clears a trip

The entry must pass the checks under "Tripwire" and appear in full, with the same heading and text, in this file at the locally recorded `origin/main`. Line endings alone do not count as a difference. If this cannot be checked, the trip stands. The check uses no network connection. The local record can be out of date, so the check says only what that record shows.

#### Recovery between the two marks

The check for one record of each scheduled decision includes these checks, through the last day even if no hourly row survives after its decision.

- **The attempts and the ledger.** For the original run, the calls and retries in the advisor's log match the attempts in the ledger one for one, in order, by day and by whether each was a call or a retry. A refusal is logged separately and has no attempt in the ledger.
- **The decision and the attempts.** The day, step and input hash on each attempt match those on the day's decision. Each recorded reply is checked again under "Output". A retry can follow only a call without a valid reply. Without a fallback, the last attempt of the day must have a valid reply and the decision must use its branch. With a fallback, no attempt that day may have a valid reply and the decision must use branch 1. The registered reasons for a fallback still apply, including days without a call after a refusal.

A disagreement fails the recovery. The original evidence and charges are kept. No model call is made.

#### Confirmation after a timeout

Once the run begins sending `GIVE_UP`, it waits for `GONE` for that same attempt, even if it then finds a reply stamped in time. It holds that reply and passes it on for the ordinary validity check only if confirmation arrives within the original 10 seconds from declaring the timeout. Sending the cancellation is part of those 10 seconds. Finding the reply does not start the clock again. A late reply never counts.

If the caller is confirmed gone in time and there was no timely reply, the ordinary timeout rule applies. If the launcher reports `NOT_GONE` for that attempt or confirmation does not arrive in time, the run stops under "The time limit" in Amendment 2. No further attempt is made.

#### What this entry does not change

The rules for selecting a prompt, the limits on time and spending, the validity of a reply, the rules for retries, fallbacks and restarts, the scoring and the protections for February.

### 2026-12-30: Lane 4, the five prompt texts, the input size and what was built

Written before the first paid attempt in lane 4. No prompt is selected and no model has been called. This entry holds the five complete prompt texts with their hashes, the analysis of the input block's size with the risk that stays open, two clarifications, and what Amendment 2 listed as due about the launcher and the caller. The final implementation commit, its test results, its proof and the confirmed model settings and prices are recorded in a later entry, before the first paid development run.

#### The five prompts

- A full prompt is the shared part followed by one guidance, with nothing between them and nothing after. Only the guidance differs.
- Each guidance is the label `Guidance: `, then that prompt's registered guidance word for word from the table under "The five prompts" in the design entry, then one line end.
- All six texts are ASCII with LF line ends. The shared part ends with an empty line. In the blocks below a text is everything between the two fence lines, the line end before the closing fence included. The shared part is each full prompt up to and including its last empty line.
- A hash is the SHA-256 of a text's bytes in UTF-8. The combined hash is the SHA-256 of the five full prompt hashes, in lowercase hexadecimal, joined in order with nothing between them. It is the value the ledger fixes at the first development attempt.
- The texts go into `lane4_prompts.py` exactly as they are here. None is edited after its first run. No prompt is selected, and `SELECTED` stays empty until the selection is recorded here.
- The shared part states the task, the scoring, the comfort rule, what a gap and a hold are, and the form of the reply. It holds no result of any run and names no home.
- The shared part does not say that a day without a valid reply runs on branch 1. That would mark branch 1 in prompts 1, 3 and 4, whose registered guidance does not name it.

| Text | Bytes | SHA-256 |
|---|---|---|
| Shared part | 1,177 | `519a73426e91ad99773fefd5c2fbaf91297838373e015ebad664a650e9544593` |
| Guidance 1, Plain | 109 | `898101425dab4ab5c77c7ed4791189c1cf787a668d411811c3bb5c56a34f331f` |
| Guidance 2, Anchored | 98 | `aa1138afda92ba6db8124a3bdef6501fc9f6b0283bf927c1ce906c23382b0126` |
| Guidance 3, Look ahead | 253 | `70e6522c37cfe2811fc8d0e84fc0f2c83c7129f1aca4dd833585b882b418741b` |
| Guidance 4, Comfort first | 411 | `82c626f224f253e87dd82d811f5dbd3e58bb9a3bfc906413bfe8982549e6e18d` |
| Guidance 5, Adaptive | 222 | `4c217e1355872cb6d087392ed08864adba70fbfcf78fc020c7d645ced6be1543` |
| Full prompt 1, Plain | 1,286 | `78ca7a6d6db120e1bc35cec7f5b69557cc12d528d45f7caef2285e1e6017b045` |
| Full prompt 2, Anchored | 1,275 | `77d960bf8df0dfa74dfce7c608f05078e05fdf2a120479a665f93ec9654ad7ba` |
| Full prompt 3, Look ahead | 1,430 | `fb8c892c811a65d4fba91fe71cd481a7abbb25dde2c2d8d2781650e422c37b05` |
| Full prompt 4, Comfort first | 1,588 | `13a7e4401a4c76ff7b0ce8cc90696e21e31052b4dbb64a9071555826032e7006` |
| Full prompt 5, Adaptive | 1,399 | `2c6481065106c1f0413cdaf7b53ed00ad514865f8fa276cb4f4a649a93b1d4ec` |
| Combined | | `7663b7d6b6a8efc4182b955aa0b95403670e91ea81889a9f2fd453ab64b49e4f` |

**Prompt 1, Plain**

```text
You advise the controller of 25 homes with heat pumps, batteries and solar. The daily target is flat, in kWh per hour for all homes combined. When the target is released, choose one branch for that day. A branch sets three parameters. The controller replans hourly up to 24 hours ahead. No later target is known.

Hourly load is the sum of max(0, net load) across homes. A gap is (load - target) / target. Score is the monthly mean of daily CV-RMSE against the target. Lower is better. For each home, total hours below 20 C or above 24 C for the month must be at most 7 more than for that home in lane 1, an unseen thermostat baseline with idle batteries.

The user message is JSON with data for this choice and this run's completed days. A held home uses thermostat heating for the rest of the run. Its battery is still planned. A surprise hold starts if the home is more than 5 C warmer than predicted an hour earlier.

Return only one JSON object with exactly two fields, each once. "branch" must be an integer from 1 to 27. "reason" must be a nonblank single-line string of at most 200 characters. No code fence. Thinking and reply share 2,800 output tokens, so be brief.

Guidance: No strategy is given. Pick the branch expected to track the coming day best while keeping comfort.
```

**Prompt 2, Anchored**

```text
You advise the controller of 25 homes with heat pumps, batteries and solar. The daily target is flat, in kWh per hour for all homes combined. When the target is released, choose one branch for that day. A branch sets three parameters. The controller replans hourly up to 24 hours ahead. No later target is known.

Hourly load is the sum of max(0, net load) across homes. A gap is (load - target) / target. Score is the monthly mean of daily CV-RMSE against the target. Lower is better. For each home, total hours below 20 C or above 24 C for the month must be at most 7 more than for that home in lane 1, an unseen thermostat baseline with idle batteries.

The user message is JSON with data for this choice and this run's completed days. A held home uses thermostat heating for the rest of the run. Its battery is still planned. A surprise hold starts if the home is more than 5 C warmer than predicted an hour earlier.

Return only one JSON object with exactly two fields, each once. "branch" must be an integer from 1 to 27. "reason" must be a nonblank single-line string of at most 200 characters. No code fence. Thinking and reply share 2,800 output tokens, so be brief.

Guidance: Stay on branch 1 unless the data gives a specific reason to move, and name that reason.
```

**Prompt 3, Look ahead**

```text
You advise the controller of 25 homes with heat pumps, batteries and solar. The daily target is flat, in kWh per hour for all homes combined. When the target is released, choose one branch for that day. A branch sets three parameters. The controller replans hourly up to 24 hours ahead. No later target is known.

Hourly load is the sum of max(0, net load) across homes. A gap is (load - target) / target. Score is the monthly mean of daily CV-RMSE against the target. Lower is better. For each home, total hours below 20 C or above 24 C for the month must be at most 7 more than for that home in lane 1, an unseen thermostat baseline with idle batteries.

The user message is JSON with data for this choice and this run's completed days. A held home uses thermostat heating for the rest of the run. Its battery is still planned. A surprise hold starts if the home is more than 5 C warmer than predicted an hour earlier.

Return only one JSON object with exactly two fields, each once. "branch" must be an integer from 1 to 27. "reason" must be a nonblank single-line string of at most 200 characters. No code fence. Thinking and reply share 2,800 output tokens, so be brief.

Guidance: Weigh what the pick leaves for later: stored energy, homes still free, holds that cannot be undone, the forecasts, and whether a gain today costs flexibility. Stay inside the registered horizon and assume no target that has not been released.
```

**Prompt 4, Comfort first**

```text
You advise the controller of 25 homes with heat pumps, batteries and solar. The daily target is flat, in kWh per hour for all homes combined. When the target is released, choose one branch for that day. A branch sets three parameters. The controller replans hourly up to 24 hours ahead. No later target is known.

Hourly load is the sum of max(0, net load) across homes. A gap is (load - target) / target. Score is the monthly mean of daily CV-RMSE against the target. Lower is better. For each home, total hours below 20 C or above 24 C for the month must be at most 7 more than for that home in lane 1, an unseen thermostat baseline with idle batteries.

The user message is JSON with data for this choice and this run's completed days. A held home uses thermostat heating for the rest of the run. Its battery is still planned. A surprise hold starts if the home is more than 5 C warmer than predicted an hour earlier.

Return only one JSON object with exactly two fields, each once. "branch" must be an integer from 1 to 27. "reason" must be a nonblank single-line string of at most 200 characters. No code fence. Thinking and reply share 2,800 output tokens, so be brief.

Guidance: Check each home's hours above 24 C and below 20 C separately. Give particular attention to recent increases in overheating and repeated increases in the same homes. Favor settings expected to limit further comfort deterioration, then favor tracking. The advisor cannot see lane 1's results. Observed discomfort is an indicator of risk and does not establish the registered relative comfort condition.
```

**Prompt 5, Adaptive**

```text
You advise the controller of 25 homes with heat pumps, batteries and solar. The daily target is flat, in kWh per hour for all homes combined. When the target is released, choose one branch for that day. A branch sets three parameters. The controller replans hourly up to 24 hours ahead. No later target is known.

Hourly load is the sum of max(0, net load) across homes. A gap is (load - target) / target. Score is the monthly mean of daily CV-RMSE against the target. Lower is better. For each home, total hours below 20 C or above 24 C for the month must be at most 7 more than for that home in lane 1, an unseen thermostat baseline with idle batteries.

The user message is JSON with data for this choice and this run's completed days. A held home uses thermostat heating for the rest of the run. Its battery is still planned. A surprise hold starts if the home is more than 5 C warmer than predicted an hour earlier.

Return only one JSON object with exactly two fields, each once. "branch" must be an integer from 1 to 27. "reason" must be a nonblank single-line string of at most 200 characters. No code fence. Thinking and reply share 2,800 output tokens, so be brief.

Guidance: Compare earlier picks and their outcomes on days with similar weather, target and held homes. Favor branches that tracked better with acceptable comfort on comparable days. When evidence is thin, favor branch 1.
```

#### The size of the input block

The figures come from `run_lane4.py input_size`, which uses made up numbers only, with 25 homes and 31 days.

- **Shown upper bound: 12,997 bytes.** It is reached by a case in which every number is as long as a float can be written.
- **Largest case tried with digits like measured ones: 11,162 bytes.** This is the largest case tried and not a bound.
- **Observed in the January stand in proofs: 3,166 bytes on day 1, rising to 8,378 on day 31.** The stand in used branch 1 every day. Other choices give other blocks, so this bounds nothing.
- The longest full prompt has 1,588 bytes. That leaves 11,412 bytes for the input block.

| Input block | Block bytes | With the longest prompt | Against 13,000 |
|---|---|---|---|
| Largest observed in the stand in proofs | 8,378 | 9,966 | 3,034 under |
| Largest case tried with digits like measured ones | 11,162 | 12,750 | 250 under |
| Shown upper bound | 12,997 | 14,585 | 1,585 over |

**The risk that stays open.** The shown upper bound with the longest prompt is over the limit, so it is not shown that every attempt fits. The bound leaves 3 bytes for a prompt, so shorter prompts cannot remove this. The prompts are not shortened further, and the work goes on with the risk written here, as Amendment 2 allows.

- An attempt whose prompt and input block together are above 13,000 bytes is refused before a charge is written down or a caller is started. The refusal is logged and branch 1 holds for the rest of that run. Nothing in this entry changes that.
- The history adds a line for each completed day. This leaves less room for the other fields late in a month.
- The number of refused attempts is reported for every run.
- The limit of 2,500 bytes for a full prompt in Amendment 2 is unchanged.

#### Recovery: what the log says of each reply

This adds to "Recovery between the two marks" in the clarification of the checks under Amendment 2. For every call and retry in the original run's advisor log the recovery also checks these fields against the recorded reply.

- The recorded reply is text or null. `valid` is a boolean. It is true exactly when the recorded text, checked again under "Output", is valid.
- `problem` is null for a valid reply and `invalid` for text that fails the check. Where the reply is null, `problem` is `no reply` or `timed out`, as logged.
- For a null reply, `timed out` and the run's timeout message in `why` must go together. The message is `no answer within 120 seconds` for a paid run. For any other time limit the number is the run's limit in seconds, written as in `ask()` with Python's `g` format. For `timed out`, `tokens_in`, `tokens_out`, `stop_reason`, `http_status` and `failure` must all be null. Those five nulls alone also occur when the caller could not start. A caller that reports `no_response_timeout` without a reply gives `no reply` in the run.
- These checks compare the records with one another. Recovery cannot measure the elapsed time again.
- `branch_used` on the record of a call or a retry is the integer branch of its reply where that is valid, and null otherwise.

A disagreement fails the recovery. This is stricter than the earlier wording alone requires. A wrong field can now lose a run whose branches and fallbacks are otherwise in order. Recovery counts valid and invalid replies from the rechecked texts. It counts missing replies and timeouts from the checked records with no reply.

This is not built yet. It is built and tested in the final implementation commit, before the first paid development run.

#### The history does not say how a branch came to be used

- The design entry lists "the branch chosen" in each line of the history. The input block gives the branch the day was run with.
- On a day with a fallback that is branch 1, and the line does not say that the advisor did not choose it. A fallback follows two attempts without a valid reply, a refused attempt, or a day without a call after a refusal.
- This is the same in all five prompts. It matters most for prompt 5, which compares earlier picks and their outcomes and can take such a day for a pick of branch 1.
- The input is not changed. The advisor's log tells the two apart, and fallbacks are reported for every run. Results of prompt 5 are read with the run's fallback days in view.

#### What Amendment 2 listed as due

**The commits.** All are on `origin/main`, which is at `df7fde4f679b090de5c2d6b5420cb4a9afeb4364`.

| Commit | What it holds |
|---|---|
| `01b333346e4cef6e12ab047cca7209bd834aa0e2` | the launcher and the real caller, with offline tests |
| `4dff6debc3bbc098114bdd3e0345a480255c3c4e` | Amendment 2 and the clarification of what the caller returns |
| `062442ac1370ee09c96927b8ddb7387e8c0d8831` | what Amendment 2 adds to lane 4 |
| `e3dae991ce2c02b63e55d1991797ff8c5c3d2cba` | the clarification of the checks under Amendment 2 |
| `df7fde4f679b090de5c2d6b5420cb4a9afeb4364` | the clarified checks |

**The launcher, `lane4_launcher.py`.**

- A lane 4 run is started only through it. It is the only process that takes the key from the environment it was started in, and it takes the key out of its own environment before it starts anything.
- The run is started with that environment, which no longer has the key.
- It starts one caller for each attempt and never two at a time. A real caller gets an environment of its own with the key and `SYSTEMROOT`, and nothing else.
- A caller is ended when its attempt is given up, when the run ends and when the launcher ends. On Windows the launcher puts itself and everything it starts into a job that the system ends with it. A paid run is refused on any other system.

**The caller, `lane4_caller.py`.**

- It is started as `python -I -B lane4_caller.py` and reads its request from its standard input. If anything in it is wrong it ends with exit code 2 and sends nothing.
- It makes one HTTPS POST to `https://api.anthropic.com/v1/messages` with the `requests` package pinned in `environment.txt`, version 2.32.5 with `urllib3` 2.6.3. It makes no second request, follows no redirect and takes no proxy, user authentication file or certificate setting from the environment.
- It sets three headers of its own: `x-api-key`, `anthropic-version` with `2023-06-01`, and `content-type` with `application/json`. The package's default headers are removed.
- The package is asked to hand over the status before it reads the body. That changes nothing in the request, and the provider is not asked to stream.
- It returns the five fields registered in the clarification of what the caller returns, and no other text of the provider's.

**The headers the HTTP package adds,** as found: `Host: api.anthropic.com`, `Content-Length` with the length of the body, `Accept-Encoding: identity` and `User-Agent: python-urllib3/2.6.3`.

**The certificates** come from `certifi` 2026.11.20, as pinned in `environment.txt`: the file `Lib\site-packages\certifi\cacert.pem`, with 113 certificates and SHA-256 `bb92c6ac31c92f4f553bffd6bf093db02c858c23e111b0b4df9bafa3fdbe00d1`. Certificate verification stays on.

**The two startup files** of the environment, as found on the machine of the paid runs. `-I` does not stop either from running. Neither holds network code.

| File | Bytes | SHA-256 | What it does |
|---|---|---|---|
| `distutils-precedence.pth` | 152 | `7ea7ffef3fe2a117ee12c68ed6553617f0d7fd2f0590257c25c484959a3b7373` | Reads the environment variable `SETUPTOOLS_USE_DISTUTILS` and does nothing unless it is `local`. The caller's environment does not have it. |
| `pywin32.pth` | 185 | `e7cd73df98b91c407dfd96d1f4dd18b7f9a60f29902b92cf5ece79b6eb637b81` | Adds the folders `win32`, `win32\lib` and `pythonwin` to the import path and imports `pywin32_bootstrap`, which registers a folder of DLLs. |

**The offline start of the real caller.** It was made once, in the session that built `062442a`.

- The command was the launcher's own: the environment's `python.exe` with `-I -B` and `lane4_caller.py`.
- Its environment held `SYSTEMROOT` and nothing else, so no key. Its standard input was the null device.
- It ended with exit code 2 after 0.25 seconds, with nothing on its standard output and nothing on its error output.
- This checks the start and the imports only. The connection to the provider stays unchecked.
- Since then only the description at the top of `lane4_caller.py` has changed, in `df7fde4`. The start is made once more at the final implementation commit and recorded with it.

**The made up caller of the tests** takes no key or the made up one only. It refuses any other value without printing it, and a fixed marker shows that its error output is thrown away. Built in `062442a`.

#### The caller's word for a timeout of the system

- The caller reports one word for the kind of a failure. It is an observation and changes no rule.
- In the test where the system gives up the connection, the error is `TimeoutError`. From Python 3.10 on, `socket.timeout` is the same exception and the caller reports `no_response_timeout` in this case. Before 3.10 the two are distinct and the caller reports `connection_failed` for the system's error.
- The paid runs are made with Python 3.9.13, so there such a timeout is reported as `connection_failed`. The tests on GitHub run on Python 3.10 and 3.12, and the test for this case expects the word of the Python it runs on.
- No rule depends on which word it is. Either way the attempt has no reply, and the registered retry and fallback follow.

#### Where the tests and the proof stand

These are not the final results. Those are recorded with the final implementation commit.

- At `df7fde4` all 1,049 tests of the exercise pass in one invocation on the machine of the paid runs. On GitHub, run 52807196515, 1,521 tests pass and 15 are skipped on Python 3.10 and the same on 3.12.
- The registered stand in proof passed from `062442a` on a clean tree: all 19,344 rows are the same as in lane 3's official January log, with 31 calls, no retry and no fallback.
- It was run once more from `df7fde4` on a clean tree and passed: the hourly log equals the official one under the official first line, and no field differs.

| Proof from | Hourly log | Advisor's log | Stand in ledger after it |
|---|---|---|---|
| `062442a` | `c9f62557c5b650749b71342185a63b809e357a31f190b5b627af67e2782d2425` | `b3e4f07922b50a61036298c8b4cf857a42f88a9c7af037846e009030fe38fb6d` | 23,146 bytes, `dcbb11c9f171d61ad322c2ebb095abe9afbeb7739fb5e648461954ed74e75850` |
| `df7fde4` | `84ea235306ed1e4f5be7ab7128adf1e8427fb6f2128b07c9e906a805cc3efb56` | `d5c069407817120f35f8bead755f36c3734ba14d716214b1c7eaa845a4d5c693` | 31,865 bytes, `11c41a0b0aab42d97d14113535acd95f986959e032d5e50d83224e39f0e1d7f8` |

Each time the ledger's earlier bytes were an exact prefix of the later ones.

#### Still due before the first paid development run

- The six texts are put into `lane4_prompts.py`. The eleven hashes printed by `run_lane4.py prompts` and the combined hash returned by `lane4_prompts.all_sha256()` are checked against the table above.
- The recovery checks of this entry are built and tested.
- The registered stand in proof is run again from the final implementation commit, and the real caller is started offline once more.
- The model identifier, the inference settings and the prices are confirmed again from the provider's pages.
- A dated entry here records the final implementation commit, its `code_sha256`, the test results, the proof, the start and the confirmation. A change to this record alone changes the Git commit and leaves `code_sha256` unchanged.
- The first round of development is planned with that one code hash. Each run records its actual commit and code hash. The registered restart rules still apply. Before selection the hashes of all first round runs are compared and any difference is explained here.

#### What this entry does not change

The registered guidance, the permitted branches, the output, the inputs, the limits on time and spending, the rules for retries, fallbacks, restarts and selection, the date of the first paid call, the scoring, lanes 1, 2, 3 and 5, and the protections for February.

### 2026-12-30: Lane 4, the final implementation commit, its tests and proof, and the confirmed model settings and prices

Written before the first paid attempt in lane 4. No prompt is selected and no model has been called. This is the entry that the one before it lists as due before the first paid development run. It records the final implementation commit and its code hash, a test that failed on GitHub with its cause and its correction, the test results, the proof, the offline start of the real caller, and the model identifier, the inference settings and the prices as read again on the provider's pages. It also records three limits that stay, one printed figure that needs explaining, and what no code checks.

#### The final implementation commit

**The commits since the entry before this one.** All are on `origin/main`, which is at `863c8e15f2b767a7324e2578e4c9ddbb40ef5fbd`.

| Commit | What it holds |
|---|---|
| `65ad5c02b821fad3f189247fd92cc6b1e03da20e` | the entry with the five prompt texts, the input size and what was built |
| `333bfd7b07e5fd3f6b39d38342f4ea29d29b2584` | the six prompt texts in `lane4_prompts.py` and the recovery checks on logged replies |
| `863c8e15f2b767a7324e2578e4c9ddbb40ef5fbd` | one end of a caller at a time in the launcher, with its tests |

- **The final implementation commit is `863c8e15f2b767a7324e2578e4c9ddbb40ef5fbd`.** Its `code_sha256` is `ea1d2f4e00094332b60b2fcfe08f291e31b9befdf39c20d8de67821ce7af577c`. At `333bfd7` it was `9c5d8a3dda507a68b89e43b4ab63a8744682c717523aea334e2ad1437937e606`. The launcher is one of the files the code hash covers, so the hash changed with it.
- **The prompt texts.** At `863c8e1` each of the eleven hashes printed by `run_lane4.py prompts` equals the table of the entry before this one, and `lane4_prompts.all_sha256()` returns `7663b7d6b6a8efc4182b955aa0b95403670e91ea81889a9f2fd453ab64b49e4f`. No prompt is selected.
- **This entry.** The commit that adds it changes `annex96/PREREG.md` and nothing else. That file is not among the files the code hash covers, so `code_sha256` stays as above. This is checked after the commit and before it is pushed.

#### A test that failed on GitHub, its cause and the correction

- **What failed.** On GitHub, run 52819806250 at `333bfd7`, one test failed on Python 3.12: `test_when_the_run_ends_unexpectedly_its_caller_and_the_launcher_end[by itself]` in `tests/test_annex96_lane4_launcher.py`, with "waited in vain until every process is gone". On Python 3.10 the same test passed in the same run. On the machine of the paid runs all tests had passed at that commit. Neither the test nor the launcher was changed by `65ad5c0` or `333bfd7`.
- **The cause.** `Callers.end()` could be entered by two threads at once. When the run ends, the launcher's serving thread and its main thread both end the caller. The thread that came first took the caller out of its place before it ended it. The other then found none and returned. If that was the main thread, the launcher's process could end before the caller had been ended. On Windows the job ends the caller with the launcher. On other systems the caller lived on. For the same reason, an attempt that was given up while the launcher was closing could be answered with `GONE` before its caller had ended.
- **How it was shown.** On Linux, on a copy of the launcher with a pause of half a second between taking the caller and ending it, the test failed in 3 of 6 runs and a caller was left each time. The fault was reproduced a second time, independently, with a made up process.
- **The correction, `863c8e1`.** `Callers` has a second lock, `ending`, held from the start of `end()` to its finish. `lock` is taken inside it and never the other way round. `start()` and `wait()` do not take `ending`. A thread that comes to end a caller while another is at it waits, and then goes by what is true by then. `CONFIRMATION` and the time a kill is waited for are unchanged. Nothing else in the launcher changed but two descriptions.
- **Its tests.** 24 tests were added. They use made up processes and depend neither on timing nor on the system. With the correction taken out, 20 of them fail. With the lock let go after the kill and before the wait, the 5 that are held in the wait fail. With the same pause as above and the correction in place, the test that failed on GitHub passed 6 of 6 times on Linux and no caller was left.
- **What was at risk.** The fault could leave a caller running or let the launcher confirm too soon that it was gone. On Windows, where the paid runs are made, the job ends the caller when the launcher exits. That does not establish that the caller had ended when `GONE` was sent. No paid call had been made, so no paid result was affected.

#### The test results

| Where | Commit | Result |
|---|---|---|
| The machine of the paid runs, Python 3.9.13, all tests of the exercise in one invocation | `333bfd7` | 1,096 passed |
| The same | `863c8e1` | 1,120 passed |
| GitHub, run 52819806250, Python 3.10 | `333bfd7` | 1,568 passed, 15 skipped |
| GitHub, run 52819806250, Python 3.12 | `333bfd7` | 1 failed, 1,567 passed, 15 skipped |
| GitHub, run 52833359510, Python 3.10 | `863c8e1` | 1,592 passed, 15 skipped |
| GitHub, run 52833359510, Python 3.12 | `863c8e1` | 1,592 passed, 15 skipped |

At `863c8e1` the repository check `scripts/check_repo.py` passed on the machine of the paid runs and in both test jobs on GitHub. The other jobs of run 52833359510 and the Pages run 52833357262 passed.

#### The proof

The registered stand in proof was run once from `863c8e1` on a clean tree, through the launcher, and passed. The hourly log equals lane 3's official January log under the official first line, SHA-256 `7e403127ed30e354f0691eac429d76e00da6ec618f1ef9a5a01223f52961f297`, and no field differs. There were 31 scheduled decisions, 31 calls, 31 valid replies, no retry and no fallback. The stand in's costs are simulated. It had passed the same way from `333bfd7`.

| Proof from | Hourly log | Advisor's log | Stand in ledger after it |
|---|---|---|---|
| `333bfd7` | `3e8398d138bae029a6a07258cbd25aea210251003831c5721c52f567f5033a9f` | `9c265ff12a0517756a33fa0a959a5e7b53ca8f62d586dda0d9873182a14280c1` | 40,584 bytes, `b5dbf9d19945aa9b86b972a34e0626e0b2ec068d0abf56850b8b4540a5f5bd95` |
| `863c8e1` | `ebf715a4a44a5ba035dc34eb8e76424b513dd152722aa1a5646ff7f1cdfe6e46` | `5ff40906ea3fcc79deee64bbf7d995f14eb20e8954c32b583a267aea0e166ee0` | 49,303 bytes, `85951f3577c37b30b9b4e1cec9eaa6f046e59bf42772476cd997d1323cc17480` |

Each time the ledger's earlier bytes were an exact prefix of the later ones. The hourly logs differ from each other in their first line only, which is each run's own.

#### The offline start of the real caller

It was made once at `333bfd7` and once at `863c8e1`, each time as registered: the launcher's own command, an environment that held `SYSTEMROOT` and nothing else, and the null device as standard input.

| At | Exit code | Standard output | Error output | Seconds |
|---|---|---|---|---|
| `333bfd7` | 2 | 0 bytes | 0 bytes | 0.20 |
| `863c8e1` | 2 | 0 bytes | 0 bytes | 0.25 |

This checks the start and the imports. What else it can show before 2027 is under "Three limits that stay".

#### The model identifier, the inference settings and the prices

They were read again on the provider's pages on 2026-12-30. Nothing differs from Amendment 2 and no change is needed.

| What | Registered | On the provider's pages |
|---|---|---|
| Identifier | `claude-opus-5-6` | The identifier has no date. It fixes the model weights and configuration. Changes to routing or sampling can still affect behavior. The release date was 2026-12-21. The provider lists the model as active and gives 2027-12-21 as the earliest retirement date. |
| Price in | 4 dollars per million tokens | 4 dollars per million input tokens |
| Price out | 20 dollars per million tokens | 20 dollars per million output tokens. Thinking is paid for as output tokens. |
| Other prices | none | The whole context window is at the standard price. Inference in the United States only costs 1.1 times as much and has to be asked for. A fast mode and a batch mode have prices of their own and have to be asked for. The request asks for none of them. |
| Effort | `medium`, sent as `output_config.effort` | The field is `output_config.effort`. The model takes `low`, `medium`, `high`, `xhigh` and `max`, and `medium` is also what it uses when none is sent. |
| Thinking | adaptive and always on, and the request says nothing about it | Adaptive and always on for this model. It cannot be turned off, and a request that tries is refused. |
| Output limit | `max_tokens` 2800 for the thinking and the reply together | `max_tokens` is a hard limit on the thinking and the reply together. |
| What comes back | the text blocks joined, every other block left out | By default the text of the thinking is left out of the response. A thinking block without text can stand ahead of the answer. |
| API version | `2023-06-01` | The version in the pages' examples. |

**The request, as built.** Its body has five fields and no other: `model`, `max_tokens`, `output_config` with `effort`, `system` with the full prompt, and `messages` with the input block as one user message. It asks for no tools, no streaming, no prompt caching, no temperature and nothing about thinking.

**What the provider adds.** The API adds a short note about the model's writing speed to the system prompt, even if no system prompt is sent. No request setting removes it. The note takes up space in the context window. The provider says it does not bill for the note's text. The note is outside the prompt and input block whose bytes we count. The ledger uses the reported input tokens as returned, with no adjustment for the note. The registered assumption and the tripwire are unchanged.

On 2026-12-30 the checks covered the [model overview](https://platform.claude.com/docs/en/models/overview), the [page of the model](https://platform.claude.com/docs/en/models/opus-5-6/overview) and [what is new in it](https://platform.claude.com/docs/en/models/opus-5-6/whats-new-opus-5-6), the [model identifiers](https://platform.claude.com/docs/en/about-claude/models/model-ids-and-versions), the [release notes](https://platform.claude.com/docs/en/release-notes/overview) and [retirement dates](https://platform.claude.com/docs/en/about-claude/model-deprecations), the [pricing](https://platform.claude.com/docs/en/about-claude/pricing), the [effort](https://platform.claude.com/docs/en/build-with-claude/effort) and the [thinking](https://platform.claude.com/docs/en/build-with-claude/thinking).

**What the pages cannot confirm.** The provider requires 30 days of data retention for this model unless the organization qualifies to use it with zero data retention. A request to the Claude API that fails this requirement receives HTTP 400. Other faults can give the same status. The account's eligibility, retention setting, credit, rate limits and key were not checked for this entry. No request was sent to check them.

**If the first decision fails.** Under "A development run that cannot reach the model" in Amendment 2, the first scheduled call and its retry must both have been made and each must have returned neither a reply nor a usable usage report. When both attempts meet those conditions, the run stops before either mark and both charges and all evidence are kept. A refusal to make an attempt does not count. A restart requires a dated entry identifying the infrastructure or configuration fault and what corrected it. HTTP 400 alone does not identify the fault. If no such cause can be shown, the round is incomplete.

#### Three limits that stay

None of them changes a rule. The Windows job provides a final safeguard when the launcher exits.

1. **Ctrl+C at two moments.** If Ctrl+C reaches the launcher's main thread inside `end()`, after it has taken the caller out of its place and before the kill is sent, the caller loses its place and a later `close()` finds none to end. A concurrent `give_up()` can then send `GONE` before the caller has ended. If it reaches `launch()` just after the serving thread was started and before the `try`, `close()` is not called. Both need Ctrl+C at one exact moment, and at the second the run has only just been started. They are not the fault corrected above and were left as they are. What stopping a run by hand means for that run is registered already and is not changed.
2. **Ends that overlap.** If an end fails, a thread that waited for it makes its own attempt on the same caller. Each attempt waits at most 10 seconds for the system, so two ends that overlap can take about 20 seconds in all. The run's own limit of 10 seconds for the confirmation is the run's. It is unchanged, and the launcher cannot make it longer. A run that gets no confirmation within it stops, as registered.
3. **The offline start before 2027.** The caller refuses on the date first, before it reads its input and before it looks for a key. So until 2027-01-01 the offline start shows that the caller starts, that its imports work and that it refuses, and it does not reach the checks of the input or the key. Those are covered by the offline tests, in which the date and the connection are replaced. The connection to the provider stays unchecked until the first paid attempt.

#### The figure that `input_size` prints

`run_lane4.py input_size` prints 15,497 under `bound_plus_the_longest_prompt_bytes`. That is the shown upper bound of 12,997 bytes plus 2,500, the limit for a full prompt, and not plus the longest prompt there is. The entry before this one gives 14,585, which is 12,997 plus the 1,588 bytes of the longest of the five prompts. Both say the same thing: it is not shown that every attempt fits. The registered risk and the refusal at run time are unchanged. The command is left as it is, because changing it would change the code hash, and the name of its field is explained here instead.

#### What no code checks

- With the six texts in place a paid development run is no longer refused for a missing text, and from 2027-01-01 on it is no longer refused for the date.
- The launcher requires Windows for paid runs. The run checks the tree, the pinned packages and the prompt number for each development run. The ledger checks run order and holds the combined prompt hash fixed from the first paid development attempt. Measurement also requires the selected prompt number and hash. The comparison of the initial texts with the hashes in this record is made in review. The paid command does not read that table to check the texts.
- No code checks that this entry exists, that it was reviewed or that it was pushed. That is procedure and not code: this entry is reviewed, committed and pushed, and `code_sha256` is found unchanged, before the first paid development run is started. That run is started from a clean tree at a commit that holds this entry.

#### The first round of development

It is planned with the one code hash above. Each run records its actual commit and code hash. The registered restart rules still apply. Before selection the hashes of all first round runs are compared and any difference is explained here.

#### What this entry does not change

The six prompt texts, the registered guidance, the permitted branches, the output, the inputs, the model identifier, the inference settings, the prices used in the ledger, the limits on time and spending, the rules for retries, fallbacks, restarts and selection, the date of the first paid call, the scoring, lanes 1, 2, 3 and 5, and the protections for February.
