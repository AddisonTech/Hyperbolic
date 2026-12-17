// The data hall model shared by the page and the Node tools. One instance is one lane: one hall, one scenario,
// one seed. Deterministic (see params.js): the same scenario and seed give the same numbers everywhere.
//
// What it models, in 5 second steps:
//   - IT power per rack from the hall's utilization (the recorded SustainDC month's July profile, with seeded
//     noise per seed) and the rack's own inlet temperature, by the curve fitted to SustainDC's servers;
//   - airflow: a cold zone in front of each two-rack segment of every row and a hot zone per pod segment. Each
//     CRAH's air reaches the cold zones by proximity; a zone short of the air its racks draw pulls the
//     difference from its hot aisle (recirculation), plus a small leak, more at the row ends and through an
//     open containment door. Zones lag and mix with their neighbors, so a hot spot spreads along the aisle;
//   - four CRAHs: fan speed, coil limited by the chilled water temperature, a local loop that follows the
//     supply air sensor (so a drifting sensor moves the real supply air);
//   - the chiller plant of the Python testbed: two duty chillers and a standby that starts by itself 30
//     minutes after a trip, the chilled water loop as one thermal mass;
//   - utility loss: generator start, CRAH fans back on the generator, chillers restarting in sequence.
// It is a reduced model calibrated to SustainDC's totals, not SustainDC itself.

import * as P from './params.js';
import { OUTDOOR_C, UTIL, HOURS } from './climate.js';
import { rng, gauss } from './rng.js';

const NOISE_C = Math.sqrt(1 - P.NOISE_PHI * P.NOISE_PHI);
const CHILLER_RESTART_AFTER_GEN_S = [300, 420];
const CRAH_RESTART_AFTER_GEN_S = 10;
const ZONES = P.ROWS * P.SEGS;
const HOT = 2 * P.SEGS;

const clamp = (v, a, b) => (v < a ? a : v > b ? b : v);
function prox(dx, dz) { const d2 = (dx * dx + 0.5 * dz * dz) / 36; return 1 / (1 + d2); }
function normalize(w) { let s = 0; for (const v of w) s += v; return w.map(v => v / s); }

// Supply weights: CRAH k's air over the cold zones, by proximity through the floor tiles. The tiles are
// balanced to the racks' design load (as a hall's tile layout is): with all four CRAHs at the same speed each
// zone gets air in proportion to its racks' share of the IT power. Return weights: the hot zones over each CRAH.
const ZONE_PROX = P.CRAH_POS.map(([x, z]) => Array.from({ length: ZONES }, (_, i) => {
  const r = Math.floor(i / P.SEGS), s = i % P.SEGS;
  const aisleZ = r === 0 ? -4.4 : r === 3 ? 4.4 : 0;
  return prox(P.segX(s) - x, aisleZ - z);
}));
const SUPPLY_W = (() => {
  const design = new Array(ZONES).fill(0);
  for (let i = 0; i < P.RACKS; i++) design[Math.floor(i / P.RACKS_PER_ROW) * P.SEGS + Math.floor((i % P.RACKS_PER_ROW) / 2)] += P.RACK_SHARE[i];
  let tile = design.slice(), w = null;
  for (let it = 0; it < 60; it++) {
    w = ZONE_PROX.map(pk => normalize(pk.map((p, z) => p * tile[z])));
    const flow = new Array(ZONES).fill(0);
    w.forEach(wk => wk.forEach((v, z) => { flow[z] += v / 4; }));
    tile = tile.map((t, z) => t * design[z] / flow[z]);
  }
  return w;
})();
const RETURN_W = P.CRAH_POS.map(([x, z]) => normalize(Array.from({ length: HOT }, (_, j) => {
  const p = Math.floor(j / P.SEGS), s = j % P.SEGS;
  return prox(P.segX(s) - x, P.POD_Z[p] - z);
})));
const zoneOfRack = i => Math.floor(i / P.RACKS_PER_ROW) * P.SEGS + Math.floor((i % P.RACKS_PER_ROW) / 2);

export function monthMinute(start) { return ((start.day - 1) * 24 + start.hour) * 60 + (start.minute || 0); }

