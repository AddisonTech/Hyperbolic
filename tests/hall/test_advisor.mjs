// The advisor lane and its checker (docs/hall/ADVISOR_PREREG.md): the checker's model is MPC's own, its three
// checks reject what they should with a reason, the shadow carries margin used up, the Null advisor is MPC alone
// bit for bit, and nothing the lane decides reads the simulator. Run: node --test tests/hall/test_advisor.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { HallLane } from '../../docs/hall/sim/hall_lane.js';
import { laneScore } from '../../docs/hall/sim/score.js';
import { mpc, mpcPlan, gTable } from '../../docs/hall/controllers/mpc.js';
import { MODEL as M } from '../../docs/hall/controllers/mpc_model.js';
import { advised, nullAdvisor, parseSuggestion, direction } from '../../docs/hall/controllers/advisor.js';
import { check, project, heldFrom, ratioAt, modelPower, Shadow, HORIZON_MIN } from '../../docs/hall/controllers/advisor_check.js';
import { loadScenario } from '../../docs/hall/tools/replay_lib.mjs';

const sha = v => createHash('sha256').update(JSON.stringify(v)).digest('hex');
const ELEVEN = ['chiller_trip', 'crah_failure', 'rack_load_spike', 'utility_loss', 'sensor_drift', 'cascade', 'containment_breach', 'trip_during_spike',
  'condenser_fouling', 'double_crah_failure', 'stuck_valve'];
const S = (o, b, precool = false) => ({ setpoint_offset_c: o, fan_bias_pct: b, precool });
const reply = (o, b, precool = false, reason = 'because') => ({ reason, setpoint_offset_c: o, fan_bias_pct: b, precool });

// A hall reading and the setpoint and fan in force after `min` minutes of MPC alone.
function stateAt(id, seed, min) {
  const lane = new HallLane({ scenario: loadScenario(id), seed, controller: mpc() });
  lane.advanceTo(min * 60);
  return { obs: lane.sim.observe(), cur: { ...lane.cur } };
}
const scripted = (id, fn) => ({ id, kind: 'live', reset() {}, advise: fn });

test('the checker\'s model is MPC\'s own: the same inlet path and energy for MPC\'s chosen move', () => {
  for (const [id, min] of [['crah_failure', 30], ['chiller_trip', 60], ['containment_breach', 90], ['condenser_fouling', 70]]) {
    const { obs } = stateAt(id, 1, min), plan = mpcPlan(obs, true), h = heldFrom(obs);
    const s0 = obs.supply_air_c, d = obs.max_inlet_c - (s0 + gTable(M.g_max, ratioAt(h, obs.fan_pct)));
    let s = s0, T = obs.max_inlet_c, e = 0;
    plan.path.forEach(({ minute: k, setpoint_c: sp, fan_pct: f, inlet_c }) => {
      s += (sp - s) * M.supply_alpha;
      T += (s + gTable(M.g_max, ratioAt(h, f)) + d + h.ramp * k - T) * M.inlet_alpha;
      e += modelPower(h, sp, f);
      assert.ok(Math.abs(T - inlet_c) < 1e-9, id + ' minute ' + k);
    });
    assert.ok(Math.abs(e - plan.terms.energy) < 1e-6, id);
  }
});

test('with no suggestion the projection is MPC alone, and its first step is MPC\'s own request', () => {
  const { obs, cur } = stateAt('cascade', 2, 50);
  const a = project(obs, cur), b = project(obs, cur, null, 10), c = project(obs, cur, S(0, 0), 10);
  assert.deepEqual(a, b); assert.deepEqual(a, c);
  assert.equal(a.path.length, HORIZON_MIN + 1); assert.equal(a.path[0], obs.max_inlet_c);
  assert.equal(a.peak, Math.max(...a.path));
});

