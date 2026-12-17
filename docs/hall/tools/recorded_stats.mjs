// Adds the Claude and hybrid recordings to the statistics, with their real sample counts: writes
// docs/hall/data/stats/recorded.json in the same form as live.json (n is the number of recorded runs; a lane
// with one run has a standard deviation of 0 and should be read as a single run).
// Run: node docs/hall/tools/recorded_stats.mjs
import { readFileSync, writeFileSync } from 'node:fs';
import { listRecordings } from './replay_lib.mjs';
import { summarize, METRICS } from './stats_lib.mjs';

const HERE = new URL('../', import.meta.url);
const ids = JSON.parse(readFileSync(new URL('faults/index.json', HERE), 'utf8')).scenarios;
const recs = listRecordings();
const out = { format: 'hyperbolic-hall-stats/1', kind: 'recorded Claude decisions on this simulator', model: 'claude-opus-5-5', metrics: METRICS, scenarios: {} };
for (const id of ids) {
  out.scenarios[id] = {};
  for (const lane of ['claude', 'hybrid']) {
    const rs = recs.filter(r => r.lane === lane && r.rec.scenario === id);
    if (!rs.length) continue;
    out.scenarios[id][lane] = { ...summarize(rs.map(r => r.rec.score)), seeds: rs.map(r => r.rec.seed).sort((a, b) => a - b),
      cost_usd: Math.round(rs.reduce((a, r) => a + r.rec.cost_usd, 0) * 100) / 100 };
  }
}
writeFileSync(new URL('data/stats/recorded.json', HERE), JSON.stringify(out, null, 1) + '\n');
console.log('wrote data/stats/recorded.json: ' + recs.length + ' recordings');