function interp(arr, hour) {
  const h = hour - 0.5; // each value is the average of its hour, so it sits at the half hour
  const i = clamp(Math.floor(h), 0, HOURS - 2), f = clamp(h - i, 0, 1);
  return arr[i] + (arr[i + 1] - arr[i]) * f;
}

function compileFaults(scenario) {
  return (scenario.faults || []).map(f => ({ ...f, at: Math.round(f.at_min * 60), until: Math.round(f.until_min * 60), params: f.params || {} }));
}

export class HallSim {
  constructor(scenario, { seed = 0 } = {}) {
    this.scenario = scenario;
    this.seed = seed;
    this.faults = compileFaults(scenario);
    this.startHour = monthMinute(scenario.start) / 60;
    this.durationS = Math.round(scenario.duration_min * 60);
    this.next = rng(seed * 7919 + 17);
    this.noisy = seed !== 0;
    this.nHall = 0;
    this.nRack = new Array(P.RACKS).fill(0);
    this.t = -P.WARMUP_S;
    this.sp = P.BASELINE_SETPOINT_C;
    this.fanCmd = P.BASELINE_FAN_PCT / 100;
    // initial temperatures near the 18.0 C, full fan steady state; the warm-up settles them
    this.inlet = new Array(P.RACKS).fill(0).map((_, i) => 18 + P.ROW_APPROACH_C[Math.floor(i / P.RACKS_PER_ROW)]);
    this.itKw = new Array(P.RACKS).fill(0);
    this.util = new Array(P.RACKS).fill(0);
    this.cold = new Array(ZONES).fill(18); // true air temperature of each cold zone (no approach)
    this.hot = new Array(HOT).fill(35);
    this.recirc = new Array(ZONES).fill(0);
    this.crah = P.CRAHS.map(id => ({ id, status: 'run', fan: 1, supply: 18, ret: 30, q: 0, qmax: 0, drift: 0, restartAt: null }));
    this.chw = P.CHW_SETPOINT_C;
    this.ch = P.CHILLERS.map((id, k) => ({ id, avail: k < 2 ? 1 : 0, readyAt: -Infinity, state: k < 2 ? 'run' : 'standby' }));
    this.standbyT = null;
    this.utility = 'normal';
    this.outageGenOn = null;
    this.capW = P.RATED_W;
    this.qCoils = 0; this.qChill = 0;
    this.outdoor = 25;
    this.hallUtil = 0.5;
    this.power = { it: 0, plant: 0, fans: 0, total: 0 };
    this.energy = { it: 0, plant: 0, fans: 0, total: 0 }; // kWh, scenario time only
    this.overS = 0;
    this.peak = -Infinity;
    this.active = [];
    this.alarms = [];
    while (this.t < 0) this.step();
    this.energy = { it: 0, plant: 0, fans: 0, total: 0 };
    this.overS = 0;
    this.peak = -Infinity;
  }

  get done() { return this.t >= this.durationS; }

  setActuators(sp, fanPct) { this.sp = sp; this.fanCmd = fanPct / 100; }

  activeFaults(t) { return t < 0 ? [] : this.faults.filter(f => t >= f.at && t < f.until); }

