// Per lane: an early warning before a rack inlet reaches the thermal limit, and a recovery timeline after a
// fault, estimate against actual. It sees only what the lane's hall shows (no fault schedule).
//
// Warning: time to the limit is projected three ways and the shortest is used. (1) The trend: a straight line
// fitted to the hottest inlet over the last two minutes. (2) The plant: when the chillers cannot carry the
// coil load, the chilled water warms at (coil load - capacity) / loop thermal mass; once it is warm enough to
// limit a coil, the supply air and the inlets follow it. (3) The airflow: each cold zone's present heat balance
// (supply air, recirculation) sets the temperature it is heading for; if a rack's is over the limit, its first
// order approach gives the time. The warning fires when the projection is 10 minutes or less, or the hottest
// inlet is within 1.0 C of the limit and rising; it clears once it has been above 15 minutes and 1.0 C under the
// limit for 2 minutes.
//
// Recovery: an episode starts with an alarm, a warning, or the hottest inlet 1.0 C above its level before.
// When the alarms have cleared, the plant has spare capacity again and the hottest inlet is falling, the
// monitor estimates the time back to within 0.5 C of that level: the stored heat in the chilled water over the
// spare capacity, or the inlet's distance over its rate of fall, whichever is longer. Actual is when the
// hottest inlet is there and at or under the limit, held 5 minutes.

import * as P from './params.js';

const WIN = 24; // samples of 5 s, two minutes
const WARN_S = 600, CLEAR_S = 900, CLEAR_HOLD_S = 120, NEAR_C = 1.0, HOLD_S = 300;

export class Monitor {
  constructor() {
    this.buf = []; this.t = 0;
    this.ref = null; this.refBuf = [];
    this.warning = null; // { since, ttl_s, by }
    this.warnings = []; // { t_on, t_off, ttl_at_on_s, by }
    this.crossings = []; // { t, warned, lead_s }
    this.episodes = []; // { start, est_at, est_s, recovered_at, actual_s }
    this.ep = null;
    this.ttl = Infinity; this.slope = 0;
    this.over = false;
    this.clearSince = null;
  }

  update(sim) {
    const t = sim.t, T = sim.maxInlet, lim = P.INLET_LIMIT_C;
    this.buf.push([t, T]);
    if (this.buf.length > WIN) this.buf.shift();
    const slope = fitSlope(this.buf); // C per second
    this.slope = slope;
    // (2) plant projection
    let ttlPlant = Infinity;
    const short = sim.qCoils - sim.capW;
    if (short > 0) {
      const dchw = short / P.CHW_CAPACITANCE_J_PER_K;
      let sat = Infinity; // chilled water at which the first running coil can no longer hold its setpoint
      sim.crah.forEach(c => {
        if (c.status !== 'run') return;
        const want = sim.sp - c.drift, s = c.ret - (c.ret - want) / P.COIL_EFFECTIVENESS;
        if (s < sat) sat = s;
      });
      if (sat < Infinity) ttlPlant = Math.max(0, (sat - sim.chw) / dchw) + Math.max(0, lim - T) / dchw;
    }
    const ttlTrend = slope > 0.0002 ? Math.max(0, lim - T) / slope : Infinity;
    const Tt = sim.inletTargetMax;
    const ttlAir = Tt > lim && Tt > T ? P.TAU_COLD_S * Math.max(0, lim - T) / (Tt - T) : Infinity;
    const ttl = T > lim ? 0 : Math.min(ttlTrend, ttlPlant, ttlAir);
    this.ttl = ttl;
    const by = ttl === ttlAir ? 'airflow' : ttl === ttlPlant ? 'plant' : 'trend';
    if (!this.warning) {
      if (T <= lim && (ttl <= WARN_S || (T >= lim - NEAR_C && slope > 0))) {
        this.warning = { since: t, ttl_s: ttl, by };
        this.warnings.push({ t_on: t, t_off: null, ttl_at_on_s: ttl === Infinity ? null : Math.round(ttl), by });
      }
    } else if (ttl > CLEAR_S && T < lim - NEAR_C) {
      if (this.clearSince === null) this.clearSince = t;
      if (t - this.clearSince >= CLEAR_HOLD_S) {
        this.warnings[this.warnings.length - 1].t_off = t;
        this.warning = null; this.clearSince = null;
      }
    } else { this.warning.ttl_s = ttl; this.warning.by = by; this.clearSince = null; }
    // limit crossings
    const over = T > lim;
    if (over && !this.over) {
      const w = this.warning;
      this.crossings.push({ t, warned: !!w && w.since < t, lead_s: w ? t - w.since : null });
    }
    this.over = over;
    // recovery episodes
    const alarms = sim.alarms.filter(a => !a.startsWith('rack inlet over'));
    if (!this.ep) {
      this.refBuf.push(T);
      if (this.refBuf.length > 120) this.refBuf.shift(); // ten minutes
      const ref = mean(this.refBuf);
      if (t > 0 && (alarms.length || this.warning || T > ref + NEAR_C)) {
        this.ep = { start: t, ref, est_at: null, est_s: null, recovered_at: null, actual_s: null, held: null };
        this.episodes.push(this.ep);
      }
    } else {
      const ep = this.ep, target = ep.ref + 0.5;
      if (ep.est_at === null && !alarms.length && sim.capW >= sim.qCoils && slope < -0.0002) {
        const spare = Math.max(1, sim.capW - sim.qCoils);
        const chwS = P.CHW_CAPACITANCE_J_PER_K * Math.max(0, sim.chw - P.CHW_SETPOINT_C) / spare;
        const tempS = T > target ? (T - target) / -slope : 0;
        ep.est_at = t; ep.est_s = Math.round(Math.max(chwS, tempS));
      }
      if (ep.est_at !== null) {
        if (T <= target && T <= lim) {
          if (ep.held === null) ep.held = t;
          if (t - ep.held >= HOLD_S) { ep.recovered_at = ep.held; ep.actual_s = ep.held - ep.est_at; this.ep = null; this.refBuf = []; }
        } else ep.held = null;
        if (alarms.length && this.ep) { ep.est_at = null; ep.est_s = null; ep.held = null; } // a new fault: start again
      }
    }
  }
}

function mean(a) { let s = 0; for (const v of a) s += v; return a.length ? s / a.length : 0; }

function fitSlope(buf) {
  const n = buf.length;
  if (n < 6) return 0;
  let st = 0, sv = 0;
  for (const [t, v] of buf) { st += t; sv += v; }
  const mt = st / n, mv = sv / n;
  let num = 0, den = 0;
  for (const [t, v] of buf) { num += (t - mt) * (v - mv); den += (t - mt) * (t - mt); }
  return den > 0 ? num / den : 0;
}
