// What the page keeps about a lane beyond the lane itself, read-only: every simulator step (for the export),
// what the controller was handed at each decision and, for the hybrid, its supervisor state either side of it
// (for the decision inspector), and the display recovery estimate. Nothing here feeds back into the lane: the
// controller gets the same observation and its reply goes to the envelope unchanged.

import { RecoveryEstimator, estimatorInput } from './recovery.js';

const snap = st => ({ target: st.target, floor: st.floor, mode: st.mode, overrideUntil: st.overrideUntil, osp: st.osp, ofan: st.ofan, calls: st.calls.length });

export function attachTrace(lane) {
  const steps = { t: [], max: [], mean: [], it: [], cap: [], coil: [], chw: [], sp: [], fan: [], supply: [] };
  const tr = { steps, decides: [], est: new RecoveryEstimator() };
  lane.trace = tr;

  const ctrl = lane.controller, decide = ctrl.decide;
  ctrl.decide = function (obs, ctx) {
    const st = ctrl.state;
    const entry = { t: obs.t_s, obs, before: st ? snap(st) : null, after: null, call: null };
    tr.decides.push(entry);
    const done = out => {
      const s2 = ctrl.state;
      if (s2) { entry.after = snap(s2); if (s2.calls.length > entry.before.calls) entry.call = s2.calls[s2.calls.length - 1]; }
      return out;
    };
    const out = decide.call(ctrl, obs, ctx);
    return out && typeof out.then === 'function' ? out.then(done) : done(out);
  };

  // the guard's two projections, once a minute while Claude has the hall
  if (ctrl.rule) {
    const watch = ctrl.watch;
    tr.checks = [];
    ctrl.watch = function (l) { const was = ctrl.rule.last; watch.call(ctrl, l); if (ctrl.rule.last !== was) tr.checks.push(ctrl.rule.last); };
  }

  const stepOnce = lane.stepOnce;
  lane.stepOnce = function () {
    stepOnce.call(lane);
    const s = lane.sim;
    let sum = 0; for (const v of s.inlet) sum += v;
    let n = 0, sup = 0;
    for (const c of s.crah) if (c.status === 'run') { n++; sup += c.supply + c.drift; }
    steps.t.push(s.t); steps.max.push(s.maxInlet); steps.mean.push(sum / s.inlet.length);
    steps.it.push(s.power.it); steps.cap.push(Math.min(s.capW, s.qmaxCoils ?? s.capW) / 1000);
    steps.coil.push(s.qCoils / 1000); steps.chw.push(s.chw);
    steps.sp.push(lane.cur.sp); steps.fan.push(lane.cur.fan); steps.supply.push(n ? sup / n : null);
    tr.est.update(estimatorInput(lane));
  };
  return tr;
}
