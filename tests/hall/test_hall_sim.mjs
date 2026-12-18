// The Data Hall head-to-head model, envelope, monitor and controllers. Run: node --test tests/hall/
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { HallSim } from '../../docs/hall/sim/sim.js';
import { Lane } from '../../docs/hall/sim/lane.js';
import { laneScore, rank } from '../../docs/hall/sim/score.js';
import { applyEnvelope, parseReply } from '../../docs/hall/sim/envelope.js';
import { ruleBased } from '../../docs/hall/controllers/rule.js';
import { pid } from '../../docs/hall/controllers/pid.js';
import { mpc } from '../../docs/hall/controllers/mpc.js';

const HALL = new URL('../../docs/hall/', import.meta.url);
const read = p => JSON.parse(readFileSync(new URL(p, HALL), 'utf8'));
const IDS = read('faults/index.json').scenarios;
const SCEN = Object.fromEntries(IDS.map(id => [id, read('faults/' + id + '.json')]));
const LIVE = [ruleBased, pid, mpc];
const run = (sc, mk, seed) => new Lane({ scenario: sc, seed, controller: mk() }).runSync();

test('eight scenarios, each a fixed schedule', () => {
  assert.equal(IDS.length, 8);
  assert.deepEqual(new Set(readdirSync(new URL('faults/', HALL)).filter(f => f !== 'index.json').map(f => f.replace('.json', ''))), new Set(IDS));
  for (const sc of Object.values(SCEN)) {
    assert.equal(sc.format, 'hyperbolic-hall-scenario/1');
    assert.equal(sc.duration_min, 180);
    for (const f of sc.faults) assert.ok(f.at_min >= 20 && f.until_min > f.at_min && f.until_min <= sc.duration_min, sc.id);
  }
  const kinds = new Set(Object.values(SCEN).flatMap(s => s.faults.map(f => f.kind)));
  for (const k of ['chiller_trip', 'crah_failure', 'rack_load_spike', 'utility_loss', 'sensor_drift', 'containment_breach', 'load_spike']) assert.ok(kinds.has(k), k);
});

test('calibrated to the recorded SustainDC month', () => {
  const d = read('datahall.json').steps;
  for (const [day, hour] of [[4, 14], [5, 4], [11, 13], [22, 3]]) {
    const sim = new HallSim({ start: { day, hour }, duration_min: 60, faults: [] }, { seed: 0 });
    let it = 0, pl = 0, n = 0;
    while (!sim.done) { sim.step(); it += sim.power.it; pl += sim.power.plant; n++; }
    const h = (day - 1) * 24 + hour;
    assert.ok(Math.abs(it / n / d.b_it_kw[h] - 1) < 0.03, `IT ${it / n} vs ${d.b_it_kw[h]}`);
    assert.ok(Math.abs(pl / n / d.b_cool_kw[h] - 1) < 0.1, `plant ${pl / n} vs ${d.b_cool_kw[h]}`);
  }
  // the recorded Opus hour at 21.5 C: IT power rises with the supply air as SustainDC's does
  const sim = new HallSim({ start: { day: 5, hour: 4 }, duration_min: 60, faults: [] }, { seed: 0 });
  sim.setActuators(21.5, 100);
  for (let k = 0; k < 360; k++) sim.step(); // settle 30 minutes, then the hour
  let it = 0, n = 0;
  const s2 = new HallSim({ start: { day: 5, hour: 4 }, duration_min: 60, faults: [] }, { seed: 0 });
  s2.setActuators(21.5, 100);
  while (!s2.done) { s2.step(); if (s2.t > 900) { it += s2.power.it; n++; } }
  const h = 4 * 24 + 4;
  assert.ok(Math.abs(it / n / d.m_it_kw[h] - 1) < 0.03, `IT at 21.5 C ${it / n} vs ${d.m_it_kw[h]}`);
});

test('the simulator uses only exactly rounded arithmetic', () => {
  for (const dir of ['sim/', 'controllers/']) for (const f of readdirSync(new URL(dir, HALL))) {
    const src = readFileSync(new URL(dir + f, HALL), 'utf8').replace(/\/\/.*$/gm, '');
    assert.ok(!/Math\.(exp|pow|log|sin|cos|tan|atan|hypot|cbrt|random)\b|\*\*/.test(src), dir + f);
  }
});

