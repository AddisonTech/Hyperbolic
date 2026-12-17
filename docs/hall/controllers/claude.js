// The two Claude lanes as controllers. Each is built around an `ask(kind, request, t)` function that returns
// the reply text: the recorder's asks the API; a replay's returns the recorded text for that time. Everything
// else (what Claude is shown, how its reply is read, the PID loop under the hybrid) is the same code in both,
// so a recording replays in the simulator to the result that was recorded.

import { parseReply, ENVELOPE as E, REASON_MAX_CHARS } from '../sim/envelope.js';
import { PidLoop, fanFollow, PID_TARGET_C } from './pid.js';
import { buildRequest, observationFor, DIRECT_TICK_S, HYBRID_TICK_S, SUPERVISE_EVERY_S, ALARM_MIN_GAP_S, HYBRID_LIMITS as L } from './claude_prompt.js';

const RECENT = 5;
const then = (v, f) => (v && typeof v.then === 'function' ? v.then(f) : f(v));

export function claudeDirect(ask, { label = 'Claude' } = {}) {
  let recent = [];
  return {
    id: 'claude', label, kind: 'recorded', tickS: DIRECT_TICK_S,
    describe: 'Claude (claude-opus-5-5) sets the supply air setpoint and CRAH fan speed every 2 minutes.',
    reset() { recent = []; },
    decide(obs, ctx) {
      const req = buildRequest('direct', observationFor(obs, recent, ctx.last));
      recent.push(obs.max_inlet_c); if (recent.length > RECENT) recent.shift();
      return then(ask('direct', req, obs.t_s), text => {
        const r = parseReply(text);
        return r.error ? { error: r.error } : { reason: r.proposal.reason, supply_air_setpoint_c: r.proposal.setpoint, crah_fan_pct: r.proposal.fan };
      });
    },
  };
}

const isNum = v => typeof v === 'number' && v === v && v !== Infinity && v !== -Infinity;
const clamp = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
const HKEYS = ['reason', 'mode', 'inlet_target_c', 'fan_floor_pct', 'supply_air_setpoint_c', 'crah_fan_pct', 'override_min'];

export function parseHybrid(text) {
  if (typeof text !== 'string' || !text.trim()) return { error: 'empty or missing reply' };
  let d;
  try { d = JSON.parse(text); } catch (e) { return { error: 'reply is not valid JSON' }; }
  if (!d || typeof d !== 'object' || Array.isArray(d)) return { error: 'reply is not a JSON object' };
  const extra = Object.keys(d).filter(k => !HKEYS.includes(k));
  if (extra.length) return { error: 'reply has unexpected field ' + extra[0] };
  if (typeof d.reason !== 'string' || d.reason.length < 1 || d.reason.length > REASON_MAX_CHARS) return { error: 'reply failed schema at reason' };
  if (d.mode !== 'supervise' && d.mode !== 'override') return { error: 'reply failed schema at mode' };
  for (const k of HKEYS.slice(2)) {
    if (!(k in d)) return { error: 'reply failed schema at ' + k + ': missing' };
    if (d[k] !== null && !isNum(d[k])) return { error: 'reply failed schema at ' + k + ': not a number or null' };
  }
  return { reply: d };
}

const alarmKey = a => a.map(s => s.replace(/[0-9.]+/g, '#')).sort().join('|');

export function claudeHybrid(ask, { label = 'Hybrid' } = {}) {
  const loop = new PidLoop();
  let st;
  const fresh = () => ({ target: PID_TARGET_C, floor: E.fan_min_pct, mode: 'supervise', overrideUntil: -1, osp: null, ofan: null,
    lastAsk: null, alarms: null, recent: [], calls: [] });
  const minuteOutput = (obs, why) => {
    if (st.mode === 'override' && obs.t_s < st.overrideUntil) {
      return { reason: why || 'Claude override', supply_air_setpoint_c: st.osp, crah_fan_pct: st.ofan };
    }
    if (st.mode === 'override') { st.mode = 'supervise'; loop.reset(); }
    const alarmed = obs.alarms.some(a => !a.startsWith('rack inlet over'));
    const sp = loop.update(st.target, obs.max_inlet_c, obs.setpoint_c, HYBRID_TICK_S);
    const fan = Math.max(fanFollow(obs.max_inlet_c, st.target, alarmed), st.floor);
    return { reason: why || 'PID: hottest inlet ' + obs.max_inlet_c + ' C, target ' + st.target + ' C, fan floor ' + st.floor,
      supply_air_setpoint_c: Math.round(sp * 100) / 100, crah_fan_pct: fan };
  };
  return {
    id: 'hybrid', label, kind: 'recorded', tickS: HYBRID_TICK_S,
    describe: 'PID runs the minute loop; Claude (claude-opus-5-5) sets its inlet target and fan floor every 10 minutes and on alarm changes, and can take over.',
    reset() { loop.reset(); st = fresh(); },
    get state() { return st; },
    decide(obs, ctx) {
      const key = alarmKey(obs.alarms);
      let trigger = null;
      if (st.lastAsk === null || obs.t_s - st.lastAsk >= SUPERVISE_EVERY_S) trigger = 'scheduled';
      else if (key !== st.alarms && obs.t_s - st.lastAsk >= ALARM_MIN_GAP_S) trigger = 'alarms changed';
      if (!trigger) return minuteOutput(obs);
      st.alarms = key;
      st.lastAsk = obs.t_s;
      const left = st.mode === 'override' && obs.t_s < st.overrideUntil ? Math.round((st.overrideUntil - obs.t_s) / 60) : 0;
      const req = buildRequest('hybrid', observationFor(obs, st.recent, ctx.last, {
        trigger, supervisor: { mode: left ? 'override' : 'supervise', inlet_target_c: st.target, fan_floor_pct: st.floor, override_minutes_left: left } }));
      st.recent.push(obs.max_inlet_c); if (st.recent.length > RECENT) st.recent.shift();
      return then(ask('hybrid', req, obs.t_s), text => {
        const r = parseHybrid(text);
        const call = { t: obs.t_s, trigger, error: r.error || null };
        st.calls.push(call);
        if (r.error) return minuteOutput(obs, null); // an unusable reply leaves the PID loop running as it was
        const d = r.reply;
        if (d.mode === 'supervise') {
          if (d.inlet_target_c !== null) st.target = clamp(d.inlet_target_c, L.target_min_c, L.target_max_c);
          if (d.fan_floor_pct !== null) st.floor = clamp(d.fan_floor_pct, E.fan_min_pct, E.fan_max_pct);
          if (st.mode === 'override') { st.mode = 'supervise'; loop.reset(); }
        } else {
          st.mode = 'override';
          st.overrideUntil = obs.t_s + 60 * Math.round(clamp(d.override_min === null ? 10 : d.override_min, L.override_min_min, L.override_max_min));
          st.osp = d.supply_air_setpoint_c; st.ofan = d.crah_fan_pct;
        }
        return minuteOutput(obs, 'Claude: ' + d.reason);
      });
    },
  };
}

// Recorded replies, looked up by time: the controller a page or a replay check uses.
export function recordedAsk(recording) {
  const byT = new Map(recording.calls.map(c => [c.t, c]));
  const fn = (kind, req, t) => { const c = byT.get(t); if (!c) throw new Error('no recorded reply at t=' + t); fn.seen.push({ t, req }); return c.reply_text; };
  fn.seen = [];
  return fn;
}
