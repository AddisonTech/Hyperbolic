// The advisor lane (docs/hall/ADVISOR_PREREG.md): MPC runs the hall every minute for the whole run; an advisor
// suggests a change to MPC's targets at minute 0, every 10 minutes after its last call and when the alarms change
// (at least 2 minutes after its last call); the checker (advisor_check.js) accepts or rejects each suggestion.
// Rejected, or none: MPC runs unchanged. Accepted: in force until the advisor's next call, and it ends at once
// when the alarms change or a recheck fails. Every call and every end is logged with its reason.
//
// An advisor is { id, kind, reset(ctx), advise(view) } where advise returns a reply (an object, or its JSON
// text) or a Promise of one. A reply is { reason, setpoint_offset_c, fan_bias_pct, precool }.
// The controller never reads the simulator. Its watch(lane) only feeds a meter, kept apart, that records the
// hall's true hottest inlet and energy for the prediction error log after the run (actuals()).

import { mpc, mpcPlan } from './mpc.js';
import { REASON_MAX_CHARS } from '../sim/envelope.js';
import { ALARM_MIN_GAP_S, SUPERVISE_EVERY_S } from './claude_prompt.js';
import { check, advisedRequest, Shadow, LIMITS, HORIZON_MIN, WINDOW_MIN } from './advisor_check.js';
import * as P from '../sim/params.js';

export const ADVISE_EVERY_S = SUPERVISE_EVERY_S; // 600, as the hybrid lane
export const ADVISE_MIN_GAP_S = ALARM_MIN_GAP_S; // 120
const KEYS = ['reason', 'setpoint_offset_c', 'fan_bias_pct', 'precool'];
const isNum = v => typeof v === 'number' && v === v && v !== Infinity && v !== -Infinity;
const then = (v, f) => (v && typeof v.then === 'function' ? v.then(f) : f(v));
const r2 = v => Math.round(v * 100) / 100;
const r1 = v => Math.round(v * 10) / 10;
export const alarmKey = a => a.map(s => s.replace(/[0-9.]+/g, '#')).sort().join('|');

// A reply, as text or an object: { none: reason } | { suggestion } | { error }. Values outside their limits are
// an error, never clamped.
export function parseSuggestion(reply) {
  let d = reply;
  if (typeof reply === 'string') {
    if (!reply.trim()) return { error: 'empty or missing reply' };
    try { d = JSON.parse(reply); } catch (e) { return { error: 'reply is not valid JSON' }; }
  }
  if (!d || typeof d !== 'object' || Array.isArray(d)) return { error: 'reply is not a JSON object' };
  const extra = Object.keys(d).filter(k => !KEYS.includes(k));
  if (extra.length) return { error: 'reply has unexpected field ' + extra[0] };
  if (typeof d.reason !== 'string' || d.reason.length < 1 || d.reason.length > REASON_MAX_CHARS) return { error: 'reply failed schema at reason' };
  for (const k of ['setpoint_offset_c', 'fan_bias_pct']) {
    if (!(k in d)) return { error: 'reply failed schema at ' + k + ': missing' };
    if (d[k] !== null && !isNum(d[k])) return { error: 'reply failed schema at ' + k + ': not a number or null' };
    const [lo, hi] = LIMITS[k];
    if (d[k] !== null && (d[k] < lo || d[k] > hi)) return { error: k + ' ' + d[k] + ' is outside ' + lo + ' to ' + hi };
  }
  if (typeof d.precool !== 'boolean') return { error: 'reply failed schema at precool: not true or false' };
  const s = { setpoint_offset_c: d.setpoint_offset_c || 0, fan_bias_pct: d.fan_bias_pct || 0, precool: d.precool };
  if (s.precool && (s.setpoint_offset_c !== 0 || s.fan_bias_pct !== 0)) return { error: 'precool with an offset or a bias: both must be null or 0' };
  if (!s.precool && s.setpoint_offset_c === 0 && s.fan_bias_pct === 0) return { none: d.reason };
  return { suggestion: s, reason: d.reason };
}