  step() {
    const dt = P.DT_S, t = this.t, act = this.activeFaults(t);
    this.active = act;
    const byKind = k => act.filter(f => f.kind === k);

    // -- utility and plant ------------------------------------------------------------------------------
    const ul = byKind('utility_loss')[0];
    if (ul) {
      const genOn = ul.at + (ul.params.generator_start_s ?? 20);
      if (this.outageGenOn !== genOn) {
        this.outageGenOn = genOn;
        const rs = ul.params.chiller_restart_s || CHILLER_RESTART_AFTER_GEN_S;
        this.ch.forEach((c, k) => { c.avail = 0; c.readyAt = genOn + (k < 2 ? rs[k] : 0); });
        this.crah.forEach(c => { c.restartAt = genOn + CRAH_RESTART_AFTER_GEN_S; c.fan = 0; });
      }
      this.utility = t < genOn ? 'outage' : 'generator';
    } else {
      this.utility = 'normal';
    }
    const powerOut = this.utility === 'outage';
    const trips = byKind('chiller_trip');
    const tripped = new Set(trips.map(f => f.params.chiller));
    const standbyFails = trips.some(f => f.params.standby_fails);
    const standbyStart = trips.reduce((a, f) => Math.min(a, f.params.standby_start_s ?? P.STANDBY_START_S), Infinity);
    const ramp = dt / P.CHILLER_RAMP_S;
    for (let k = 0; k < 2; k++) {
      const c = this.ch[k];
      if (tripped.has(c.id)) { c.avail = 0; c.state = 'tripped'; c.wasTripped = true; continue; }
      if (c.wasTripped) { c.wasTripped = false; c.readyAt = t; }
      if (powerOut || t < c.readyAt) { c.avail = 0; c.state = 'off'; continue; }
      c.avail = Math.min(1, c.avail + ramp);
      c.state = c.avail < 1 ? 'starting' : 'run';
    }
    const sb = this.ch[2];
    const dutyShort = this.ch[0].avail + this.ch[1].avail < 2;
    if (tripped.size > 0) {
      if (standbyFails) { sb.avail = 0; sb.state = 'failed'; this.standbyT = null; }
      else {
        this.standbyT = this.standbyT === null ? 0 : this.standbyT + dt;
        if (this.standbyT >= standbyStart && !powerOut) { sb.avail = Math.min(1, sb.avail + ramp); sb.state = sb.avail < 1 ? 'starting' : 'run'; }
        else { sb.avail = 0; sb.state = 'starting'; }
      }
    } else if (sb.avail > 0 && dutyShort && !powerOut) {
      sb.state = 'run'; // carries on until the returning duty chiller is at full capacity
    } else {
      sb.avail = 0; sb.state = 'standby'; this.standbyT = null;
    }
    const units = Math.min(2, this.ch[0].avail + this.ch[1].avail + sb.avail);
    this.capW = units * P.UNIT_W;

    // -- CRAHs: status, drift, fan ------------------------------------------------------------------------
    const failed = new Set(byKind('crah_failure').map(f => f.params.crah));
    const drifts = byKind('sensor_drift');
    const fanStep = P.CRAH_FAN_RAMP_PER_S * dt;
    this.crah.forEach(c => {
      const d = drifts.find(f => f.params.crah === c.id);
      if (d) {
        let v = d.params.rate_c_per_min * (t - d.at) / 60;
        const m = d.params.max_c;
        if ((m < 0 && v < m) || (m > 0 && v > m)) v = m;
        c.drift = v;
      } else c.drift = 0;
      if (failed.has(c.id)) { c.status = 'failed'; c.fan = 0; return; }
      if (powerOut || (c.restartAt !== null && t < c.restartAt)) { c.status = 'off'; c.fan = 0; return; }
      c.status = 'run';
      const target = this.fanCmd;
      c.fan = c.fan < target ? Math.min(target, c.fan + fanStep) : Math.max(target, c.fan - fanStep);
    });

    // -- weather and load ---------------------------------------------------------------------------------
    const hour = this.startHour + t / 3600;
    this.outdoor = interp(OUTDOOR_C, hour);
    const U = interp(UTIL, hour);
    const utilAdd = byKind('load_spike').reduce((a, f) => a + (f.params.util_add || 0), 0);
    const mult = new Array(P.RACKS).fill(1);
    byKind('rack_load_spike').forEach(f => (f.params.racks || []).forEach(g => {
      for (let j = g.from; j <= g.to; j++) mult[g.row * P.RACKS_PER_ROW + j] *= f.params.power_mult || 1;
    }));
    if (this.noisy) {
      this.nHall = P.NOISE_PHI * this.nHall + NOISE_C * gauss(this.next);
      for (let i = 0; i < P.RACKS; i++) this.nRack[i] = P.NOISE_PHI * this.nRack[i] + NOISE_C * gauss(this.next);
    }
    let itSum = 0, utilSum = 0;
    const C = P.IT_COEF;
    for (let i = 0; i < P.RACKS; i++) {
      const r = Math.floor(i / P.RACKS_PER_ROW);
      const u = clamp(U * (1 + P.NOISE_HALL * this.nHall + P.NOISE_RACK * this.nRack[i]) + utilAdd, 0, 1);
      const tt = clamp(this.inlet[i] - P.ROW_APPROACH_C[r] - 18, P.IT_T_RANGE[0], P.IT_T_RANGE[1]);
      const f = C[0] + C[1] * u + C[2] * tt + C[3] * u * tt + C[4] * tt * tt + C[5] * u * tt * tt;
      this.util[i] = u;
      this.itKw[i] = P.RACK_SHARE[i] * f * mult[i];
      itSum += this.itKw[i]; utilSum += u;
    }
    this.hallUtil = utilSum / P.RACKS;

    // -- airflow ------------------------------------------------------------------------------------------
    const M = this.crah.map(c => (c.status === 'run' ? c.fan * P.CRAH_MAX_KG_S : 0));
    const demand = new Array(ZONES).fill(0);
    for (let i = 0; i < P.RACKS; i++) demand[zoneOfRack(i)] += this.itKw[i] * 1000 / (P.CP_AIR * P.SERVER_DT_C);
    const breach = new Array(ZONES).fill(0);
    byKind('containment_breach').forEach(f => {
      const p = f.params.pod, east = f.params.end !== 'west', eps = f.params.eps, decay = f.params.decay;
      for (let r = 0; r < P.ROWS; r++) {
        if (P.podOfRow(r) !== p) continue;
        let e = eps;
        for (let k = 0; k < P.SEGS; k++) { const s = east ? P.SEGS - 1 - k : k; breach[r * P.SEGS + s] += e; e *= decay; }
      }
    });
    let flowTot = 0, bypass = 0, bypassT = 0;
    const kc = dt / P.TAU_COLD_S;
    const target = new Array(ZONES);
    for (let z = 0; z < ZONES; z++) {
      const r = Math.floor(z / P.SEGS), s = z % P.SEGS;
      let F = 0, FT = 0;
      for (let k = 0; k < 4; k++) { const w = M[k] * SUPPLY_W[k][z]; F += w; FT += w * this.crah[k].supply; }
      const Ts = F > 0 ? FT / F : this.hot[P.podOfRow(r) * P.SEGS + s];
      const D = demand[z];
      const def = D > 0 ? Math.max(0, (D - F) / D) : 0;
      const base = P.LEAK + (s === 0 || s === P.SEGS - 1 ? P.LEAK_END : 0) + breach[z];
      const rc = Math.min(0.95, 1 - (1 - def) * (1 - Math.min(0.9, base)));
      this.recirc[z] += (rc - this.recirc[z]) * kc; // the air in the zone turns over with it
      if (F > D) { bypass += F - D; bypassT += (F - D) * Ts; }
      flowTot += F;
      target[z] = (1 - rc) * Ts + rc * this.hot[P.podOfRow(r) * P.SEGS + s];
    }
    const cold = this.cold;
    for (let z = 0; z < ZONES; z++) cold[z] += (target[z] - cold[z]) * kc;
    for (let s = 0; s < P.SEGS; s++) { // rows 1 and 2 share the center aisle
      const a = P.SEGS + s, b = 2 * P.SEGS + s, m = (cold[b] - cold[a]) * P.MIX_CENTER_PER_S * dt;
      cold[a] += m; cold[b] -= m;
    }
    mixAlong(cold, P.ROWS, P.MIX_COLD_PER_S * dt);

    // rack inlets: the zone's air, plus SustainDC's row approach (what the inlet sees over the supply air; not
    // extra heat), plus a hot spot term from the rack's and its neighbors' power density
    const meanKw = itSum / P.RACKS;
    const local = new Array(P.RACKS);
    for (let i = 0; i < P.RACKS; i++) {
      const j = i % P.RACKS_PER_ROW, z = zoneOfRack(i), r = Math.floor(i / P.RACKS_PER_ROW);
      let p = this.itKw[i], n = 1;
      if (j > 0) { p += 0.5 * this.itKw[i - 1]; n += 0.5; }
      if (j < P.RACKS_PER_ROW - 1) { p += 0.5 * this.itKw[i + 1]; n += 0.5; }
      local[i] = P.HOTSPOT_C * (1 + 4 * this.recirc[z]) * (p / n / meanKw - 1);
      this.inlet[i] = cold[z] + P.ROW_APPROACH_C[r] + local[i];
      const tgt = target[z] + P.ROW_APPROACH_C[r] + local[i]; // where this inlet is heading now
      if (i === 0 || tgt > this.inletTargetMax) this.inletTargetMax = tgt;
    }
    // hot zones: the airflow-weighted outlets of the pod's two rows in that segment
    const kh = dt / P.TAU_HOT_S;
    for (let pz = 0; pz < HOT; pz++) {
      const p = Math.floor(pz / P.SEGS), s = pz % P.SEGS;
      let m = 0, mt = 0;
      for (const r of [2 * p, 2 * p + 1]) for (const j of [2 * s, 2 * s + 1]) {
        const i = r * P.RACKS_PER_ROW + j, w = this.itKw[i];
        m += w; mt += w * (cold[zoneOfRack(i)] + local[i] + P.SERVER_DT_C);
      }
      this.hot[pz] += ((m > 0 ? mt / m : this.hot[pz]) - this.hot[pz]) * kh;
    }
    mixAlong(this.hot, 2, P.MIX_HOT_PER_S * dt);

    // -- CRAH coils and the chilled water loop -------------------------------------------------------------
    const b = flowTot > 0 ? bypass / flowTot : 0, Tb = bypass > 0 ? bypassT / bypass : 20;
    let qc = 0, qmaxTot = 0;
    const kcoil = dt / P.COIL_TAU_S;
    this.crah.forEach((c, k) => {
      let hr = 0;
      for (let j = 0; j < HOT; j++) hr += RETURN_W[k][j] * this.hot[j];
      c.ret = (1 - b) * hr + b * Tb;
      if (M[k] <= 0) { c.q = 0; c.qmax = 0; c.supply += (c.ret - c.supply) * kcoil; return; }
      const mc = M[k] * P.CP_AIR, want = this.sp - c.drift;
      const qreq = mc * Math.max(0, c.ret - want), qmax = P.COIL_EFFECTIVENESS * mc * Math.max(0, c.ret - this.chw);
      c.q = Math.min(qreq, qmax); c.qmax = qmax;
      c.supply += ((c.ret - c.q / mc) - c.supply) * kcoil;
      qc += c.q; qmaxTot += qmax;
    });
    const Cw = P.CHW_CAPACITANCE_J_PER_K;
    const qch = clamp(qc + Cw * (this.chw - P.CHW_SETPOINT_C) / P.CHW_PULL_S, 0, this.capW);
    this.chw += (qc - qch) * dt / Cw;
    this.qCoils = qc; this.qChill = qch; this.qmaxCoils = qmaxTot;

    // -- power and energy ---------------------------------------------------------------------------------
    const q = qch / 1e6;
    let plant = 0;
    if (q > 0 && this.capW > 0) {
      const K = P.PLANT_COEF, o = clamp(this.outdoor, P.PLANT_O_RANGE[0], P.PLANT_O_RANGE[1]);
      const qe = clamp(q * P.RATED_W / this.capW, P.PLANT_Q_RANGE[0], P.PLANT_Q_RANGE[1]);
      const ts = clamp(this.sp - 18, -3, 3.6);
      plant = q * Math.max(P.PLANT_MIN_KW_PER_MW, K[0] + K[1] * o + K[2] * o * o + K[3] * qe + K[4] * ts);
    }
    let fans = 0;
    this.crah.forEach(c => { if (c.status === 'run') fans += P.CRAH_FAN_KW * c.fan * c.fan * c.fan; });
    this.power = { it: itSum, plant, fans, total: itSum + plant + fans };
    let mx = -Infinity;
    for (let i = 0; i < P.RACKS; i++) if (this.inlet[i] > mx) mx = this.inlet[i];
    this.maxInlet = mx;
    this.t = t + dt;
    if (t >= 0) {
      const h = dt / 3600;
      this.energy.it += itSum * h; this.energy.plant += plant * h; this.energy.fans += fans * h;
      this.energy.total += (itSum + plant + fans) * h;
      if (mx > P.INLET_LIMIT_C) this.overS += dt;
      if (mx > this.peak) this.peak = mx;
    }
    this.alarms = this.makeAlarms(mx);
  }

