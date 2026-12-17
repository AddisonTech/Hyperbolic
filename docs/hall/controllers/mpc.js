// Model predictive control with a reduced linear model of the hall (identified from the simulator by
// docs/hall/tools/identify.mjs, in mpc_model.js), a 15 minute horizon and one move held over it.
//
// Model, per one minute tick: the hottest inlet relaxes toward supply air + g(airflow ratio) + d, where the
// airflow ratio is the racks' air demand over the running CRAHs' airflow at the candidate fan speed, g is the
// identified table, and d is the offset the model missed at the last tick (offset free). When the plant is
// short of capacity, d also grows each tick by the chilled water's warming rate. Facility power is linear in
// the setpoint and in the inlets' rise over the supply air, plus the CRAH fans' cube law.
// Each tick it tries every pair of setpoint (15.0 to 21.6 C in 0.5 C) and fan speed (40 to 100 percent in 10),
// moved at the envelope's rates, keeps the cheapest (energy, plus a soft penalty above 25.5 C and a hard one
// above 26.5 C) and asks for its first step, so its requests are within the envelope's rates.

import { MODEL } from './mpc_model.js';

const SP = [15, 15.5, 16, 16.5, 17, 17.5, 18, 18.5, 19, 19.5, 20, 20.5, 21, 21.5, 21.6];
const FAN = [40, 50, 60, 70, 80, 90, 100];
const H = 15, SOFT = 25.5, HARD = 26.5, W_SOFT = 60, W_HARD = 3000;
const SP_STEP = 4 / 60, FAN_STEP = 20;

export function gTable(tab, x) {
  const { x0, dx, y } = tab;
  const p = (x - x0) / dx;
  if (p <= 0) return y[0];
  const i = Math.floor(p);
  if (i >= y.length - 1) return y[y.length - 1] + (p - (y.length - 1)) * (y[y.length - 1] - y[y.length - 2]);
  return y[i] + (p - i) * (y[i + 1] - y[i]);
}

// One tick's search, from the observation alone. With trace, it also returns the chosen move's predicted
// path and cost terms, for the page's decision inspector; the search and its arithmetic are the same either way.
export function mpcPlan(obs, trace = false) {
  const M = MODEL;
  const running = obs.crahs.filter(c => c.status === 'run').length;
  const demand = obs.power_kw.it * 1000 / (1006 * M.server_dt_c); // kg/s
  const sup = obs.supply_air_c === null ? obs.setpoint_c : obs.supply_air_c;
  const T = obs.max_inlet_c;
  const ratioAt = f => (running > 0 ? demand / (running * M.crah_max_kg_s * f / 100) : 9);
  // offset: what the model missed for the current state
  const model0 = sup + gTable(M.g_max, ratioAt(obs.fan_pct));
  const d = T - model0;
  const short = Math.max(0, obs.plant.coil_load_kw - obs.plant.running_capacity_kw) * 1000;
  const ramp = short * 60 / M.chw_capacitance_j_per_k;
  const rollout = (spT, fT, path) => {
    let sp = obs.setpoint_c, f = obs.fan_pct, Tk = T, s = sup, cost = 0, sp1 = 0, f1 = 0, energy = 0, soft = 0, hardC = 0;
    for (let k = 1; k <= H; k++) {
      sp = spT > sp ? Math.min(spT, sp + SP_STEP) : Math.max(spT, sp - SP_STEP);
      f = fT > f ? Math.min(fT, f + FAN_STEP) : Math.max(fT, f - FAN_STEP);
      if (k === 1) { sp1 = sp; f1 = f; }
      s += (sp - s) * M.supply_alpha;
      const target = s + gTable(M.g_max, ratioAt(f)) + d + ramp * k;
      Tk += (target - Tk) * M.inlet_alpha;
      const rise = gTable(M.g_mean, ratioAt(f));
      const p = M.p_sp * (sp - 18) + M.p_rise * rise + M.fan_kw * running * (f / 100) * (f / 100) * (f / 100);
      const over = Tk - SOFT, hard = Tk - HARD;
      cost += p + (over > 0 ? W_SOFT * over * over : 0) + (hard > 0 ? W_HARD * hard * hard : 0);
      if (path) { energy += p; soft += over > 0 ? W_SOFT * over * over : 0; hardC += hard > 0 ? W_HARD * hard * hard : 0; path.push({ minute: k, setpoint_c: sp, fan_pct: f, supply_c: s, inlet_c: Tk }); }
    }
    return { cost, T: Tk, sp1, f1, energy, soft, hard: hardC };
  };
  let best = null;
  for (const spT of SP) for (const fT of FAN) {
    const r = rollout(spT, fT, null);
    if (best === null || r.cost < best.cost - 1e-9) best = { cost: r.cost, sp: spT, fan: fT, T: r.T, sp1: r.sp1, f1: r.f1 };
  }
  if (trace) {
    const path = [], r = rollout(best.sp, best.fan, path);
    best.path = path; best.terms = { energy: r.energy, soft: r.soft, hard: r.hard };
    best.model = { offset_c: d, chw_warming_c_per_min: ramp, running_crahs: running, demand_kg_s: demand, supply_c: sup };
    best.limits = { soft_c: SOFT, hard_c: HARD, w_soft: W_SOFT, w_hard: W_HARD, sp_step_c_per_min: SP_STEP, fan_step_pct_per_min: FAN_STEP,
      sp_grid: [SP[0], SP[SP.length - 1]], fan_grid: [FAN[0], FAN[FAN.length - 1]], horizon_min: H };
  }
  return best;
}

export function mpc() {
  return {
    id: 'mpc', label: 'MPC', kind: 'live', tickS: 60,
    describe: 'Model predictive control: a reduced linear model of the hall, a 15 minute horizon, energy against inlet margin.',
    reset() {},
    decide(obs) {
      const best = mpcPlan(obs);
      return { reason: 'MPC: toward ' + best.sp + ' C and fans ' + best.fan + ' percent; predicted hottest inlet ' + (Math.round(best.T * 10) / 10) + ' C in 15 minutes',
        supply_air_setpoint_c: Math.round(best.sp1 * 1e4) / 1e4, crah_fan_pct: Math.round(best.f1 * 1e4) / 1e4 };
    },
  };
}
