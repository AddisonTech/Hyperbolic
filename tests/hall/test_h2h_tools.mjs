// Head to head page tools: the display recovery estimate, the camera fit, the decision inspector and the export.
// Run: node --test tests/hall/test_h2h_tools.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as P from '../../docs/hall/sim/params.js';
import { Lane } from '../../docs/hall/sim/lane.js';
import { Session, makeController, LANES, KIND_TEXT } from '../../docs/hall/h2h/core.js';
import { RecoveryEstimator, estimatorInput } from '../../docs/hall/h2h/recovery.js';
import { fitFov, projectNdc, boxCorners, FOV_MAX } from '../../docs/hall/h2h/camfit.js';
import { explain, decisionAt } from '../../docs/hall/h2h/inspect.js';
import { buildExport, SERIES_COLUMNS } from '../../docs/hall/h2h/export.js';
import { evaluateAll, summarize } from '../../docs/hall/tools/recovery_eval.mjs';

const HALL = new URL('../../docs/hall/', import.meta.url);
const read = p => JSON.parse(readFileSync(new URL(p, HALL), 'utf8'));
const scen = id => read('faults/' + id + '.json');
const recs = (id, seed) => ({ claude: read('data/claude_scenarios/' + id + '_seed' + seed + '.json'), hybrid: read('data/hybrid_scenarios/' + id + '_seed' + seed + '.json') });

test('recovery estimate error stays at or under the figures in data/stats/recovery.json', () => {
  const locked = read('data/stats/recovery.json');
  const now = summarize(evaluateAll());
  const EPS = 1e-3;
  const check = (where, a, b) => {
    assert.equal(a.n, b.n, where + ': number of estimates');
    for (const k of ['meanAbs', 'medianAbs', 'p90abs']) assert.ok(a[k] <= b[k] + EPS, where + ' ' + k + ' ' + a[k] + ' > ' + b[k]);
    assert.ok(Math.abs(a.worst) <= Math.abs(b.worst) + EPS, where + ' worst');
  };
  for (const k of ['display', 'display_forward']) {
    check('overall ' + k, now.overall[k], locked.overall[k]);
    for (const id of Object.keys(locked.scenarios)) check(id + ' ' + k, now.scenarios[id][k], locked.scenarios[id][k]);
  }
  // and it beats the monitor's estimate it replaces on the page, on absolute error
  assert.ok(now.overall.display.meanAbs < now.overall.monitor.meanAbs);
  assert.ok(now.overall.display.p90abs < now.overall.monitor.p90abs);
});

// Two scenarios that are the same up to minute M and differ after it: every estimate up to M must match.
function sameUntil(a, b, M, laneId) {
  const run = sc => {
    const lane = new Lane({ scenario: sc, seed: 3, controller: makeController(laneId) }), est = new RecoveryEstimator(), out = [];
    while (!lane.done && lane.t < M * 60) {
      lane.advanceTo(lane.t + 5);
      const obs = estimatorInput(lane);
      est.update(obs);
      out.push(JSON.stringify([obs, est.now, est.episodes]));
    }
    return out;
  };
  const ra = run(a), rb = run(b);
  assert.equal(ra.length, M * 12);
  for (let i = 0; i < ra.length; i++) assert.equal(ra[i], rb[i], 'step ' + i);
}

test('the recovery estimate uses no future data: a fault ending later changes nothing before it ends', () => {
  const a = scen('rack_load_spike'), b = structuredClone(a);
  b.faults[0].until_min = a.faults[0].until_min + 40; // the spike lasts longer in b
  sameUntil(a, b, a.faults[0].until_min - 1, 'pid');
  const c = scen('utility_loss'), d = structuredClone(c);
  d.faults[0].until_min = c.faults[0].until_min + 15;
  sameUntil(c, d, c.faults[0].until_min - 1, 'rule');
});

