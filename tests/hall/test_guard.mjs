// The guard: it replays Claude exactly until it hands over, is deterministic, and uses nothing from later steps.
// Run: node --test tests/hall/test_guard.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { HallLane } from '../../docs/hall/sim/hall_lane.js';
import { Lane } from '../../docs/hall/sim/lane.js';
import { copyHall } from '../../docs/hall/sim/hold.js';
import { laneScore } from '../../docs/hall/sim/score.js';
import { claudeDirect, recordedAsk } from '../../docs/hall/controllers/claude.js';
import { mpc } from '../../docs/hall/controllers/mpc.js';
import { GuardRule, guarded, mpcRollout, THRESHOLDS } from '../../docs/hall/controllers/guard.js';
import { guardRun, claudeRuns, TUNING } from '../../docs/hall/tools/guard_lib.mjs';

const HALL = new URL('../../docs/hall/', import.meta.url);
const read = p => JSON.parse(readFileSync(new URL(p, HALL), 'utf8'));
const scen = id => read('faults/' + id + '.json');
const recording = (id, seed) => read('data/claude_scenarios/' + id + '_seed' + seed + '.json');
const sha = v => createHash('sha256').update(JSON.stringify(v)).digest('hex');
const RUNS = claudeRuns(TUNING);

// Runs a guard over a recording and keeps what it saw each minute. `rule` may be another rule, for the control.
function watched(scenario, rec, rule = new GuardRule()) {
  const lane = new HallLane({ scenario, seed: rec.seed, controller: guarded(claudeDirect(recordedAsk(rec)), { rule }) }), log = [];
  const check = rule.check.bind(rule);
  rule.check = l => { const out = check(l); log.push(JSON.stringify([l.t, rule.last, rule.streak, out])); return out; };
  lane.runSync();
  return { lane, log, handoff: lane.controller.handoff };
}
// The recording with every reply from time t on replaced by a different, valid one.
function rewrittenFrom(rec, t) {
  const r = structuredClone(rec);
  for (const c of r.calls) if (c.t >= t) c.reply_text = '{"reason":"rewritten","supply_air_setpoint_c":21.6,"crah_fan_pct":40}';
  return r;
}
// Minutes at which the guard's log first differs between a recording and the same one rewritten from minute M.
function firstDifference(scenario, rec, M, mk) {
  const a = watched(scenario, rec, mk(rec)), later = rewrittenFrom(rec, M * 60), b = watched(scenario, later, mk(later));
  const i = a.log.findIndex((x, k) => x !== b.log[k]);
  return { i, a, b };
}

test('with thresholds that never fire, the guard lane is the Claude recording, bit for bit', () => {
  for (const { id, seed } of RUNS.filter(r => r.seed <= 2)) {
    const rec = recording(id, seed), rule = new GuardRule({ ...THRESHOLDS, window_min: -1 });
    const { lane, handoff } = watched(scen(id), rec, rule);
    assert.equal(handoff, null);
    assert.deepEqual(laneScore(lane), rec.score, id);
    assert.equal(sha(lane.decisions), rec.check.decisions_sha256, id);
    assert.equal(sha(lane.hist), rec.check.hist_sha256, id);
  }
});

test('guard results are deterministic and match data/guard/results.json, every tuning run', () => {
  const saved = read('data/guard/results.json');
  assert.deepEqual(saved.thresholds, { ...THRESHOLDS });
  assert.equal(saved.tuning.runs.length, RUNS.length);
  RUNS.forEach((r, i) => assert.deepEqual(JSON.parse(JSON.stringify(guardRun(r))), saved.tuning.runs[i], r.id + ' seed ' + r.seed));
  for (const { id, seed } of RUNS.filter(r => r.seed === 3)) {
    const a = watched(scen(id), recording(id, seed)), b = watched(scen(id), recording(id, seed));
    assert.deepEqual(a.log, b.log); assert.deepEqual(a.lane.hist, b.lane.hist); assert.deepEqual(a.lane.decisions, b.lane.decisions);
  }
});

