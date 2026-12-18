// Two kinds of fault beside the ones in sim.js, for the held out scenarios (faults_heldout/). sim.js is not
// changed: these limit two of its own quantities as its step sets them, and everything downstream (chilled
// water, supply air, inlets, power, alarms) follows by its physics.
//
//   capacity_fouling  { loss, ramp_min }  the running chillers lose a share of their capacity, rising in a
//                     straight line from nothing to `loss` over `ramp_min` minutes, then level until the fault
//                     ends. As for a chiller trip, the plant's running capacity is in every lane's readings.
//   chw_valve_stuck   { flow_kg_s }       the chilled water header valve passes at most this flow, shared
//                     evenly by the running CRAHs. A coil can then pick up at most effectiveness x its water
//                     flow x 4186 x (return air - chilled water). No alarm: the chillers look healthy.

import * as P from './params.js';
import { HOLD_KINDS, ON_COPY } from './hold.js';

const CP_WATER = 4186; // J/(kg K)
export const ADDED_KINDS = ['capacity_fouling', 'chw_valve_stuck'];

const active = (sim, kind) => sim.active.find(f => f.kind === kind);

// The share of capacity lost at time t, seconds.
function foulingLoss(f, t) {
  const p = f.params, ramp = p.ramp_min * 60;
  return ramp > 0 && t - f.at < ramp ? p.loss * (t - f.at) / ramp : p.loss;
}

function coilCap(sim, c) {
  const f = active(sim, 'chw_valve_stuck');
  if (!f) return Infinity;
  let n = 0;
  for (const u of sim.crah) if (u.status === 'run') n++;
  return n ? P.COIL_EFFECTIVENESS * f.params.flow_kg_s / n * CP_WATER * Math.max(0, c.ret - sim.chw) : 0;
}

// Gives a hall the added kinds. A hall whose faults are all sim.js's own is left exactly as it was.
export function addFaultKinds(sim) {
  const has = k => sim.faults.some(f => f.kind === k);
  if (has('capacity_fouling')) {
    let capW = sim.capW;
    Object.defineProperty(sim, 'capW', { enumerable: true, configurable: true, get: () => capW,
      set(v) { const f = active(sim, 'capacity_fouling'); capW = f ? v * (1 - foulingLoss(f, sim.t)) : v; } });
  }
  if (has('chw_valve_stuck')) {
    sim.crah.forEach(c => {
      let q = c.q;
      Object.defineProperty(c, 'q', { enumerable: true, configurable: true, get: () => q, set(v) { q = Math.min(v, coilCap(sim, c)); } });
    });
    let most = sim.qmaxCoils;
    Object.defineProperty(sim, 'qmaxCoils', { enumerable: true, configurable: true, get: () => most,
      set(v) { let s = 0; for (const c of sim.crah) if (c.status === 'run') s += coilCap(sim, c); most = Math.min(v, s); } });
  }
  return sim;
}

// In a held copy (hold.js): fouling stays at the share lost now; a stuck valve is constant already.
HOLD_KINDS.capacity_fouling = (f, sim) => ({ loss: foulingLoss(f, sim.t - P.DT_S), ramp_min: 0 });
ON_COPY.push(addFaultKinds);
