// The safety envelope every controller's request passes through, the JS port of hyperbolic/hall_envelope.py.
//
// The supply air setpoint, in this order (as the Python envelope): the reply's schema (an invalid or missing
// reply gets the baseline, 18.0 C and fans at 100 percent, which then passes the same limits); SustainDC's
// range, 15.0 to 21.6 C; at most 4.0 C of change an hour (scaled to the controller's tick); the rack inlet
// limit, 27.0 C: a setpoint whose inlet would pass it (setpoint plus the 5.3 C approach) is lowered, and when
// a rack inlet is already over the limit or the supply air puts one there, the setpoint goes to the minimum,
// past the rate limit, since that is the safe direction.
// Added for the CRAH fan speed, the second lever here: range 40 to 100 percent, at most 20 points a minute,
// and 100 percent whenever a rack inlet is over the limit.
// Every clamp and fallback is returned with its rule and reason.

import * as P from './params.js';

export const ENVELOPE = Object.freeze({
  setpoint_min_c: P.SETPOINT_MIN_C, setpoint_max_c: P.SETPOINT_MAX_C, max_change_c_per_hour: P.MAX_CHANGE_C_PER_HOUR,
  inlet_limit_c: P.INLET_LIMIT_C, max_approach_c: P.MAX_APPROACH_C, baseline_setpoint_c: P.BASELINE_SETPOINT_C,
  fan_min_pct: P.FAN_MIN_PCT, fan_max_pct: P.FAN_MAX_PCT, fan_max_change_pct_per_min: P.FAN_MAX_CHANGE_PCT_PER_MIN,
  baseline_fan_pct: P.BASELINE_FAN_PCT,
});
export const REASON_MAX_CHARS = 300;
const KEYS = ['reason', 'supply_air_setpoint_c', 'crah_fan_pct'];

const r4 = v => Math.round(v * 1e4) / 1e4;
const isNum = v => typeof v === 'number' && v === v && v !== Infinity && v !== -Infinity;

// A model's reply text: one JSON object with exactly a reason and two numbers (or null to keep the value).
export function parseReply(text) {
  if (typeof text !== 'string' || !text.trim()) return { error: 'empty or missing reply' };
  let d;
  try { d = JSON.parse(text); } catch (e) { return { error: 'reply is not valid JSON' }; }
  return checkProposal(d);
}

export function checkProposal(d) {
  if (!d || typeof d !== 'object' || Array.isArray(d)) return { error: 'reply is not a JSON object' };
  const extra = Object.keys(d).filter(k => !KEYS.includes(k));
  if (extra.length) return { error: 'reply has unexpected field ' + extra[0] };
  if (typeof d.reason !== 'string' || d.reason.length < 1 || d.reason.length > REASON_MAX_CHARS) return { error: 'reply failed schema at reason' };
  for (const k of KEYS.slice(1)) {
    if (!(k in d)) return { error: 'reply failed schema at ' + k + ': missing' };
    if (d[k] !== null && !isNum(d[k])) return { error: 'reply failed schema at ' + k + ': not a number or null' };
  }
  return { proposal: { reason: d.reason, setpoint: d.supply_air_setpoint_c, fan: d.crah_fan_pct } };
}

// proposal: { reason, setpoint (C or null), fan (percent or null) } or null with why; current: { sp, fan }
// in force; obs: the observation the request was made from; tickS: seconds since the last decision.
export function applyEnvelope(proposal, current, obs, tickS, why = 'no reply') {
  const c = ENVELOPE, clamps = [];
  let fallback = null, reason, askedSp, askedFan;
  if (!proposal) {
    fallback = why;
    reason = 'fallback: ' + why;
    askedSp = null; askedFan = null;
    proposal = { setpoint: c.baseline_setpoint_c, fan: c.baseline_fan_pct };
  } else {
    reason = proposal.reason;
    askedSp = proposal.setpoint; askedFan = proposal.fan;
  }
  let sp = proposal.setpoint === null || proposal.setpoint === undefined ? current.sp : proposal.setpoint;
  let fan = proposal.fan === null || proposal.fan === undefined ? current.fan : proposal.fan;
  if (!isNum(sp)) sp = c.baseline_setpoint_c;
  if (!isNum(fan)) fan = c.baseline_fan_pct;
  const lo = c.setpoint_min_c, hi = c.setpoint_max_c;
  if (sp < lo || sp > hi) { const v = Math.min(hi, Math.max(lo, sp)); clamps.push(clamp('range', 'setpoint', sp, v, 'outside ' + lo + ' to ' + hi + ' C')); sp = v; }
  const step = c.max_change_c_per_hour * tickS / 3600;
  if (Math.abs(sp - current.sp) > step + 1e-9) {
    let v = current.sp + (sp > current.sp ? step : -step);
    v = Math.min(hi, Math.max(lo, v));
    clamps.push(clamp('rate', 'setpoint', sp, v, 'more than ' + r4(step) + ' C from the current ' + r4(current.sp) + ' C'));
    sp = v;
  }
  const top = c.inlet_limit_c - c.max_approach_c;
  if (sp > top + 1e-9) { clamps.push(clamp('inlet_limit', 'setpoint', sp, top, 'a rack inlet would pass ' + c.inlet_limit_c + ' C')); sp = top; }
  const over = obs.max_inlet_c > c.inlet_limit_c + 1e-9 ||
    (obs.supply_air_c !== null && obs.supply_air_c + c.max_approach_c > c.inlet_limit_c + 1e-9);
  if (over && sp > lo + 1e-9) {
    clamps.push(clamp('inlet_limit', 'setpoint', sp, lo, 'a rack inlet is over ' + c.inlet_limit_c + ' C: cooling at the minimum setpoint'));
    sp = lo;
  }
  const flo = c.fan_min_pct, fhi = c.fan_max_pct;
  if (fan < flo || fan > fhi) { const v = Math.min(fhi, Math.max(flo, fan)); clamps.push(clamp('range', 'fan', fan, v, 'outside ' + flo + ' to ' + fhi + ' percent')); fan = v; }
  const fstep = c.fan_max_change_pct_per_min * tickS / 60;
  if (Math.abs(fan - current.fan) > fstep + 1e-9) {
    const v = current.fan + (fan > current.fan ? fstep : -fstep);
    clamps.push(clamp('rate', 'fan', fan, v, 'more than ' + fstep + ' points from the current ' + r4(current.fan) + ' percent'));
    fan = v;
  }
  if (over && fan < fhi - 1e-9) { clamps.push(clamp('inlet_limit', 'fan', fan, fhi, 'a rack inlet is over ' + c.inlet_limit_c + ' C: fans to full')); fan = fhi; }
  const status = fallback ? 'fallback' : clamps.length ? 'clamped' : 'ok';
  return { reason, asked_setpoint_c: askedSp, asked_fan_pct: askedFan, setpoint_c: r4(sp), fan_pct: r4(fan), status, clamps, fallback };
}

function clamp(rule, field, asked, set, why) { return { rule, field, asked: r4(asked), set: r4(set), why }; }
