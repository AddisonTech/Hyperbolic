// Runs the oracle of docs/hall/ORACLE_PREREG.md on all eleven scenarios over a range of seeds, against MPC alone on
// the same scenario and seed. Writes <out>/<name>.json (per run, per scenario and overall: energy saved, safety,
// what was picked) and <out>/<name>_calls.json (every call: every option tried, the one picked and why).
// Runs (scenario, seed) jobs on worker threads. Prints the wall time; the files carry no times, so two runs of
// the same set can be compared byte for byte.
//   node docs/hall/tools/oracle_run.mjs [--seeds 1-5] [--exploratory] [--out docs/hall/data/oracle]
// --exploratory: the doubled limits (EXPLORATORY_GRID), labeled exploratory in its files; not part of the reading.
import { writeFileSync, mkdirSync } from 'node:fs';
import { availableParallelism } from 'node:os';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { Worker, isMainThread, parentPort, workerData } from 'node:worker_threads';
import { oracleRun, REGISTERED_GRID, EXPLORATORY_GRID } from '../controllers/oracle.js';
import { SCENARIOS, mpcAlone } from './advisor_lib.mjs';
import { loadScenario } from './replay_lib.mjs';

const r2 = v => Math.round(v * 100) / 100, r3 = v => Math.round(v * 1000) / 1000;

// The kind of a suggestion, for counting what the oracle picked.
export function kindOf(s) {
  if (s.precool) return 'precool';
  const p = [];
  if (s.setpoint_offset_c) p.push('setpoint ' + (s.setpoint_offset_c > 0 ? 'up' : 'down'));
  if (s.fan_bias_pct) p.push('fan ' + (s.fan_bias_pct > 0 ? 'up' : 'down'));
  return p.join(' and ');
}
const label = s => (s.precool ? 'precool' : 'setpoint ' + (s.setpoint_offset_c > 0 ? '+' : '') + s.setpoint_offset_c + ' C, fan ' + (s.fan_bias_pct > 0 ? '+' : '') + s.fan_bias_pct);

function job({ id, seed, exploratory }) {
  const sc = loadScenario(id), a = mpcAlone(id, seed), t0 = Date.now();
  const r = oracleRun(sc, seed, a.score, exploratory ? EXPLORATORY_GRID : REGISTERED_GRID);
  const picks = r.oracle.calls.filter(c => c.picked).map(c => c.picked);
  return {
    ms: Date.now() - t0,
    run: { scenario: id, seed, energy_kwh: r.score.energy_kwh, energy_mpc_kwh: a.score.energy_kwh, saved_pct: r3(100 * (1 - r.energy / a.lane.sim.energy.total)),
      minutes_over: r.score.minutes_over_limit, minutes_over_mpc: a.score.minutes_over_limit, peak_c: r.score.peak_inlet_c, peak_mpc_c: a.score.peak_inlet_c,
      safe: r.score.minutes_over_limit <= a.score.minutes_over_limit && r.score.peak_inlet_c <= a.score.peak_inlet_c,
      calls: r.oracle.calls.length, picked: picks.length, picks: picks.map(label), unrounded: { energy: r.energy, energy_mpc: a.lane.sim.energy.total } },
    calls: r.oracle.calls,
  };
}

