// The guard: a supervisor over a Claude lane that hands the hall to MPC, one way, when Claude is projected to
// lose it and MPC is projected to hold it. The rule, what it may read and how its thresholds were picked are in
// docs/hall/GUARD_PREREG.md.
//
// Once a minute, before any decision due then, it takes two projections from the state at that step:
//   1. the lane monitor's projected time to the limit (sim/monitor.js, unchanged);
//   2. MPC run forward through the same envelope in a held copy of the hall (sim/hold.js), and the hottest inlet
//      it reaches.
// It never sees Claude's replies: the Claude controller is asked for one only when a decision is due and the
// guard has not taken over. It never sees the fault schedule: the copy does not carry it.

import * as P from '../sim/params.js';
import { applyEnvelope, checkProposal } from '../sim/envelope.js';
import { copyHall } from '../sim/hold.js';
import { mpc } from './mpc.js';

export const GUARD_STEP_S = 60;

// window_min: hand over when the limit is projected this close or closer; steps: for this many guard steps in a
// row; margin_c: MPC's projected peak must be this far under the limit; horizon_min: how far MPC is run forward.
export const STARTING_THRESHOLDS = Object.freeze({ window_min: 10, steps: 1, margin_c: 0, horizon_min: 15 });
// Picked on the eight tuning scenarios by the registered grid and order (tools/guard_tune.mjs), then fixed.
export const THRESHOLDS = Object.freeze({ window_min: 10, steps: 1, margin_c: 0, horizon_min: 10 });

// MPC from this lane's exact state. Returns the hottest inlet up to each minute of the horizon, the starting
// state included (index 0).
export function mpcRollout(lane, horizonMin) {
  const hall = copyHall(lane.sim), ctrl = mpc(), n = lane.decisions.length;
  let cur = { ...lane.cur }, peak = lane.sim.maxInlet;
  let tick = n ? lane.sim.t - lane.decisions[n - 1].t : lane.controller.tickS;
  const peaks = [peak];
  for (let m = 0; m < horizonMin; m++) {
    const obs = hall.observe();
    const d = applyEnvelope(checkProposal(ctrl.decide(obs)).proposal, cur, obs, tick);
    cur = { sp: d.setpoint_c, fan: d.fan_pct };
    hall.setActuators(cur.sp, cur.fan);
    for (let s = 0; s < ctrl.tickS; s += P.DT_S) { hall.step(); if (hall.maxInlet > peak) peak = hall.maxInlet; }
    tick = ctrl.tickS;
    peaks.push(peak);
  }
  return peaks;
}

const r = (v, k) => { const m = k === 1 ? 10 : 100; return Math.round(v * m) / m; };

// The rule, on its own, so it can drive a handoff (guarded, below) or only watch another lane.
export class GuardRule {
  constructor(thresholds = THRESHOLDS) { this.th = thresholds; this.reset(); }

  reset() { this.streak = 0; this.checkedAt = null; this.last = null; this.fired = null; }

  // Looks at the lane at this step. Returns the handoff record the first time the rule fires, else null.
  check(lane) {
    const t = lane.sim.t, th = this.th;
    if (this.fired || t % GUARD_STEP_S !== 0 || this.checkedAt === t) return null;
    this.checkedAt = t;
    const ttl = lane.monitor.ttl, w = lane.monitor.warning;
    this.streak = ttl <= th.window_min * 60 ? this.streak + 1 : 0;
    const peak = mpcRollout(lane, th.horizon_min)[th.horizon_min];
    const near = this.streak >= th.steps, holds = peak <= P.INLET_LIMIT_C - th.margin_c;
    this.last = { t_s: t, time_to_limit_s: ttl === Infinity ? null : ttl, mpc_peak_c: r(peak, 2), near, holds };
    if (!near || !holds) return null;
    const by = w ? w.by : null, ttlMin = r(ttl / 60, 1), T = r(lane.sim.maxInlet, 1);
    this.fired = {
      step: t / GUARD_STEP_S, t_s: t, minute: t / 60,
      hottest_inlet_c: r(lane.sim.maxInlet, 2), time_to_limit_min: r(ttl / 60, 2), projected_by: by,
      mpc_peak_c: r(peak, 2), horizon_min: th.horizon_min,
      reason: 'Handed to MPC at minute ' + t / 60 + ': the hottest inlet, ' + T.toFixed(1) + ' C, was projected to reach ' + P.INLET_LIMIT_C.toFixed(1) +
        ' C in ' + ttlMin.toFixed(1) + ' min' + (by ? ' (' + by + ')' : '') + ', and MPC from the same state was projected to peak at ' +
        r(peak, 1).toFixed(1) + ' C over the next ' + th.horizon_min + ' min.',
    };
    return this.fired;
  }
}

// A controller that runs `inner` (a recorded Claude lane) until the rule fires, then MPC live. It needs a lane
// that calls watch (sim/hall_lane.js).
export function guarded(inner, { thresholds = THRESHOLDS, rule = new GuardRule(thresholds), label = 'Guard' } = {}) {
  const ctrl = mpc();
  let handoff = null;
  return {
    id: 'guard', label, kind: 'guard', inner, rule,
    describe: 'Claude\'s recorded decisions until a guard projects that Claude will cross the limit and MPC will not; then MPC, live, for the rest of the run.',
    get tickS() { return handoff ? ctrl.tickS : inner.tickS; },
    get handoff() { return handoff; },
    reset(ctx) { handoff = null; rule.reset(); if (inner.reset) inner.reset(ctx); ctrl.reset(ctx); },
    watch(lane) { if (!handoff) handoff = rule.check(lane); },
    decide(obs, ctx) { return handoff ? ctrl.decide(obs, ctx) : inner.decide(obs, ctx); },
  };
}
