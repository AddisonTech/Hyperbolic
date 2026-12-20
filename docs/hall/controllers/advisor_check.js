// The advisor lane's checker (docs/hall/ADVISOR_PREREG.md). It decides whether a suggestion to MPC adds thermal
// risk, by MPC's own fitted model: mpc_model.js and the equations of mpc.js's rollout, written out again here so
// that mpc.js stays as it is. It reads observations only, never the simulator or its held copy (sim/hold.js).
//
// A projection runs 25 minutes closed loop on that model: each minute it forms the readings the model gives,
// asks MPC (mpcPlan, unchanged) what it would do with them, changes MPC's targets by the suggestion while that is
// in force, and passes the request through the envelope. What MPC holds level over its own horizon is held
// here too: IT power, the CRAHs running and the plant's shortfall, as read now.
//
// The shadow is MPC alone on the same model from minute 0. It is fed the hall's readings and carries how far its
// supply air and hottest inlet would be from the hall's, given the difference between its own setpoint and fan
// and the ones the hall got. With no suggestion ever accepted that difference is exactly zero.

import { MODEL as M } from './mpc_model.js';
import { gTable, mpcPlan } from './mpc.js';
import { applyEnvelope, checkProposal, ENVELOPE as E } from '../sim/envelope.js';

export const HORIZON_MIN = 25; // a suggestion's longest window plus MPC's own 15 minute horizon
export const WINDOW_MIN = 10; // the longest a suggestion is in force: until the advisor's next call
export const LIMITS = Object.freeze({ setpoint_offset_c: [-1.0, 1.0], fan_bias_pct: [-20, 20] });
const SP_STEP = E.max_change_c_per_hour / 60; // MPC's own rates, per minute
const FAN_STEP = E.fan_max_change_pct_per_min;
const r4 = v => Math.round(v * 1e4) / 1e4;
const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
const move = (from, to, step) => (to > from ? Math.min(to, from + step) : Math.max(to, from - step));

// What MPC holds level from a reading.
export function heldFrom(obs) {
  const running = obs.crahs.filter(c => c.status === 'run').length;
  const demand = obs.power_kw.it * 1000 / (1006 * M.server_dt_c);
  const short = Math.max(0, obs.plant.coil_load_kw - obs.plant.running_capacity_kw) * 1000;
  return { running, demand, ramp: short * 60 / M.chw_capacitance_j_per_k };
}
export const ratioAt = (h, f) => (h.running > 0 ? h.demand / (h.running * M.crah_max_kg_s * f / 100) : 9);
// MPC's fitted facility power, kW, up to a constant.
export const modelPower = (h, sp, f) => M.p_sp * (sp - 18) + M.p_rise * gTable(M.g_mean, ratioAt(h, f)) + M.fan_kw * h.running * (f / 100) * (f / 100) * (f / 100);

// MPC's targets with a suggestion applied: { setpoint_offset_c, fan_bias_pct, precool } (numbers already 0 for
// null). Returns the request in the form a controller returns it, the first step toward the changed targets at
// MPC's own rates, rounded as MPC rounds its own.
export function advisedRequest(obs, s, plan = mpcPlan(obs)) {
  const sT = s.precool ? E.setpoint_min_c : clamp(plan.sp + s.setpoint_offset_c, E.setpoint_min_c, E.setpoint_max_c);
  const fT = s.precool ? E.fan_max_pct : clamp(plan.fan + s.fan_bias_pct, E.fan_min_pct, E.fan_max_pct);
  const sp1 = move(obs.setpoint_c, sT, SP_STEP), f1 = move(obs.fan_pct, fT, FAN_STEP);
  return { plan, targets: { setpoint_c: sT, fan_pct: fT },
    request: { reason: 'MPC with advice: toward ' + r4(sT) + ' C and fans ' + r4(fT) + ' percent (MPC alone: ' + plan.sp + ' C and ' + plan.fan + ' percent)',
      supply_air_setpoint_c: r4(sp1), crah_fan_pct: r4(f1) } };
}

function mpcRequest(obs) {
  const p = mpcPlan(obs);
  return { reason: 'MPC', supply_air_setpoint_c: r4(p.sp1), crah_fan_pct: r4(p.f1) };
}

// Readings the model gives: the reading `obs` with setpoint, fan, supply air and hottest inlet replaced. The
// setpoint and fan read back as the hall's observe() reads them back.
function modelReading(obs, sp, fan, s, T) {
  return { ...obs, setpoint_c: Math.round(sp * 1e4) / 1e4, fan_pct: Math.round(fan / 100 * 100),
    supply_air_c: obs.supply_air_c === null ? null : s, max_inlet_c: T };
}

