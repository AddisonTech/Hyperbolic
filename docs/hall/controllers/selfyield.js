// Self yield: the Claude lane with the choice, at each of its decisions, to hand the hall to MPC for the rest of
// the run. As in claude.js, `ask` returns the reply text (the API's when recording, the recorded one in a
// replay) and everything else is the same code, so a recording replays to the result that was recorded.

import { parseReply } from '../sim/envelope.js';
import { observationFor, DIRECT_TICK_S } from './claude_prompt.js';
import { selfYieldRequest } from './selfyield_prompt.js';
import { mpc } from './mpc.js';

const RECENT = 5;

// { yield: reason } | { set: proposal } | { error }
export function parseSelfYield(text) {
  if (typeof text !== 'string' || !text.trim()) return { error: 'empty or missing reply' };
  let d;
  try { d = JSON.parse(text); } catch (e) { return { error: 'reply is not valid JSON' }; }
  if (!d || typeof d !== 'object' || Array.isArray(d)) return { error: 'reply is not a JSON object' };
  const { action, ...rest } = d;
  if (action !== 'set' && action !== 'yield') return { error: 'reply failed schema at action' };
  const r = parseReply(JSON.stringify(rest)); // the Claude lane's own checks on the reason and the two numbers
  if (r.error) return { error: r.error };
  return action === 'yield' ? { yield: r.proposal.reason } : { set: r.proposal };
}

export function selfYield(ask, { label = 'Self yield' } = {}) {
  const ctrl = mpc();
  let recent = [], handoff = null;
  const read = (text, obs, ctx) => {
    const r = parseSelfYield(text);
    if (r.error) return { error: r.error };
    if (r.set) return { reason: r.set.reason, supply_air_setpoint_c: r.set.setpoint, crah_fan_pct: r.set.fan };
    handoff = { step: obs.t_s / 60, t_s: obs.t_s, minute: obs.t_s / 60, hottest_inlet_c: obs.max_inlet_c, reason: r.yield };
    return ctrl.decide(obs, ctx);
  };
  return {
    id: 'selfyield', label, kind: 'recorded',
    describe: 'Claude (claude-opus-5-5) sets the supply air setpoint and CRAH fan speed every 2 minutes, and may yield the hall to MPC for the rest of the run.',
    get tickS() { return handoff ? ctrl.tickS : DIRECT_TICK_S; },
    get handoff() { return handoff; },
    reset(ctx) { recent = []; handoff = null; ctrl.reset(ctx); },
    decide(obs, ctx) {
      if (handoff) return ctrl.decide(obs, ctx);
      const req = selfYieldRequest(observationFor(obs, recent, ctx.last));
      recent.push(obs.max_inlet_c); if (recent.length > RECENT) recent.shift();
      const text = ask('selfyield', req, obs.t_s);
      return text && typeof text.then === 'function' ? text.then(x => read(x, obs, ctx)) : read(text, obs, ctx);
    },
  };
}
