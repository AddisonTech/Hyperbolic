// Recovery estimate error, estimated minus actual, over the eight scenarios, five lanes and every seed on disk:
// rule based, PID and MPC on seeds 1 to 30, Claude and Hybrid on each recorded seed. Reports the monitor's
// estimate (sim/monitor.js, which the recordings' scores hold and which must not change) and the display
// estimator (h2h/recovery.js) side by side.
//   node docs/hall/tools/recovery_eval.mjs [--find EST ACT] [--write]
import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import { Lane } from '../sim/lane.js';
import { makeController } from '../h2h/core.js';
import { RecoveryEstimator, estimatorInput, errorStats } from '../h2h/recovery.js';

const HERE = new URL('../', import.meta.url);
const json = p => JSON.parse(readFileSync(new URL(p, HERE), 'utf8'));
const LANE_IDS = ['rule', 'pid', 'mpc', 'claude', 'hybrid']; // the locked figures are over these
const DIR = { claude: 'data/claude_scenarios/', hybrid: 'data/hybrid_scenarios/' };

export function runs() {
  const out = [];
  for (const id of json('faults/index.json').scenarios) {
    const scenario = json('faults/' + id + '.json');
    for (const L of LANE_IDS) {
      for (let seed = 1; seed <= 30; seed++) {
        let rec = null;
        if (DIR[L]) { const u = new URL(DIR[L] + id + '_seed' + seed + '.json', HERE); if (!existsSync(u)) continue; rec = JSON.parse(readFileSync(u, 'utf8')); }
        out.push({ scenario, lane: L, seed, rec });
      }
    }
  }
  return out;
}

// One run, stepping 5 s at a time so the display estimator sees every step the monitor sees.
export function evaluate({ scenario, lane: L, seed, rec }) {
  const lane = new Lane({ scenario, seed, controller: makeController(L, rec) });
  const est = new RecoveryEstimator();
  while (!lane.done) { lane.advanceTo(lane.t + 5); est.update(estimatorInput(lane)); }
  const mon = lane.monitor.episodes.filter(e => e.est_s !== null && e.actual_s !== null)
    .map(e => ({ at: e.est_at, est: e.est_s / 60, act: e.actual_s / 60, err: (e.est_s - e.actual_s) / 60, fwd: e.est_s > 0 }));
  const monOpen = lane.monitor.episodes.filter(e => e.est_s !== null && e.actual_s === null).length;
  const disp = est.closed().map(e => ({ at: e.at, est: e.est_s / 60, act: e.actual_s / 60, err: (e.est_s - e.actual_s) / 60, lo: e.lo_s / 60, hi: e.hi_s === null ? null : e.hi_s / 60, conf: e.confidence, basis: e.basis, fwd: e.basis !== 'at target' }));
  return { scenario: scenario.id, lane: L, seed, mon, monOpen, disp, dispOpen: est.open().length, lane_: lane, est_: est };
}

// Error figures, in minutes, overall and per scenario: every estimate that closed, and the forward ones only
// (made while the hall was still above its target, so not a plain 0 at the target).
const KEYS = { monitor: ['mon', false], monitor_forward: ['mon', true], display: ['disp', false], display_forward: ['disp', true] };
export function summarize(all) {
  const out = { overall: {}, scenarios: {} };
  for (const [name, [key, fwd]] of Object.entries(KEYS)) {
    const per = {};
    for (const r of all) (per[r.scenario] ||= []).push(...r[key].filter(e => !fwd || e.fwd).map(e => e.err));
    out.overall[name] = errorStats(Object.values(per).flat());
    for (const [id, v] of Object.entries(per)) (out.scenarios[id] ||= {})[name] = errorStats(v);
  }
  out.overall.monitor.never_closed = all.reduce((a, r) => a + r.monOpen, 0);
  out.overall.display.never_closed = all.reduce((a, r) => a + r.dispOpen, 0);
  return out;
}

export function evaluateAll(filter) {
  return runs().filter(r => !filter || filter(r)).map(r => { const e = evaluate(r); delete e.lane_; delete e.est_; return e; });
}

const f2 = v => v.toFixed(2);
if (process.argv[1] && process.argv[1].endsWith('recovery_eval.mjs')) {
  const find = process.argv.indexOf('--find');
  const all = evaluateAll();
  if (find > 0) {
    const want = +process.argv[find + 1], act = +process.argv[find + 2];
    for (const r of all) for (const e of r.mon) if (Math.abs(e.est - want) < 0.05 && Math.abs(e.act - act) < 0.05)
      console.log('found', r.scenario, r.lane, 'seed', r.seed, 'estimate made at minute', (e.at / 60).toFixed(2), 'est', e.est.toFixed(2), 'actual', e.act.toFixed(2));
  }
  const S = summarize(all);
  const TITLES = { monitor: 'Monitor estimate (replayed, unchanged), all', monitor_forward: 'Monitor estimate, forward only (made above the target)',
    display: 'Display estimate, all', display_forward: 'Display estimate, forward only (made above the target)' };
  for (const name of Object.keys(KEYS)) {
    const s = S.overall[name];
    console.log('\n' + TITLES[name] + ': n ' + s.n + ', signed median ' + f2(s.median) + ' min; |error| mean ' + f2(s.meanAbs) + ', median ' + f2(s.medianAbs) + ', p90 ' + f2(s.p90abs) + '; worst ' + f2(s.worst) + ' min' + (s.never_closed !== undefined ? '; estimates never closed: ' + s.never_closed : ''));
    for (const [id, v] of Object.entries(S.scenarios)) { const t = v[name]; console.log('  ' + id.padEnd(20) + ' n ' + String(t.n).padStart(4) + '  signed median ' + f2(t.median).padStart(7) + '  |error| mean ' + f2(t.meanAbs).padStart(6) + ' median ' + f2(t.medianAbs).padStart(6) + ' p90 ' + f2(t.p90abs).padStart(6) + '  worst ' + f2(t.worst).padStart(7)); }
  }
  if (process.argv.includes('--write')) {
    const r3 = v => Math.round(v * 1000) / 1000, clean = o => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, typeof v === 'number' ? r3(v) : v]));
    const doc = { note: 'Recovery estimate error in minutes, estimated minus actual: every lane, every seed (rule based, PID, MPC on seeds 1 to 30; Claude and Hybrid on each recorded seed). monitor: the estimate the scores and recordings hold (sim/monitor.js, unchanged). display: the page estimate (h2h/recovery.js). _forward: only estimates made while the hall was above its target.',
      written_by: 'docs/hall/tools/recovery_eval.mjs --write', overall: {}, scenarios: {} };
    for (const [k, v] of Object.entries(S.overall)) doc.overall[k] = clean(v);
    for (const [id, v] of Object.entries(S.scenarios)) doc.scenarios[id] = Object.fromEntries(Object.entries(v).map(([k, x]) => [k, clean(x)]));
    writeFileSync(new URL('data/stats/recovery.json', HERE), JSON.stringify(doc, null, 1) + '\n');
    console.log('\nwrote data/stats/recovery.json');
  }
}
