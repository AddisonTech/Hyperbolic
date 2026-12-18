// Every string the head to head page shows, and the exports, on all 11 scenarios with every lane: none may read
// Infinity, NaN, undefined or a bare null where a number belongs.
// Run: node --test tests/hall/test_h2h_text.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import * as P from '../../docs/hall/sim/params.js';
import { Session, statsRows, mergeStats, seedsFor, LANE_IDS, REC_DIR } from '../../docs/hall/h2h/core.js';
import { decisionAt } from '../../docs/hall/h2h/inspect.js';
import { buildExport } from '../../docs/hall/h2h/export.js';
import { CHARTS, tipRows } from '../../docs/hall/h2h/charts.js';
import {
  handText, resultNodes, clockText, warnBadge, footText, boardCells, bestText, warnRow, statsCells, recErrText, popContent, whyHeadText, whyNodes, nodeTexts, recText, recNow,
} from '../../docs/hall/h2h/text.js';

const HALL = new URL('../../docs/hall/', import.meta.url);
const read = p => JSON.parse(readFileSync(new URL(p, HALL), 'utf8'));
const HELD = read('faults_heldout/index.json').scenarios;
const scen = id => read((HELD.includes(id) ? 'faults_heldout/' : 'faults/') + id + '.json');
const recs = (id, seed) => Object.fromEntries(Object.entries(REC_DIR).map(([k, dir]) => [k, dir + id + '_seed' + seed + '.json']).filter(([, p]) => existsSync(new URL(p, HALL))).map(([k, p]) => [k, read(p)]));
const SCENARIOS = [...read('faults/index.json').scenarios, ...HELD];
const STATS = mergeStats(read('data/stats/live.json'), read('data/stats/recorded.json'), read('data/stats/heldout.json'), read('data/guard/summary.json'));
// every lane that has a run on the scenario, on its own clock in each session
const SETS = id => [['rule', 'pid', 'mpc'], ['claude', 'guard', 'selfyield', ...(HELD.includes(id) ? [] : ['hybrid'])]];

const BAD = /Infinity|NaN|undefined|\bnull\b/;
const BAD_VERBATIM = /Infinity|NaN|undefined/; // a recorded reply or the readings Claude was given: null there is what was sent

function checker() {
  const errs = [];
  const add = (where, text, verbatim = false) => {
    if (typeof text !== 'string') { errs.push(where + ': not a string (' + text + ')'); return; }
    if ((verbatim ? BAD_VERBATIM : BAD).test(text) && errs.length < 20) errs.push(where + ': ' + text);
  };
  return { errs, add };
}