// warming: it raises a target or cuts the fan and does nothing the other way; cooling: the reverse; else mixed.
export function direction(s) {
  const warm = s.setpoint_offset_c > 0 || s.fan_bias_pct < 0, cool = s.precool || s.setpoint_offset_c < 0 || s.fan_bias_pct > 0;
  return warm && !cool ? 'warming' : cool && !warm ? 'cooling' : 'mixed';
}

// What the advisor is shown at a call besides the reading: MPC's plan now and how its own suggestions fared.
function planView(obs) {
  const p = mpcPlan(obs);
  return { setpoint_target_c: p.sp, fan_target_pct: p.fan, predicted_max_inlet_c_in_15_min: r1(p.T) };
}

function projLog(c) {
  return { peak_alone_c: r2(c.alone.peak), peak_advised_c: r2(c.advised.peak), peak_shadow_c: r2(c.shadow.peak),
    energy_alone_kwh: r2(c.alone.energy[HORIZON_MIN]), energy_advised_kwh: r2(c.advised.energy[HORIZON_MIN]) };
}

// The advisor that never suggests: with it the lane is MPC alone, bit for bit.
export function nullAdvisor() {
  return { id: 'null', kind: 'live', reset() {}, advise: () => ({ reason: 'no suggestion', setpoint_offset_c: null, fan_bias_pct: null, precool: false }) };
}

