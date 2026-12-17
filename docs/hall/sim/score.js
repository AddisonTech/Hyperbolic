// How a lane is scored on a scenario, and which lane handled it best. Fixed before any Claude recording.
//
//   peak_inlet_c        the hottest rack inlet from the first fault to the end (every lane starts from the same
//                       18.0 C state, so the minutes before it show the start, not the controller);
//   minutes_over_limit  time with any rack inlet above 27.0 C;
//   energy_kwh          total facility energy over the scenario: IT, plant (chillers and towers) and CRAH fans;
//   cooling_kwh         plant and CRAH fans only (reported, decides nothing);
//   recover_min         time from the end of the scenario's last fault until the hottest inlet is back within
//                       0.5 C of its own level in the 5 minutes before the first fault and at or under 27.0 C,
//                       held 5 minutes (0 when that already holds at the end; null when it never does);
//   warnings            early warnings raised, and the lead each gave before a limit crossing.
// Best lane: fewest minutes over the limit; then the lower peak inlet (more than 0.1 C apart); then less energy
// (more than 0.1 percent apart); then the faster recovery. Lanes level on all four share the place.

import * as P from './params.js';

const HOLD = 300 / P.DT_S;

export function laneScore(lane) {
  const sc = lane.scenario, s = lane.sim, m = lane.maxSeries;
  const first = Math.min(...sc.faults.map(f => f.at_min)) * 60, last = Math.max(...sc.faults.map(f => f.until_min)) * 60;
  const i0 = Math.max(0, first / P.DT_S - 60), i1 = first / P.DT_S;
  let ref = 0; for (let i = i0; i < i1; i++) ref += m[i]; ref /= Math.max(1, i1 - i0);
  const target = Math.min(P.INLET_LIMIT_C, ref + 0.5);
  let recover = null, run = 0;
  for (let i = last / P.DT_S - 1; i < m.length; i++) {
    if (m[i] <= target + 1e-9) { run++; if (run >= HOLD) { recover = (i - HOLD + 1) * P.DT_S + P.DT_S - last; break; } } else run = 0;
  }
  const cr = lane.monitor.crossings;
  let peak = -Infinity; for (let i = first / P.DT_S; i < m.length; i++) if (m[i] > peak) peak = m[i];
  return {
    peak_inlet_c: round(peak, 2),
    minutes_over_limit: round(s.overS / 60, 2),
    energy_kwh: round(s.energy.total, 1),
    cooling_kwh: round(s.energy.plant + s.energy.fans, 1),
    it_kwh: round(s.energy.it, 1),
    recover_min: recover === null ? null : round(Math.max(0, recover) / 60, 2),
    pre_fault_inlet_c: round(ref, 2),
    decisions: lane.decisions.length,
    clamped: lane.decisions.filter(d => d.status === 'clamped').length,
    fallback: lane.decisions.filter(d => d.status === 'fallback').length,
    warnings: lane.monitor.warnings.length,
    crossings: cr.length,
    crossings_warned: cr.filter(c => c.warned).length,
    min_lead_s: cr.length ? Math.min(...cr.map(c => (c.lead_s === null ? 0 : c.lead_s))) : null,
    recovery_estimates: lane.monitor.episodes.filter(e => e.est_s !== null).map(e => ({ est_at_min: round(e.est_at / 60, 2), est_min: round(e.est_s / 60, 2), actual_min: e.actual_s === null ? null : round(e.actual_s / 60, 2) })),
  };
}

function round(v, n) { const k = n === 1 ? 10 : n === 2 ? 100 : 1000; return Math.round(v * k) / k; }

// Returns lanes ordered best first, each with its place (1 is best; equal places for a tie on every rule).
export function rank(entries) {
  const cmp = (a, b) => {
    if (a.minutes_over_limit !== b.minutes_over_limit) return a.minutes_over_limit - b.minutes_over_limit;
    if (Math.abs(a.peak_inlet_c - b.peak_inlet_c) > 0.1) return a.peak_inlet_c - b.peak_inlet_c;
    if (Math.abs(a.energy_kwh - b.energy_kwh) > 0.001 * Math.min(a.energy_kwh, b.energy_kwh)) return a.energy_kwh - b.energy_kwh;
    const ra = a.recover_min === null ? Infinity : a.recover_min, rb = b.recover_min === null ? Infinity : b.recover_min;
    return ra === rb ? 0 : ra - rb;
  };
  const sorted = entries.map((e, i) => ({ ...e, _i: i })).sort((a, b) => cmp(a.score, b.score) || a._i - b._i);
  sorted.forEach((e, k) => { e.place = k > 0 && cmp(sorted[k - 1].score, e.score) === 0 ? sorted[k - 1].place : k + 1; delete e._i; });
  return sorted;
}

export const RANK_RULE = 'Fewest minutes over 27.0 C, then the lower peak inlet (more than 0.1 C apart), then less total energy (more than 0.1 percent apart), then the faster recovery.';
