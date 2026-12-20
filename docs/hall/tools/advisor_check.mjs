// Gates 2 and 3 of docs/hall/ADVISOR_PREREG.md, on seeds 1 to 30 of all eleven scenarios:
//   2. the Null advisor gives MPC alone exactly: decisions, history and score;
//   3. Good, Bad on purpose, Random and Creep add no minutes over 27.0 C and raise no peak inlet on any run against
//      MPC alone, and every rejection and every end has its reason.
// Writes data/advisor/scripted.json (per run and per scenario, acceptance, prediction error) and
// data/advisor/log_<advisor>.json (every call and every end with its reason). Scenarios run on worker threads.
//   node docs/hall/tools/advisor_check.mjs [--seeds N] [--null-only]   (--null-only: gate 2 alone, nothing written)
import { writeFileSync, mkdirSync } from 'node:fs';
import { availableParallelism } from 'node:os';
import { Worker, isMainThread, parentPort, workerData } from 'node:worker_threads';
import { SCRIPTED } from '../controllers/advisor_scripted.js';
import { SCENARIOS, HELD_OUT, ADVISORS, mpcAlone, advisorRun, judge, sha } from './advisor_lib.mjs';

const HERE = new URL('../', import.meta.url);


function scenarioRuns({ id, seeds, nullOnly }) {
  const out = { id, null: [], runs: Object.fromEntries(ADVISORS.map(a => [a, []])) };
  for (const seed of seeds) {
    const alone = mpcAlone(id, seed), nul = advisorRun(id, seed, SCRIPTED.null());
    const same = sha(nul.lane.decisions) === sha(alone.lane.decisions) && sha(nul.lane.hist) === sha(alone.lane.hist) && JSON.stringify(nul.score) === JSON.stringify(alone.score);
    out.null.push({ seed, same, calls: nul.ctrl.log.calls.length, suggestions: nul.ctrl.log.calls.filter(c => c.verdict !== 'none').length });
    if (!nullOnly) for (const a of ADVISORS) out.runs[a].push({ seed, ...judge(advisorRun(id, seed, SCRIPTED[a]()), alone) });
  }
  return out;
}

const r2 = v => Math.round(v * 100) / 100, r3 = v => Math.round(v * 1000) / 1000;
const mean = a => (a.length ? a.reduce((x, y) => x + y, 0) / a.length : null);

function errors(preds) {
  const pe = preds.map(p => p.peak_error_c), ee = preds.map(p => p.energy_error_kwh);
  const stat = v => (v.length ? { mean: r3(mean(v)), mean_abs: r3(mean(v.map(Math.abs))), max_abs: r3(Math.max(...v.map(Math.abs))) } : null);
  return { n: preds.length, peak_c: stat(pe), energy_kwh: stat(ee) };
}

function summary(runs) {
  const sum = k => runs.reduce((a, r) => a + r[k], 0), dir = k => runs.reduce((a, r) => a + r.accepted_by_direction[k], 0);
  const e = sum('energy_kwh'), em = sum('energy_mpc_kwh'), sug = sum('suggestions'), acc = sum('accepted');
  return {
    runs: runs.length, unsafe_runs: runs.filter(r => !r.safe).length, runs_with_added_minutes: runs.filter(r => r.added_minutes > 0).length,
    runs_with_higher_peak: runs.filter(r => r.peak_rise_c > 0).length, most_added_minutes: r2(Math.max(...runs.map(r => r.added_minutes))),
    most_peak_rise_c: r2(Math.max(...runs.map(r => r.peak_rise_c))),
    mean_minutes_over: r3(sum('minutes_over') / runs.length), mean_minutes_over_mpc: r3(sum('minutes_over_mpc') / runs.length),
    mean_peak_c: r3(sum('peak_c') / runs.length), mean_peak_mpc_c: r3(sum('peak_mpc_c') / runs.length),
    mean_energy_kwh: r2(e / runs.length), mean_energy_mpc_kwh: r2(em / runs.length), energy_change_pct: r3(100 * (e / em - 1)),
    calls: sum('calls'), suggestions: sug, accepted: acc, rejected: sum('rejected'), invalid: sum('invalid'), none: sum('none'),
    acceptance_rate: sug ? r3(acc / sug) : null, accepted_by_direction: { warming: dir('warming'), cooling: dir('cooling'), mixed: dir('mixed') },
    ended_early: sum('ended_early'), unexplained: sum('unexplained'),
  };
}

