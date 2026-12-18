// A copy of a hall at this moment, for looking ahead from it: the same physics (sim.js) started from the exact
// state, with everything outside the hall held as it is now. Used by the guard (controllers/guard.js).
//
// Held: the faults that were in effect in the step just simulated, at their present strength and with no end;
// outdoor temperature, utilization and load noise at their present level. Equipment timers already running (a
// restart delay, the standby's start) keep counting, since the equipment reports them.
// Never copied: the scenario, its fault schedule, when a fault ends, or the random number stream. The copy does
// not touch the hall it was made from.

import * as P from './params.js';
import { HallSim } from './sim.js';

// Faults whose strength changes with time, by kind: (fault, hall) => the params that keep it as it is now, or
// null when it has no effect yet. Any other kind is constant while it lasts, so its params carry over.
export const HOLD_KINDS = {
  sensor_drift(f, sim) {
    const d = sim.crah.find(c => c.id === f.params.crah).drift;
    return d === 0 ? null : { crah: f.params.crah, rate_c_per_min: d < 0 ? -1e6 : 1e6, max_c: d };
  },
};
// Called on every copy, so fault kinds added beside sim.js can attach themselves to it.
export const ON_COPY = [];

const LEFT_OUT = new Set(['scenario', 'faults', 'active', 'next', 'noisy', 'startHour', 'durationS']);

export function heldFaults(sim) {
  const out = [];
  for (const f of sim.active) {
    const params = HOLD_KINDS[f.kind] ? HOLD_KINDS[f.kind](f, sim) : structuredClone(f.params);
    if (params) out.push({ id: f.id, kind: f.kind, at: f.at, until: Infinity, params });
  }
  return out;
}

export function copyHall(sim) {
  const c = Object.create(HallSim.prototype);
  for (const k of Object.keys(sim)) if (!LEFT_OUT.has(k)) c[k] = structuredClone(sim[k]);
  c.scenario = null;
  c.faults = heldFaults(sim);
  c.active = c.faults;
  c.next = () => { throw new Error('a held copy draws no random numbers'); };
  c.noisy = false; // the noise stays at its present level
  c.durationS = Infinity;
  const hour = sim.startHour + (sim.t - P.DT_S) / 3600; // the hour of the step just simulated
  Object.defineProperty(c, 'startHour', { get() { return hour - this.t / 3600; } }); // so the hour stands still
  for (const fn of ON_COPY) fn(c, sim);
  return c;
}