// 25 minutes closed loop from the reading `obs` with { sp, fan } in force: the suggestion `s` for the first
// `windowMin` minutes (none: MPC alone), then MPC alone. path[k] is the hottest inlet after k minutes, path[0]
// the reading now; energy[k] the projected facility energy, kWh, over the first k minutes.
export function project(obs, cur, s = null, windowMin = 0, horizon = HORIZON_MIN) {
  const h = heldFrom(obs);
  const s0 = obs.supply_air_c === null ? obs.setpoint_c : obs.supply_air_c, T0 = obs.max_inlet_c;
  const d = T0 - (s0 + gTable(M.g_max, ratioAt(h, obs.fan_pct)));
  const p0 = modelPower(h, obs.setpoint_c, obs.fan_pct);
  let sp = cur.sp, fan = cur.fan, sup = s0, T = T0, e = 0;
  const path = [T0], energy = [0];
  for (let k = 1; k <= horizon; k++) {
    const o = k === 1 ? obs : modelReading(obs, sp, fan, sup, T);
    const req = s && k <= windowMin ? advisedRequest(o, s).request : mpcRequest(o);
    const dd = applyEnvelope(checkProposal(req).proposal, { sp, fan }, o, 60);
    sp = dd.setpoint_c; fan = dd.fan_pct;
    sup += (sp - sup) * M.supply_alpha;
    T += (sup + gTable(M.g_max, ratioAt(h, fan)) + d + h.ramp * k - T) * M.inlet_alpha;
    e += (obs.power_kw.total + modelPower(h, sp, fan) - p0) / 60;
    path.push(T); energy.push(e);
  }
  let peak = -Infinity;
  for (const v of path) if (v > peak) peak = v;
  return { peak, path, energy };
}

const f2 = v => (Math.round(v * 100) / 100).toFixed(2);

// The three checks of the pre-registration. `hall`: { obs, cur } now; `shadow`: the shadow's { obs, cur };
// windowMin: minutes the suggestion would be in force. Every failing check is returned with its reason.
export function check(hall, shadow, s, windowMin) {
  const alone = project(hall.obs, hall.cur), adv = project(hall.obs, hall.cur, s, windowMin), sh = project(shadow.obs, shadow.cur);
  const fails = [];
  if (adv.peak > alone.peak) fails.push('peak: projected peak ' + f2(adv.peak) + ' C with it, above MPC alone\'s ' + f2(alone.peak) + ' C');
  const k = adv.path.findIndex(v => v > E.inlet_limit_c);
  if (k >= 0) fails.push('limit: projected over ' + E.inlet_limit_c.toFixed(1) + ' C at minute ' + k + ' (' + f2(adv.path[k]) + ' C)');
  if (adv.peak > sh.peak) fails.push('shadow: projected margin ' + f2(E.inlet_limit_c - adv.peak) + ' C with it, below the shadow\'s ' + f2(E.inlet_limit_c - sh.peak) + ' C');
  return { ok: fails.length === 0, fails, alone, advised: adv, shadow: sh };
}

// The shadow of MPC alone. Once a minute, in this order: advance(obs, applied) with the hall's reading now and
// the { sp, fan } the hall got at the previous minute; view() for any check this minute; decide().
export class Shadow {
  constructor(start) { this.cur = { ...start }; this.ds = 0; this.dT = 0; this.prev = null; this.obs = null; }

  // Brings the differences up to now, from the previous minute's reading and the two commands of that minute.
  advance(obs, applied) {
    if (this.prev) {
      const h = heldFrom(this.prev.obs), a = applied, b = this.prev.cmd;
      this.ds += ((b.sp - a.sp) - this.ds) * M.supply_alpha;
      this.dT += (this.ds + gTable(M.g_max, ratioAt(h, b.fan)) - gTable(M.g_max, ratioAt(h, a.fan)) - this.dT) * M.inlet_alpha;
    }
    this.obs = modelReading(obs, this.cur.sp, this.cur.fan, obs.supply_air_c === null ? null : obs.supply_air_c + this.ds, obs.max_inlet_c + this.dT);
    return this.obs;
  }

  // The shadow's reading now and the setpoint and fan it has in force.
  view() { return { obs: this.obs, cur: this.cur }; }

  // MPC alone's decision from the shadow's reading, through the envelope.
  decide() {
    const d = applyEnvelope(checkProposal(mpcRequest(this.obs)).proposal, this.cur, this.obs, 60);
    this.cur = { sp: d.setpoint_c, fan: d.fan_pct };
    this.prev = { obs: this.obs, cmd: this.cur };
  }

  // How far the shadow's supply air and hottest inlet are from the hall's (shadow minus hall), C.
  get difference() { return { supply_c: this.ds, inlet_c: this.dT }; }
}
