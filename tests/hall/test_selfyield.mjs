// The self yield lane: its prompt is the Claude lane's plus the choice to yield, its replies are checked, a yield
// is one way, and every recording replays. Run: node --test tests/hall/test_selfyield.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { HallLane } from '../../docs/hall/sim/hall_lane.js';
import { claudeDirect } from '../../docs/hall/controllers/claude.js';
import { directSystem, buildRequest } from '../../docs/hall/controllers/claude_prompt.js';
import { selfYield, parseSelfYield } from '../../docs/hall/controllers/selfyield.js';
import { selfYieldSystem, selfYieldRequest } from '../../docs/hall/controllers/selfyield_prompt.js';

const HALL = new URL('../../docs/hall/', import.meta.url);
const scen = id => JSON.parse(readFileSync(new URL('faults/' + id + '.json', HALL), 'utf8'));
const reply = (action, sp, fan, reason = 'because') => JSON.stringify({ reason, action, supply_air_setpoint_c: sp, crah_fan_pct: fan });

test('the prompt is the Claude lane\'s with the yield choice added, and says nothing about past scores', () => {
  const a = directSystem(), b = selfYieldSystem();
  const i = b.indexOf('At any decision you may instead yield'), j = b.indexOf('The safety envelope applies');
  assert.ok(i > 0 && j > i);
  assert.equal(b.slice(0, i) + b.slice(j), a);
  const added = b.slice(i, j);
  assert.match(added, /model predictive control/); assert.match(added, /one way/); assert.match(added, /reason either way/);
  assert.ok(!/score|scored|better|worse|beat|past runs|usually|recommend|on average|\d+ percent/i.test(added), added);
  const r = selfYieldRequest({ t_s: 0 }), d = buildRequest('direct', { t_s: 0 });
  assert.deepEqual([r.model, r.max_tokens, r.output_config.effort, r.messages], [d.model, d.max_tokens, d.output_config.effort, d.messages]);
  assert.deepEqual(r.output_config.format.schema.required, ['reason', 'action', 'supply_air_setpoint_c', 'crah_fan_pct']);
  assert.equal(d.output_config.format.schema.properties.action, undefined); // the Claude lane's schema is untouched
});

test('replies: a reason is required for both actions, and anything else is an error', () => {
  assert.deepEqual(parseSelfYield(reply('set', 17, 90)), { set: { reason: 'because', setpoint: 17, fan: 90 } });
  assert.deepEqual(parseSelfYield(reply('yield', null, null, 'MPC should take it')), { yield: 'MPC should take it' });
  for (const bad of ['', 'x', '[]', reply('hold', 17, 90), reply('yield', null, null, ''), reply('set', '17', 90), '{"reason":"a","action":"yield"}',
    '{"reason":"a","supply_air_setpoint_c":17,"crah_fan_pct":90}', reply('set', 17, 90, 'r'.repeat(301))]) assert.ok(parseSelfYield(bad).error, bad.slice(0, 50));
});

test('while it only sets, the lane is the Claude lane; a yield hands over at once and for good', () => {
  const sc = scen('cascade'), sp = t => 17 + (t / 120 % 5) / 2;
  const plain = new HallLane({ scenario: sc, seed: 2, controller: claudeDirect((k, q, t) => JSON.stringify({ reason: 'because', supply_air_setpoint_c: sp(t), crah_fan_pct: 90 })) }).runSync();
  const sets = new HallLane({ scenario: sc, seed: 2, controller: selfYield((k, q, t) => reply('set', sp(t), 90)) }).runSync();
  assert.deepEqual(sets.decisions, plain.decisions); assert.deepEqual(sets.hist, plain.hist); assert.equal(sets.controller.handoff, null);
  const asked = [];
  const y = new HallLane({ scenario: sc, seed: 2, controller: selfYield((k, q, t) => { asked.push(t); return t < 2400 ? reply('set', sp(t), 90) : reply('yield', null, null, 'over to MPC'); }) }).runSync();
  assert.equal(y.controller.handoff.t_s, 2400); assert.equal(y.controller.handoff.reason, 'over to MPC');
  assert.equal(asked[asked.length - 1], 2400);
  const after = y.decisions.filter(d => d.t >= 2400);
  assert.equal(after.length, (10800 - 2400) / 60); assert.ok(after.every(d => d.reason.startsWith('MPC: ')));
});

test('recording and replay agree: an asynchronous run gives the same lane as a synchronous one', async () => {
  const sc = scen('trip_during_spike'), text = t => (t < 4800 ? reply('set', 18, 85) : reply('yield', null, null));
  const a = new HallLane({ scenario: sc, seed: 3, controller: selfYield(async (k, q, t) => text(t)) }), b = new HallLane({ scenario: sc, seed: 3, controller: selfYield((k, q, t) => text(t)) });
  await a.run(); b.runSync();
  assert.deepEqual(a.hist, b.hist); assert.deepEqual(a.decisions, b.decisions); assert.deepEqual(a.controller.handoff, b.controller.handoff);
});

test('every self yield recording replays to its recorded result, yield included', async () => {
  const { listRecordings, replay } = await import('../../docs/hall/tools/replay_lib.mjs');
  const all = listRecordings().filter(r => r.lane === 'selfyield');
  assert.ok(all.length >= 11);
  for (const { file, rec } of all) assert.deepEqual(replay(rec).problems, [], file);
});

test('the yield and its reason show on the lane and in the Why panel', async () => {
  const { Session } = await import('../../docs/hall/h2h/core.js');
  const { explain } = await import('../../docs/hall/h2h/inspect.js');
  const { whyNodes, nodeTexts, handText, handoffCell } = await import('../../docs/hall/h2h/text.js');
  // a made up recording, so this does not depend on what was recorded
  const sc = scen('cascade'), calls = Array.from({ length: 90 }, (_, i) => ({ t: i * 120, reply_text: i < 20 ? reply('set', 17, 90) : reply('yield', null, null, 'MPC should take it') }));
  const s = new Session({ scenario: sc, seed: 1, laneIds: ['mpc', 'selfyield'], recordings: { selfyield: { scenario: 'cascade', seed: 1, calls } } });
  s.advanceTo(s.end);
  const l = s.lanes[1], words = i => whyNodes(l, 'selfyield', i).flatMap(n => nodeTexts(n)).map(x => x.text).join('\n');
  assert.equal(handText(l), 'Claude yielded to MPC at minute 40');
  assert.match(handoffCell(l), /MPC should take it/);
  assert.equal(explain(l, 'selfyield', 19).control, 'claude'); assert.ok(!/yielded at minute/.test(words(19)));
  for (const i of [20, 25]) { assert.equal(explain(l, 'selfyield', i).control, 'mpc'); assert.match(words(i), /yielded at minute 40/); assert.match(words(i), /MPC should take it/); assert.match(words(i), /MPC, 15 minute horizon/); }
  assert.ok(explain(l, 'selfyield', 20).claude && !explain(l, 'selfyield', 21).claude);
});
