// One lane: a hall, a controller, the envelope and the monitor, on the scenario's clock. The page and the
// Node tools drive lanes through this same file. A controller is
//   { id, label, kind: 'live' | 'recorded', tickS, reset(ctx), decide(obs, ctx) }
// where decide returns { reason, supply_air_setpoint_c, crah_fan_pct } (each number may be null to keep the
// value in force), or { error } for a reply that could not be used, or a Promise of either.

import * as P from './params.js';
import { HallSim } from './sim.js';
import { applyEnvelope, checkProposal } from './envelope.js';
import { Monitor } from './monitor.js';

export const SAMPLE_S = 15; // chart and history resolution

export class Lane {
  constructor({ scenario, seed = 0, controller }) {
    this.scenario = scenario;
    this.seed = seed;
    this.controller = controller;
    this.sim = new HallSim(scenario, { seed });
    this.monitor = new Monitor();
    this.ctx = { scenario, seed, tickS: controller.tickS };
    if (controller.reset) controller.reset(this.ctx);
    this.cur = { sp: P.BASELINE_SETPOINT_C, fan: P.BASELINE_FAN_PCT };
    this.decisions = [];
    this.hist = { t: [], max: [], mean: [], it: [], cap: [], total: [], sp: [], fan: [], supply: [], warn: [] };
    this.maxSeries = []; // hottest inlet after every 5 s step, for the score
    this.faultLog = []; // [t, fault ids] whenever the active set changes
    this.lastFaults = '';
    this.decidedAt = null;
    this.record(); // t = 0
  }

  get done() { return this.sim.done; }
  get t() { return this.sim.t; }

  due() { return !this.sim.done && this.sim.t % this.controller.tickS === 0 && this.decidedAt !== this.sim.t; }

  apply(obs, out) {
    let proposal = null, why = 'no reply';
    if (out && out.error) why = out.error;
    else if (out) { const c = checkProposal(out); if (c.error) why = c.error; else proposal = c.proposal; }
    const tick = this.decisions.length ? obs.t_s - this.decisions[this.decisions.length - 1].t : this.controller.tickS;
    const d = applyEnvelope(proposal, this.cur, obs, tick, why);
    d.t = obs.t_s;
    this.decisions.push(d);
    this.cur = { sp: d.setpoint_c, fan: d.fan_pct };
    this.ctx.last = d; // what the controller asked for last tick and what the envelope applied
    this.sim.setActuators(d.setpoint_c, d.fan_pct);
    this.decidedAt = obs.t_s;
    return d;
  }

  decideSync() {
    const obs = this.sim.observe();
    const out = this.controller.decide(obs, this.ctx);
    if (out && typeof out.then === 'function') throw new Error(this.controller.id + ' decides asynchronously; use run()');
    return this.apply(obs, out);
  }

  async decideAsync() {
    const obs = this.sim.observe();
    return this.apply(obs, await this.controller.decide(obs, this.ctx));
  }

  stepOnce() {
    this.sim.step();
    this.monitor.update(this.sim);
    this.maxSeries.push(this.sim.maxInlet);
    const ids = this.sim.active.map(f => f.id).join(',');
    if (ids !== this.lastFaults) { this.faultLog.push([this.sim.t - P.DT_S, ids]); this.lastFaults = ids; }
    if (this.sim.t % SAMPLE_S === 0) this.record();
  }

  record() {
    const s = this.sim, h = this.hist;
    let sum = 0; for (const v of s.inlet) sum += v;
    h.t.push(s.t); h.max.push(s.maxInlet ?? Math.max(...s.inlet)); h.mean.push(sum / s.inlet.length);
    h.it.push(s.power.it); h.cap.push(Math.min(s.capW, s.qmaxCoils ?? s.capW) / 1000); h.total.push(s.power.total);
    h.sp.push(this.cur.sp); h.fan.push(this.cur.fan);
    const run = s.crah.filter(c => c.status === 'run');
    h.supply.push(run.length ? run.reduce((a, c) => a + c.supply, 0) / run.length : null);
    h.warn.push(this.monitor.warning ? 1 : 0);
  }

  // Synchronous driver (live and recorded controllers): advance to sim time tEnd or the end.
  advanceTo(tEnd) {
    while (!this.sim.done && this.sim.t < tEnd) {
      if (this.due()) this.decideSync();
      this.stepOnce();
    }
  }

  runSync() { this.advanceTo(Infinity); return this; }

  async run() {
    while (!this.sim.done) {
      if (this.due()) await this.decideAsync();
      this.stepOnce();
    }
    return this;
  }
}
