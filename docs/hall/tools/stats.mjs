// Statistics for the controllers: every scenario, every controller, over seeds 1 to 30 (each seed varies the
// load noise; the fault timing is the scenario's, the same in every run). Writes docs/hall/data/stats/live.json
// with each metric's mean, standard deviation, range and worst case, and the number of runs behind them.
// Recorded lanes (Claude, Hybrid) are added by docs/hall/tools/recorded_stats.mjs from their recordings.
// Run: node docs/hall/tools/stats.mjs [--seeds 30]
import { readFileSync, writeFileSync } from 'node:fs';
import { Lane } from '../sim/lane.js';
import { laneScore } from '../sim/score.js';
import { ruleBased } from '../controllers/rule.js';
import { pid } from '../controllers/pid.js';
import { mpc } from '../controllers/mpc.js';
import { summarize, METRICS } from './stats_lib.mjs';

const arg = process.argv.indexOf('--seeds');
const SEEDS = arg > 0 ? +process.argv[arg + 1] : 30;
const read = p => JSON.parse(readFileSync(new URL(p, import.meta.url), 'utf8'));
const ids = read('../faults/index.json').scenarios;
const out = { format: 'hyperbolic-hall-stats/1', kind: 'live simulation', seeds: [1, SEEDS], metrics: METRICS, scenarios: {} };
const t0 = Date.now();
for (const id of ids) {
  const sc = read('../faults/' + id + '.json');
  out.scenarios[id] = {};
  for (const mk of [ruleBased, pid, mpc]) {
    const runs = [];
    let ctrl;
    for (let seed = 1; seed <= SEEDS; seed++) {
      ctrl = mk();
      runs.push(laneScore(new Lane({ scenario: sc, seed, controller: ctrl }).runSync()));
    }
    out.scenarios[id][ctrl.id] = summarize(runs);
  }
}
writeFileSync(new URL('../data/stats/live.json', import.meta.url), JSON.stringify(out, null, 1) + '\n');
console.log('wrote data/stats/live.json:', ids.length, 'scenarios x 3 controllers x', SEEDS, 'seeds in', ((Date.now() - t0) / 1000).toFixed(1), 's');