test('envelope: schema, range, rate, inlet limit, fallback', () => {
  const obs = { max_inlet_c: 24, supply_air_c: 18 };
  const cur = { sp: 18, fan: 100 };
  let d = applyEnvelope({ reason: 'x', setpoint: 12, fan: 30 }, cur, obs, 60);
  assert.equal(d.status, 'clamped');
  assert.equal(d.setpoint_c, 17.9333); // range to 15, then 4 C an hour over one minute
  assert.equal(d.fan_pct, 80); // range to 40, then 20 points a minute
  d = applyEnvelope({ reason: 'x', setpoint: null, fan: null }, cur, obs, 60);
  assert.deepEqual([d.status, d.setpoint_c, d.fan_pct], ['ok', 18, 100]);
  d = applyEnvelope({ reason: 'x', setpoint: 21, fan: 60 }, { sp: 20, fan: 70 }, { max_inlet_c: 27.4, supply_air_c: 20 }, 60);
  assert.deepEqual([d.setpoint_c, d.fan_pct], [15, 100]); // over the limit: minimum setpoint, full fans, past the rate
  d = applyEnvelope(null, { sp: 21, fan: 60 }, obs, 120, 'reply is not valid JSON');
  assert.equal(d.status, 'fallback');
  assert.equal(d.setpoint_c, 20.8667); // toward the baseline, at the rate limit
  assert.ok(parseReply('{"reason":"a","supply_air_setpoint_c":17,"crah_fan_pct":null}').proposal);
  for (const bad of ['', 'nope', '[]', '{"reason":"a","supply_air_setpoint_c":17}', '{"reason":"a","supply_air_setpoint_c":"17","crah_fan_pct":1}',
    '{"reason":"a","supply_air_setpoint_c":17,"crah_fan_pct":1,"x":1}', JSON.stringify({ reason: 'r'.repeat(301), supply_air_setpoint_c: 1, crah_fan_pct: 1 })]) {
    assert.ok(parseReply(bad).error, bad.slice(0, 40));
  }
});

test('every scenario runs through every live controller, under the envelope', () => {
  for (const sc of Object.values(SCEN)) for (const mk of LIVE) {
    const lane = run(sc, mk, 0);
    assert.ok(lane.done);
    assert.equal(lane.decisions.length, 180, sc.id + ' ' + lane.controller.id);
    assert.equal(lane.decisions.filter(d => d.status === 'fallback').length, 0);
    for (const d of lane.decisions) assert.ok(d.setpoint_c >= 15 && d.setpoint_c <= 21.6 && d.fan_pct >= 40 && d.fan_pct <= 100);
  }
});

test('deterministic per seed, and seeds differ', () => {
  for (const id of ['cascade', 'utility_loss']) for (const mk of LIVE) {
    const a = run(SCEN[id], mk, 7), b = run(SCEN[id], mk, 7), c = run(SCEN[id], mk, 8);
    assert.deepEqual(laneScore(a), laneScore(b));
    assert.deepEqual(a.hist, b.hist);
    assert.deepEqual(a.decisions, b.decisions);
    assert.notDeepEqual(a.hist.it, c.hist.it);
  }
});

test('fault timing is identical in every lane and matches the schedule', () => {
  for (const sc of Object.values(SCEN)) for (const seed of [0, 11]) {
    const logs = LIVE.map(mk => JSON.stringify(run(sc, mk, seed).faultLog));
    assert.equal(new Set(logs).size, 1, sc.id);
    const log = JSON.parse(logs[0]);
    for (const f of sc.faults) {
      assert.ok(log.some(([t, ids]) => t === f.at_min * 60 && ids.split(',').includes(f.id)), sc.id + ' ' + f.id + ' start');
      assert.ok(log.some(([t, ids]) => t === f.until_min * 60 && !ids.split(',').includes(f.id)), sc.id + ' ' + f.id + ' end');
    }
  }
});

test('every limit crossing is warned before it happens', () => {
  let crossings = 0;
  for (const sc of Object.values(SCEN)) for (const mk of LIVE) for (const seed of [0, 1, 2, 3]) {
    for (const c of run(sc, mk, seed).monitor.crossings) {
      crossings++;
      assert.ok(c.warned && c.lead_s > 0, `${sc.id} ${mk.name} seed ${seed} at ${c.t}`);
    }
  }
  assert.ok(crossings > 0);
});

test('recovery is estimated after a fault and tracked', () => {
  const lane = run(SCEN.trip_during_spike, ruleBased, 0);
  const ep = lane.monitor.episodes.find(e => e.est_s !== null);
  assert.ok(ep && ep.actual_s !== null);
});

