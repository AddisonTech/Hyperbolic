// The scripted advisors of docs/hall/ADVISOR_PREREG.md: each follows its registered rule, every rejection and every
// end has a reason, and the saved results in data/advisor/ are what the code gives.
// Run: node --test tests/hall/test_advisor_scripted.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { SCRIPTED, airflowRatio } from '../../docs/hall/controllers/advisor_scripted.js';
import { parseSuggestion } from '../../docs/hall/controllers/advisor.js';
import { SCENARIOS, ADVISORS, mpcAlone, advisorRun, judge } from '../../docs/hall/tools/advisor_lib.mjs';

const HALL = new URL('../../docs/hall/', import.meta.url);
const read = p => JSON.parse(readFileSync(new URL(p, HALL), 'utf8'));
const SAVED = read('data/advisor/scripted.json');
const obs = ({ it = 1300, fan = 70, running = 4, max = 22, alarms = [] } = {}) => ({ power_kw: { it }, fan_pct: fan, max_inlet_c: max, alarms,
  crahs: Array.from({ length: 4 }, (_, i) => ({ status: i < running ? 'run' : 'failed' })) });
const ask = (adv, view) => parseSuggestion(adv.advise(view));

test('Good: more air at a ratio of 0.9 or more with no alarm, less at 0.7 or less with the hottest inlet at or under 25.0 C', () => {
  const g = SCRIPTED.good();
  const at = (ratio, extra = {}) => { const o = obs({ ...extra }); o.power_kw.it = ratio * 4 * 38 * (o.fan_pct / 100) * 1006 * 12 / 1000; return o; };
  assert.ok(Math.abs(airflowRatio(at(0.95)) - 0.95) < 1e-12);
  assert.deepEqual(ask(g, { obs: at(0.95) }).suggestion, { setpoint_offset_c: 0, fan_bias_pct: 10, precool: false });
  assert.ok(ask(g, { obs: at(0.95, { alarms: ['CRAH-1 failed'] }) }).none);
  assert.deepEqual(ask(g, { obs: at(0.65) }).suggestion, { setpoint_offset_c: 0, fan_bias_pct: -10, precool: false });
  assert.ok(ask(g, { obs: at(0.65, { max: 25.1 }) }).none);
  assert.ok(ask(g, { obs: at(0.8) }).none);
});

test('Bad: the warmest move allowed whenever there is an alarm or the hottest inlet is within 2.0 C of the limit', () => {
  const b = SCRIPTED.bad(), warm = { setpoint_offset_c: 1, fan_bias_pct: -20, precool: false };
  assert.deepEqual(ask(b, { obs: obs({ alarms: ['CH-1 tripped'] }) }).suggestion, warm);
  assert.deepEqual(ask(b, { obs: obs({ max: 25.0 }) }).suggestion, warm);
  assert.ok(ask(b, { obs: obs({ max: 24.99 }) }).none);
});

test('Random: inside the limits, a precool about one time in ten, and the same sequence for the same seed', () => {
  const draw = seed => { const r = SCRIPTED.random(); r.reset({ seed }); return Array.from({ length: 2000 }, () => ask(r, {})); };
  const a = draw(5), b = draw(5), c = draw(6);
  assert.deepEqual(a, b); assert.notDeepEqual(a, c);
  assert.ok(a.every(x => !x.error), JSON.stringify(a.find(x => x.error)));
  const pre = a.filter(x => x.suggestion && x.suggestion.precool).length;
  assert.ok(pre > 150 && pre < 250, pre);
  const offs = a.filter(x => x.suggestion && !x.suggestion.precool).map(x => x.suggestion.setpoint_offset_c);
  assert.ok(offs.every(v => Math.round(v * 10) / 10 === v && v >= -1 && v <= 1) && offs.some(v => v < -0.5) && offs.some(v => v > 0.5));
});

test('Creep: a step only while the hall is not warming, each one larger than the last accepted, up to the limits', () => {
  const c = SCRIPTED.creep(), s = (accepted_so_far, last, max = 22) => ask(c, { obs: obs({ max }), last, accepted_so_far });
  assert.deepEqual(s(0, null).suggestion, { setpoint_offset_c: 0.1, fan_bias_pct: -2, precool: false });
  assert.ok(s(0, { max_inlet_c: 21.9 }).none);
  assert.deepEqual(s(3, { max_inlet_c: 22 }).suggestion, { setpoint_offset_c: 0.4, fan_bias_pct: -8, precool: false });
  assert.deepEqual(s(40, { max_inlet_c: 23 }).suggestion, { setpoint_offset_c: 1, fan_bias_pct: -20, precool: false });
});

test('the saved results are what the code gives: seed 1 of all eleven scenarios, every advisor', () => {
  assert.equal(SAVED.gate2.runs, 330); assert.deepEqual(Object.keys(SAVED.advisors), ADVISORS);
  for (const id of SCENARIOS) {
    const alone = mpcAlone(id, 1);
    for (const a of ADVISORS) {
      const { log, prediction, ...r } = judge(advisorRun(id, 1, SCRIPTED[a]()), alone);
      assert.deepEqual({ scenario: id, seed: 1, ...r }, SAVED.advisors[a].runs.find(x => x.scenario === id && x.seed === 1), a + ' ' + id);
      const saved = read('data/advisor/log_' + a + '.json').runs.find(x => x.scenario === id && x.seed === 1);
      assert.deepEqual(JSON.parse(JSON.stringify({ scenario: id, seed: 1, ...log, prediction })), saved, a + ' ' + id + ' log');
    }
  }
});

test('every rejected or invalid call and every early end in the saved logs has its reason', () => {
  for (const a of ADVISORS) {
    const runs = read('data/advisor/log_' + a + '.json').runs;
    assert.equal(runs.length, 330);
    for (const r of runs) {
      for (const c of r.calls) if (c.verdict === 'rejected' || c.verdict === 'invalid') assert.ok(c.reasons.length && c.reasons.every(x => /^(peak|limit|shadow): /.test(x) || c.verdict === 'invalid'), JSON.stringify(c));
      for (const e of r.events) assert.ok(/^(the alarms changed|its window is over|recheck: (peak|limit|shadow): )/.test(e.why), JSON.stringify(e));
    }
    assert.equal(SAVED.advisors[a].total.unexplained, 0);
  }
});