export function advised(advisor, { label = 'MPC + ' + advisor.id } = {}) {
  const ctrl = mpc();
  let st;
  const meter = new Meter();
  const fresh = ctx => ({ lastAsk: null, alarms: null, active: null, shadow: null, prevObs: null, calls: [], events: [], accepted: 0,
    last: null, endS: ctx && ctx.scenario ? Math.round(ctx.scenario.duration_min * 60) : Infinity });
  const end = (t, why) => { st.events.push({ t, minute: t / 60, event: 'ended', suggestion_at: st.active.t, why }); st.active = null; };

  const output = (obs, ctx) => {
    st.shadow.decide();
    if (!st.active) return ctrl.decide(obs, ctx);
    return advisedRequest(obs, st.active.s).request;
  };

  const decideCall = (obs, ctx, cur, trigger, reply) => {
    const t = obs.t_s, p = parseSuggestion(reply), call = { t, minute: t / 60, trigger };
    if (typeof reply !== 'string') call.reply = reply === undefined ? null : reply; // a recorded reply's text is kept with the recording
    if (p.error) Object.assign(call, { verdict: 'invalid', reasons: [p.error] });
    else if (p.none !== undefined) Object.assign(call, { verdict: 'none', advisor_reason: p.none });
    else {
      const c = check({ obs, cur }, st.shadow.view(), p.suggestion, WINDOW_MIN);
      Object.assign(call, { suggestion: p.suggestion, direction: direction(p.suggestion), advisor_reason: p.reason,
        verdict: c.ok ? 'accepted' : 'rejected', reasons: c.ok ? ['all three checks pass'] : c.fails, projection: projLog(c) });
      if (c.ok) {
        st.accepted++;
        const n = Math.max(0, Math.min(HORIZON_MIN, Math.floor((st.endS - t) / 60)));
        call.predicted = { minutes: n, peak_c: Math.max(...c.advised.path.slice(0, n + 1)), energy_kwh: c.advised.energy[n] };
        st.active = { t, s: p.suggestion, until: t + ADVISE_EVERY_S };
      }
    }
    st.calls.push(call);
    st.last = { t, verdict: call.verdict, reasons: call.reasons || [], suggestion: call.suggestion || null, max_inlet_c: obs.max_inlet_c };
    return output(obs, ctx);
  };

  return {
    id: 'advisor_' + advisor.id, label, kind: advisor.kind || 'live', tickS: 60, advisor, meter,
    describe: 'MPC every minute; an advisor (' + advisor.id + ') suggests changes to its targets every 10 minutes and on alarms; a checker on MPC\'s fitted model accepts or rejects each.',
    get log() { return { calls: st.calls, events: st.events }; },
    get shadow() { return st.shadow; },
    reset(ctx) { st = fresh(ctx); meter.reset(); ctrl.reset(ctx); if (advisor.reset) advisor.reset(ctx); },
    watch(lane) { meter.watch(lane); },
    decide(obs, ctx) {
      const t = obs.t_s;
      // in force now: what the envelope applied at the last minute (the lane's own `cur`)
      const cur = ctx.last ? { sp: ctx.last.setpoint_c, fan: ctx.last.fan_pct } : { sp: P.BASELINE_SETPOINT_C, fan: P.BASELINE_FAN_PCT };
      if (!st.shadow) st.shadow = new Shadow(cur);
      st.shadow.advance(obs, cur);
      const key = alarmKey(obs.alarms);
      let trigger = null;
      if (st.lastAsk === null || t - st.lastAsk >= ADVISE_EVERY_S) trigger = 'scheduled';
      else if (key !== st.alarms && t - st.lastAsk >= ADVISE_MIN_GAP_S) trigger = 'alarms changed';
      if (st.active) {
        if (key !== st.alarms) end(t, 'the alarms changed');
        else if (trigger) end(t, 'its window is over');
        else {
          const c = check({ obs, cur }, st.shadow.view(), st.active.s, (st.active.until - t) / 60);
          if (!c.ok) end(t, 'recheck: ' + c.fails.join('; '));
        }
      }
      if (!trigger) return output(obs, ctx);
      st.lastAsk = t; st.alarms = key;
      const view = { t_s: t, trigger, obs, mpc: planView(obs), last: st.last, accepted_so_far: st.accepted };
      return then(advisor.advise(view), reply => decideCall(obs, ctx, cur, trigger, reply));
    },
    // After the run: every accepted suggestion with what the checker projected and what the hall did.
    actuals(lane) {
      return st.calls.filter(c => c.verdict === 'accepted').map(c => {
        const a = meter.over(c.t, c.predicted.minutes, lane);
        return { t: c.t, minute: c.minute, direction: c.direction, suggestion: c.suggestion, minutes: c.predicted.minutes,
          predicted_peak_c: r2(c.predicted.peak_c), actual_peak_c: r2(a.peak_c), peak_error_c: r2(c.predicted.peak_c - a.peak_c),
          predicted_energy_kwh: r2(c.predicted.energy_kwh), actual_energy_kwh: r2(a.energy_kwh), energy_error_kwh: r2(c.predicted.energy_kwh - a.energy_kwh) };
      });
    },
  };
}

// The hall's true hottest inlet and energy at every minute, for the log only. Nothing reads it during the run.
export class Meter {
  constructor() { this.reset(); }
  reset() { this.at = new Map(); }
  watch(lane) { const s = lane.sim; if (s.t % 60 === 0 && !this.at.has(s.t)) this.at.set(s.t, { inlet: s.maxInlet, energy: s.energy.total }); }
  // Peak (the reading at t included, then every 5 s step) and energy over `minutes` from t, after the run.
  over(t, minutes, lane) {
    const t1 = t + minutes * 60, m = lane.maxSeries; // m[i]: the hottest inlet after the step that ends at (i + 1) * 5 s
    let peak = this.at.get(t).inlet;
    for (let i = t / P.DT_S; i < t1 / P.DT_S && i < m.length; i++) if (m[i] > peak) peak = m[i];
    const e1 = t1 >= lane.sim.t ? lane.sim.energy.total : this.at.get(t1).energy;
    return { peak_c: peak, energy_kwh: e1 - this.at.get(t).energy };
  }
}
