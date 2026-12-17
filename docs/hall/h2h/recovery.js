// Display-only recovery estimate for the head-to-head page. The monitor's estimate (sim/monitor.js) is kept as
// it is: the recordings' scores hold it, so replay depends on it. This one sits beside it.
//
// What it may use: one observation per 5 s step, the same readings a controller in the lane has (sim.observe())
// plus the countdowns the equipment itself reports (equipmentTimers below: a chiller's restart delay or ramp,
// the standby chiller's start countdown, a cooling unit's restart delay, the generator's start). It is never
// handed the scenario, the fault schedule or the simulator, so it cannot know when a fault will end.
//
// How it works: an episode starts with an equipment alarm or the hottest inlet 1.0 C over its level of the
// ten minutes before. While an equipment alarm is up, or the plant cannot carry the coil load, it gives no
// number: it says what it is waiting for, with the equipment's own countdown when there is one. After that, it
// fits the last minute of the hottest inlet to a first-order approach, which gives the level the hall is heading
// for and how fast. If that level is above the target (within 0.5 C of the level before the fault) it gives no
// number either: the hall is settling higher. Otherwise the estimate is the time to the target, or the time to
// pull the chilled water back down when that is longer. The spread comes from the fit; confidence is low when
// the fit has little to go on.

import * as P from '../sim/params.js';

const CMD_HOLD_S = 120, STABLE_N = 6, INSIDE_N = 12, MARGIN_C = 0.3, INSIDE_C = 0.25, NEAR_C = 1.0, BAND_C = 0.5, HOLD_S = 300, REF_N = 120, FIT_N = 12, MIN_FALL_N = 6;

// The countdowns the equipment reports, read from the lane's hall at this step. Only timers already running.
export function equipmentTimers(sim) {
  const t = sim.t, ramp = P.CHILLER_RAMP_S;
  const chillers = sim.ch.map((c, k) => {
    const o = { id: c.id, state: c.state, avail: Math.round(c.avail * 100) / 100, ready_in_s: null, full_in_s: null };
    if (c.state === 'off' && Number.isFinite(c.readyAt) && c.readyAt > t) o.ready_in_s = c.readyAt - t;
    if (c.state === 'starting' && k < 2) o.full_in_s = Math.round((1 - c.avail) * ramp);
    return o;
  });
  const sb = chillers[2];
  if (sim.ch[2].state === 'starting') {
    if (sim.ch[2].avail > 0) sb.full_in_s = Math.round((1 - sim.ch[2].avail) * ramp);
    else if (sim.standbyT !== null && sim.standbyT !== undefined) {
      // the standby's start sequence: the plant's configured delay, counting since a duty chiller tripped
      sb.ready_in_s = Math.max(0, P.STANDBY_START_S - sim.standbyT);
    }
  }
  const crahs = sim.crah.map(c => ({ id: c.id, status: c.status, restart_in_s: c.status === 'off' && c.restartAt !== null && c.restartAt > t ? c.restartAt - t : null }));
  const generator_in_s = sim.utility === 'outage' && Number.isFinite(sim.outageGenOn) ? Math.max(0, sim.outageGenOn - t) : null;
  return { chillers, crahs, generator_in_s };
}

// The estimator's whole input: the lane's observation and the equipment's countdowns, nothing else.
export function estimatorInput(lane) { return { ...lane.sim.observe(), timers: equipmentTimers(lane.sim) }; }

const isEquipmentAlarm = a => !a.startsWith('rack inlet over') && !a.startsWith('plant capacity');

export class RecoveryEstimator {
  constructor() {
    this.refBuf = []; this.ref = null;
    this.buf = []; // [t, T]
    this.ep = null;
    this.episodes = []; // { start, ref, at, est_s, lo_s, hi_s, confidence, basis, actual_s, recovered_at, held }
    this.now = { state: 'normal', text: '' };
    this.cmd = null; this.cmdAt = 0;
  }