test('the recovery estimate uses no future data: a fault not yet started changes nothing before it starts', () => {
  const a = scen('cascade'), b = structuredClone(a);
  b.faults.push({ id: 'late_spike', kind: 'load_spike', at_min: 165, until_min: 175, params: structuredClone(scen('trip_during_spike').faults.find(f => f.kind === 'load_spike').params) });
  sameUntil(a, b, 164, 'mpc');
});

test('the recovery estimator takes an observation only', () => {
  const sc = scen('cascade'), lane = new Lane({ scenario: sc, seed: 1, controller: makeController('rule') });
  lane.advanceTo(30 * 60);
  const input = estimatorInput(lane);
  assert.deepEqual(Object.keys(input).sort(), [...Object.keys(lane.sim.observe()), 'timers'].sort());
  const text = JSON.stringify(input);
  for (const k of ['at_min', 'until_min', 'faults', 'standby_start_s', 'params']) assert.ok(!text.includes(k), k);
  const est = new RecoveryEstimator();
  assert.throws(() => est.update(lane), /observation/); // a lane is not an observation
  assert.throws(() => est.update(lane.sim), /observation/);
});

test('camera fit keeps the hall bounding box in frame for aspect ratios 0.5 to 2.5', () => {
  const box = { min: [-8.6, 0, -6], max: [11.2, 5.22, 6] };
  const target = [(box.min[0] + box.max[0]) / 2, (box.min[1] + box.max[1]) / 2, (box.min[2] + box.max[2]) / 2];
  for (let a = 0.5; a <= 2.5 + 1e-9; a += 0.1) {
    for (const polar of [0.25, 0.6, 0.95, 1.2, Math.PI * 0.48]) for (const az of [0, 0.6, 1.6, 2.6, 3.6, 4.7, 5.8]) {
      const dir = [Math.sin(polar) * Math.sin(az), Math.cos(polar), Math.sin(polar) * Math.cos(az)];
      const pos = [target[0] + dir[0] * 30, target[1] + dir[1] * 30, target[2] + dir[2] * 30];
      const fov = fitFov({ min: box.min, max: box.max, pos, target, aspect: a, dist: 27 });
      assert.ok(fov < FOV_MAX, 'fov clamped at aspect ' + a);
      for (const c of boxCorners(box.min, box.max)) {
        const [x, y, z] = projectNdc(c, { target, pos, dist: 27, fov, aspect: a });
        assert.ok(z > 0 && Math.abs(x) <= 1 && Math.abs(y) <= 1, 'corner out of frame at aspect ' + a.toFixed(1) + ': ' + x.toFixed(3) + ', ' + y.toFixed(3));
      }
    }
  }
});

test('decision inspector returns a complete record for every lane at every decision step, two scenarios', () => {
  for (const id of ['cascade', 'trip_during_spike']) {
    const sc = scen(id), rr = recs(id, 1);
    for (const ids of [['rule', 'pid', 'mpc', 'claude'], ['hybrid', 'mpc']]) {
      const s = new Session({ scenario: sc, seed: 1, laneIds: ids, recordings: rr });
      s.advanceTo(s.end);
      s.lanes.forEach((l, k) => {
        const lid = ids[k];
        assert.equal(l.decisions.length, s.end / l.controller.tickS);
        assert.equal(l.trace.decides.length, l.decisions.length);
        l.decisions.forEach((d, i) => {
          const x = explain(l, lid, i), where = id + ' ' + lid + ' step ' + i;
          assert.ok(x, where);
          assert.equal(x.t_s, d.t); assert.equal(x.kind, KIND_TEXT[LANES[lid].kind]);
          for (const f of ['readings', 'asked', 'applied', 'status', 'envelope']) assert.ok(x[f] !== undefined, where + ' ' + f);
          assert.equal(decisionAt(l, d.t), i);
          if (lid === 'rule') assert.ok(x.rule.fired && x.rule.readings, where);
          if (lid === 'pid') {
            for (const f of ['setpoint_target_c', 'measured_c', 'error_c', 'p_c', 'i_c', 'd_c', 'output_c']) assert.ok(typeof x.pid[f] === 'number', where + ' ' + f);
            assert.equal(x.pid.output_c, d.asked_setpoint_c, where + ' output'); assert.equal(x.fan.output_pct, d.asked_fan_pct, where + ' fan');
          }
          if (lid === 'mpc') {
            assert.equal(x.mpc.prediction.length, x.mpc.horizon_min, where);
            assert.equal(x.mpc.chosen.first_setpoint_c, d.asked_setpoint_c, where); assert.equal(x.mpc.chosen.first_fan_pct, d.asked_fan_pct, where);
            assert.ok(x.mpc.binding.length && typeof x.mpc.cost.total === 'number', where);
          }
          if (lid === 'claude') {
            const call = rr.claude.calls.find(c => c.t === d.t);
            assert.equal(x.claude.reply_text, call.reply_text, where + ' reply exactly as recorded');
            assert.equal(x.claude.readings_given.max_inlet_c, l.trace.decides[i].obs.max_inlet_c, where);
          }
          if (lid === 'hybrid') {
            const call = rr.hybrid.calls.find(c => c.t === d.t), h = x.hybrid;
            assert.equal(!!h.call, !!call, where + ' call');
            if (call) assert.equal(h.call.reply_text, call.reply_text, where + ' reply exactly as recorded');
            assert.ok(h.layer, where);
            if (h.pid) { assert.equal(h.pid.output_c, d.asked_setpoint_c, where + ' pid'); assert.equal(h.fan.output_pct, d.asked_fan_pct, where + ' fan'); }
            else assert.ok(h.layer.startsWith('Claude override'), where);
          }
        });
      });
    }
  }
});