async function main() {
  const arg = (k, d) => { const i = process.argv.indexOf(k); return i > 0 ? process.argv[i + 1] : d; };
  const [s0, s1] = arg('--seeds', '1-5').split('-').map(Number), exploratory = process.argv.includes('--exploratory');
  if (!(s0 >= 1 && s1 >= s0 && s1 <= 30)) throw new Error('--seeds must be a range within 1-30');
  const out = pathToFileURL(resolve(arg('--out', 'docs/hall/data/oracle')) + '/');
  const name = exploratory ? 'exploratory_doubled_limits' : 'oracle';
  const jobs = [];
  for (let seed = s0; seed <= s1; seed++) for (const id of SCENARIOS) jobs.push({ id, seed, exploratory });
  const t0 = Date.now(), done = new Map();
  let next = 0;
  const worker = async () => {
    while (next < jobs.length) {
      const j = jobs[next++];
      const res = await new Promise((ok, bad) => { const w = new Worker(new URL(import.meta.url), { workerData: j }); w.on('message', ok); w.on('error', bad); });
      done.set(j.id + ':' + j.seed, res);
      if (done.size % 11 === 0 || done.size === jobs.length) console.log('  ' + done.size + ' of ' + jobs.length + ' runs, ' + ((Date.now() - t0) / 60000).toFixed(1) + ' min');
    }
  };
  await Promise.all(Array.from({ length: Math.min(jobs.length, Math.max(1, availableParallelism() - 2)) }, worker));
  const wall = (Date.now() - t0) / 60000;

  const runs = jobs.map(j => done.get(j.id + ':' + j.seed).run);
  const kinds = {}, options = {};
  for (const j of jobs) for (const c of done.get(j.id + ':' + j.seed).calls) if (c.picked) { kinds[kindOf(c.picked)] = (kinds[kindOf(c.picked)] || 0) + 1; options[label(c.picked)] = (options[label(c.picked)] || 0) + 1; }
  const summary = rs => {
    const e = rs.reduce((a, r) => a + r.unrounded.energy, 0), em = rs.reduce((a, r) => a + r.unrounded.energy_mpc, 0), sv = rs.map(r => r.saved_pct);
    return { runs: rs.length, saved_pct: r3(100 * (1 - e / em)), saved_pct_min: Math.min(...sv), saved_pct_max: Math.max(...sv), mean_energy_kwh: r2(e / rs.length), mean_energy_mpc_kwh: r2(em / rs.length),
      unsafe_runs: rs.filter(r => !r.safe).length, calls: rs.reduce((a, r) => a + r.calls, 0), picked: rs.reduce((a, r) => a + r.picked, 0), runs_with_no_pick: rs.filter(r => !r.picked).length };
  };
  const per = Object.fromEntries(SCENARIOS.map(id => [id, summary(runs.filter(r => r.scenario === id))]));
  const total = summary(runs);
  const res = { format: 'hyperbolic-hall-oracle/1', prereg: 'docs/hall/ORACLE_PREREG.md', ...(exploratory ? { exploratory: 'EXPLORATORY, not part of the reading: setpoint and fan limits doubled' } : {}),
    grid_options: (exploratory ? EXPLORATORY_GRID : REGISTERED_GRID).length, seeds: [s0, s1], look_ahead: 'to the end of the run',
    total, picked_by_kind: kinds, picked_by_option: Object.fromEntries(Object.entries(options).sort((a, b) => b[1] - a[1])),
    nothing_to_save: SCENARIOS.filter(id => per[id].picked === 0), scenarios: per, runs: runs.map(({ unrounded, ...r }) => r) };
  mkdirSync(out, { recursive: true });
  writeFileSync(new URL(name + '.json', out), JSON.stringify(res, null, 1) + '\n');
  writeFileSync(new URL(name + '_calls.json', out), '{"format":"hyperbolic-hall-oracle-calls/1",' + (exploratory ? '"exploratory":"EXPLORATORY, not part of the reading",' : '')
    + '"option_fields":["offset_c","bias_pct","precool","energy_kwh","minutes_over","peak_c","safe"],"runs":[\n'
    + jobs.map(j => JSON.stringify({ scenario: j.id, seed: j.seed, calls: done.get(j.id + ':' + j.seed).calls })).join(',\n') + '\n]}\n');

  console.log((exploratory ? 'EXPLORATORY (doubled limits, not part of the reading): ' : '') + 'seeds ' + s0 + ' to ' + s1 + ', ' + runs.length + ' runs, wall time ' + wall.toFixed(1) + ' min');
  console.log('scenario              saved (mean, range over seeds)        picks/calls  unsafe');
  for (const id of SCENARIOS) { const p = per[id]; console.log('  ' + id.padEnd(20) + (p.saved_pct.toFixed(3) + '%').padStart(9) + ('(' + p.saved_pct_min.toFixed(3) + ' to ' + p.saved_pct_max.toFixed(3) + ')').padStart(22) + (p.picked + '/' + p.calls).padStart(13) + String(p.unsafe_runs).padStart(8)); }
  console.log('  ' + 'all eleven'.padEnd(20) + (total.saved_pct.toFixed(3) + '%').padStart(9) + ('(' + total.saved_pct_min.toFixed(3) + ' to ' + total.saved_pct_max.toFixed(3) + ')').padStart(22) + (total.picked + '/' + total.calls).padStart(13) + String(total.unsafe_runs).padStart(8));
  console.log('picked by kind: ' + JSON.stringify(kinds));
  console.log('nothing to save: ' + (res.nothing_to_save.join(', ') || 'none'));
  process.exit(total.unsafe_runs ? 1 : 0);
}

if (isMainThread) await main();
else parentPort.postMessage(job(workerData));
