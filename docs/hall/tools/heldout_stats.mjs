// Statistics on the held out scenarios, in the form of data/stats/live.json and recorded.json: Rule based, PID
// and MPC over seeds 1 to 30, and the Claude recordings with their real sample counts. Writes
// data/stats/heldout.json. Guard and Self yield are in data/guard/summary.json (tools/guard_check.mjs).
// Run: node docs/hall/tools/heldout_stats.mjs
import { readFileSync, writeFileSync, readdirSync, existsSync } from 'node:fs';
import { HallLane } from '../sim/hall_lane.js';
import { laneScore } from '../sim/score.js';
import { ruleBased } from '../controllers/rule.js';
import { pid } from '../controllers/pid.js';
import { mpc } from '../controllers/mpc.js';
import { summarize, METRICS } from './stats_lib.mjs';

const HERE = new URL('../', import.meta.url), SEEDS = 30;
const read = p => JSON.parse(readFileSync(new URL(p, HERE), 'utf8'));
const RECORDED = { claude: 'data/claude_scenarios/' };
const out = { format: 'hyperbolic-hall-stats/1', kind: 'held out scenarios: live simulation, and recorded Claude decisions with their own n', seeds: [1, SEEDS], metrics: METRICS, scenarios: {} };
for (const id of read('faults_heldout/index.json').scenarios) {
  const scenario = read('faults_heldout/' + id + '.json'), row = out.scenarios[id] = {};
  for (const mk of [ruleBased, pid, mpc]) {
    const runs = Array.from({ length: SEEDS }, (_, i) => laneScore(new HallLane({ scenario, seed: i + 1, controller: mk() }).runSync()));
    row[mk().id] = summarize(runs);
  }
  for (const [lane, dir] of Object.entries(RECORDED)) {
    const u = new URL(dir, HERE), files = existsSync(u) ? readdirSync(u).filter(f => f.startsWith(id + '_seed')) : [];
    const recs = files.map(f => read(dir + f)).sort((a, b) => a.seed - b.seed);
    if (recs.length) row[lane] = { ...summarize(recs.map(r => r.score)), seeds: recs.map(r => r.seed), cost_usd: Math.round(recs.reduce((a, r) => a + r.cost_usd, 0) * 100) / 100 };
  }
  for (const [k, v] of Object.entries(row)) console.log(id.padEnd(20), k.padEnd(9), 'n', String(v.n).padStart(2), ' over', v.minutes_over_limit.mean.toFixed(2), '(max ' + v.minutes_over_limit.max.toFixed(2) + ')', ' peak', v.peak_inlet_c.mean.toFixed(2), '(max ' + v.peak_inlet_c.max.toFixed(2) + ')', ' kWh', v.energy_kwh.mean.toFixed(0), ' recover', v.recover_min.mean === null ? '-' : v.recover_min.mean.toFixed(2), 'crossings warned', v.crossings_warned + '/' + v.crossings);
}
writeFileSync(new URL('data/stats/heldout.json', HERE), JSON.stringify(out, null, 1) + '\n');
console.log('wrote data/stats/heldout.json');