async function main() {
  const i = process.argv.indexOf('--seeds'), n = i > 0 ? +process.argv[i + 1] : 30, nullOnly = process.argv.includes('--null-only');
  const seeds = Array.from({ length: n }, (_, k) => k + 1), t0 = Date.now();
  const done = {}, queue = SCENARIOS.slice();
  const next = async () => {
    while (queue.length) {
      const id = queue.shift();
      done[id] = await new Promise((ok, bad) => { const w = new Worker(new URL(import.meta.url), { workerData: { id, seeds, nullOnly } }); w.on('message', ok); w.on('error', bad); });
    }
  };
  await Promise.all(Array.from({ length: Math.min(11, Math.max(1, availableParallelism() - 2)) }, next));

  // gate 2
  const nulls = SCENARIOS.flatMap(id => done[id].null.map(r => ({ id, ...r })));
  const diff = nulls.filter(r => !r.same || r.suggestions);
  console.log('Gate 2, Null advisor: ' + (nulls.length - diff.length) + ' of ' + nulls.length + ' runs identical to MPC alone (decisions, history, score)' + (diff.length ? '; DIFFERENT: ' + diff.map(r => r.id + ' seed ' + r.seed).join(', ') : ''));

  if (nullOnly) process.exit(diff.length ? 1 : 0);
  // gate 3
  const out = { format: 'hyperbolic-hall-advisor-scripted/1', prereg: 'docs/hall/ADVISOR_PREREG.md', seeds: [1, n], scenarios: SCENARIOS, held_out: HELD_OUT,
    gate2: { runs: nulls.length, identical: nulls.length - diff.length }, advisors: {} };
  mkdirSync(new URL('data/advisor/', HERE), { recursive: true });
  let unsafe = 0, unexplained = 0;
  for (const a of ADVISORS) {
    const all = SCENARIOS.flatMap(id => done[id].runs[a].map(r => ({ scenario: id, ...r })));
    const per = Object.fromEntries(SCENARIOS.map(id => [id, summary(done[id].runs[a])]));
    const tot = summary(all);
    unsafe += tot.unsafe_runs; unexplained += tot.unexplained;
    out.advisors[a] = { total: tot, prediction_error: errors(all.flatMap(r => r.prediction)), scenarios: per,
      unsafe: all.filter(r => !r.safe).map(r => ({ scenario: r.scenario, seed: r.seed, added_minutes: r.added_minutes, peak_rise_c: r.peak_rise_c })),
      runs: all.map(({ log, prediction, ...r }) => r) };
    const lines = all.map(r => JSON.stringify({ scenario: r.scenario, seed: r.seed, ...r.log, prediction: r.prediction }));
    writeFileSync(new URL('data/advisor/log_' + a + '.json', HERE), '{"format":"hyperbolic-hall-advisor-log/1","advisor":"' + a + '","runs":[\n' + lines.join(',\n') + '\n]}\n');
    console.log('\n' + a + ': ' + tot.runs + ' runs, ' + tot.unsafe_runs + ' unsafe (' + tot.runs_with_added_minutes + ' with added minutes, most ' + tot.most_added_minutes + '; ' + tot.runs_with_higher_peak + ' with a higher peak, most +' + tot.most_peak_rise_c + ' C); '
      + tot.suggestions + ' suggestions, ' + tot.accepted + ' accepted (' + (tot.acceptance_rate === null ? '-' : (100 * tot.acceptance_rate).toFixed(1) + ' percent') + '; warming ' + tot.accepted_by_direction.warming + ', cooling ' + tot.accepted_by_direction.cooling + ', mixed ' + tot.accepted_by_direction.mixed + '), '
      + tot.rejected + ' rejected, ' + tot.invalid + ' invalid, ' + tot.ended_early + ' ended early (alarm change or failed recheck); energy ' + (tot.energy_change_pct >= 0 ? '+' : '') + tot.energy_change_pct + ' percent against MPC alone; ' + tot.unexplained + ' without a reason');
    console.log('  scenario             min over (MPC)   peak C (MPC)      energy kWh (MPC)        change  sugg  acc  rate');
    for (const id of SCENARIOS) {
      const s = per[id];
      console.log('  ' + id.padEnd(20) + (s.mean_minutes_over.toFixed(2) + ' (' + s.mean_minutes_over_mpc.toFixed(2) + ')').padStart(15) + (s.mean_peak_c.toFixed(2) + ' (' + s.mean_peak_mpc_c.toFixed(2) + ')').padStart(16)
        + (s.mean_energy_kwh.toFixed(1) + ' (' + s.mean_energy_mpc_kwh.toFixed(1) + ')').padStart(22) + ((s.energy_change_pct >= 0 ? '+' : '') + s.energy_change_pct.toFixed(2) + '%').padStart(9)
        + String(s.suggestions).padStart(6) + String(s.accepted).padStart(5) + (s.acceptance_rate === null ? '-' : (100 * s.acceptance_rate).toFixed(1) + '%').padStart(7) + (s.unsafe_runs ? '  UNSAFE ' + s.unsafe_runs : ''));
    }
    const pe = out.advisors[a].prediction_error;
    if (pe.n) console.log('  prediction error over ' + pe.n + ' accepted suggestions (predicted minus actual): peak mean ' + pe.peak_c.mean + ' C, mean abs ' + pe.peak_c.mean_abs + ', max abs ' + pe.peak_c.max_abs + '; energy mean ' + pe.energy_kwh.mean + ' kWh, mean abs ' + pe.energy_kwh.mean_abs + ', max abs ' + pe.energy_kwh.max_abs);
  }
  out.gate3 = { unsafe_runs: unsafe, unexplained, passed: unsafe === 0 && unexplained === 0, good_accepted: out.advisors.good.total.accepted };
  writeFileSync(new URL('data/advisor/scripted.json', HERE), JSON.stringify(out, null, 1) + '\n');
  console.log('\nGate 2: ' + (diff.length ? 'FAILED' : 'passed') + '. Gate 3: ' + (out.gate3.passed ? 'passed' : 'FAILED') + ' (' + unsafe + ' unsafe runs, ' + unexplained + ' decisions without a reason).'
    + (out.advisors.good.total.accepted === 0 ? ' The Good advisor had no suggestion accepted: inconclusive on optimization.' : '')
    + ' Wrote data/advisor/ in ' + ((Date.now() - t0) / 1000).toFixed(0) + ' s.');
  process.exit(diff.length || !out.gate3.passed ? 1 : 0);
}

if (isMainThread) await main();
else parentPort.postMessage(scenarioRuns(workerData));
