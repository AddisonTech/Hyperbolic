"""Data hall testbed: SustainDC's data center model for one month, with a scripted fault schedule.

What comes from SustainDC (pinned, see hyperbolic/sustaindc.py), unchanged:
  - the hall: SustainDC's default data center, 4 rows of 5 racks (20 racks), its server power
    curves and its per rack supply and return approach temperatures (utils/dc_config.json), sized
    to 1 MW as SustainDC sizes it;
  - every rack's inlet temperature (supply air plus the rack's supply approach, 5.0 C in rows 2
    and 3 and 5.3 C in rows 1 and 4), every rack's IT power (CPU plus server fans, which rise with
    inlet temperature and utilization), the rack outlet temperatures and the CRAC return air;
  - the cooling load the CRAC must remove, the chiller compressor power (an EnergyPlus electric
    chiller curve) and the cooling tower fan power, and the plant's rated capacity
    (`chiller_sizing`, called with the values SustainDC's own factory uses for New York: setpoint
    15 to 21.6 C, 30 C design ambient);
  - the weather (New York LaGuardia TMY, July, interpolated to 15 minutes, wet bulb by PsychroLib)
    and the workload (SustainDC's default Alibaba trace, scaled and smoothed by its manager), both
    without SustainDC's random noise and random day roll, so the month is the same every run;
  - the control: the CRAC supply air setpoint, 15.0 to 21.6 C, SustainDC's range, and its baseline,
    the setpoint held at its initial 18.0 C (SustainDC's BaseHVACAgent does nothing). SustainDC
    steps the setpoint by 1 C per 15 minutes; here the supervisor names it directly, once an hour.

One change to how SustainDC is called: its configuration reader builds the racks' server lists in
whatever order its threads finish (`as_completed`), so which rack gets which server type can change
from run to run. The adapter rebuilds that list in rack order, the order of SustainDC's own
commented-out sequential line, so every run has the same racks.

What this testbed adds (a wrapper; SustainDC has no fault hooks and no thermal dynamics):
  - Chiller plant: SustainDC's rated capacity split over two duty chillers (CH-1, CH-2, half
    each), with a standby (CH-3, the same size) that starts by itself STANDBY_START_S after a duty
    chiller trips, if it is able to. Chiller power uses SustainDC's curve at the running capacity.
  - Hall thermal mass: SustainDC's supply air always equals its setpoint. Here, when the cooling
    load exceeds the running capacity, the shortfall heats a single lumped thermal mass (the hall
    air and structure and the chilled water inventory, THERMAL_CAPACITANCE_J_PER_K, an assumption
    of this testbed) and the supply air rises above the setpoint; spare capacity later pulls it
    back down to the setpoint. The setpoint cannot make cold air the plant cannot produce: while
    capacity is short, a lower setpoint changes nothing.
  - Faults, scripted (hyperbolic.hall_faults), applied identically to every run.

What is not modeled: airflow, recirculation and hot spots between racks (SustainDC gives each rack
a fixed approach temperature, so racks in a row share one inlet); server throttling or shutdown at
high inlet (the server model is evaluated at no more than SERVER_MODEL_MAX_C); humidity limits;
economizers, thermal storage, pumps' variable speed; moving or shedding IT load (the supervisor's
only lever is the setpoint); chiller staging beyond the trips below.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from . import sustaindc
from .hall_faults import FaultSchedule, default_schedule

STEP_S = 900  # SustainDC's step, 15 minutes
SUBSTEPS = 4  # per hourly decision
MONTH = "July"
INIT_DAY = 181  # 0-based day of the TMY year: July 1
DAYS = 31
HOURS = DAYS * 24  # 744 hourly decisions
SETPOINT_MIN_C = 15.0  # SustainDC make_dc_pyeplus_env min_temp
SETPOINT_MAX_C = 21.6  # its max_temp
BASELINE_SETPOINT_C = 18.0  # its initial setpoint, which its BaseHVACAgent keeps
INLET_LIMIT_C = 27.0  # ASHRAE recommended maximum rack inlet, 80.6 F
SIZING_MAX_AMBIENT_C = 30.0  # SustainDC's chiller sizing ambient for New York
DATACENTER_MW = 1  # SustainDC's default size
THERMAL_CAPACITANCE_J_PER_K = 120e6  # assumption; see docs/DATAHALL.md
STANDBY_START_S = 1800  # assumption: the standby chiller runs 30 minutes after a trip
SERVER_MODEL_MAX_C = 40.0  # SustainDC's server curves are evaluated at no more than this supply air
SEED = 2026  # numpy seed; the month itself uses no random draws
ROWS = 4
RACKS_PER_ROW = 5
CHILLERS = ("CH-1", "CH-2", "CH-3")


def _f(x) -> float:
    v = float(x)
    return v if math.isfinite(v) else 0.0


@dataclass
class Plant:
    """Which chillers run this 15 minutes, given the faults. CH-3 is the standby."""

    rated_w: float  # SustainDC's sized capacity, carried by the two duty chillers
    standby_t: float | None = None  # seconds the standby has been starting
    state: dict = field(default_factory=lambda: {"CH-1": "run", "CH-2": "run", "CH-3": "standby"})

    @property
    def unit_w(self) -> float:
        return self.rated_w / 2

    def update(self, tripped: set[str], standby_blocked: bool) -> None:
        for ch in ("CH-1", "CH-2"):
            self.state[ch] = "tripped" if ch in tripped else "run"
        need = any(self.state[c] == "tripped" for c in ("CH-1", "CH-2"))
        if not need:
            self.state["CH-3"] = "standby"
            self.standby_t = None
        elif standby_blocked:
            self.state["CH-3"] = "failed"
            self.standby_t = None
        else:
            self.standby_t = 0.0 if self.standby_t is None else self.standby_t + STEP_S
            self.state["CH-3"] = "run" if self.standby_t >= STANDBY_START_S else "starting"

    def running_w(self) -> float:
        n = sum(1 for c in CHILLERS if self.state[c] == "run")
        return min(n, 2) * self.unit_w


class DataHallSimulator:
    """One month of the data hall, 15 minute physics, hourly setpoint decisions."""

    kind = "sustaindc"

    def __init__(self, faults: FaultSchedule | None = None, hours: int | None = None) -> None:
        self.faults = faults if faults is not None else default_schedule()
        self.hours = int(hours) if hours else HOURS
        if not 1 <= self.hours <= HOURS:
            raise ValueError(f"hours must be 1 to {HOURS}")

    # -- setup -------------------------------------------------------------------

    def start(self) -> dict:
        np.random.seed(SEED)
        dcm = sustaindc.datacenter()
        cfg = sustaindc.config_reader().DC_Config(dc_config_file="dc_config.json",
                                                  datacenter_capacity_mw=DATACENTER_MW)
        # Rack order fixed (see the module docstring): SustainDC's commented sequential construction.
        cfg.RACK_CPU_CONFIG = [[{"full_load_pwr": j[0], "idle_pwr": j[-1]} for _ in range(int(cfg.CPUS_PER_RACK))]
                               for j in cfg.DEFAULT_SERVER_POWER_CHARACTERISTICS]
        ctafr, rated = dcm.chiller_sizing(cfg, min_CRAC_setpoint=SETPOINT_MIN_C, max_CRAC_setpoint=SETPOINT_MAX_C,
                                          max_ambient_temp=SIZING_MAX_AMBIENT_C)
        cfg.CT_REFRENCE_AIR_FLOW_RATE = ctafr
        cfg.CT_FAN_REF_P = rated
        self.dcm, self.cfg = dcm, cfg
        self.dc = dcm.DataCenter_ITModel(num_racks=cfg.NUM_RACKS,
                                         rack_supply_approach_temp_list=cfg.RACK_SUPPLY_APPROACH_TEMP_LIST,
                                         rack_CPU_config=cfg.RACK_CPU_CONFIG, max_W_per_rack=cfg.MAX_W_PER_RACK,
                                         DC_ITModel_config=cfg)
        self.approach = [max(3.8, min(float(a), 5.3)) for a in cfg.RACK_SUPPLY_APPROACH_TEMP_LIST]
        mgr = sustaindc.managers()
        wm = mgr.Weather_Manager(location=sustaindc.WEATHER_FILE)
        wl = mgr.Workload_Manager(workload_filename=sustaindc.WORKLOAD_FILE, init_day=INIT_DAY)
        wl.reset(init_day=INIT_DAY)
        a, b = INIT_DAY * 96, (INIT_DAY + DAYS) * 96
        self.base_dry = [float(x) for x in wm.original_temp_data[a:b + 96]]  # one day more for forecasts
        self.base_wet = [float(x) for x in wm.original_wb_data[a:b + 96]]
        self.base_util = [float(x) for x in wl.cpu_smooth[a:b]]
        self.plant = Plant(rated_w=float(rated))
        self.rated_w = float(rated)
        self.t = 0  # hour index
        self.supply_c = BASELINE_SETPOINT_C
        self.setpoint_c = BASELINE_SETPOINT_C
        self.last_sub: dict | None = None
        self.last_hour: dict | None = None
        return self.state()

    def describe(self) -> dict:
        return {
            "kind": self.kind,
            "sustaindc_repo": sustaindc.REPO,
            "sustaindc_commit": sustaindc.COMMIT,
            "license": sustaindc.LICENSE_NOTE,
            "location": "New York LaGuardia (TMY, SustainDC's default)",
            "weather_file": sustaindc.WEATHER_FILE,
            "workload_file": sustaindc.WORKLOAD_FILE,
            "month": MONTH,
            "init_day": INIT_DAY,
            "hours": self.hours,
            "step_s": STEP_S,
            "substeps_per_decision": SUBSTEPS,
            "racks": ROWS * RACKS_PER_ROW,
            "rows": ROWS,
            "datacenter_mw": DATACENTER_MW,
            "rated_cooling_kw": round(self.rated_w / 1000, 3),
            "setpoint_range_c": [SETPOINT_MIN_C, SETPOINT_MAX_C],
            "baseline_setpoint_c": BASELINE_SETPOINT_C,
            "inlet_limit_c": INLET_LIMIT_C,
            "thermal_capacitance_mj_per_k": THERMAL_CAPACITANCE_J_PER_K / 1e6,
            "standby_start_s": STANDBY_START_S,
            "server_model_max_c": SERVER_MODEL_MAX_C,
            "seed": SEED,
            "faults": self.faults.as_list(),
        }

    # -- inputs with faults ----------------------------------------------------------

    def inputs(self, i: int) -> tuple[float, float, float]:
        """Dry bulb, wet bulb and IT utilization for 15 minute step i, with the faults applied."""
        hot = self.faults.weather_offset_c(i)
        util = min(1.0, max(0.0, self.base_util[i] + self.faults.util_offset(i)))
        return self.base_dry[i] + hot, self.base_wet[i] + hot, util

    # -- physics ------------------------------------------------------------------------

    def _substep(self, i: int, setpoint: float) -> dict:
        dcm, cfg = self.dcm, self.cfg
        dry, wet, util = self.inputs(i)
        tripped, blocked = self.faults.chillers(i)
        self.plant.update(tripped, blocked)
        cap = self.plant.running_w()
        supply = max(self.supply_c, setpoint)  # air side: never colder than asked
        ev = min(supply, SERVER_MODEL_MAX_C)
        cpu, fan, outlet = self.dc.compute_datacenter_IT_load_outlet_temp(
            ITE_load_pct_list=[util * 100.0] * cfg.NUM_RACKS, CRAC_setpoint=ev)
        it_w = _f(sum(cpu)) + _f(sum(fan))
        ret = dcm.calculate_avg_CRAC_return_temp(rack_return_approach_temp_list=cfg.RACK_RETURN_APPROACH_TEMP_LIST,
                                                 rackwise_outlet_temp=outlet)
        need = _f(dcm.calculate_HVAC_power(CRAC_setpoint=ev, avg_CRAC_return_temp=ret, ambient_temp=dry,
                                           data_center_full_load=it_w, DC_Config=cfg)[2])
        c = THERMAL_CAPACITANCE_J_PER_K
        if need >= cap:
            delivered = cap
            nxt = supply + (need - cap) * STEP_S / c
        else:
            pull = min(cap - need, c * (supply - setpoint) / STEP_S)
            delivered = need + pull
            nxt = supply - pull * STEP_S / c
        # Cooling power for the heat actually removed, by SustainDC's own functions: the tower fan
        # from calculate_HVAC_power with the return air that gives that load, and the chiller from
        # calculate_chiller_power at the running plant's capacity (SustainDC passes the full plant).
        m_sys = cfg.RHO_AIR * cfg.CRAC_SUPPLY_AIR_FLOW_RATE_pu * it_w
        ret_d = ev + delivered / (m_sys * cfg.C_AIR) if m_sys > 0 else ev
        tower_w = _f(dcm.calculate_HVAC_power(CRAC_setpoint=ev, avg_CRAC_return_temp=ret_d, ambient_temp=dry,
                                              data_center_full_load=it_w, DC_Config=cfg)[1]) if delivered > 0 else 0.0
        chiller_w = _f(dcm.calculate_chiller_power(cap, delivered, dry)) if cap > 0 and delivered > 0 else 0.0
        inlets = [supply + a for a in self.approach]
        sub = {
            "i": i,
            "dry_c": dry, "wet_c": wet, "util": util,
            "setpoint_c": setpoint, "supply_c": supply,
            "inlets_c": inlets, "rack_it_w": [_f(x) + _f(y) for x, y in zip(cpu, fan)],
            "it_w": it_w, "need_w": need, "delivered_w": delivered, "capacity_w": cap,
            "chiller_w": chiller_w, "tower_w": tower_w,
            "chillers": dict(self.plant.state),
            "faults": self.faults.active(i),
        }
        self.supply_c = nxt
        return sub

    def step(self, setpoint: float) -> tuple[dict, dict | None]:
        """Run the hour at this setpoint; return what happened and the next hour's state."""
        self.setpoint_c = float(setpoint)
        subs = [self._substep(self.t * SUBSTEPS + k, self.setpoint_c) for k in range(SUBSTEPS)]
        self.last_sub = subs[-1]
        out = hour_outcome(subs)
        self.last_hour = out
        self.t += 1
        return out, (None if self.t >= self.hours else self.state())

    # -- what the supervisor sees ------------------------------------------------------

    def state(self) -> dict:
        """The hall at the start of hour t, before this hour's decision."""
        i = self.t * SUBSTEPS
        dry, wet, util = self.inputs(i)
        tripped, blocked = self.faults.chillers(i)
        probe = Plant(self.rated_w, self.plant.standby_t, dict(self.plant.state))
        probe.update(tripped, blocked)
        supply = max(self.supply_c, self.setpoint_c)
        rows = [round(supply + self.approach[r * RACKS_PER_ROW], 3) for r in range(ROWS)]
        fc = [round(self.base_dry[i + 4 * h] + self.faults.weather_offset_c(i + 4 * h), 2) for h in range(1, 25)]
        last = self.last_hour or {}
        return {
            "hour": self.t,
            "day": self.t // 24 + 1,
            "hour_of_day": self.t % 24,
            "outdoor_c": round(dry, 2),
            "wet_bulb_c": round(wet, 2),
            "outdoor_forecast_c": fc,
            "it_utilization": round(util, 4),
            "setpoint_c": round(self.setpoint_c, 3),
            "supply_air_c": round(supply, 3),
            "row_inlet_c": rows,
            "max_inlet_c": max(rows),
            "capacity_kw": round(probe.running_w() / 1000, 1),
            "rated_kw": round(self.rated_w / 1000, 1),
            "chillers": dict(probe.state),
            "last_hour": {k: last.get(k) for k in ("it_kwh", "cooling_kwh", "chiller_kwh", "tower_kwh", "pue",
                                                    "max_inlet_c", "shortfall_kwh", "minutes_over_limit",
                                                    "need_kw_max")} if last else None,
        }


