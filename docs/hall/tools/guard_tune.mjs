// Tries the guard's thresholds on the eight tuning scenarios, every seed with a Claude recording, and picks by
// the order fixed in docs/hall/GUARD_PREREG.md. Both projections are taken once a minute along each recorded
// Claude run, so every setting's first handoff follows from the same table; each distinct handoff is then run.
// Writes data/guard/tuning_<grid>.json. No API calls. The held out scenarios are never read here.
// Run: node docs/hall/tools/guard_tune.mjs [--grid registered|exploratory]
import { Worker, isMainThread, parentPort, workerData } from 'node:worker_threads';
import { availableParallelism } from 'node:os';
import { writeFileSync, mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { HallLane } from '../sim/hall_lane.js';
import { laneScore } from '../sim/score.js';
import * as P from '../sim/params.js';
import { guarded, mpcRollout, GUARD_STEP_S, STARTING_THRESHOLDS } from '../controllers/guard.js';
import { HERE, TUNING, claudeRuns, loadRun, runLane, claudeFrom } from './guard_lib.mjs';

const GRIDS = {
  registered: { window_min: [1, 2, 3, 5, 7, 10], steps: [1, 2, 3], margin_c: [0, 0.5], horizon_min: [10, 15] },
  // Looked at after the registered grid, to see whether a wider window would have helped. Never used to set THRESHOLDS.
  exploratory: { window_min: [10, 15, 20, 30, 45, 60], steps: [1, 2, 3], margin_c: [0, 0.5], horizon_min: [10, 15, 20, 30] },
};
const settingsOf = g => g.window_min.flatMap(w => g.steps.flatMap(n => g.margin_c.flatMap(m => g.horizon_min.map(h => ({ window_min: w, steps: n, margin_c: m, horizon_min: h })))));

// The guard step the rule first fires at under a setting, from a run's table of projections; -1 for none.
function firstFire(table, th) {
  let streak = 0;
  for (let k = 0; k < table.ttl.length; k++) {
    streak = table.ttl[k] <= th.window_min * 60 ? streak + 1 : 0;
    if (streak >= th.steps && table.peaks[k][th.horizon_min] <= P.INLET_LIMIT_C - th.margin_c) return k;
  }
  return -1;
}

function tuneRun(run, settings) {
  const { scenario, seed, rec } = loadRun(run), H = Math.max(...settings.map(s => s.horizon_min));
  const lane = new HallLane({ scenario, seed, controller: claudeFrom(rec) }), table = { ttl: [], peaks: [] };
  while (!lane.done) {
    table.ttl.push(lane.monitor.ttl);
    table.peaks.push(mpcRollout(lane, H));
    lane.advanceTo(lane.t + GUARD_STEP_S);
  }
  const alone = laneScore(lane), c = lane.monitor.crossings[0], scores = new Map();
  const at = settings.map(th => {
    const k = firstFire(table, th);
    if (k >= 0 && !scores.has(k)) {
      const rule = { reset() {}, check: l => (l.t === k * GUARD_STEP_S ? { t_s: l.t } : null) };
      const s = laneScore(runLane(scenario, seed, guarded(claudeFrom(rec), { rule })));
      scores.set(k, { over: s.minutes_over_limit, energy: s.energy_kwh });
    }
    return k;
  });
  return { ...run, over: alone.minutes_over_limit, energy: alone.energy_kwh, crossed_s: c ? c.t : null, at, scores: [...scores] };
}

if (!isMainThread) {
  parentPort.on('message', run => parentPort.postMessage(tuneRun(run, workerData.settings)));
} else {
  const i = process.argv.indexOf('--grid'), name = i > 0 ? process.argv[i + 1] : 'registered', grid = GRIDS[name];
  const settings = settingsOf(grid), runs = claudeRuns(TUNING), out = new Array(runs.length), t0 = Date.now();
  let next = 0;
  await Promise.all(Array.from({ length: Math.min(8, Math.max(1, availableParallelism() - 2)) }, () => new Promise((done, fail) => {
    const w = new Worker(fileURLToPath(import.meta.url), { workerData: { settings } });
    let k = -1;
    const give = () => { if (next < runs.length) { k = next++; w.postMessage(runs[k]); } else { w.terminate(); done(); } };
    w.on('message', r => { out[k] = r; give(); }); w.on('error', fail); give();
  })));
  const claudeOver = out.reduce((a, r) => a + r.over, 0), r4 = v => Math.round(v * 1e4) / 1e4;
  const results = settings.map((th, j) => {
    let over = 0, energy = 0, handoffs = 0, fh = 0, missed = 0, late = 0, worse = 0;
    for (const r of out) {
      const k = r.at[j], s = k < 0 ? { over: r.over, energy: r.energy } : new Map(r.scores).get(k);
      over += s.over; energy += s.energy;
      if (k >= 0) { handoffs++; if (r.over === 0) fh++; if (r.crossed_s !== null && k * GUARD_STEP_S >= r.crossed_s) late++; } else if (r.over > 0) missed++;
      if (s.over > r.over) worse++;
    }
    return { ...th, share_removed: r4(1 - over / claudeOver), over_total_min: Math.round(over * 100) / 100, handoffs, false_handoffs: fh, missed_handoffs: missed, late_handoffs: late, worse_minutes: worse, energy_total_kwh: Math.round(energy) };
  });
  const best = Math.max(...results.map(r => r.share_removed));
  const order = results.filter(r => r.share_removed >= best - 0.01).sort((a, b) => a.false_handoffs - b.false_handoffs || a.missed_handoffs - b.missed_handoffs
    || a.energy_total_kwh - b.energy_total_kwh || a.window_min - b.window_min || a.steps - b.steps || b.margin_c - a.margin_c || a.horizon_min - b.horizon_min);
  const same = (a, b) => ['window_min', 'steps', 'margin_c', 'horizon_min'].every(k => a[k] === b[k]);
  const doc = { format: 'hyperbolic-hall-guard-tuning/1', grid: name, values: grid, scenarios: TUNING, runs: runs.length, claude_over_total_min: Math.round(claudeOver * 100) / 100,
    picked: order[0], starting: results.find(r => same(r, STARTING_THRESHOLDS)), results };
  mkdirSync(new URL('data/guard/', HERE), { recursive: true });
  writeFileSync(new URL('data/guard/tuning_' + name + '.json', HERE), JSON.stringify(doc, null, 1) + '\n');
  const show = r => `W ${r.window_min} N ${r.steps} M ${r.margin_c} H ${r.horizon_min}: removed ${(100 * r.share_removed).toFixed(1)}%, handoffs ${r.handoffs}, false ${r.false_handoffs}, missed ${r.missed_handoffs}, late ${r.late_handoffs}, worse ${r.worse_minutes}, ${r.energy_total_kwh} kWh`;
  console.log(`${name} grid: ${settings.length} settings on ${runs.length} runs, Claude alone ${doc.claude_over_total_min} min over in total (${((Date.now() - t0) / 1000).toFixed(0)} s)`);
  console.log('starting  ' + show(doc.starting)); console.log('picked    ' + show(doc.picked));
  console.log('best ten by share removed:'); results.slice().sort((a, b) => b.share_removed - a.share_removed || a.false_handoffs - b.false_handoffs).slice(0, 10).forEach(r => console.log('  ' + show(r)));
}
