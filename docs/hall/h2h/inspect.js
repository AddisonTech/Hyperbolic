// The decision inspector: why a lane did what it did at one decision step, from what the lane recorded at the
// time (trace.js) and the controller's own code, never from a rerun that could differ.
//   Rule based: which rule set the output, and the readings it turned on.
//   PID: setpoint, measured value, error, P, I and D terms, output and any clamp on it.
//   MPC: its predicted path over the horizon, the chosen move, cost terms and what bound the choice.
//   Claude and Hybrid: the reply exactly as recorded, the readings Claude was given and what the envelope
//   changed; for the Hybrid also the PID terms and which layer moved the output. Nothing is written about
//   Claude's reasoning beyond the recorded reply.
//   Guard and Self yield: who has the hall, the handoff and its reason, then that controller's own record; for the
//   guard also its two projections at that minute.
// Every record also carries the readings at that step, what was asked, what the envelope applied and why.

import { ENVELOPE as E } from '../sim/envelope.js';
import { PidLoop, fanFollow, PID_TARGET_C } from '../controllers/pid.js';
import { mpcPlan } from '../controllers/mpc.js';
import { HYBRID_TICK_S } from '../controllers/claude_prompt.js';
import { THRESHOLDS } from '../controllers/guard.js';
import { LANES, KIND_TEXT, handoffOf } from './core.js';

const LOOP = new PidLoop(); // its gains and limits only
const r = (v, k = 2) => (v === null || v === undefined ? null : Math.round(v * 10 ** k) / 10 ** k);

// The last decision at or before simulator time t, or -1.
export function decisionAt(lane, t) {
  const d = lane.decisions;
  let lo = 0, hi = d.length - 1, at = -1;
  while (lo <= hi) { const m = (lo + hi) >> 1; if (d[m].t <= t) { at = m; lo = m + 1; } else hi = m - 1; }
  return at;
}

function readings(o) {
  return { max_inlet_c: o.max_inlet_c, hottest_rack: 'row ' + o.hottest_rack.row + ' rack ' + o.hottest_rack.rack, mean_inlet_c: o.mean_inlet_c,
    supply_air_c: o.supply_air_c, setpoint_c: r(o.setpoint_c, 4), fan_pct: o.fan_pct, it_kw: o.power_kw.it,
    capacity_kw: o.plant.running_capacity_kw, coil_load_kw: o.plant.coil_load_kw, chilled_water_c: o.plant.chilled_water_c,
    utility: o.plant.utility, alarms: o.alarms.slice() };
}

// One PI step, exactly as PidLoop.update computes it (velocity form, derivative on the measurement).
function pidTerms(prevErr, target, pv, applied, dt) {
  const e = target - pv;
  const i = LOOP.kp * dt / LOOP.ti * e;
  const p = prevErr === null ? 0 : LOOP.kp * (e - prevErr);
  const d = 0; // LOOP.td is 0: no derivative action
  let du = i; if (prevErr !== null) du += p; // the same order of operations as PidLoop.update
  const raw = applied + du;
  const out = raw < LOOP.lo ? LOOP.lo : raw > LOOP.hi ? LOOP.hi : raw;
  return { setpoint_target_c: target, measured_c: pv, error_c: r(e, 4), p_c: r(p, 4), i_c: r(i, 4), d_c: d,
    kp: LOOP.kp, ti_s: LOOP.ti, td_s: LOOP.td, setpoint_before_c: r(applied, 4), unclamped_c: r(raw, 4), output_c: Math.round(out * 100) / 100,
    clamp: raw < LOOP.lo ? 'loop floor ' + LOOP.lo + ' C' : raw > LOOP.hi ? 'loop ceiling ' + LOOP.hi + ' C' : null,
    first_step: prevErr === null, _e: e };
}

function fanTerms(pv, target, alarmed, floor) {
  const follow = fanFollow(pv, target, alarmed);
  const out = floor === undefined ? follow : Math.max(follow, floor);
  return { rule: alarmed ? 'equipment alarm: fans to 100 percent' : '70 percent at 1.0 C under the target, 15 points more per C above that',
    follow_pct: follow, floor_pct: floor === undefined ? null : floor, output_pct: out,
    bound: alarmed ? 'alarm' : floor !== undefined && floor > follow ? 'fan floor' : follow >= 100 ? 'fan maximum' : follow <= 70 ? 'fan minimum of the rule' : null };
}

const alarmedOf = o => o.alarms.some(a => !a.startsWith('rack inlet over'));