def hour_outcome(subs: list[dict]) -> dict:
    """An hour from its four 15 minute steps. Energy in kWh, temperatures in C."""
    h = STEP_S / 3600
    it = math.fsum(s["it_w"] for s in subs) * h / 1000
    chiller = math.fsum(s["chiller_w"] for s in subs) * h / 1000
    tower = math.fsum(s["tower_w"] for s in subs) * h / 1000
    cooling = chiller + tower
    rows = [[max(s["inlets_c"][r * RACKS_PER_ROW + k] for k in range(RACKS_PER_ROW)) for s in subs] for r in range(ROWS)]
    over = sum(1 for s in subs if max(s["inlets_c"]) > INLET_LIMIT_C)
    shortfall = math.fsum(max(0.0, s["need_w"] - s["capacity_w"]) for s in subs) * h / 1000
    return {
        "it_kwh": round(it, 4),
        "cooling_kwh": round(cooling, 4),
        "chiller_kwh": round(chiller, 4),
        "tower_kwh": round(tower, 4),
        "total_kwh": round(it + cooling, 4),
        "pue": round((it + cooling) / it, 5) if it > 0 else None,
        "row_inlet_max_c": [round(max(r), 3) for r in rows],
        "max_inlet_c": round(max(max(r) for r in rows), 3),
        "supply_c": [round(s["supply_c"], 4) for s in subs],
        "rack_it_kw": [round(math.fsum(s["rack_it_w"][k] for s in subs) / len(subs) / 1000, 3)
                       for k in range(len(subs[0]["rack_it_w"]))],
        "util": round(math.fsum(s["util"] for s in subs) / len(subs), 4),
        "outdoor_c": round(math.fsum(s["dry_c"] for s in subs) / len(subs), 3),
        "need_kw_max": round(max(s["need_w"] for s in subs) / 1000, 3),
        "capacity_kw_min": round(min(s["capacity_w"] for s in subs) / 1000, 3),
        "shortfall_kwh": round(shortfall, 4),
        "minutes_over_limit": over * STEP_S // 60,
        "steps_over_limit": over,
        "inlet_max_by_step_c": [round(max(s["inlets_c"]), 4) for s in subs],
        "chillers": [s["chillers"] for s in subs],
        "faults": sorted({f for s in subs for f in s["faults"]}),
    }
