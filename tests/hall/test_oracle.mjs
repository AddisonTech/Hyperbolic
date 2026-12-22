// The oracle of docs/hall/ORACLE_PREREG.md: with an empty grid it is MPC alone, its lane is the advisor lane without
// the checker, it picks the lowest energy safe option by the true outcome, and its own run is what it evaluated.
// Run: node --test tests/hall/test_oracle.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { HallLane } from '../../docs/hall/sim/hall_lane.js';
import { laneScore } from '../../docs/hall/sim/score.js';
import { mpc } from '../../docs/hall/controllers/mpc.js';
import { advised } from '../../docs/hall/controllers/advisor.js';
import { randomAdvisor } from '../../docs/hall/controllers/advisor_scripted.js';
import { unchecked, oracle, oracleRun, replay, gridOf, NONE, REGISTERED_GRID, EXPLORATORY_GRID } from '../../docs/hall/controllers/oracle.js';
import { loadScenario } from '../../docs/hall/tools/replay_lib.mjs';
import { SCENARIOS } from '../../docs/hall/tools/advisor_lib.mjs';

const sha = v => createHash('sha256').update(JSON.stringify(v)).digest('hex');
const alone = (sc, seed) => new HallLane({ scenario: sc, seed, controller: mpc() }).runSync();

test('the grids: 26 registered options and 82 exploratory, no suggestion first, precool last with both numbers 0', () => {
  assert.equal(REGISTERED_GRID.length, 26); assert.equal(EXPLORATORY_GRID.length, 82);
  for (const g of [REGISTERED_GRID, EXPLORATORY_GRID]) {
    assert.deepEqual(g[0], NONE); assert.deepEqual(g[g.length - 1], { setpoint_offset_c: 0, fan_bias_pct: 0, precool: true });
    assert.equal(new Set(g.map(x => JSON.stringify(x))).size, g.length);
  }
  assert.ok(REGISTERED_GRID.every(x => Math.abs(x.setpoint_offset_c) <= 1 && Math.abs(x.fan_bias_pct) <= 20));
  assert.deepEqual(gridOf(), [NONE]);
});

test('gate 2: the oracle with an empty grid is MPC alone exactly, seed 1 of all eleven scenarios', () => {
  for (const id of SCENARIOS) {
    const sc = loadScenario(id), a = alone(sc, 1), base = laneScore(a);
    const r = oracleRun(sc, 1, base, gridOf());
    assert.equal(sha(r.lane.decisions), sha(a.decisions), id); assert.equal(sha(r.lane.hist), sha(a.hist), id);
    assert.deepEqual(r.score, base, id);
    assert.ok(r.oracle.calls.length >= 18 && r.oracle.calls.every(c => c.picked === null && c.options.length === 1), id);
  }
});

test('the lane without the checker is the advisor lane: the same run until the checker first refuses or ends a suggestion', () => {
  let cases = 0;
  for (const id of ['crah_failure', 'stuck_valve', 'cascade']) for (let seed = 1; seed <= 10; seed++) {
    const sc = loadScenario(id), a = advised(randomAdvisor());
    const la = new HallLane({ scenario: sc, seed, controller: a }).runSync();
    const firstRefusal = Math.min(...a.log.calls.filter(c => c.verdict === 'rejected').map(c => c.t),
      ...a.log.events.filter(e => e.why.startsWith('recheck')).map(e => e.t));
    // a case with at least two suggestions accepted before the checker first refuses or ends one
    if (a.log.calls.filter(c => c.verdict === 'accepted' && c.t < firstRefusal).length < 2) continue;
    cases++;
    // the same suggestions, at the same times, with no checker
    const sugg = new Map(a.log.calls.filter(c => c.suggestion && c.t < firstRefusal).map(c => [c.t, c.suggestion]));
    const b = unchecked({ id: 'same', advise: ({ t_s }) => sugg.get(t_s) || null });
    const lb = new HallLane({ scenario: sc, seed, controller: b }).runSync();
    const before = d => d.t < firstRefusal;
    assert.ok(la.decisions.filter(before).length > 10, id);
    assert.deepEqual(lb.decisions.filter(before), la.decisions.filter(before), id);
    assert.deepEqual(b.log.calls.filter(c => c.t < firstRefusal).map(c => c.t), a.log.calls.filter(c => c.t < firstRefusal).map(c => c.t), id);
    break;
  }
  assert.equal(cases, 3);
});

test('the oracle picks the lowest energy safe option by the true outcome, records why, and its run is the one it evaluated', () => {
  const grid = gridOf({ offsets: [0], biases: [-10, 10], precool: true }), sc = loadScenario('stuck_valve'), base = laneScore(alone(sc, 1));
  const r = oracleRun(sc, 1, base, grid), calls = r.oracle.calls;
  assert.ok(calls.some(c => c.picked) && calls.every(c => c.options.length === 4 && c.why));
  for (const c of calls) {
    const safe = c.options.filter(o => o[6] === 1), low = Math.min(...safe.map(o => o[3]));
    assert.equal(c.options[0][6], 1); // no suggestion stays safe: it continues a run already chosen safe
    if (c.picked) { assert.equal(c.energy_picked_kwh, low); assert.match(c.why, /^lowest energy of the \d+ safe options/); }
    else assert.match(c.why, /^no safe option uses less energy/);
    for (const o of c.options) assert.equal(o[6], o[4] <= base.minutes_over_limit && o[5] <= base.peak_inlet_c ? 1 : 0);
  }
  const last = calls[calls.length - 1];
  assert.equal(Math.round(r.energy * 100) / 100, last.energy_picked_kwh);
  assert.deepEqual(laneScore(replay(sc, 1, r.oracle.plan)), r.score);
  assert.ok(r.score.minutes_over_limit <= base.minutes_over_limit && r.score.peak_inlet_c <= base.peak_inlet_c);
  assert.ok(r.score.energy_kwh <= base.energy_kwh);
});

test('the saved registered results reproduce: seed 1 of trip_during_spike, every call and option, and every saved run is safe', () => {
  const saved = JSON.parse(readFileSync(new URL('../../docs/hall/data/oracle/oracle.json', import.meta.url), 'utf8'));
  const calls = JSON.parse(readFileSync(new URL('../../docs/hall/data/oracle/oracle_calls.json', import.meta.url), 'utf8'));
  // seeds 1 to 5 only: the departure recorded in ORACLE_PREREG.md on 2026-12-22
  assert.equal(saved.exploratory, undefined); assert.equal(saved.grid_options, 26); assert.deepEqual(saved.seeds, [1, 5]);
  assert.equal(saved.runs.length, 55); assert.equal(calls.runs.length, 55); assert.ok(saved.runs.every(r => r.safe && r.minutes_over <= r.minutes_over_mpc && r.peak_c <= r.peak_mpc_c));
  const sc = loadScenario('trip_during_spike'), r = oracleRun(sc, 1, laneScore(alone(sc, 1)));
  const run = saved.runs.find(x => x.scenario === 'trip_during_spike' && x.seed === 1);
  assert.equal(r.score.energy_kwh, run.energy_kwh); assert.equal(r.score.peak_inlet_c, run.peak_c); assert.equal(r.oracle.calls.length, run.calls);
  assert.deepEqual(JSON.parse(JSON.stringify(r.oracle.calls)), calls.runs.find(x => x.scenario === 'trip_during_spike' && x.seed === 1).calls);
});