test('no peeking: replies from the handoff on are never used, every run that hands over', () => {
  let n = 0;
  for (const { id, seed } of RUNS) {
    const rec = recording(id, seed), a = watched(scen(id), rec);
    if (!a.handoff) continue;
    n++;
    const b = watched(scen(id), rewrittenFrom(rec, a.handoff.t_s));
    assert.deepEqual(b.handoff, a.handoff, id + ' ' + seed); assert.deepEqual(b.log, a.log);
    assert.deepEqual(b.lane.decisions, a.lane.decisions); assert.deepEqual(b.lane.hist, a.lane.hist);
  }
  assert.ok(n > 0);
});

test('no peeking: what the guard sees up to a minute does not change when every later reply does', () => {
  for (const { id, seed } of RUNS.filter(r => r.seed === 1)) for (const M of [10, 22, 46, 92]) {
    const { i, a } = firstDifference(scen(id), recording(id, seed), M, () => new GuardRule());
    if (i >= 0) assert.ok(JSON.parse(a.log[i])[0] > M * 60, id + ' differs at ' + JSON.parse(a.log[i])[0] + ' s, replies changed from ' + M * 60 + ' s');
  }
});

test('the no peeking check catches a guard that does look ahead', () => {
  const peeking = rec => { // fires when Claude's reply ten minutes on asks for a warm hall
    const rule = new GuardRule(), check = rule.check.bind(rule);
    rule.check = l => { const c = rec.calls.find(x => x.t === l.t + 600); if (c && JSON.parse(c.reply_text).supply_air_setpoint_c === 21.6) { rule.last = { peeked: l.t }; } else check(l); return null; };
    return rule;
  };
  const { i, a } = firstDifference(scen('cascade'), recording('cascade', 1), 46, peeking);
  assert.ok(i >= 0 && JSON.parse(a.log[i])[0] < 46 * 60);
});

test('Claude is asked for a reply only at its own decision steps, at that step, and not after a handoff', () => {
  const id = 'cascade', rec = recording(id, 1), asked = [];
  let lane = null;
  const ask = (kind, req, t) => { assert.equal(t, lane.t); asked.push(t); return rec.calls.find(c => c.t === t).reply_text; };
  lane = new HallLane({ scenario: scen(id), seed: 1, controller: guarded(claudeDirect(ask)) });
  lane.runSync();
  const h = lane.controller.handoff;
  assert.ok(h);
  assert.deepEqual(asked, rec.calls.map(c => c.t).filter(t => t < h.t_s));
});

test('the guard does not see the fault schedule: faults that start or end later change nothing before they do', () => {
  const same = (id, change, M) => {
    const a = scen(id), b = structuredClone(a), rec = recording(id, 1);
    change(b);
    const x = watched(a, rec), y = watched(b, rec);
    const upTo = w => w.log.filter(s => JSON.parse(s)[0] <= M * 60);
    assert.ok(upTo(x).length > 0);
    assert.deepEqual(upTo(x), upTo(y), id);
  };
  same('trip_during_spike', s => { s.faults[1].until_min = 175; }, 110); // the trip lasts longer
  same('cascade', s => { s.faults[1].at_min = 60; }, 45); // the second fault comes later
  same('chiller_trip', s => { s.faults.push({ id: 'late', kind: 'load_spike', at_min: 150, until_min: 175, params: { util_add: 0.3 } }); }, 150);
  same('sensor_drift', s => { s.faults[0].until_min = 178; }, 150);
});

