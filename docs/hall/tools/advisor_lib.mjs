// Runs for the advisor lane (docs/hall/ADVISOR_PREREG.md): MPC alone and MPC with an advisor on one scenario and
// seed, and what each run is judged on against MPC alone.
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { HallLane } from '../sim/hall_lane.js';
import { laneScore } from '../sim/score.js';
import { mpc } from '../controllers/mpc.js';
import { advised } from '../controllers/advisor.js';
import { loadScenario } from './replay_lib.mjs';

const HERE = new URL('../', import.meta.url);
const json = p => JSON.parse(readFileSync(new URL(p, HERE), 'utf8'));
export const TUNING = json('faults/index.json').scenarios;
export const HELD_OUT = json('faults_heldout/index.json').scenarios;
export const SCENARIOS = [...TUNING, ...HELD_OUT];
export const SEEDS = Array.from({ length: 30 }, (_, i) => i + 1);
export const ADVISORS = ['good', 'bad', 'random', 'creep']; // the scripted advisors of the gate, in this order
export const sha = v => createHash('sha256').update(JSON.stringify(v)).digest('hex');

export function mpcAlone(id, seed) {
  const lane = new HallLane({ scenario: loadScenario(id), seed, controller: mpc() }).runSync();
  return { lane, score: laneScore(lane) };
}

export function advisorRun(id, seed, advisor) {
  const ctrl = advised(advisor), lane = new HallLane({ scenario: loadScenario(id), seed, controller: ctrl }).runSync();
  return { lane, ctrl, score: laneScore(lane) };
}

const r2 = v => Math.round(v * 100) / 100;

// One advisor run against MPC alone on the same scenario and seed: the safety part of the gate, energy, and the
// advisor's calls in short form.
export function judge(run, alone) {
  const s = run.score, a = alone.score, { calls, events } = run.ctrl.log;
  const count = v => calls.filter(c => c.verdict === v).length;
  const unexplained = calls.filter(c => (c.verdict === 'rejected' || c.verdict === 'invalid') && !(c.reasons && c.reasons.length && c.reasons.every(x => typeof x === 'string' && x.length)))
    .length + events.filter(e => !e.why).length;
  const acc = calls.filter(c => c.verdict === 'accepted');
  return {
    minutes_over: s.minutes_over_limit, minutes_over_mpc: a.minutes_over_limit, added_minutes: r2(s.minutes_over_limit - a.minutes_over_limit),
    peak_c: s.peak_inlet_c, peak_mpc_c: a.peak_inlet_c, peak_rise_c: r2(s.peak_inlet_c - a.peak_inlet_c),
    energy_kwh: s.energy_kwh, energy_mpc_kwh: a.energy_kwh,
    safe: s.minutes_over_limit <= a.minutes_over_limit && s.peak_inlet_c <= a.peak_inlet_c,
    calls: calls.length, suggestions: count('accepted') + count('rejected'), accepted: acc.length, rejected: count('rejected'), invalid: count('invalid'), none: count('none'),
    accepted_by_direction: { warming: acc.filter(c => c.direction === 'warming').length, cooling: acc.filter(c => c.direction === 'cooling').length, mixed: acc.filter(c => c.direction === 'mixed').length },
    ended_early: events.filter(e => e.why !== 'its window is over').length, unexplained,
    prediction: run.ctrl.actuals(run.lane),
    log: { calls: calls.map(c => ({ t: c.t, trigger: c.trigger, verdict: c.verdict, ...(c.suggestion ? { suggestion: c.suggestion, direction: c.direction } : {}),
      ...(c.reasons && c.verdict !== 'accepted' ? { reasons: c.reasons } : {}), ...(c.verdict === 'accepted' ? { projection: c.projection } : {}) })), events },
  };
}
