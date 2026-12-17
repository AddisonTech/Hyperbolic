// Head-to-head check: every scenario, every combination of 2, 3 and 4 lanes, driven the way the page drives
// them (uneven clock steps). Checks that the lanes stay on one clock, see the same faults at the same times,
// and score exactly as each controller does on its own (and, for Claude and Hybrid, as recorded). Prints the
// scoreboard per scenario with all five lanes.
//   node docs/hall/tools/h2h_check.mjs [--seed N] [--quick]
import { readFileSync } from 'node:fs';
import { Session, LANES, LANE_IDS, makeController } from '../h2h/core.js';
import { Lane } from '../sim/lane.js';
import { laneScore, rank } from '../sim/score.js';

const HERE = new URL('../', import.meta.url);
const json = p => JSON.parse(readFileSync(new URL(p, HERE), 'utf8'));
const arg = (k, d) => { const i = process.argv.indexOf(k); return i > 0 ? process.argv[i + 1] : d; };
const SEED = +arg('--seed', 1), QUICK = process.argv.includes('--quick');

const combos = [];
(function pick(start, cur) {
  if (cur.length >= 2) combos.push(cur.slice());
  if (cur.length === 4) return;
  for (let i = start; i < LANE_IDS.length; i++) { cur.push(LANE_IDS[i]); pick(i + 1, cur); cur.pop(); }
})(0, []);
const sets = QUICK ? combos.filter(c => c.length === 2 || c.length === 4) : combos;

let rngState = 12345;
const rnd = () => { rngState = (rngState * 1103515245 + 12345) % 2147483648; return rngState / 2147483648; };

const index = json('faults/index.json');
let failures = 0;
const boards = [];
for (const id of index.scenarios) {
  const scenario = json('faults/' + id + '.json');
  const recs = { claude: json('data/claude_scenarios/' + id + '_seed' + SEED + '.json'), hybrid: json('data/hybrid_scenarios/' + id + '_seed' + SEED + '.json') };
  const alone = {};
  for (const L of LANE_IDS) alone[L] = laneScore(new Lane({ scenario, seed: SEED, controller: makeController(L, recs[L]) }).runSync());
  for (const L of ['claude', 'hybrid']) if (JSON.stringify(alone[L]) !== JSON.stringify(recs[L].score)) { failures++; console.log('FAIL', id, L, 'does not replay to its recorded score'); }
  let skewMax = 0, n = 0;
  for (const ids of sets) {
    const s = new Session({ scenario, seed: SEED, laneIds: ids, recordings: recs });
    while (!s.done) {
      s.play(0.3 + rnd() * 150); // frame steps from 30x at 100 fps to 300x at 2 fps
      skewMax = Math.max(skewMax, s.clockSkew());
    }
    const logs = s.lanes.map(l => JSON.stringify(l.faultLog));
    if (logs.some(x => x !== logs[0])) { failures++; console.log('FAIL', id, ids.join('+'), 'fault timing differs between lanes'); }
    if (s.clockSkew() !== 0 || s.lanes.some(l => l.t !== s.end)) { failures++; console.log('FAIL', id, ids.join('+'), 'lanes ended on different clocks'); }
    s.scores().forEach(({ id: L, score }) => { if (JSON.stringify(score) !== JSON.stringify(alone[L])) { failures++; console.log('FAIL', id, ids.join('+'), L, 'scores differently in a session'); } });
    n++;
  }
  if (skewMax) { failures++; console.log('FAIL', id, 'clock skew', skewMax, 's'); }
  const faultTimes = new Lane({ scenario, seed: SEED, controller: makeController('rule') }).runSync().faultLog.map(([t, f]) => (t / 60) + 'm ' + (f || 'none')).join(', ');
  boards.push({ id, n, faultTimes, order: rank(LANE_IDS.map(L => ({ id: L, score: alone[L] }))) });
}

const f = (v, d = 1) => (v === null ? '-' : v.toFixed(d));
for (const b of boards) {
  console.log('\n' + b.id + ' (seed ' + SEED + ', ' + b.n + ' lane sets checked; faults: ' + b.faultTimes + ')');
  console.log('  place  lane        peak C  min>27  energy kWh  recover min');
  for (const o of b.order) {
    const s = o.score;
    console.log('  ' + String(o.place).padEnd(6) + ' ' + LANES[o.id].label.padEnd(11) + ' ' + f(s.peak_inlet_c, 2).padStart(6) + ' ' + f(s.minutes_over_limit, 2).padStart(7) + ' ' +
      f(s.energy_kwh, 0).padStart(11) + ' ' + (s.recover_min === null ? 'none' : f(s.recover_min, 1)).padStart(12));
  }
}
console.log('\n' + (failures ? failures + ' FAILURES' : 'all lane sets in sync, same fault timing, same scores as alone and as recorded'));
process.exit(failures ? 1 : 0);