test('export of one scenario matches the lane scores and has one row per simulator step per lane', () => {
  const id = 'utility_loss', sc = scen(id), ids = ['rule', 'pid', 'claude', 'hybrid'];
  const s = new Session({ scenario: sc, seed: 1, laneIds: ids, recordings: recs(id, 1) });
  s.advanceTo(s.end);
  const x = buildExport(s, { commit: 'abc1234' }), steps = s.end / P.DT_S;
  const h = x.json.header;
  assert.equal(h.scenario, id); assert.equal(h.seed, 1); assert.equal(h.page_commit, 'abc1234'); assert.equal(h.complete, true);
  assert.deepEqual(h.lanes.map(l => l.id), ids);
  assert.deepEqual(h.lanes.map(l => l.kind), ['live simulation', 'live simulation', 'recorded Claude decisions on this simulator', 'recorded Claude decisions on this simulator']);
  const scores = Object.fromEntries(s.scores().map(e => [e.id, e.score]));
  for (const row of x.json.scoreboard) {
    for (const k of ['peak_inlet_c', 'minutes_over_limit', 'energy_kwh', 'recover_min', 'warnings']) assert.deepEqual(row[k], scores[row.lane][k], row.lane + ' ' + k);
  }
  x.json.lanes.forEach((l, k) => {
    assert.equal(l.series.t.length, steps, l.id);
    assert.equal(l.series.t[0], P.DT_S); assert.equal(l.series.t[steps - 1], s.end);
    for (const key of ['max', 'mean', 'it', 'cap', 'sp', 'fan']) assert.equal(l.series[key].length, steps, l.id + ' ' + key);
    assert.deepEqual(l.series.max, s.lanes[k].maxSeries, l.id + ' hottest inlet series is the scored one');
    assert.equal(l.decisions.length, s.lanes[k].decisions.length);
    assert.ok(l.decisions.every(Boolean));
  });
  const lines = x.seriesCsv.trim().split('\n'), body = lines.filter(t => !t.startsWith('#'));
  assert.equal(body[0], SERIES_COLUMNS.join(','));
  assert.equal(body.length - 1, steps * ids.length);
  for (const lid of ids) assert.equal(body.filter(t => t.startsWith(lid + ',')).length, steps, lid);
  assert.ok(lines.some(t => t === '# page commit: abc1234'));
  const sb = x.scoreboardCsv.trim().split('\n').filter(t => !t.startsWith('#'));
  assert.equal(sb.length - 1, ids.length);
});