test('replies: limits are rejected with a reason, never clamped; none is not a suggestion', () => {
  assert.deepEqual(parseSuggestion(reply(0.5, -10)), { suggestion: S(0.5, -10), reason: 'because' });
  assert.deepEqual(parseSuggestion(JSON.stringify(reply(null, 20))), { suggestion: S(0, 20), reason: 'because' });
  assert.deepEqual(parseSuggestion(reply(null, null, true)), { suggestion: S(0, 0, true), reason: 'because' });
  assert.deepEqual(parseSuggestion(reply(0, null)), { none: 'because' });
  for (const [bad, why] of [[reply(1.1, 0), /outside -1 to 1/], [reply(0, -21), /outside -20 to 20/], [reply(0.5, 0, true), /precool with/],
    [{ ...reply(0, 0), extra: 1 }, /unexpected field/], [reply('1', 0), /not a number/], [{ reason: 'x', setpoint_offset_c: 0, fan_bias_pct: 0 }, /precool/],
    [reply(0, 0, false, ''), /reason/], ['{', /not valid JSON/], ['', /empty/]]) {
    const p = parseSuggestion(bad);
    assert.ok(p.error && why.test(p.error), JSON.stringify(bad) + ' -> ' + JSON.stringify(p));
  }
  assert.equal(direction(S(0.5, 0)), 'warming'); assert.equal(direction(S(0, -5)), 'warming');
  assert.equal(direction(S(-0.5, 5)), 'cooling'); assert.equal(direction(S(0, 0, true)), 'cooling'); assert.equal(direction(S(0.5, 5)), 'mixed');
});