  update(obs) {
    if (!obs || typeof obs.t_s !== 'number' || typeof obs.max_inlet_c !== 'number') throw new Error('estimator needs an observation');
    const t = obs.t_s, T = obs.max_inlet_c, lim = obs.inlet_limit_c;
    this.buf.push([t, T]); if (this.buf.length > FIT_N) this.buf.shift();
    // the fit assumes the controller's commands hold; note when they last moved
    if (!this.cmd || Math.abs(obs.fan_pct - this.cmd.fan) >= 5 || Math.abs(obs.setpoint_c - this.cmd.sp) >= 0.5) { this.cmd = { fan: obs.fan_pct, sp: obs.setpoint_c }; this.cmdAt = t; }
    const alarms = obs.alarms.filter(isEquipmentAlarm);
    if (!this.ep) {
      this.refBuf.push(T); if (this.refBuf.length > REF_N) this.refBuf.shift();
      const ref = mean(this.refBuf);
      if (t > 0 && (alarms.length || T > ref + NEAR_C)) {
        this.ep = { start: t, ref, at: null, est_s: null, lo_s: null, hi_s: null, confidence: null, basis: null, actual_s: null, recovered_at: null, held: null, cur: null };
        this.episodes.push(this.ep);
      } else { this.now = { state: 'normal', text: '' }; return; }
    }
    const ep = this.ep, target = Math.min(ep.ref + BAND_C, lim);
    // a new equipment alarm after an estimate: that estimate no longer stands
    if (alarms.length && ep.at !== null && ep.actual_s === null) { ep.at = null; ep.est_s = null; ep.lo_s = null; ep.hi_s = null; ep.held = null; ep.confidence = null; ep.basis = null; }
    const wait = this.waiting(obs, alarms);
    if (wait) { this.now = { state: 'waiting', text: wait, target }; ep.cur = null; ep.held = null; return; }
    // the plant carries the load and no equipment alarm is up: fit the approach
    const fit = approach(this.buf);
    let est = null;
    ep.inside = T <= target - INSIDE_C ? (ep.inside || 0) + 1 : 0;
    if (ep.inside >= INSIDE_N && !(fit && fit.rising) && t - this.cmdAt >= CMD_HOLD_S) est = { s: 0, lo: 0, hi: 0, basis: 'at target', low: false };
    else if (T <= target) { this.now = { state: 'settling', text: 'at the edge of the target band (' + target.toFixed(1) + ' C); no estimate yet', target }; ep.cur = null; this.track(ep, t, T, target, lim); return; }
    else if (fit && fit.ok && fit.falling >= MIN_FALL_N) {
      const cautious = T + 0.7 * fit.tau * fit.s2; // the level with a shorter time constant: higher, so harder to pass
      ep.below = cautious < target - MARGIN_C ? (ep.below || 0) + 1 : 0;
      if ((ep.below < STABLE_N || t - this.cmdAt < CMD_HOLD_S) && ep.at === null) { this.now = { state: 'settling', text: (fit.Tinf >= target - MARGIN_C ? 'settling near ' + fit.Tinf.toFixed(1) + ' C, above the target of ' + target.toFixed(1) + ' C' : 'cooling toward the target of ' + target.toFixed(1) + ' C') + '; no estimate yet', target }; ep.cur = null; this.track(ep, t, T, target, lim); return; }
      if (fit.Tinf >= target - MARGIN_C) { this.now = { state: 'settling', text: 'settling near ' + fit.Tinf.toFixed(1) + ' C, above the target of ' + target.toFixed(1) + ' C; no estimate', target }; ep.cur = null; this.track(ep, t, T, target, lim); return; }
      const time = k => { const tau = k * fit.tau, Ti = T + tau * fit.s2, d = target - Ti; return d > 0.02 ? tau * Math.log((T - Ti) / d) : Infinity; };
      const s = time(1), a = time(0.7), b = time(1.5);
      const lo = Math.min(s, a, b), hi = Math.max(s, a, b);
      est = { s, lo, hi, basis: 'inlet approach', low: !Number.isFinite(hi) || hi > 3 * s + 120 };
    }
    // a warm chilled water loop: the coils cannot yet supply the air the controller asks for, so the inlet may
    // stall before the target. The estimate stands, but its upper end stretches to the loop's pull-down time.
    const spare = (obs.plant.running_capacity_kw - obs.plant.coil_load_kw) * 1000;
    const dchw = obs.plant.chilled_water_c - obs.plant.chilled_water_setpoint_c;
    const supplyHigh = obs.supply_air_c !== null && obs.supply_air_c > obs.setpoint_c + 0.5; // coils limited by warm water
    if (est && est.basis !== 'at target' && dchw > 0.3 && spare > 0 && supplyHigh) {
      const chwS = P.CHW_CAPACITANCE_J_PER_K * dchw / spare;
      if (chwS > est.hi) est = { ...est, hi: chwS, low: true };
    }
    if (!est) { this.now = { state: 'waiting', text: 'waiting for the hall to start cooling down', target }; ep.cur = null; this.track(ep, t, T, target, lim); return; }
    ep.cur = { at: t, s: est.s, lo: est.lo, hi: est.hi, confidence: est.low ? 'low' : 'ok', basis: est.basis };
    if (ep.at === null) { ep.at = t; ep.est_s = Math.round(est.s); ep.lo_s = Math.round(est.lo); ep.hi_s = Number.isFinite(est.hi) ? Math.round(est.hi) : null; ep.confidence = ep.cur.confidence; ep.basis = est.basis; }
    this.now = { state: 'estimate', target, ...ep.cur };
    this.track(ep, t, T, target, lim);
  }