test('the look ahead copy: no schedule, everything outside the hall held, the lane untouched', () => {
  for (const id of TUNING) {
    const lane = new HallLane({ scenario: scen(id), seed: 4, controller: claudeDirect(recordedAsk(recording(id, 4))) });
    const still = new HallLane({ scenario: scen(id), seed: 4, controller: claudeDirect(recordedAsk(recording(id, 4))) });
    while (!lane.done) {
      lane.advanceTo(lane.t + 600); still.advanceTo(still.t + 600);
      const c = copyHall(lane.sim), u = lane.sim.hallUtil, out = lane.sim.outdoor, drift = lane.sim.crah.map(x => x.drift);
      assert.equal(c.scenario, null);
      assert.ok(!/"(at_min|until_min|label|description)"/.test(JSON.stringify(c.faults)), id);
      assert.ok(c.faults.every(f => f.until === Infinity && lane.sim.active.some(a => a.id === f.id)));
      assert.deepEqual(c.inlet, lane.sim.inlet);
      const was = lane.sim.inlet.slice();
      for (let k = 0; k < 120; k++) c.step();
      assert.ok(Math.abs(c.hallUtil - u) < 1e-9 && Math.abs(c.outdoor - out) < 1e-9, id + ' load or weather moved');
      assert.deepEqual(c.crah.map(x => x.drift), drift, id);
      assert.deepEqual(lane.sim.inlet, was);
      mpcRollout(lane, 10);
    }
    assert.deepEqual(lane.hist, still.hist, id);
  }
});

test('after a handoff MPC runs live from the exact state at that step, one way', () => {
  const id = 'cascade', rec = recording(id, 1), { lane, handoff } = watched(scen(id), rec);
  assert.ok(handoff);
  const before = new Lane({ scenario: scen(id), seed: 1, controller: claudeDirect(recordedAsk(rec)) });
  before.advanceTo(handoff.t_s);
  const n = before.maxSeries.length;
  assert.deepEqual(lane.maxSeries.slice(0, n), before.maxSeries);
  const after = lane.decisions.filter(d => d.t >= handoff.t_s);
  assert.equal(after.length, (lane.sim.durationS - handoff.t_s) / 60);
  assert.ok(after.every(d => d.reason.startsWith('MPC: ')));
  assert.equal(after[0].asked_setpoint_c, mpc().decide(before.sim.observe()).supply_air_setpoint_c);
  for (const k of ['step', 't_s', 'minute', 'time_to_limit_min', 'mpc_peak_c', 'reason']) assert.ok(handoff[k] !== undefined && handoff[k] !== null, k);
  assert.equal(handoff.t_s, handoff.step * 60);
});

test('the handoff and its reason show on the lane and in the Why panel', async () => {
  const { Session } = await import('../../docs/hall/h2h/core.js');
  const { explain } = await import('../../docs/hall/h2h/inspect.js');
  const { whyNodes, nodeTexts, handText, handoffCell } = await import('../../docs/hall/h2h/text.js');
  const s = new Session({ scenario: read('faults/rack_load_spike.json'), seed: 1, laneIds: ['claude', 'guard'], recordings: { claude: read('data/claude_scenarios/rack_load_spike_seed1.json') } });
  assert.equal(handText(s.lanes[1]), '');
  s.advanceTo(s.end);
  const l = s.lanes[1], h = l.controller.handoff, at = l.decisions.findIndex(d => d.t >= h.t_s);
  const words = i => whyNodes(l, 'guard', i).flatMap(n => nodeTexts(n)).map(x => x.text).join('\n');
  assert.equal(handText(l), 'Handed to MPC at minute ' + h.minute); assert.ok(handoffCell(l).includes(h.reason));
  assert.ok(words(at).includes(h.reason)); assert.match(words(at), /MPC, 15 minute horizon/);
  assert.match(words(at - 1), /with the guard watching/); assert.match(words(at - 1), /The guard at minute/);
  assert.equal(explain(l, 'guard', at - 1).control, 'claude'); assert.equal(explain(l, 'guard', at).claude, undefined);
  assert.equal(handText(s.lanes[0]), ''); assert.equal(handoffCell(s.lanes[0]), 'does not hand over');
});