test('the three checks: a warming move in steady state fails on peak, precool passes, a hot hall fails on the limit, used margin fails on the shadow', () => {
  const hall = stateAt('chiller_trip', 1, 60), sh = new Shadow(hall.cur);
  sh.advance(hall.obs, hall.cur);
  const warm = check(hall, sh.view(), S(1.0, -20), 10);
  assert.equal(warm.ok, false); assert.match(warm.fails[0], /^peak: projected peak .* above MPC alone's/);
  const cool = check(hall, sh.view(), S(0, 0, true), 10);
  assert.equal(cool.ok, true, cool.fails.join('; ')); assert.ok(cool.advised.peak <= cool.alone.peak);
  // the present reading counts: a hall read over the limit fails even a precool, at minute 0
  const over = { ...hall, obs: { ...hall.obs, max_inlet_c: 27.05 } };
  const lim = check(over, { obs: over.obs, cur: over.cur }, S(0, 0, true), 10);
  assert.deepEqual(lim.fails.map(f => f.split(':')[0]), ['limit']); assert.match(lim.fails[0], /at minute 0 \(27.05 C\)/);
  // read just under it, a warming move goes over later in the horizon
  const near = { ...hall, obs: { ...hall.obs, max_inlet_c: 26.9 } };
  const later = check(near, { obs: near.obs, cur: near.cur }, S(1.0, -20), 10);
  assert.ok(later.fails.some(f => /^limit: projected over 27.0 C at minute [1-9]/.test(f)), later.fails.join('; '));
  // a shadow that is 0.5 C cooler than the hall: a move that is no worse than MPC alone still fails on margin
  const cooler = { obs: { ...hall.obs, max_inlet_c: hall.obs.max_inlet_c - 0.5 }, cur: hall.cur };
  const used = check(hall, cooler, S(0, 0, true), 10);
  assert.deepEqual(used.fails.map(f => f.split(':')[0]), ['shadow']);
});

test('the shadow is exactly the hall while nothing is accepted, and carries what accepted suggestions used up', () => {
  for (const id of ['crah_failure', 'stuck_valve']) {
    const c = advised(nullAdvisor()), seen = [];
    const lane = new HallLane({ scenario: loadScenario(id), seed: 3, controller: c });
    const adv = lane.controller.decide.bind(lane.controller);
    lane.controller.decide = (obs, ctx) => { const out = adv(obs, ctx); seen.push([c.shadow.difference, c.shadow.view().cur, ctx.last]); return out; };
    lane.runSync();
    for (const [d, cur] of seen) { assert.deepEqual(d, { supply_c: 0, inlet_c: 0 }); assert.ok(cur.sp >= 15 && cur.fan >= 40); }
  }
  // a warming suggestion forced into force (no checker) leaves the hall warmer than the shadow: negative difference
  const sh = new Shadow({ sp: 15, fan: 70 }), { obs } = stateAt('chiller_trip', 1, 60);
  sh.advance(obs, { sp: 15, fan: 70 }); sh.decide();
  sh.advance(obs, { sp: 15.0667, fan: 50 });
  assert.ok(sh.difference.supply_c < 0 && sh.difference.inlet_c < 0, JSON.stringify(sh.difference));
});

test('the Null advisor is MPC alone, bit for bit, on seeds 1 and 2 of all eleven scenarios', () => {
  for (const id of ELEVEN) for (const seed of [1, 2]) {
    const sc = loadScenario(id);
    const a = new HallLane({ scenario: sc, seed, controller: mpc() }).runSync(), b = new HallLane({ scenario: sc, seed, controller: advised(nullAdvisor()) }).runSync();
    assert.equal(sha(b.decisions), sha(a.decisions), id + ' ' + seed); assert.equal(sha(b.hist), sha(a.hist), id + ' ' + seed);
    assert.deepEqual(laneScore(b), laneScore(a));
    assert.ok(b.controller.log.calls.length >= 18 && b.controller.log.calls.every(c => c.verdict === 'none'));
  }
});

test('calls: minute 0, every 10 minutes after the last, and on alarm changes at least 2 minutes after it', () => {
  const c = advised(nullAdvisor());
  new HallLane({ scenario: loadScenario('cascade'), seed: 1, controller: c }).runSync();
  const calls = c.log.calls;
  assert.deepEqual([calls[0].t, calls[0].trigger], [0, 'scheduled']);
  calls.slice(1).forEach((x, i) => {
    const gap = x.t - calls[i].t;
    assert.ok(x.trigger === 'scheduled' ? gap === 600 : gap >= 120 && gap < 600, JSON.stringify(x));
  });
  assert.ok(calls.some(x => x.trigger === 'alarms changed'));
});

test('a suggestion in force: MPC\'s targets move by it, it ends at the next call or on an alarm change, and every end has a reason', () => {
  const pre = scripted('pre', () => reply(null, null, true));
  const c = advised(pre), lane = new HallLane({ scenario: loadScenario('cascade'), seed: 1, controller: c }).runSync();
  const acc = c.log.calls.filter(x => x.verdict === 'accepted');
  assert.ok(acc.length > 5);
  for (const x of acc) {
    const d = lane.decisions.find(y => y.t === x.t);
    assert.match(d.reason, /^MPC with advice: toward 15 C and fans 100 percent/);
  }
  assert.ok(c.log.events.length > 0 && c.log.events.every(e => e.why && e.t > e.suggestion_at));
  assert.ok(c.log.events.some(e => e.why === 'the alarms changed'));
  assert.ok(c.log.calls.filter(x => x.verdict === 'rejected').every(x => x.reasons.length > 0));
});

test('nothing the lane decides reads the simulator: the meter can be cut off and the run is the same', () => {
  const mk = () => scripted('alt', ({ t_s }) => (t_s % 1200 === 0 ? reply(null, null, true) : reply(0.3, -4)));
  for (const id of ['crah_failure', 'double_crah_failure']) {
    const a = advised(mk()), b = advised(mk());
    b.watch = () => {};
    const la = new HallLane({ scenario: loadScenario(id), seed: 4, controller: a }).runSync(), lb = new HallLane({ scenario: loadScenario(id), seed: 4, controller: b }).runSync();
    assert.deepEqual(lb.decisions, la.decisions); assert.deepEqual(lb.hist, la.hist); assert.deepEqual(b.log, a.log);
    assert.ok(a.actuals(la).length > 0);
    for (const p of a.actuals(la)) assert.ok(p.minutes <= HORIZON_MIN && Number.isFinite(p.actual_peak_c) && Number.isFinite(p.actual_energy_kwh));
  }
});

test('an asynchronous advisor gives the same lane as a synchronous one', async () => {
  const fn = ({ t_s }) => (t_s % 1800 === 0 ? reply(null, 10) : reply(null, null));
  const a = advised(scripted('s', fn)), b = advised(scripted('s', async v => fn(v)));
  const la = new HallLane({ scenario: loadScenario('trip_during_spike'), seed: 2, controller: a }).runSync();
  const lb = new HallLane({ scenario: loadScenario('trip_during_spike'), seed: 2, controller: b });
  await lb.run();
  assert.deepEqual(lb.decisions, la.decisions); assert.deepEqual(lb.hist, la.hist); assert.deepEqual(b.log, a.log);
});