  makeAlarms(mx) {
    const a = [];
    if (this.utility === 'outage') a.push('utility lost, generator starting');
    else if (this.utility === 'generator') a.push('on generator');
    this.ch.forEach(c => {
      if (c.state === 'tripped') a.push(c.id + ' tripped');
      if (c.state === 'failed') a.push(c.id + ' failed to start');
      if (c.state === 'off') a.push(c.id + ' off, waiting to restart');
    });
    this.crah.forEach(c => {
      if (c.status === 'failed') a.push(c.id + ' failed');
      if (c.status === 'off') a.push(c.id + ' fan off');
    });
    if (this.capW < P.RATED_W - 1) a.push('plant capacity ' + Math.round(this.capW / 1000) + ' of ' + Math.round(P.RATED_W / 1000) + ' kW');
    if (mx > P.INLET_LIMIT_C) a.push('rack inlet over ' + P.INLET_LIMIT_C.toFixed(1) + ' C');
    return a;
  }

  // What a controller sees. Supply air readings are the sensors' (a drifting sensor shows its drift);
  // rack inlets, plant and power are true. Values are rounded the same way everywhere.
  observe() {
    const r1 = v => Math.round(v * 10) / 10, r2 = v => Math.round(v * 100) / 100;
    const inlets = [];
    for (let r = 0; r < P.ROWS; r++) inlets.push(this.inlet.slice(r * P.RACKS_PER_ROW, (r + 1) * P.RACKS_PER_ROW).map(r1));
    let hi = 0;
    for (let i = 1; i < P.RACKS; i++) if (this.inlet[i] > this.inlet[hi]) hi = i;
    let sum = 0;
    for (const v of this.inlet) sum += v;
    const run = this.crah.filter(c => c.status === 'run');
    const meas = run.length ? run.reduce((a, c) => a + c.supply + c.drift, 0) / run.length : null;
    return {
      t_s: this.t,
      minute: Math.floor(this.t / 60),
      outdoor_c: r1(this.outdoor),
      it_utilization: r2(this.hallUtil),
      setpoint_c: Math.round(this.sp * 1e4) / 1e4,
      fan_pct: Math.round(this.fanCmd * 100),
      supply_air_c: meas === null ? null : r2(meas),
      crahs: this.crah.map(c => ({ id: c.id, status: c.status, fan_pct: Math.round(c.fan * 100),
        supply_c: c.status === 'run' ? r2(c.supply + c.drift) : null, return_c: r1(c.ret) })),
      chillers: this.ch.map(c => ({ id: c.id, state: c.state })),
      plant: { running_capacity_kw: Math.round(this.capW / 1000), rated_kw: Math.round(P.RATED_W / 1000),
        chilled_water_c: r2(this.chw), chilled_water_setpoint_c: P.CHW_SETPOINT_C, coil_load_kw: Math.round(this.qCoils / 1000),
        utility: this.utility },
      rack_inlet_c: inlets,
      max_inlet_c: r2(this.maxInlet),
      mean_inlet_c: r2(sum / P.RACKS),
      hottest_rack: { row: Math.floor(hi / P.RACKS_PER_ROW) + 1, rack: (hi % P.RACKS_PER_ROW) + 1 },
      inlet_limit_c: P.INLET_LIMIT_C,
      power_kw: { it: Math.round(this.power.it), cooling: Math.round(this.power.plant), crah_fans: r1(this.power.fans),
        total: Math.round(this.power.total) },
      alarms: this.alarms.slice(),
    };
  }
}

function mixAlong(arr, lines, k) {
  for (let l = 0; l < lines; l++) {
    const o = l * P.SEGS, prev = arr.slice(o, o + P.SEGS);
    for (let s = 0; s < P.SEGS; s++) {
      let d = 0;
      if (s > 0) d += prev[s - 1] - prev[s];
      if (s < P.SEGS - 1) d += prev[s + 1] - prev[s];
      arr[o + s] = prev[s] + k * d;
    }
  }
}

export { ZONES, HOT, zoneOfRack };
