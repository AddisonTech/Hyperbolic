// Claude alone, MPC alone and the guard on the eight tuning scenarios, every seed with a Claude recording.
// Saves every run and the summaries to data/guard/results.json and prints one table with every metric of
// docs/hall/GUARD_PREREG.md. Claude's decisions are the recorded ones; no API calls.
// Run: node docs/hall/tools/guard_check.mjs
import { writeFileSync, mkdirSync } from 'node:fs';
import { THRESHOLDS } from '../controllers/guard.js';
import { HERE, TUNING, claudeRuns, guardRun, summarizeRuns } from './guard_lib.mjs';

const f = (v, d = 2) => (v === null || v === undefined ? '-' : v.toFixed(d));

export function buildGroup(ids) {
  const runs = claudeRuns(ids).map(guardRun), scenarios = {};
  for (const id of ids) { const r = runs.filter(x => x.scenario === id); if (r.length) scenarios[id] = summarizeRuns(r); }
  return { scenarios, all: summarizeRuns(runs), runs };
}

export function printGroup(title, g) {
  const cols = ['n', 'over C', 'over M', 'over G', 'peak C', 'peak M', 'peak G', 'kWh C', 'kWh M', 'kWh G', 'handoffs', 'at min', 'lead min (range, n)', 'false', 'missed', 'late', 'removed', 'worse min/peak/kWh'];
  const row = s => [s.n, f(s.claude.minutes_over_limit), f(s.mpc.minutes_over_limit), f(s.guard.minutes_over_limit), f(s.claude.peak_inlet_c), f(s.mpc.peak_inlet_c), f(s.guard.peak_inlet_c),
    f(s.claude.energy_kwh, 0), f(s.mpc.energy_kwh, 0), f(s.guard.energy_kwh, 0), s.handoffs, s.handoff_min ? f(s.handoff_min.mean, 1) : '-',
    s.lead_min ? f(s.lead_min.mean, 1) + ' (' + f(s.lead_min.min, 1) + ' to ' + f(s.lead_min.max, 1) + ', ' + s.lead_min.n + ')' : '-',
    s.false_handoffs, s.missed_handoffs, s.late_handoffs, s.share_removed === null ? '-' : f(100 * s.share_removed, 1) + '%', s.worse_minutes + '/' + s.worse_peak + '/' + s.worse_energy].map(String);
  const rows = [['scenario', ...cols], ...Object.entries(g.scenarios).map(([id, s]) => [id, ...row(s)]), ['ALL', ...row(g.all)]];
  const w = rows[0].map((_, j) => Math.max(...rows.map(r => r[j].length)));
  console.log('\n' + title);
  for (const r of rows) console.log(r.map((v, j) => (j ? v.padStart(w[j]) : v.padEnd(w[j]))).join('  '));
}

if (process.argv[1] && process.argv[1].endsWith('guard_check.mjs')) {
  const doc = { format: 'hyperbolic-hall-guard/1', thresholds: THRESHOLDS, tuning: buildGroup(TUNING) };
  mkdirSync(new URL('data/guard/', HERE), { recursive: true });
  writeFileSync(new URL('data/guard/results.json', HERE), JSON.stringify(doc, null, 1) + '\n');
  console.log('C Claude alone, M MPC alone, G guard; over: minutes above 27.0 C; means per run. Window ' + THRESHOLDS.window_min + ' min, ' + THRESHOLDS.steps + ' step, margin ' + THRESHOLDS.margin_c + ' C, horizon ' + THRESHOLDS.horizon_min + ' min.');
  printGroup('Tuning scenarios (thresholds were picked on these runs)', doc.tuning);
}