  // Why no number yet: an equipment alarm, or the plant short of the load, with any countdown the plant reports.
  waiting(obs, alarms) {
    const tm = obs.timers || { chillers: [], crahs: [], generator_in_s: null };
    const notes = [];
    if (tm.generator_in_s !== null) notes.push('generator starts in ' + mins(tm.generator_in_s));
    for (const c of tm.chillers) {
      if (c.ready_in_s !== null) notes.push(c.id + (c.state === 'starting' ? ' (standby) starts in ' : ' restarts in ') + mins(c.ready_in_s));
      else if (c.full_in_s !== null) notes.push(c.id + ' at full capacity in ' + mins(c.full_in_s));
    }
    for (const c of tm.crahs) if (c.restart_in_s !== null) notes.push(c.id + ' restarts in ' + mins(c.restart_in_s));
    const short = obs.plant.coil_load_kw - obs.plant.running_capacity_kw;
    if (short > 0) return 'no estimate while the plant is ' + short + ' kW short of the load' + (notes.length ? '; ' + notes.join(', ') : '');
    if (alarms.length) return 'no estimate while ' + alarms.join(', ') + (notes.length ? '; ' + notes.join(', ') : '');
    return null;
  }

  track(ep, t, T, target, lim) {
    if (ep.at === null) return;
    if (T <= target && T <= lim) {
      if (ep.held === null) ep.held = t;
      if (t - ep.held >= HOLD_S) { ep.recovered_at = ep.held; ep.actual_s = ep.held - ep.at; this.ep = null; this.refBuf = []; this.now = { state: 'normal', text: '' }; }
    } else ep.held = null;
  }

  closed() { return this.episodes.filter(e => e.at !== null && e.actual_s !== null); }
  open() { return this.episodes.filter(e => e.at !== null && e.actual_s === null); }
}

// First-order fit to the last minute of the hottest inlet: T(t) = Tinf + (T0 - Tinf) exp(-t / tau). The local
// slope and its change give tau and the level it is heading for; a straight-line fit sets the spread.
function approach(buf) {
  const n = buf.length;
  if (n < 8) return null;
  let falling = 0;
  for (let i = n - 1; i > 0 && buf[i][1] < buf[i - 1][1] - 1e-9; i--) falling++;
  const h = Math.floor(n / 2);
  const s1 = slope(buf.slice(0, h)), s2 = slope(buf.slice(n - h)), dt = (buf[n - 1][0] - buf[0][0]) / 2;
  if (!(s2 < -1e-4)) return { falling: 0, ok: false, rising: s2 > 1e-4 };
  // tau from the ratio of the two slopes; a wide default when they do not tell (still steepening, or noise)
  let tau = 60, ok = false;
  if (s1 < s2 && s2 / s1 > 0.05) { tau = -dt / Math.log(s2 / s1); ok = tau > 10 && tau < 900; }
  if (!ok) tau = 60;
  const T = buf[n - 1][1];
  const Tinf = T + tau * s2;
  return { ok, rising: false, falling: Math.min(falling, FIT_N), tau, Tinf, s2 };
}

function slope(b) {
  const n = b.length; let st = 0, sv = 0;
  for (const [t, v] of b) { st += t; sv += v; }
  const mt = st / n, mv = sv / n; let num = 0, den = 0;
  for (const [t, v] of b) { num += (t - mt) * (v - mv); den += (t - mt) * (t - mt); }
  return den > 0 ? num / den : 0;
}

function mean(a) { let s = 0; for (const v of a) s += v; return a.length ? s / a.length : 0; }
const mins = s => (s / 60).toFixed(1) + ' min';

export function errorStats(errs) {
  const n = errs.length;
  if (!n) return { n: 0, median: 0, meanAbs: 0, medianAbs: 0, p90abs: 0, worst: 0 };
  const s = errs.slice().sort((a, b) => a - b), ab = errs.map(Math.abs).sort((a, b) => a - b);
  const q = (a, p) => a[Math.min(a.length - 1, Math.floor(p * (a.length - 1) + 0.5))];
  let worst = 0; for (const e of errs) if (Math.abs(e) > Math.abs(worst)) worst = e;
  return { n, median: q(s, 0.5), meanAbs: ab.reduce((a, b) => a + b, 0) / n, medianAbs: q(ab, 0.5), p90abs: q(ab, 0.9), worst };
}
