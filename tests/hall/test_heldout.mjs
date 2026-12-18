// The held out scenarios and the fault kinds added for them. The guard is not run on them here.
// Run: node --test tests/hall/test_heldout.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import * as P from '../../docs/hall/sim/params.js';
import { Lane } from '../../docs/hall/sim/lane.js';
import { HallLane } from '../../docs/hall/sim/hall_lane.js';
import { ADDED_KINDS } from '../../docs/hall/sim/fault_kinds.js';
import { copyHall } from '../../docs/hall/sim/hold.js';
import { laneScore } from '../../docs/hall/sim/score.js';
import { ruleBased } from '../../docs/hall/controllers/rule.js';
import { pid } from '../../docs/hall/controllers/pid.js';
import { mpc } from '../../docs/hall/controllers/mpc.js';

const HALL = new URL('../../docs/hall/', import.meta.url);
const read = p => JSON.parse(readFileSync(new URL(p, HALL), 'utf8'));
const TUNING = read('faults/index.json').scenarios, HELD = read('faults_heldout/index.json').scenarios;
const scen = id => read((HELD.includes(id) ? 'faults_heldout/' : 'faults/') + id + '.json');
const LIVE = [ruleBased, pid, mpc];

test('three held out scenarios, on the same injection rules, apart from the eight', () => {
  assert.equal(HELD.length, 3);
  assert.ok(HELD.every(id => !TUNING.includes(id)));
  assert.deepEqual(new Set(readdirSync(new URL('faults_heldout/', HALL)).map(f => f.replace('.json', ''))), new Set([...HELD, 'index']));
  for (const id of HELD) {
    const sc = scen(id);
    assert.equal(sc.format, 'hyperbolic-hall-scenario/1'); assert.equal(sc.id, id); assert.equal(sc.duration_min, 180);
    for (const f of sc.faults) assert.ok(f.at_min >= 20 && f.until_min > f.at_min && f.until_min <= sc.duration_min, id);
  }
});

test('a lane with the added kinds available is the same as a plain lane on the eight', () => {
  for (const id of TUNING) for (const mk of LIVE) {
    const a = new Lane({ scenario: scen(id), seed: 5, controller: mk() }).runSync(), b = new HallLane({ scenario: scen(id), seed: 5, controller: mk() }).runSync();
    assert.deepEqual(b.hist, a.hist); assert.deepEqual(b.decisions, a.decisions); assert.deepEqual(laneScore(b), laneScore(a));
  }
});

test('fault timing is the same in every lane, on schedule, and runs are deterministic', () => {
  for (const id of HELD) {
    const sc = scen(id), lanes = LIVE.map(mk => new HallLane({ scenario: sc, seed: 2, controller: mk() }).runSync());
    assert.equal(new Set(lanes.map(l => JSON.stringify(l.faultLog))).size, 1);
    for (const f of sc.faults) {
      assert.ok(lanes[0].faultLog.some(([t, ids]) => t === f.at_min * 60 && ids.split(',').includes(f.id)));
      assert.ok(lanes[0].faultLog.some(([t, ids]) => t === f.until_min * 60 && !ids.split(',').includes(f.id)));
    }
    assert.deepEqual(new HallLane({ scenario: sc, seed: 2, controller: mpc() }).runSync().hist, lanes[2].hist);
    for (const l of lanes) for (const v of l.maxSeries) assert.ok(Number.isFinite(v));
  }
});

test('fouling takes capacity away in a straight line over 40 minutes and gives it back when cleared', () => {
  const lane = new HallLane({ scenario: scen('condenser_fouling'), seed: 0, controller: ruleBased() });
  const at = m => { lane.advanceTo(m * 60 + 5); return lane.sim.capW / P.RATED_W; };
  for (const [m, left] of [[19, 1], [20, 1], [30, 0.85], [40, 0.7], [50, 0.55], [60, 0.4], [100, 0.4], [139, 0.4], [140, 1], [170, 1]]) assert.ok(Math.abs(at(m) - left) < 1e-9, m + ' min: ' + lane.sim.capW / P.RATED_W);
});

test('a stuck valve caps the heat the coils pick up, raises no equipment alarm, and lets go when freed', () => {
  const sc = scen('stuck_valve'), lane = new HallLane({ scenario: sc, seed: 0, controller: ruleBased() }), flow = sc.faults[0].params.flow_kg_s;
  let capped = 0;
  while (!lane.done) {
    lane.advanceTo(lane.t + 60);
    const s = lane.sim;
    if (s.active.length) {
      const most = s.crah.reduce((a, c) => a + P.COIL_EFFECTIVENESS * flow / 4 * 4186 * (c.ret - s.chw), 0);
      assert.ok(s.qCoils <= most * 1.001);
      if (s.qCoils > most * 0.995) capped++;
      assert.ok(s.alarms.every(a => a.startsWith('rack inlet over')));
      assert.equal(s.capW, P.RATED_W);
    }
  }
  assert.ok(capped > 30);
});

test('a held copy keeps the added faults at their present strength', () => {
  for (const [id, minutes] of [['condenser_fouling', [35, 90]], ['stuck_valve', [60, 120]]]) {
    const lane = new HallLane({ scenario: scen(id), seed: 3, controller: pid() });
    for (const m of minutes) {
      lane.advanceTo(m * 60);
      const c = copyHall(lane.sim), cap = lane.sim.capW, before = JSON.stringify(lane.sim.inlet);
      assert.ok(Math.abs(c.capW - cap) < 1e-6);
      assert.ok(c.faults.length === 1 && ADDED_KINDS.includes(c.faults[0].kind) && c.faults[0].until === Infinity);
      c.step();
      assert.ok(Math.abs(c.capW - cap) < 1e-6, id + ' ' + c.capW + ' ' + cap);
      for (let k = 0; k < 240; k++) c.step();
      assert.ok(Math.abs(c.capW - cap) < 1e-6);
      assert.equal(JSON.stringify(lane.sim.inlet), before);
      if (id === 'stuck_valve') { const most = c.crah.reduce((a, u) => a + P.COIL_EFFECTIVENESS * 22 / 4 * 4186 * (u.ret - c.chw), 0); assert.ok(c.qCoils <= most * 1.001); }
    }
  }
});

test('the held out statistics cover the live controllers over 30 seeds', () => {
  const s = read('data/stats/heldout.json');
  assert.deepEqual(Object.keys(s.scenarios), HELD);
  for (const c of Object.values(s.scenarios)) for (const k of ['rule', 'pid', 'mpc']) assert.equal(c[k].n, 30);
});