test('ranking puts fewer minutes over the limit first', () => {
  const r = rank([{ id: 'a', score: { minutes_over_limit: 2, peak_inlet_c: 26, energy_kwh: 1, recover_min: 1 } },
    { id: 'b', score: { minutes_over_limit: 0, peak_inlet_c: 26.5, energy_kwh: 9, recover_min: 1 } },
    { id: 'c', score: { minutes_over_limit: 0, peak_inlet_c: 26.45, energy_kwh: 9.001, recover_min: 1 } }]);
  assert.deepEqual(r.map(e => [e.id, e.place]), [['b', 1], ['c', 1], ['a', 3]]);
});

test('the stats file covers every scenario and live controller over 30 seeds', () => {
  const s = read('data/stats/live.json');
  assert.deepEqual(Object.keys(s.scenarios).sort(), [...IDS].sort());
  for (const c of Object.values(s.scenarios)) for (const k of ['rule', 'pid', 'mpc']) assert.equal(c[k].n, 30);
});

test('every scenario has a Claude and a hybrid recording, and every recording replays to its recorded result', async () => {
  const { listRecordings, replay } = await import('../../docs/hall/tools/replay_lib.mjs');
  const recs = listRecordings();
  for (const id of IDS) for (const lane of ['claude', 'hybrid']) assert.ok(recs.some(r => r.lane === lane && r.rec.scenario === id), lane + ' ' + id);
  for (const r of recs) {
    assert.equal(r.rec.model, 'claude-opus-5-5');
    const v = replay(r.rec);
    assert.ok(v.ok, r.file + ': ' + v.problems.join('; '));
  }
});

test('recorded stats carry their sample counts', () => {
  const s = read('data/stats/recorded.json');
  for (const id of IDS) for (const lane of ['claude', 'hybrid']) {
    const v = s.scenarios[id][lane];
    assert.ok(v && v.n >= 1 && v.n === v.seeds.length, id + ' ' + lane);
  }
});

test('head to head: lanes share one clock and one fault timeline, and score as they do alone', async () => {
  const { Session, LANE_IDS, LANES, KIND_TEXT, makeController, statsRows } = await import('../../docs/hall/h2h/core.js');
  assert.deepEqual(LANE_IDS, ['rule', 'pid', 'mpc', 'claude', 'hybrid', 'guard', 'selfyield']);
  assert.equal(new Set(LANE_IDS.map(id => LANES[id].color)).size, 7);
  assert.equal(KIND_TEXT.recorded, 'recorded Claude decisions on this simulator');
  assert.equal(KIND_TEXT.live, 'live simulation');
  assert.equal(KIND_TEXT[LANES.guard.kind], 'recorded Claude decisions with a live guard and live MPC after handoff');
  assert.equal(KIND_TEXT[LANES.selfyield.kind], KIND_TEXT.recorded);
  for (const id of ['cascade', 'trip_during_spike']) {
    const sc = SCEN[id];
    const recs = { claude: read('data/claude_scenarios/' + id + '_seed1.json'), hybrid: read('data/hybrid_scenarios/' + id + '_seed1.json') };
    const alone = Object.fromEntries(['rule', 'pid', 'mpc', 'claude', 'hybrid'].map(L => [L, laneScore(new Lane({ scenario: sc, seed: 1, controller: makeController(L, recs[L]) }).runSync())]));
    for (const ids of [['rule', 'claude'], ['pid', 'mpc', 'hybrid'], ['rule', 'mpc', 'claude', 'hybrid']]) {
      const s = new Session({ scenario: sc, seed: 1, laneIds: ids, recordings: recs });
      let k = 0;
      while (!s.done) { s.play([0.4, 7, 333, 61.5][k++ % 4]); assert.equal(s.clockSkew(), 0); }
      const logs = s.lanes.map(l => JSON.stringify(l.faultLog));
      assert.ok(logs.every(x => x === logs[0]));
      for (const { id: L, score } of s.scores()) assert.deepEqual(score, alone[L]);
      assert.ok(s.ranking().final);
    }
    for (const L of ['claude', 'hybrid']) assert.deepEqual(alone[L], recs[L].score);
  }
  assert.throws(() => new Session({ scenario: SCEN.cascade, seed: 1, laneIds: ['rule'] }));
  assert.throws(() => new Session({ scenario: SCEN.cascade, seed: 2, laneIds: ['rule', 'claude'], recordings: { claude: read('data/claude_scenarios/cascade_seed1.json') } }));
  const rows = statsRows(read('data/stats/live.json'), read('data/stats/recorded.json'), 'cascade');
  assert.equal(rows.length, 5);
  for (const r of rows) assert.ok(r.n > 0 && r.s.peak_inlet_c.n === r.n);
});
