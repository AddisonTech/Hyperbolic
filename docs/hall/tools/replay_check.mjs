// Gate check for the recordings: every scenario has at least one Claude and one hybrid recording, and each
// replays in the simulator to the result that was recorded. Prints the spend from data/spend.json.
// Run: node docs/hall/tools/replay_check.mjs
import { readFileSync, existsSync } from 'node:fs';
import { listRecordings, replay } from './replay_lib.mjs';

const HERE = new URL('../', import.meta.url);
const ids = JSON.parse(readFileSync(new URL('faults/index.json', HERE), 'utf8')).scenarios;
const recs = listRecordings();
const pad = (v, n) => String(v).padStart(n);
let bad = 0;
console.log('lane      scenario            seed calls invalid  peak C  min over    kWh     cost   replay');
for (const r of recs) {
  const v = replay(r.rec), s = r.rec.score;
  if (!v.ok) bad++;
  console.log(r.lane.padEnd(9) + ' ' + r.rec.scenario.padEnd(19) + pad(r.rec.seed, 5) + pad(r.rec.calls.length, 6) + pad(r.rec.invalid_replies, 8)
    + pad(s.peak_inlet_c.toFixed(2), 8) + pad(s.minutes_over_limit.toFixed(2), 10) + pad(s.energy_kwh.toFixed(0), 7)
    + pad('$' + r.rec.cost_usd.toFixed(2), 9) + '   ' + (v.ok ? 'same' : 'DIFFERS: ' + v.problems.join('; ')));
}
const missing = [];
for (const id of ids) for (const lane of ['claude', 'hybrid']) if (!recs.some(r => r.lane === lane && r.rec.scenario === id)) missing.push(lane + ' ' + id);
console.log('\n' + recs.length + ' recordings, ' + bad + ' replay differently; missing: ' + (missing.length ? missing.join(', ') : 'none'));
for (const p of ['data/spend.json', 'data/spend_guard.json']) {
  if (!existsSync(new URL(p, HERE))) continue;
  const L = JSON.parse(readFileSync(new URL(p, HERE), 'utf8'));
  console.log(p + ': $' + L.spent_usd.toFixed(2) + ' of $' + L.limit_usd + ' over ' + L.calls + ' calls (+' + L.test_calls + ' test), '
    + L.runs.filter(r => r.status !== 'saved').length + ' runs not saved');
}
process.exit(bad || missing.length ? 1 : 0);
