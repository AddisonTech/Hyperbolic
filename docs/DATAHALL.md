# The data hall testbed

A second simulator beside CityLearn: one month of a data hall, cooled by a chilled water plant, with scripted faults. Claude makes the hourly supervisory call on the hall's cooling, a deterministic envelope checks it, and the month is scored against a fixed setpoint baseline. Code: `hyperbolic/sustaindc.py`, `hyperbolic/hall_sim.py`, `hyperbolic/hall_faults.py`, `hyperbolic/hall_envelope.py`, `hyperbolic/hall_prompt.py`, `hyperbolic/hall_run.py`, `hyperbolic/hall_score.py`.

## The simulator: SustainDC, pinned

[SustainDC](https://github.com/HewlettPackard/dc-rl) (Hewlett Packard Enterprise, MIT license) is a set of Gymnasium environments for data center control. Hyperbolic uses its data center model, pinned to commit `a92b4755aca560e34a98d14028dda629eb968482` (main, 2025-08-25).

SustainDC is not a Python package (it has no setup.py or pyproject), so it cannot be installed by pip. `hyperbolic hall fetch` downloads the seven files Hyperbolic uses from that exact commit into a cache folder outside the repository and checks each against the sha256 recorded in `hyperbolic/sustaindc.py`; a file that does not match is refused. Nothing of SustainDC is copied into this repository. The files are loaded by path under names of their own, so SustainDC's generic package names (`envs`, `utils`) never enter `sys.path`. Its one extra dependency is PsychroLib 2.5.0 (MIT). After one fetch everything runs offline; on Windows in this project's Python 3.12 venv a month simulates in about a second.

```powershell
.\.venv\Scripts\python -m hyperbolic hall fetch
.\.venv\Scripts\python -m hyperbolic hall baseline
.\.venv\Scripts\python -m hyperbolic hall run --scripted --inject-faults   # the model path, no API calls
.\.venv\Scripts\python -m hyperbolic hall run --model opus --budget 15 --stop-after 100
.\.venv\Scripts\python -m hyperbolic hall run --resume RUN_DIR --stop-after 100
.\.venv\Scripts\python -m hyperbolic hall replay RUN_DIR
.\.venv\Scripts\python -m hyperbolic hall score BASELINE_DIR RUN_DIR
```

### What SustainDC models, used unchanged

- **The hall.** SustainDC's default data center (`utils/dc_config.json`): 4 rows of 5 racks, 20 racks, about 200 servers each, sized to 1 MW the way SustainDC sizes it.
- **Rack inlet temperature.** The CRAC supply air plus a fixed supply approach per rack: 5.3 C in rows 1 and 4 and 5.0 C in rows 2 and 3. SustainDC gives every rack its own inlet, but because the approach is set per row, the racks in a row always share one inlet temperature. The page colors racks by row for that reason.
- **IT power.** Every rack's CPU and server fan power, from its server power curves, at the rack's inlet temperature and the hall's utilization. In SustainDC the servers draw markedly more power at warmer inlets: in this hall, going from a 15 C to a 21.6 C setpoint raises IT power by about 21 percent at the same utilization (1,104 to 1,341 kWh in the hour at 14:00 on day 4) while cooling falls only from 789 to 758 kWh. That is far more than typical servers, and it means that in this simulator a colder hall can use less total energy, the opposite of common practice. Hyperbolic passes it through unchanged and the results must be read with it in mind.
- **Cooling.** The CRAC cooling load, the chiller compressor power (an EnergyPlus electric chiller curve), the cooling tower fan power, and the plant's rated capacity (`chiller_sizing`, called with the values SustainDC's own environment factory uses for New York: setpoint 15 to 21.6 C, 30 C design ambient). Cooling power here is what SustainDC counts as HVAC power: chiller compressors plus cooling tower fans.
- **Weather.** New York LaGuardia (SustainDC's default location), the TMY weather file's July, interpolated to 15 minutes, with wet bulb from PsychroLib. SustainDC normally adds random noise and rolls the weather by a random number of days at each reset; Hyperbolic uses the series without either, so the month is the same in every run.
- **Workload.** SustainDC's default Alibaba trace, scaled and smoothed by its workload manager, the same utilization on every rack. In July it repeats a weekly pattern, from about 0.20 to 0.87.
- **Control and baseline.** The CRAC supply air setpoint, SustainDC's one cooling action, in its range of 15.0 to 21.6 C. SustainDC's baseline HVAC agent does nothing, which holds the setpoint at its initial 18.0 C; that is the baseline here. SustainDC moves the setpoint 1 C per 15 minutes; here the supervisor names it directly, once an hour.

One change to how SustainDC is called: its configuration reader builds each rack's server list in the order its threads finish (`as_completed`), so which rack gets which server type can change from run to run. The adapter rebuilds that list in rack order, the order of SustainDC's own commented-out sequential line, so every run has the same racks. A test checks it.

### What the testbed adds around SustainDC

SustainDC has no fault hooks and no thermal dynamics: its supply air always equals its setpoint, and its plant never runs short. The testbed adds, in `hyperbolic/hall_sim.py`:

- **A chiller plant.** SustainDC's rated capacity (2,307 kW) carried by two duty chillers, CH-1 and CH-2, half each, with a standby, CH-3, of the same size. When a duty chiller trips, the standby starts by itself and carries load 30 minutes later (an assumption), unless the fault says it fails to start. This is the building management system's job in both runs, not the supervisor's. Chiller power is SustainDC's curve at the running plant's capacity.
- **Hall thermal mass.** When the cooling load is more than the running capacity, the heat the plant cannot remove warms one lumped thermal mass of 120 MJ/K and the supply air rises above the setpoint; once capacity returns, spare capacity pulls it back down to the setpoint. The figure is an assumption: the chilled water inventory of a plant this size (about 25 m3 of water, roughly 10 US gallons per ton, 104 MJ/K) plus the hall's air, raised floor and structure. The supply air is never colder than the setpoint, and the setpoint cannot make cold air the plant cannot produce: while capacity is short, a lower setpoint changes nothing. Cooling the hall down after a setpoint change also takes plant capacity, so a large step down lands over the next 15 minutes, not at once.
- **The faults** below, applied to the inputs and the plant before any controller acts, identically in every run.

### What is not modeled

Airflow, recirculation and hot spots between racks; server throttling or shutdown at high inlet temperature (SustainDC's server curves are evaluated at no more than 40 C supply air, and the inlet is still reported as it is); humidity limits; economizers, thermal storage and variable speed pumps; moving, deferring or shedding IT load (the supervisor's only lever is the setpoint); chiller staging beyond the trips below; the effect of hot weather on chiller capacity (in SustainDC hot weather changes cooling power, not capacity or inlet temperatures). The fault magnitudes, the 30 minute standby start and the 120 MJ/K thermal mass are this testbed's choices, not measurements.

## The faults

Scripted in `hyperbolic/hall_faults.py`, fixed before any run, and the same for the baseline and the model:

| Fault | When (July, hall time) | What happens |
|---|---|---|
| `trip_1`, chiller capacity loss | Day 4, 12:00 to 16:00 | CH-1 trips on one of the month's busiest afternoons (utilization 0.85 at the start, 0.71 by the end). The standby starts after 30 minutes, so the plant runs at half capacity for the first 30 minutes. |
| `hot_weather` | Day 16, 00:00 to day 19, 00:00 | Outdoor dry bulb and wet bulb 6 C above the weather file for 72 hours. The forecast the supervisor sees includes it. |
| `trip_2`, chiller capacity loss | Day 18, 14:00 to 18:00 | CH-2 trips in the hot stretch and the standby fails to start: half capacity for 4 hours on the same busy weekday pattern. |
| `load_spike` | Day 25, 10:00 to 16:00 | IT utilization 0.30 higher on every rack, capped at 1.0. |

The supervisor is not told the schedule. It sees a trip in the plant status once it has happened, the heat in the weather and its forecast, and the spike in the utilization. The magnitudes were chosen from the plant's design figures before any run: one chiller alone (1,154 kW) cannot carry the hall's peak cooling load (about 1,390 kW at 18.0 C, on the evening of day 4), so a trip at peak with no standby must warm the hall. With nominal capacity no utilization in this month exceeds the plant, so the load spike changes energy, not inlet temperatures.

## The safety envelope

`hyperbolic/hall_envelope.py`, in this order: the reply's schema (one JSON object with a reason and a number or null; null keeps the current setpoint; an invalid or missing reply gets the baseline 18.0 C, as every Hyperbolic fallback uses the baseline action); SustainDC's range, 15.0 to 21.6 C; at most 4.0 C of change an hour (SustainDC's 1 C per 15 minutes); and the hard rack inlet limit, 27.0 C (ASHRAE's recommended maximum, 80.6 F). A setpoint whose hottest rack inlet would pass 27.0 C is lowered to the highest that keeps it, and when the supply air already puts an inlet over the limit (the plant is short), the setpoint goes to the minimum for maximum cooling, past the rate limit, since that is the safe direction. Inside SustainDC's range no setpoint can pass the limit by itself (21.6 + 5.3 = 26.9 C); only a capacity shortfall can, and the envelope cannot create capacity, so an inlet over the limit in a fault is counted against the run, not hidden. Every clamp and fallback is logged with its reason.

## What the supervisor sees and is told

`hyperbolic/hall_prompt.py`, hall prompt version 1, blind in the sense of CityLearn prompt version 11: the goals (first keep every rack inlet at or below 27.0 C, then use the least total facility energy, IT plus cooling, over the month, against the 18.0 C baseline), what it sees, the one action and the envelope's rules, and no strategy, rule of thumb or tuned number. It is not told how IT or cooling power respond to the setpoint. Each hour it sees the time, outdoor dry bulb and wet bulb and a 24 hour forecast, utilization, the setpoint and the actual supply air, each row's rack inlet, the chillers' states and running capacity, the last hour's energy, PUE, hottest inlet and any shortfall, and its last action with any clamp.

## Runs and replay

A run folder has the same files as a CityLearn run: `manifest.json`, `steps.jsonl` (every hour's state, decision, call and outcome, with each 15 minute step's supply air and hottest inlet), `calls.jsonl` (every call's full request, reply, tokens and cost) and `result.json`. A month can run in chunks: `--stop-after` ends an invocation after that many hours, and `--resume` starts the simulator from the beginning, serves the recorded replies for the hours already done (zero API calls, every request checked against its recorded sha256), checks that every re-simulated hour equals its record, and carries on live. `hyperbolic hall replay` re-runs a whole recorded run that way and fails if any hour differs. The runner checks each call's worst case cost against what is left of the budget before making it; once a call could pass the budget the run ends there and is reported as partial.

## The 0.18.0 month

One Opus month, blind, against the fixed 18.0 C baseline, read as pre-registered: **lost to the baseline**. Total facility energy 1,205,546.5 kWh against 1,089,600.9 kWh (10.64 percent more), 8.0 hours with a rack inlet over 27.0 C against 3.5, the hottest inlet 78.8 C against 47.1 C, and worse in all four faults. Opus held the supply air at 21.5 to 21.6 C in 730 of 744 hours to save cooling energy; in SustainDC that raises IT power more than it saves, and it left the hall 0.1 to 0.2 C under the limit when the chillers tripped. Spend $2.988958. The full figures, per fault, are in the [0.18.0 release notes](../CHANGELOG.md#0180-2026-12-02); the run folders are in `results/datahall/`; [Data Hall Live](https://addisontech.github.io/Hyperbolic/hall/) replays the month beside the baseline. The limits that go with it are in [LIMITS.md](LIMITS.md).