function recordedCall(lane, t) {
  const c = lane.controller.recording && lane.controller.recording.calls.find(x => x.t === t);
  const seen = lane.controller.ask && lane.controller.ask.seen.find(x => x.t === t);
  let given = null;
  if (seen) {
    const m = seen.req.messages[0].content, k = m.indexOf('OBSERVATION_JSON\n');
    given = k >= 0 ? JSON.parse(m.slice(k + 17)) : m;
  }
  return { reply_text: c ? c.reply_text : null, readings_given: given, model: c ? c.model : null };
}

function parsedReply(text) {
  try { const v = JSON.parse(text); return v && typeof v === 'object' ? v : null; } catch (e) { return null; }
}

// MPC's plan from the observation it had, as its own code makes it.
function mpcRecord(o) {
  const b = mpcPlan(o, true);
  const binding = [];
  if (b.sp1 !== b.sp) binding.push('setpoint rate: ' + r(b.limits.sp_step_c_per_min * 60, 1) + ' C per hour, so this minute only to ' + r(b.sp1, 2) + ' C');
  if (b.f1 !== b.fan) binding.push('fan rate: ' + b.limits.fan_step_pct_per_min + ' points per minute, so this minute only to ' + r(b.f1, 1) + ' percent');
  if (b.terms.hard > 0) binding.push('hard inlet penalty: predicted inlet over ' + b.limits.hard_c + ' C');
  else if (b.terms.soft > 0) binding.push('soft inlet penalty: predicted inlet over ' + b.limits.soft_c + ' C');
  if (b.sp === b.limits.sp_grid[0]) binding.push('coldest setpoint it may choose, ' + b.limits.sp_grid[0] + ' C');
  if (b.sp === b.limits.sp_grid[1]) binding.push('warmest setpoint it may choose, ' + b.limits.sp_grid[1] + ' C');
  if (b.fan === b.limits.fan_grid[1]) binding.push('fans at their maximum, ' + b.limits.fan_grid[1] + ' percent');
  if (b.fan === b.limits.fan_grid[0]) binding.push('fans at the lowest it may choose, ' + b.limits.fan_grid[0] + ' percent');
  return {
    horizon_min: b.limits.horizon_min,
    prediction: b.path.map(s => ({ minute: s.minute, setpoint_c: r(s.setpoint_c, 2), fan_pct: r(s.fan_pct, 1), inlet_c: r(s.inlet_c, 2) })),
    chosen: { toward_setpoint_c: b.sp, toward_fan_pct: b.fan, first_setpoint_c: r(b.sp1, 4), first_fan_pct: r(b.f1, 4), predicted_inlet_end_c: r(b.T, 2) },
    cost: { total: r(b.cost, 1), energy: r(b.terms.energy, 1), soft_penalty: r(b.terms.soft, 1), hard_penalty: r(b.terms.hard, 1) },
    model: { offset_c: r(b.model.offset_c, 3), chilled_water_warming_c_per_min: r(b.model.chw_warming_c_per_min, 4), running_crahs: b.model.running_crahs },
    binding: binding.length ? binding : ['nothing binds: the cheapest move by energy'],
  };
}

function claudeRecord(lane, d) {
  const c = recordedCall(lane, d.t);
  return { reply_text: c.reply_text, model: c.model, readings_given: c.readings_given, note: replyNote(c.reply_text, d) };
}