// Every number in an export object is finite and nothing is undefined.
function walkExport(o, path, errs) {
  if (o === undefined) errs.push(path + ' undefined');
  else if (typeof o === 'number') { if (!Number.isFinite(o)) errs.push(path + ' ' + o); }
  else if (o && typeof o === 'object') for (const [k, v] of Object.entries(o)) walkExport(v, path + '.' + k, errs);
}
function checkExport(s, where, errs) {
  const x = buildExport(s, { commit: 'abc1234' });
  walkExport(x.json, where + ' json', errs);
  const text = JSON.stringify(x.json);
  if (/Infinity|NaN/.test(text.replace(/"reply_text":"(?:[^"\\]|\\.)*"/g, ''))) errs.push(where + ' json text');
  for (const [name, csv] of [['series csv', x.seriesCsv], ['scoreboard csv', x.scoreboardCsv]]) {
    const bad = csv.split('\n').find(l => BAD.test(l));
    if (bad) errs.push(where + ' ' + name + ': ' + bad);
  }
}

for (const id of SCENARIOS) {
  test('every string the page shows is a real number or words: ' + id + ', seed 1, every lane', () => {
    const sc = scen(id), rr = recs(id, 1), { errs, add } = checker();
    for (const ids of SETS(id)) {
      const s = new Session({ scenario: sc, seed: 1, laneIds: ids, recordings: rr });
      const whySeen = ids.map(() => new Set());
      const firstFault = Math.min(...sc.faults.map(f => f.at_min)) * 60;
      let exported = 0;
      while (!s.done) {
        s.advanceTo(s.t + P.DT_S);
        const t = s.t, at = id + ' ' + ids.join('+') + ' t=' + t;
        add(at + ' clock', clockText(s));
        const { final, order } = s.ranking();
        order.forEach(o => boardCells(o.score, final, o.place).forEach((c, j) => add(at + ' board ' + o.id + ' col ' + j, c.text)));
        add(at + ' best', bestText(order, final));
        s.lanes.forEach((l, k) => {
          const w = at + ' ' + ids[k];
          add(w + ' badge', warnBadge(l).text);
          add(w + ' footer', footText(l, t));
          add(w + ' handoff mark', handText(l));
          warnRow(l, t).forEach((x, j) => add(w + ' warnings table col ' + j, x));
          const i = decisionAt(l, t);
          if (!whySeen[k].has(i)) { whySeen[k].add(i); for (const n of whyNodes(l, ids[k], i)) for (const x of nodeTexts(n)) add(w + ' why ' + i, x.text, x.verbatim); }
        });
        add(at + ' why head', whyHeadText(t));
        if (t % 60 === 0) {
          CHARTS.forEach((c, k) => { for (const m of [t / 60, Math.max(0, t / 60 - 7.3), s.end / 60]) tipRows(s, k, m).forEach(([L, v]) => add(at + ' tooltip ' + c.key + ' ' + L.label, L.label + ': ' + v)); });
          s.lanes.forEach((l, k) => {
            const items = [...Array.from({ length: l.sim.inlet.length }, (_, i) => ({ type: 'rack', i })), ...l.sim.crah.map((_, i) => ({ type: 'crah', i })), ...l.sim.ch.map((_, i) => ({ type: 'chiller', i }))];
            for (const it of items) { const p = popContent(it, l.sim); add(at + ' pop ' + ids[k], p.title); p.rows.forEach(([a, b]) => add(at + ' pop ' + ids[k] + ' ' + a, a + ' ' + b)); }
          });
        }
        // the export: before the first fault, at the fault, and at the end
        if ((exported === 0 && t >= 60) || (exported === 1 && t >= firstFault + 300)) { checkExport(s, at, errs); exported++; }
      }
      checkExport(s, id + ' ' + ids.join('+') + ' end', errs);
    }
    // the statistics table for this scenario
    const rows = statsRows(STATS.live, STATS.recorded, id);
    assert.deepEqual(rows.map(r => r.id), LANE_IDS.filter(l => l !== 'hybrid' || !HELD.includes(id)), id + ' stats rows');
    rows.forEach(r => statsCells(r).forEach((x, j) => add(id + ' stats ' + r.id + ' col ' + j, x)));
    const re = read('data/stats/recovery.json').scenarios[id];
    if (re) add(id + ' recovery error', recErrText(re));
    assert.deepEqual(errs, []);
  });
}

test('the results section reads as words and real numbers, with held out apart from tuning', () => {
  const g = read('data/guard/summary.json'), { errs, add } = checker(), nodes = resultNodes(g, SCENARIOS.map(scen));
  const texts = nodes.flatMap(n => nodeTexts(n)).map(x => x.text);
  texts.forEach((t, i) => add('results ' + i, t));
  assert.deepEqual(errs, []);
  assert.deepEqual(nodes.filter(n => n.tag === 'h3').map(n => n.text), ['Guard on the eight scenarios its thresholds were picked on', 'Guard on the three held out scenarios', 'Self yield on the eight scenarios', 'Self yield on the three held out scenarios']);
  const all = texts.join('\n');
  assert.ok(all.includes((100 * g.guard.tuning.all.share_removed).toFixed(1) + '%'));
  const tables = nodes.filter(n => n.cls === 'scroll').map(n => nodeTexts(n).map(x => x.text).join('|'));
  for (const id of HELD) { const name = scen(id).name; assert.ok(!tables[0].includes(name) && tables[1].includes(name) && !tables[2].includes(name) && tables[3].includes(name)); }
});

test('seeds offered for a set of lanes are the ones every recorded lane in it has', () => {
  for (const id of SCENARIOS) {
    assert.equal(seedsFor(STATS.recorded, id, ['rule', 'mpc']).length, 30);
    for (const l of LANE_IDS) for (const seed of seedsFor(STATS.recorded, id, ['mpc', l])) {
      const rec = { claude: 'claude', guard: 'claude', hybrid: 'hybrid', selfyield: 'selfyield' }[l];
      if (rec) assert.ok(existsSync(new URL(REC_DIR[rec] + id + '_seed' + seed + '.json', HALL)), id + ' ' + l + ' ' + seed);
    }
    assert.equal(seedsFor(STATS.recorded, id, ['mpc', 'hybrid']).length > 0, !HELD.includes(id));
    assert.ok(seedsFor(STATS.recorded, id, ['mpc', 'claude', 'guard', 'selfyield']).includes(1), id);
  }
});

test('the warning badge when the monitor has no time to the limit (trip_during_spike, seed 1)', () => {
  const sc = scen('trip_during_spike'), s = new Session({ scenario: sc, seed: 1, laneIds: ['rule', 'mpc', 'claude', 'hybrid'], recordings: recs('trip_during_spike', 1) });
  const seen = { near: 0, clearing: 0, finite: 0 };
  while (!s.done) {
    s.advanceTo(s.t + P.DT_S);
    s.lanes.forEach(l => {
      const w = l.monitor.warning, b = warnBadge(l).text;
      if (!w || l.sim.maxInlet > P.INLET_LIMIT_C) return;
      if (Number.isFinite(w.ttl_s)) { seen.finite++; assert.match(b, /^Early warning: limit in about \d+\.\d min \((trend|plant|airflow)\)$/); }
      else if (l.monitor.clearSince !== null) { seen.clearing++; assert.equal(b, 'Early warning clearing: no projection reaches the limit, so no time estimate'); }
      else { seen.near++; assert.equal(b, 'Early warning: within 1.0 C of the limit; no projection reaches it, so no time estimate'); }
    });
  }
  assert.ok(seen.near > 0 && seen.clearing > 0 && seen.finite > 0, JSON.stringify(seen));
});

test('the badge says over the limit, not a time, while the hall is over it', () => {
  const sc = scen('utility_loss'), s = new Session({ scenario: sc, seed: 1, laneIds: ['rule', 'mpc'] });
  let over = 0;
  while (!s.done) {
    s.advanceTo(s.t + P.DT_S);
    s.lanes.forEach(l => { if (l.sim.maxInlet > P.INLET_LIMIT_C) { over++; assert.match(warnBadge(l).text, /^Over the limit: \d+\.\d C$/); } });
  }
  assert.ok(over > 0);
});

test('a recovery estimate made with the hall already at its target is worded as such, not as zeros', () => {
  const e = { start: 600, at: 900, est_s: 0, lo_s: 0, hi_s: 0, confidence: 'ok', basis: 'at target', actual_s: 0, recovered_at: 900 };
  assert.equal(recText(e, 1500), 'at its target by 15:00, so no time to estimate; it held there');
  assert.equal(recText({ ...e, actual_s: 120, recovered_at: 1020 }, 1500), 'at its target by 15:00, so no time to estimate; it held there from 17:00, 2.0 min later');
  assert.equal(recText({ ...e, actual_s: null, recovered_at: null }, 1000), 'at its target by 15:00, so no time to estimate; waiting for it to hold 5 min');
  assert.equal(recNow({ now: { state: 'estimate', basis: 'at target', s: 0, lo: 0, hi: 0 }, episodes: [] }, 1000), 'Recovery: back at the target, waiting for it to hold 5 min');
  // an estimate made while the hall was still above its target keeps its usual wording
  assert.equal(recText({ ...e, est_s: 330, lo_s: 240, hi_s: null, basis: 'inlet approach', actual_s: 300, confidence: 'low' }, 1500), 'from 15:00: estimated 5.5 min (4.0 to open), low confidence, took 5.0 min');
  // and the page shows at least one of these on seed 1
  let n = 0;
  for (const id of ['chiller_trip', 'crah_failure']) {
    const s = new Session({ scenario: scen(id), seed: 1, laneIds: ['rule', 'pid', 'mpc'] });
    s.advanceTo(s.end);
    s.lanes.forEach(l => l.trace.est.episodes.forEach(ep => { const x = recText(ep, s.t); assert.ok(!/estimated 0\.0 min \(0\.0 to 0\.0\)/.test(x), x); if (ep.basis === 'at target') n++; }));
  }
  assert.ok(n > 0);
});

test('an export before the first fault has no Infinity or NaN in its scores', () => {
  const sc = scen('chiller_trip'), s = new Session({ scenario: sc, seed: 1, laneIds: ['rule', 'pid'] });
  s.advanceTo(120);
  assert.ok(!Number.isFinite(s.scores()[0].score.peak_inlet_c)); // the score itself is unchanged: no peak before the first fault
  const x = buildExport(s);
  for (const row of x.json.scoreboard) { assert.equal(row.peak_inlet_c, null); assert.equal(row.pre_fault_inlet_c, null); }
  assert.ok(!/Infinity|NaN/.test(x.scoreboardCsv));
  assert.ok(x.json.notes.nulls['scoreboard peak_inlet_c, pre_fault_inlet_c']);
});
