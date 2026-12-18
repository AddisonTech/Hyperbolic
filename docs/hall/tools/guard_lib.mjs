// Shared by the guard tools: one scenario and seed under Claude alone, MPC alone and the guard, the metrics of
// docs/hall/GUARD_PREREG.md, and their summary over runs. No API calls: Claude's decisions are the recorded ones.
import { readFileSync, readdirSync } from 'node:fs';
import { HallLane } from '../sim/hall_lane.js';
import { laneScore } from '../sim/score.js';
import { claudeDirect, recordedAsk } from '../controllers/claude.js';
import { mpc } from '../controllers/mpc.js';
import { guarded } from '../controllers/guard.js';

export const HERE = new URL('../', import.meta.url);
export const json = p => JSON.parse(readFileSync(new URL(p, HERE), 'utf8'));
export const TUNING = json('faults/index.json').scenarios;

// Every [scenario, seed] with a Claude recording, for the scenarios named, seeds in order.
export function claudeRuns(ids) {
  const files = readdirSync(new URL('data/claude_scenarios/', HERE));
  return ids.flatMap(id => files.map(f => f.match(/^(.+)_seed(\d+)\.json$/)).filter(m => m && m[1] === id).map(m => +m[2])
    .sort((a, b) => a - b).map(seed => ({ id, seed })));
}

export const loadRun = ({ id, seed }) => ({ scenario: json('faults/' + id + '.json'), seed, rec: json('data/claude_scenarios/' + id + '_seed' + seed + '.json') });

export const runLane = (scenario, seed, controller) => new HallLane({ scenario, seed, controller }).runSync();
export const claudeFrom = rec => claudeDirect(recordedAsk(rec));

const pick = s => ({ minutes_over_limit: s.minutes_over_limit, peak_inlet_c: s.peak_inlet_c, energy_kwh: s.energy_kwh });
const r2 = v => Math.round(v * 100) / 100;

// The metrics for one run, from the three lanes' scores, the handoff record (or null) and the second Claude
// alone first crossed the limit (or null).
export function runMetrics({ id, seed, claude, mpcScore, guard, handoff, crossedAt }) {
  return {
    scenario: id, seed, claude: pick(claude), mpc: pick(mpcScore), guard: pick(guard), handoff,
    claude_crossed_min: crossedAt === null ? null : r2(crossedAt / 60),
    lead_min: handoff && crossedAt !== null ? r2((crossedAt - handoff.t_s) / 60) : null,
    false_handoff: !!handoff && claude.minutes_over_limit === 0,
    missed_handoff: !handoff && claude.minutes_over_limit > 0,
    late_handoff: !!handoff && crossedAt !== null && handoff.t_s >= crossedAt,
    worse_minutes: guard.minutes_over_limit > claude.minutes_over_limit,
    worse_peak: guard.peak_inlet_c > claude.peak_inlet_c + 0.1,
    worse_energy: guard.energy_kwh > claude.energy_kwh,
  };
}

export function guardRun(run) {
  const { scenario, seed, rec } = loadRun(run);
  const alone = runLane(scenario, seed, claudeFrom(rec));
  const g = runLane(scenario, seed, guarded(claudeFrom(rec)));
  const m = runLane(scenario, seed, mpc());
  const c = alone.monitor.crossings[0];
  return runMetrics({ ...run, claude: laneScore(alone), mpcScore: laneScore(m), guard: laneScore(g), handoff: g.controller.handoff, crossedAt: c ? c.t : null });
}

const sum = (a, f) => a.reduce((s, x) => s + f(x), 0);
const round = (v, n = 3) => (v === null ? null : Math.round(v * 10 ** n) / 10 ** n);

export function summarizeRuns(runs) {
  const n = runs.length, mean = f => round(sum(runs, f) / n);
  const lane = k => ({ minutes_over_limit: mean(r => r[k].minutes_over_limit), peak_inlet_c: mean(r => r[k].peak_inlet_c),
    worst_peak_c: Math.max(...runs.map(r => r[k].peak_inlet_c)), energy_kwh: mean(r => r[k].energy_kwh) });
  const handed = runs.filter(r => r.handoff), lead = runs.filter(r => r.lead_min !== null).map(r => r.lead_min);
  const overC = sum(runs, r => r.claude.minutes_over_limit), overG = sum(runs, r => r.guard.minutes_over_limit);
  return {
    n, claude: lane('claude'), mpc: lane('mpc'), guard: lane('guard'),
    claude_over_total_min: round(overC, 2), guard_over_total_min: round(overG, 2),
    share_removed: overC > 0 ? round(1 - overG / overC, 4) : null,
    claude_went_over: runs.filter(r => r.claude.minutes_over_limit > 0).length,
    handoffs: handed.length,
    handoff_min: handed.length ? { mean: round(sum(handed, r => r.handoff.minute) / handed.length, 1), min: Math.min(...handed.map(r => r.handoff.minute)), max: Math.max(...handed.map(r => r.handoff.minute)) } : null,
    lead_min: lead.length ? { n: lead.length, mean: round(lead.reduce((a, b) => a + b, 0) / lead.length, 2), min: Math.min(...lead), max: Math.max(...lead) } : null,
    false_handoffs: runs.filter(r => r.false_handoff).length, missed_handoffs: runs.filter(r => r.missed_handoff).length,
    late_handoffs: runs.filter(r => r.late_handoff).length,
    worse_minutes: runs.filter(r => r.worse_minutes).length, worse_peak: runs.filter(r => r.worse_peak).length, worse_energy: runs.filter(r => r.worse_energy).length,
  };
}
