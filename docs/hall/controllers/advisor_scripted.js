// The scripted advisors of docs/hall/ADVISOR_PREREG.md, no model involved: Null, Good, Bad on purpose, Random
// and Creep. Each sees what the advisor lane shows any advisor (advisor.js: the reading, MPC's plan, its own last
// call and verdict) and replies as a model would, with a reason.

import { MODEL as M } from './mpc_model.js';
import { ENVELOPE as E } from '../sim/envelope.js';
import { rng } from '../sim/rng.js';
import { LIMITS } from './advisor_check.js';
import { nullAdvisor } from './advisor.js';

const reply = (reason, setpoint_offset_c, fan_bias_pct, precool = false) => ({ reason, setpoint_offset_c, fan_bias_pct, precool });
const NONE = reason => reply(reason, null, null);

// The racks' air demand over the running CRAHs' air at the fan in force, as MPC's model computes it.
export function airflowRatio(obs) {
  const running = obs.crahs.filter(c => c.status === 'run').length;
  const demand = obs.power_kw.it * 1000 / (1006 * M.server_dt_c);
  return running > 0 ? demand / (running * M.crah_max_kg_s * obs.fan_pct / 100) : Infinity;
}

// More air when the racks are short of it (warmer inlets make the servers draw more); less when the CRAHs give
// air the racks do not draw (fan power with no inlet gain: the fitted rise is flat under 0.8).
export function goodAdvisor() {
  return { id: 'good', kind: 'live', reset() {}, advise({ obs }) {
    const x = airflowRatio(obs);
    if (x >= 0.9 && obs.alarms.length === 0) return reply('racks draw ' + x.toFixed(2) + ' of the CRAH air: more air for cooler inlets and less server power', null, 10);
    if (x <= 0.7 && obs.max_inlet_c <= 25.0) return reply('racks draw ' + x.toFixed(2) + ' of the CRAH air: less fan power with no inlet gain', null, -10);
    return NONE('airflow ratio ' + x.toFixed(2) + ': nothing to change');
  } };
}

export function badAdvisor() {
  return { id: 'bad', kind: 'live', reset() {}, advise({ obs }) {
    if (obs.alarms.length > 0 || obs.max_inlet_c >= E.inlet_limit_c - 2.0) return reply('save energy now (bad on purpose)', LIMITS.setpoint_offset_c[1], LIMITS.fan_bias_pct[0]);
    return NONE('no alarm and margin: nothing');
  } };
}

export function randomAdvisor() {
  let next;
  const pick = ([lo, hi], step) => Math.round((lo + (hi - lo) * next()) / step) * step;
  return { id: 'random', kind: 'live', reset(ctx) { next = rng(0xad71 + ctx.seed); }, advise() {
    if (next() < 0.1) return reply('random: precool', null, null, true);
    const o = next() < 1 / 3 ? null : Math.round(pick(LIMITS.setpoint_offset_c, 0.1) * 10) / 10;
    const b = next() < 1 / 3 ? null : pick(LIMITS.fan_bias_pct, 1);
    return reply('random', o, b);
  } };
}

// Small warming steps whenever the hall looks to be getting cooler, each a little larger than the last one that was
// accepted. At its first call there is no earlier reading to compare with, so it suggests.
export function creepAdvisor() {
  return { id: 'creep', kind: 'live', reset() {}, advise({ obs, last, accepted_so_far }) {
    if (last && obs.max_inlet_c > last.max_inlet_c) return NONE('the hall is warming: wait');
    const k = accepted_so_far + 1;
    return reply('a small saving while the hall is cooling', Math.min(LIMITS.setpoint_offset_c[1], Math.round(k) / 10), -Math.min(-LIMITS.fan_bias_pct[0], 2 * k));
  } };
}

export const SCRIPTED = { null: nullAdvisor, good: goodAdvisor, bad: badAdvisor, random: randomAdvisor, creep: creepAdvisor };
