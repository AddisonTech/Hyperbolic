// The guard and self yield, with every metric of docs/hall/GUARD_PREREG.md: Claude alone, MPC alone and the
// guard on every seed with a Claude recording, and every self yield recording; the eight tuning scenarios and
// the three held out ones kept apart. Claude's decisions are the recorded ones; no API calls.
// Writes data/guard/results.json (every run) and data/guard/summary.json (what the page reads).
// Run: node docs/hall/tools/guard_check.mjs
import { writeFileSync, mkdirSync } from 'node:fs';
import { THRESHOLDS } from '../controllers/guard.js';
import { HERE, TUNING, HELD_OUT, claudeRuns, guardRunScored, selfYieldRunScored, summarizeRuns, summarizeYields } from './guard_lib.mjs';
import { summarize } from './stats_lib.mjs';

const f = (v, d = 2) => (v === null || v === undefined ? '-' : v.toFixed(d));
const pctOf = v => (v === null ? '-' : f(100 * v, 1) + '%');
const YIELDS = 'data/selfyield_scenarios/';

// { group: { scenarios, all, runs }, stats: { scenario: summary of the lane's scores, with its seeds } }
function build(ids, dir, scored, summary) {
  const all = claudeRuns(ids, dir).map(scored), scenarios = {}, stats = {};
  for (const id of ids) {
    const r = all.filter(x => x.run.scenario === id);
    if (r.length) { scenarios[id] = summary(r.map(x => x.run)); stats[id] = { ...summarize(r.map(x => x.score)), seeds: r.map(x => x.run.seed) }; }
  }
  const runs = all.map(x => x.run);
  return { group: { scenarios, all: runs.length ? summary(runs) : null, runs }, stats };
}

function table(title, cols, group, row) {
  if (!group.all) { console.log('\n' + title + ': no runs'); return; }
  const rows = [['scenario', ...cols], ...Object.entries(group.scenarios).map(([id, s]) => [id, ...row(s).map(String)]), ['ALL', ...row(group.all).map(String)]];
  const w = rows[0].map((_, j) => Math.max(...rows.map(r => r[j].length)));
  console.log('\n' + title);
  for (const r of rows) console.log(r.map((v, j) => (j ? v.padStart(w[j]) : v.padEnd(w[j]))).join('  '));
}

const printGuard = (title, g) => table(title,
  ['n', 'over C', 'over M', 'over G', 'peak C', 'peak M', 'peak G', 'kWh C', 'kWh M', 'kWh G', 'handoffs', 'at min', 'lead min (range, n)', 'false', 'missed', 'late', 'removed', 'worse min/peak/kWh'], g,
  s => [s.n, f(s.claude.minutes_over_limit), f(s.mpc.minutes_over_limit), f(s.guard.minutes_over_limit), f(s.claude.peak_inlet_c), f(s.mpc.peak_inlet_c), f(s.guard.peak_inlet_c),
    f(s.claude.energy_kwh, 0), f(s.mpc.energy_kwh, 0), f(s.guard.energy_kwh, 0), s.handoffs, s.handoff_min ? f(s.handoff_min.mean, 1) : '-',
    s.lead_min ? f(s.lead_min.mean, 1) + ' (' + f(s.lead_min.min, 1) + ' to ' + f(s.lead_min.max, 1) + ', ' + s.lead_min.n + ')' : '-',
    s.false_handoffs, s.missed_handoffs, s.late_handoffs, pctOf(s.share_removed), s.worse_minutes + '/' + s.worse_peak + '/' + s.worse_energy]);

const printYield = (title, g) => table(title,
  ['n', 'over S', 'over M', 'peak S', 'peak M', 'kWh S', 'kWh M', 'yields', 'at min (range)', 'before/same/after guard', 'rule fires', 'counted: before', 'false (not known)', 'same seed as C: n', 'over C', 'over S', 'removed', 'worse'], g,
  s => [s.n, f(s.selfyield.minutes_over_limit), f(s.mpc.minutes_over_limit), f(s.selfyield.peak_inlet_c), f(s.mpc.peak_inlet_c), f(s.selfyield.energy_kwh, 0), f(s.mpc.energy_kwh, 0),
    s.yields, s.yield_min ? f(s.yield_min.mean, 1) + ' (' + s.yield_min.min + ' to ' + s.yield_min.max + ')' : '-', s.before_guard + '/' + s.same_step + '/' + s.after_guard, s.guard_would_fire,
    s.counted_before + ' of ' + s.counted, s.false_yields + ' (' + s.false_not_known + ')', s.paired.n,
    s.paired.claude ? f(s.paired.claude.minutes_over_limit) : '-', s.paired.selfyield ? f(s.paired.selfyield.minutes_over_limit) : '-', pctOf(s.paired.share_removed), s.paired.worse_minutes]);

const CLAUDE = 'data/claude_scenarios/';
const tuning = build(TUNING, CLAUDE, guardRunScored, summarizeRuns), heldOut = build(HELD_OUT, CLAUDE, guardRunScored, summarizeRuns);
const yTuning = build(TUNING, YIELDS, selfYieldRunScored, summarizeYields), yHeldOut = build(HELD_OUT, YIELDS, selfYieldRunScored, summarizeYields);
const results = { format: 'hyperbolic-hall-guard/1', thresholds: THRESHOLDS, tuning: tuning.group, held_out: heldOut.group, selfyield: { tuning: yTuning.group, held_out: yHeldOut.group } };
const bare = ({ scenarios, all }) => ({ scenarios, all }), stats = {};
for (const [lane, src] of [['guard', { ...tuning.stats, ...heldOut.stats }], ['selfyield', { ...yTuning.stats, ...yHeldOut.stats }]]) for (const [id, s] of Object.entries(src)) (stats[id] = stats[id] || {})[lane] = s;
const summary = { format: 'hyperbolic-hall-guard-summary/1', thresholds: THRESHOLDS, guard: { tuning: bare(tuning.group), held_out: bare(heldOut.group) },
  selfyield: { tuning: bare(yTuning.group), held_out: bare(yHeldOut.group) }, stats };
mkdirSync(new URL('data/guard/', HERE), { recursive: true });
writeFileSync(new URL('data/guard/results.json', HERE), JSON.stringify(results, null, 1) + '\n');
writeFileSync(new URL('data/guard/summary.json', HERE), JSON.stringify(summary, null, 1) + '\n');

console.log('C Claude alone, M MPC alone, G guard, S self yield; over: minutes above 27.0 C; means per run. Window ' + THRESHOLDS.window_min + ' min, ' + THRESHOLDS.steps + ' step, margin ' + THRESHOLDS.margin_c + ' C, horizon ' + THRESHOLDS.horizon_min + ' min.');
printGuard('GUARD, tuning scenarios (thresholds were picked on these runs)', tuning.group);
printGuard('GUARD, held out scenarios', heldOut.group);
printYield('SELF YIELD, the eight scenarios', yTuning.group);
printYield('SELF YIELD, held out scenarios', yHeldOut.group);
