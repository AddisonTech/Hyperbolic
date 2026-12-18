// Head-to-head check: every scenario, the eight and the three held out, with every combination of 2, 3 and 4 of
// the lanes that have a run on it, driven the way the page drives them (uneven clock steps). Checks that the
// lanes stay on one clock, see the same faults at the same times, and score exactly as each controller does on
// its own (and, for the recorded lanes, as recorded). Prints the scoreboard per scenario. Scenarios run on
// worker threads.
//   node docs/hall/tools/h2h_check.mjs [--seed N] [--quick]
import { readFileSync, existsSync } from 'node:fs';
import { availableParallelism } from 'node:os';
import { Worker, isMainThread, parentPort, workerData } from 'node:worker_threads';
import { Session, LANES, LANE_IDS, REC_DIR, makeController, handoffOf } from '../h2h/core.js';
import { HallLane } from '../sim/hall_lane.js';
import { laneScore, rank } from '../sim/score.js';
import { loadScenario } from './replay_lib.mjs';

const HERE = new URL('../', import.meta.url);
const json = p => JSON.parse(readFileSync(new URL(p, HERE), 'utf8'));

function lanesets(ids, quick) {
  const combos = [];
  (function pick(start, cur) {
    if (cur.length >= 2) combos.push(cur.slice());
    if (cur.length === 4) return;
    for (let i = start; i < ids.length; i++) { cur.push(ids[i]); pick(i + 1, cur); cur.pop(); }
  })(0, []);
  return quick ? combos.filter(c => c.length === 2 || c.length === 4) : combos;
}

function checkScenario({ id, seed, quick }) {
  let rngState = 12345;
  const rnd = () => { rngState = (rngState * 1103515245 + 12345) % 2147483648; return rngState / 2147483648; };
  const scenario = loadScenario(id), fails = [], recs = {}, alone = {}, hand = {};
  for (const [k, dir] of Object.entries(REC_DIR)) if (existsSync(new URL(dir + id + '_seed' + seed + '.json', HERE))) recs[k] = json(dir + id + '_seed' + seed + '.json');
  const ids = LANE_IDS.filter(L => !LANES[L].rec || recs[LANES[L].rec]);
  for (const L of ids) {
    const lane = new HallLane({ scenario, seed, controller: makeController(L, recs[LANES[L].rec]) }).runSync();
    alone[L] = laneScore(lane); hand[L] = handoffOf(lane);
    if (LANES[L].kind === 'recorded' && JSON.stringify(alone[L]) !== JSON.stringify(recs[L].score)) fails.push(L + ' does not replay to its recorded score');
  }
  let skewMax = 0;
  const sets = lanesets(ids, quick);
  for (const set of sets) {
    const s = new Session({ scenario, seed, laneIds: set, recordings: recs });
    while (!s.done) {
      s.play(0.3 + rnd() * 150); // frame steps from 30x at 100 fps to 300x at 2 fps
      skewMax = Math.max(skewMax, s.clockSkew());
    }
    const logs = s.lanes.map(l => JSON.stringify(l.faultLog));
    if (logs.some(x => x !== logs[0])) fails.push(set.join('+') + ' fault timing differs between lanes');
    if (s.clockSkew() !== 0 || s.lanes.some(l => l.t !== s.end)) fails.push(set.join('+') + ' lanes ended on different clocks');
    s.scores().forEach(({ id: L, score }) => { if (JSON.stringify(score) !== JSON.stringify(alone[L])) fails.push(set.join('+') + ' ' + L + ' scores differently in a session'); });
  }
  if (skewMax) fails.push('clock skew ' + skewMax + ' s');
  const faultTimes = new HallLane({ scenario, seed, controller: makeController('rule') }).runSync().faultLog.map(([t, f]) => (t / 60) + 'm ' + (f || 'none')).join(', ');
  return { id, n: sets.length, fails, faultTimes, hand, order: rank(ids.map(L => ({ id: L, score: alone[L] }))) };
}

async function main() {
  const arg = (k, d) => { const i = process.argv.indexOf(k); return i > 0 ? process.argv[i + 1] : d; };
  const seed = +arg('--seed', 1), quick = process.argv.includes('--quick');
  const ids = [...json('faults/index.json').scenarios, ...json('faults_heldout/index.json').scenarios];
  const done = {}, queue = ids.slice();
  const next = async () => {
    while (queue.length) {
      const id = queue.shift();
      done[id] = await new Promise((ok, bad) => { const w = new Worker(new URL(import.meta.url), { workerData: { id, seed, quick } }); w.on('message', ok); w.on('error', bad); });
    }
  };
  await Promise.all(Array.from({ length: Math.min(8, Math.max(1, availableParallelism() - 2)) }, next));
  const f = (v, d = 1) => (v === null ? '-' : v.toFixed(d));
  let failures = 0;
  for (const id of ids) {
    const b = done[id];
    b.fails.forEach(x => { failures++; console.log('FAIL', id, x); });
    console.log('\n' + id + ' (seed ' + seed + ', ' + b.n + ' lane sets checked; faults: ' + b.faultTimes + ')');
    console.log('  place  lane        peak C  min>27  energy kWh  recover min  to MPC at min');
    for (const o of b.order) {
      const s = o.score, h = b.hand[o.id];
      console.log('  ' + String(o.place).padEnd(6) + ' ' + LANES[o.id].label.padEnd(11) + ' ' + f(s.peak_inlet_c, 2).padStart(6) + ' ' + f(s.minutes_over_limit, 2).padStart(7) + ' ' +
        f(s.energy_kwh, 0).padStart(11) + ' ' + (s.recover_min === null ? 'none' : f(s.recover_min, 1)).padStart(12) + ' ' + (h ? String(h.minute) : '-').padStart(14));
    }
  }
  console.log('\n' + (failures ? failures + ' FAILURES' : 'all lane sets in sync, same fault timing, same scores as alone and as recorded'));
  process.exit(failures ? 1 : 0);
}

if (isMainThread) await main();
else parentPort.postMessage(checkScenario(workerData));