export function explain(lane, id, i) {
  const d = lane.decisions[i], e = lane.trace.decides[i];
  if (!d || !e || e.t !== d.t) return null;
  const o = e.obs;
  const rec = {
    lane: id, label: LANES[id].label, kind: KIND_TEXT[LANES[id].kind], t_s: d.t, step: i,
    readings: readings(o),
    asked: { setpoint_c: d.asked_setpoint_c, fan_pct: d.asked_fan_pct },
    applied: { setpoint_c: d.setpoint_c, fan_pct: d.fan_pct },
    status: d.status, fallback: d.fallback, reason: d.reason,
    envelope: d.clamps.map(c => ({ rule: c.rule, field: c.field, asked: c.asked, set: c.set, why: c.why })),
  };
  if (id === 'rule') {
    const over = o.max_inlet_c > E.inlet_limit_c || (o.supply_air_c !== null && o.supply_air_c + E.max_approach_c > E.inlet_limit_c);
    rec.rule = {
      fired: over ? 'over the limit: the envelope cools at ' + E.setpoint_min_c.toFixed(1) + ' C with fans at ' + E.fan_max_pct + ' percent' : 'baseline: ' + E.baseline_setpoint_c.toFixed(1) + ' C supply air, fans at ' + E.baseline_fan_pct + ' percent',
      readings: { max_inlet_c: o.max_inlet_c, inlet_limit_c: E.inlet_limit_c, supply_air_c: o.supply_air_c, max_approach_c: E.max_approach_c },
    };
  } else if (id === 'pid') {
    const prev = i > 0 ? PID_TARGET_C - lane.trace.decides[i - 1].obs.max_inlet_c : null;
    const p = pidTerms(prev, PID_TARGET_C, o.max_inlet_c, o.setpoint_c, 60); delete p._e;
    rec.pid = p;
    rec.fan = fanTerms(o.max_inlet_c, PID_TARGET_C, alarmedOf(o));
  } else if (id === 'mpc') {
    rec.mpc = mpcRecord(o);
  } else if (id === 'claude') {
    rec.claude = claudeRecord(lane, d);
  } else if (id === 'guard' || id === 'selfyield') {
    const ho = handoffOf(lane), after = ho && d.t >= ho.t_s;
    rec.control = after ? 'mpc' : 'claude';
    rec.handoff = after ? { ...ho } : null;
    if (id === 'guard') {
      const c = lane.trace.checks.findLast(x => x.t_s <= d.t);
      rec.guard = { window_min: THRESHOLDS.window_min, margin_c: THRESHOLDS.margin_c, horizon_min: THRESHOLDS.horizon_min,
        check: c ? { minute: c.t_s / 60, time_to_limit_min: c.time_to_limit_s === null ? null : r(c.time_to_limit_s / 60, 1), mpc_peak_c: c.mpc_peak_c, near: c.near, holds: c.holds } : null };
    }
    // Claude's reply shows at its own steps, and at the step it yielded
    if (!after || (id === 'selfyield' && d.t === ho.t_s)) rec.claude = claudeRecord(lane, d);
    if (after) rec.mpc = mpcRecord(o);
  } else if (id === 'hybrid') {
    const st = e.after, before = e.before;
    const h = { target_c: st.target, fan_floor_pct: st.floor, mode: st.mode };
    if (e.call) {
      const c = recordedCall(lane, d.t);
      h.call = { trigger: e.call.trigger, error: e.call.error, reply_text: c.reply_text, model: c.model, readings_given: c.readings_given, note: replyNote(c.reply_text, d) };
      h.changed = [];
      if (before.target !== st.target) h.changed.push('inlet target ' + before.target + ' to ' + st.target + ' C');
      if (before.floor !== st.floor) h.changed.push('fan floor ' + before.floor + ' to ' + st.floor + ' percent');
      if (before.mode !== st.mode) h.changed.push('mode ' + before.mode + ' to ' + st.mode);
      if (st.mode === 'override' && (before.mode !== 'override' || st.overrideUntil !== before.overrideUntil)) h.changed.push('override until minute ' + Math.round(st.overrideUntil / 60));
    } else h.call = null;
    if (st.mode === 'override' && d.t < st.overrideUntil) {
      h.layer = 'Claude override: setpoint and fans as Claude set them, until minute ' + Math.round(st.overrideUntil / 60) + '; the PID loop is idle';
      h.pid = null; h.fan = null;
    } else {
      const prevPid = hybridPrevErr(lane, i);
      const p = pidTerms(prevPid, st.target, o.max_inlet_c, o.setpoint_c, HYBRID_TICK_S); delete p._e;
      h.pid = p;
      h.fan = fanTerms(o.max_inlet_c, st.target, alarmedOf(o), st.floor);
      h.layer = e.call && h.changed.length ? 'PID, on the target and floor Claude set this minute' : 'PID, on the target and floor Claude set earlier';
    }
    rec.hybrid = h;
  }
  return rec;
}

// The hybrid's loop error from the previous step, or null where the loop started fresh: the first step, after
// an override, or when the previous step was an override.
function hybridPrevErr(lane, i) {
  if (i === 0) return null;
  const e = lane.trace.decides[i], p = lane.trace.decides[i - 1];
  if (e.before.mode === 'override') return null;
  const pd = lane.decisions[i - 1];
  if (p.after.mode === 'override' && pd.t < p.after.overrideUntil) return null;
  return p.after.target - p.obs.max_inlet_c;
}

function replyNote(text, d) {
  if (text === null) return 'no reply was recorded for this step';
  const v = parsedReply(text);
  if (!v) return 'the reply could not be read; the envelope used its fallback';
  if (typeof v.reason !== 'string' || !v.reason) return 'the recording holds only the action, with no reason';
  if (d.status === 'fallback') return 'the reply failed the schema; the envelope used its fallback';
  return null;
}
