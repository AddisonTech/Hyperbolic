// Every string the head to head page shows, built without the DOM so the Node tests read exactly what the page
// prints. main.js puts these into the page with textContent; nodes (h below) are plain objects it mounts.
//
// Numbers: a value that is not a finite number never reaches the page as a number. fmt() prints '-' for one, and
// the places where the model can hold Infinity on purpose (the monitor's time to the limit when nothing projects
// it, a score read before the first fault) are worded for what that state means.

import * as P from '../sim/params.js';
import { LANES, handoffOf } from './core.js';
import { explain } from './inspect.js';

export const fmt = (v, d) => (typeof v === 'number' && Number.isFinite(v) ? v.toFixed(d) : '-');
export const f1 = v => fmt(v, 1);
export const f2 = v => fmt(v, 2);
export const mmss = s => { if (!Number.isFinite(s)) return '-'; const m = Math.floor(s / 60); return m + ':' + String(Math.floor(s % 60)).padStart(2, '0'); };
export const signed = v => (typeof v === 'number' && Number.isFinite(v) ? (v >= 0 ? '+' : '') + v.toFixed(3) : '-');
const pct = v => (typeof v === 'number' && Number.isFinite(v) ? String(Math.round(v)) : '-');
const kw = w => (typeof w === 'number' && Number.isFinite(w) ? String(Math.round(w / 1000)) : '-');

// A light node: { tag, cls, text | kids, attrs }. attrs.k names a details box the reader may keep open;
// attrs.verbatim marks text shown exactly as recorded (Claude's reply, the readings it was given).
export const h = (tag, cls, body, attrs) => ({ tag, cls: cls || null, text: typeof body === 'string' ? body : null, kids: Array.isArray(body) ? body : null, attrs: attrs || null });
const dl = rows => h('dl', null, rows.flatMap(([a, b]) => [h('dt', null, a), h('dd', null, String(b))]));

// ---- clock ----
export function clockText(s) {
  const faults = s.activeFaults();
  return 'Minute ' + fmt(s.t / 60, 1) + ' of ' + (s.end / 60) + (faults.length ? '. Faults now: ' + faults.join(', ') : '. No fault now');
}

// ---- lane cell: warning badge and footer ----
// The monitor (sim/monitor.js) keeps a warning up until its time to the limit has been over 15 minutes, with the
// hottest inlet more than 1.0 C under the limit, for 2 minutes. Its time is Infinity when none of its three
// projections (trend, plant, airflow) reaches the limit: the inlet is level or falling. A warning can be up in
// that state two ways: raised by its other rule (within 1.0 C of the limit and rising, too slowly for the trend
// to project), or still up after the projections stopped reaching the limit. Its 'by' then names no projection.
export function warnBadge(lane) {
  const m = lane.monitor, w = m.warning, T = lane.sim.maxInlet;
  if (T > P.INLET_LIMIT_C) return { text: 'Over the limit: ' + f1(T) + ' C', cls: 'cellwarn over' };
  if (!w) return { text: '', cls: 'cellwarn' };
  if (Number.isFinite(w.ttl_s)) return { text: 'Early warning: limit in about ' + fmt(Math.max(0, w.ttl_s / 60), 1) + ' min (' + w.by + ')', cls: 'cellwarn on' };
  if (m.clearSince !== null) return { text: 'Early warning clearing: no projection reaches the limit, so no time estimate', cls: 'cellwarn on' };
  return { text: 'Early warning: within 1.0 C of the limit; no projection reaches it, so no time estimate', cls: 'cellwarn on' };
}

export function footText(lane, t) {
  const rn = recNow(lane.trace.est, t);
  return 'Hottest inlet ' + f1(lane.sim.maxInlet) + ' C, setpoint ' + f1(lane.cur.sp) + ' C, fans ' + pct(lane.cur.fan) + '%' + (rn ? '. ' + rn : '');
}

// The mark on a lane once the hall has been handed to MPC.
export function handText(lane) {
  const h = handoffOf(lane);
  return h ? (lane.controller.id === 'selfyield' ? 'Claude yielded to MPC at minute ' : 'Handed to MPC at minute ') + fmt(h.minute, 0) : '';
}
export function handoffCell(lane) {
  const h = handoffOf(lane), id = lane.controller.id;
  if (h) return mmss(h.t_s) + ': ' + (id === 'selfyield' ? 'Claude yielded. ' : '') + h.reason;
  return id === 'guard' || id === 'selfyield' ? 'not so far; Claude has the hall' : 'does not hand over';
}

// ---- recovery estimate text (the page's estimate, h2h/recovery.js) ----
// 'at target': the estimate came due with the hall already back at its target, so there was no time to estimate;
// the episode closes once the hall has held there 5 minutes.
function spread(lo_s, hi_s) {
  if (!Number.isFinite(lo_s)) return '';
  return ' (' + f1(lo_s / 60) + ' to ' + (Number.isFinite(hi_s) ? f1(hi_s / 60) : 'open') + ')';
}
export function recText(e, t) {
  if (e.at === null) return 'hall disturbed since ' + mmss(e.start) + ', no estimate yet';
  if (e.basis === 'at target') {
    const head = 'at its target by ' + mmss(e.at) + ', so no time to estimate';
    if (e.actual_s === null) return head + '; waiting for it to hold 5 min';
    return head + (e.actual_s > 0 ? '; it held there from ' + mmss(e.recovered_at) + ', ' + f1(e.actual_s / 60) + ' min later' : '; it held there');
  }
  const low = e.confidence === 'low' ? ', low confidence' : '';
  const est = Number.isFinite(e.est_s) ? 'estimated ' + f1(e.est_s / 60) + ' min' + spread(e.lo_s, e.hi_s) + low : 'no time estimate';
  if (e.actual_s !== null) return 'from ' + mmss(e.at) + ': ' + est + ', took ' + f1(e.actual_s / 60) + ' min';
  return 'from ' + mmss(e.at) + ': ' + est + ', ' + f1((t - e.at) / 60) + ' min so far';
}
export function recNow(est, t) {
  const n = est.now;
  if (n.state === 'normal') { const last = est.episodes[est.episodes.length - 1]; return last && last.actual_s !== null ? 'Recovery: ' + recText(last, t) : ''; }
  if (n.state === 'estimate') {
    if (n.basis === 'at target') return 'Recovery: back at the target, waiting for it to hold 5 min';
    if (!Number.isFinite(n.s)) return 'Recovery: no time estimate';
    return 'Recovery: about ' + f1(n.s / 60) + ' min' + spread(n.lo, n.hi) + (n.confidence === 'low' ? ', low confidence' : '');
  }
  return 'Recovery: ' + n.text;
}

// ---- scoreboard ----
export const BOARD_HEAD = ['Lane', 'Peak inlet', 'Minutes above 27.0 C', 'Energy used', 'Time to recover', 'Place'];
export function boardCells(sc, final, place) {
  return [
    { text: Number.isFinite(sc.peak_inlet_c) ? f1(sc.peak_inlet_c) + ' C' : 'from the first fault', cls: sc.peak_inlet_c > P.INLET_LIMIT_C ? 'bad' : '' },
    { text: f2(sc.minutes_over_limit), cls: sc.minutes_over_limit > 0 ? 'bad' : '' },
    { text: fmt(sc.energy_kwh / 1000, 3) + ' MWh', cls: '' },
    { text: sc.recover_min === null ? (final ? 'did not recover' : 'not yet') : f1(sc.recover_min) + ' min', cls: '' },
    { text: String(place), cls: '' },
  ];
}
export function bestText(order, final) {
  return (final ? 'Handled it best: ' : 'Leading so far: ') + order.filter(o => o.place === 1).map(o => LANES[o.id].label).join(' and ') + '.';
}

// ---- warnings and recovery table: [warnings, limit crossings, handoff, recovery] ----
export const WARN_HEAD = ['Lane', 'Warnings', 'Limit crossings', 'Handoff to MPC', 'Recovery, estimate against actual'];
export function warnRow(lane, t) {
  const m = lane.monitor, est = lane.trace.est;
  const wl = m.warnings.map(w => mmss(w.t_on) + ' (' + (w.ttl_at_on_s === null ? 'within 1.0 C of the limit and rising' : w.by) + ')');
  const cl = m.crossings.map(x => mmss(x.t) + (x.warned && Number.isFinite(x.lead_s) ? ', warned ' + Math.round(x.lead_s) + ' s before' : ', not warned'));
  const rl = est.episodes.map(e => recText(e, t));
  if (est.now.state === 'waiting' || est.now.state === 'settling') rl.push('now: ' + est.now.text);
  return [wl.length ? wl.join('; ') : 'none', cl.length ? cl.join('; ') : 'none', handoffCell(lane), rl.length ? rl.join('; ') : 'no recovery tracked yet'];
}

// ---- statistics table ----
export const STATS_HEAD = ['Controller', 'Runs', 'Peak inlet, C', 'Minutes above 27.0 C', 'Energy, kWh', 'Time to recover, min'];
const spreadCell = (m, d) => (m && m.n ? fmt(m.mean, d) + ' ± ' + fmt(m.sd, d) + ' (worst ' + fmt(m.worst, d) + ', n ' + m.n + ')' : 'no runs');
export function statsCells(r) {
  const rec = r.s.recover_min;
  return [String(r.n), spreadCell(r.s.peak_inlet_c, 2), spreadCell(r.s.minutes_over_limit, 2), spreadCell(r.s.energy_kwh, 0),
    rec && rec.n ? fmt(rec.mean, 2) + ' (n ' + rec.n + (rec.not_recovered ? ', ' + rec.not_recovered + ' did not recover' : '') + ')' : 'none recovered'];
}
export function recErrText(re) {
  const d = re.display, df = re.display_forward, m = re.monitor;
  return 'Estimated minus actual, every run of the five lanes other than Guard and Self yield: mean absolute error ' + f2(d.meanAbs) + ' min, median ' + f2(d.medianAbs) + ', 90th percentile ' + f2(d.p90abs) + ', n ' + d.n +
    (df.n ? ' (of these, ' + df.n + ' made while the hall was still above its target: mean absolute error ' + f2(df.meanAbs) + ' min)' : ' (none made while the hall was still above its target)') +
    '. The monitor\'s estimate in the scores: mean absolute error ' + f2(m.meanAbs) + ' min, n ' + m.n + '.';
}

// ---- the pop-up for a picked rack, cooling unit or chiller ----
export function popContent(item, sim) {
  const rows = [];
  let title;
  if (item.type === 'rack') {
    const i = item.i, r = Math.floor(i / P.RACKS_PER_ROW), j = i % P.RACKS_PER_ROW, z = r * P.SEGS + Math.floor(j / 2), hz = P.podOfRow(r) * P.SEGS + Math.floor(j / 2);
    title = 'Row ' + (r + 1) + ', rack ' + (j + 1);
    rows.push(['Inlet air', f1(sim.inlet[i]) + ' C' + (sim.inlet[i] > P.INLET_LIMIT_C ? ', over the limit' : '')], ['IT power', f1(sim.itKw[i]) + ' kW'],
      ['Cold aisle zone air', f1(sim.cold[z]) + ' C'], ['Hot air recirculating', pct((sim.recirc[z] || 0) * 100) + '%'], ['Hot aisle behind it', f1(sim.hot[hz]) + ' C']);
  } else if (item.type === 'crah') {
    const u = sim.crah[item.i];
    title = u.id;
    rows.push(['Status', u.status], ['Fan speed', pct(u.fan * 100) + '%'], ['Supply air, true', u.status === 'run' ? f1(u.supply) + ' C' : '-'],
      ['Supply air, its sensor', u.status === 'run' ? f1(u.supply + u.drift) + ' C' + (Math.abs(u.drift) > 0.05 ? ' (drifting)' : '') : '-'],
      ['Return air', f1(u.ret) + ' C'], ['Coil heat removed', kw(u.q || 0) + ' kW']);
  } else {
    const u = sim.ch[item.i];
    title = u.id;
    rows.push(['State', u.state], ['Plant capacity running', kw(sim.capW) + ' of ' + kw(P.RATED_W) + ' kW'],
      ['Chilled water', f1(sim.chw) + ' C (setpoint ' + f1(P.CHW_SETPOINT_C) + ' C)'], ['Coil load', kw(sim.qCoils) + ' kW'], ['Utility', sim.utility]);
  }
  return { title, rows };
}

// ---- decision inspector ----
export const whyHeadText = t => 'Why, at minute ' + fmt(t / 60, 1) + ': the last decision each lane made';

// The body of one lane's card at decision i (or -1): a list of nodes.
export function whyNodes(lane, id, i) {
  const x = i >= 0 ? explain(lane, id, i) : null;
  if (!x) return [h('p', 'dim', 'No decision yet.')];
  const out = [h('p', 'when', 'Decision at minute ' + fmt(x.t_s / 60, 0) + ' (' + mmss(x.t_s) + ')')];
  out.push(...whyBody(x, id));
  const r = x.readings;
  out.push(h('details', null, [h('summary', null, 'Readings at that step'), dl([
    ['Hottest inlet', f2(r.max_inlet_c) + ' C, ' + r.hottest_rack], ['Mean inlet', f2(r.mean_inlet_c) + ' C'],
    ['Supply air', r.supply_air_c === null ? 'no unit running' : f2(r.supply_air_c) + ' C'], ['Setpoint, fans', f2(r.setpoint_c) + ' C, ' + num(r.fan_pct) + '%'],
    ['IT power', num(r.it_kw) + ' kW'], ['Plant', num(r.capacity_kw) + ' kW running, coil load ' + num(r.coil_load_kw) + ' kW'],
    ['Chilled water', f2(r.chilled_water_c) + ' C, utility ' + r.utility], ['Alarms', r.alarms.length ? r.alarms.join('; ') : 'none']])], { k: id + ':readings' }));
  const env = [h('b', null, 'Safety envelope')];
  const asked = x.asked.setpoint_c === null && x.asked.fan_pct === null ? 'no usable request' : 'asked ' + (x.asked.setpoint_c === null ? 'no setpoint change' : f2(x.asked.setpoint_c) + ' C') + ', ' + (x.asked.fan_pct === null ? 'no fan change' : f1(x.asked.fan_pct) + '%');
  env.push(h('p', null, asked + '; applied ' + f2(x.applied.setpoint_c) + ' C, ' + f1(x.applied.fan_pct) + '%.'));
  if (x.fallback) env.push(h('p', 'bad', 'Fallback: ' + x.fallback));
  if (x.envelope.length) env.push(h('ul', null, x.envelope.map(c => h('li', null, c.field + ': ' + c.rule + ' limit, ' + c.why + ' (asked ' + num(c.asked) + ', set ' + num(c.set) + ')'))));
  else if (!x.fallback) env.push(h('p', 'dim', 'The envelope changed nothing.'));
  out.push(h('div', 'env', env));
  return out;
}
// a value as it came: a number to at most 4 places, anything else as text; nothing missing reads as a number
const num = v => (typeof v === 'number' ? (Number.isFinite(v) ? String(Math.round(v * 1e4) / 1e4) : '-') : v === null || v === undefined ? 'none' : String(v));

function pidBlock(p, title) {
  return h('div', 'blk', [h('b', null, title), dl([
    ['Inlet target', f2(p.setpoint_target_c) + ' C'], ['Measured, hottest inlet', f2(p.measured_c) + ' C'], ['Error', f2(p.error_c) + ' C'],
    ['P term', (p.first_step ? 'none on the first step' : signed(p.p_c) + ' C') + ' (gain ' + num(p.kp) + ')'], ['I term', signed(p.i_c) + ' C (reset time ' + num(p.ti_s) + ' s)'],
    ['D term', '0 C (no derivative gain)'], ['Setpoint before', f2(p.setpoint_before_c) + ' C'], ['Output', f2(p.output_c) + ' C'],
    ['Clamp on the output', p.clamp || 'none']])]);
}
function fanBlock(f) {
  return h('div', 'blk', [h('b', null, 'Fans'), h('p', null, f.bound === 'alarm' ? 'An equipment alarm is up, so fans at ' + num(f.output_pct) + '%.' :
    f.rule + ': ' + num(f.follow_pct) + '%' + (f.floor_pct !== null ? ', fan floor ' + num(f.floor_pct) + '%' : '') + ', so ' + num(f.output_pct) + '%' + (f.bound ? ' (' + f.bound + ')' : '') + '.')]);
}
function replyBlock(c, laneId, title) {
  const kids = [h('b', null, title)];
  if (c.reply_text === null) kids.push(h('p', 'dim', 'No reply was recorded for this step.'));
  else kids.push(h('p', 'dim', 'Exactly as recorded' + (c.model ? ' from ' + c.model : '') + ':'), h('pre', 'reply', c.reply_text, { verbatim: true }));
  if (c.note) kids.push(h('p', 'bad', c.note.charAt(0).toUpperCase() + c.note.slice(1) + '.'));
  kids.push(h('details', null, [h('summary', null, 'Readings Claude was given'),
    h('pre', 'given', c.readings_given === null ? 'not available' : JSON.stringify(c.readings_given, null, 1), { verbatim: true })], { k: laneId + ':given:' + title }));
  return h('div', 'blk', kids);
}
function mpcBlock(m) {
  const table = h('table', 'mini', [h('tr', null, ['Minute', 'Setpoint, C', 'Fans, %', 'Hottest inlet, C'].map(t => h('th', null, t))),
    ...m.prediction.map(p => h('tr', null, [num(p.minute), f2(p.setpoint_c), f1(p.fan_pct), f2(p.inlet_c)].map(v => h('td', null, v))))]);
  return [h('div', 'blk', [h('b', null, 'MPC, ' + num(m.horizon_min) + ' minute horizon'),
    h('p', null, 'Chosen: toward ' + num(m.chosen.toward_setpoint_c) + ' C and fans ' + num(m.chosen.toward_fan_pct) + '%; this minute ' + f2(m.chosen.first_setpoint_c) + ' C and ' + f1(m.chosen.first_fan_pct) + '%. Predicted hottest inlet ' + f2(m.chosen.predicted_inlet_end_c) + ' C at the end.'),
    h('p', null, 'Cost ' + num(m.cost.total) + ': energy ' + num(m.cost.energy) + ', soft inlet penalty ' + num(m.cost.soft_penalty) + ', hard inlet penalty ' + num(m.cost.hard_penalty) + '.'),
    h('p', null, 'Binding: ' + m.binding.join('; ') + '.'),
    h('p', 'dim', 'Model offset ' + num(m.model.offset_c) + ' C, chilled water warming ' + num(m.model.chilled_water_warming_c_per_min) + ' C per minute, ' + num(m.model.running_crahs) + ' cooling units running.'),
    h('details', null, [h('summary', null, 'Prediction, minute by minute'), table], { k: 'mpc:prediction' })])];
}
// Guard and Self yield: who has the hall and why, then that controller's own record.
function handoffBody(x, id) {
  const h0 = x.handoff, kids = [h('b', null, 'Who has the hall')];
  if (h0) {
    kids.push(h('p', null, (id === 'selfyield' ? 'MPC, live. Claude yielded at minute ' : 'MPC, live. The guard took the hall from Claude at minute ') + num(h0.minute) + ', for the rest of the run.'));
    kids.push(h('p', null, (id === 'selfyield' ? 'Claude\'s reason, as recorded: ' : 'Reason: ') + h0.reason, { verbatim: id === 'selfyield' }));
  } else kids.push(h('p', null, id === 'selfyield' ? 'Claude. It may yield to MPC at any of its decisions and has not.' : 'Claude, from its recorded decisions, with the guard watching.'));
  const c = x.guard && !h0 ? x.guard.check : null;
  if (c) kids.push(h('p', 'dim', 'The guard at minute ' + num(c.minute) + ': ' + (c.time_to_limit_min === null ? 'no projection reaches the limit' : 'limit projected in ' + f1(c.time_to_limit_min) + ' min') + ' (it acts at ' + num(x.guard.window_min) +
    ' min or less); MPC from this state projected to peak at ' + f1(c.mpc_peak_c) + ' C over ' + num(x.guard.horizon_min) + ' min' + (c.near && !c.holds ? ', over the limit too, so it does not hand over' : '') + '.'));
  const out = [h('div', 'blk', kids)];
  if (x.claude) out.push(replyBlock(x.claude, id, 'Claude\'s reply'));
  if (x.mpc) out.push(...mpcBlock(x.mpc));
  return out;
}
function whyBody(x, id) {
  if (id === 'rule') {
    const r = x.rule.readings;
    return [h('div', 'blk', [h('b', null, 'Rule that set the output'), h('p', null, x.rule.fired + '.'),
      h('p', 'dim', 'Hottest inlet ' + f2(r.max_inlet_c) + ' C against the ' + f1(r.inlet_limit_c) + ' C limit; supply air ' + (r.supply_air_c === null ? 'not measured' : f2(r.supply_air_c) + ' C') + '.')])];
  }
  if (id === 'pid') return [pidBlock(x.pid, 'PID loop on the supply air setpoint'), fanBlock(x.fan)];
  if (id === 'mpc') return mpcBlock(x.mpc);
  if (id === 'guard' || id === 'selfyield') return handoffBody(x, id);
  if (id === 'claude') return [replyBlock(x.claude, id, 'Claude\'s reply')];
  const hy = x.hybrid, kids = [h('b', null, 'Which layer moved'), h('p', null, hy.layer + '.'),
    h('p', 'dim', 'Supervisor now: inlet target ' + f1(hy.target_c) + ' C, fan floor ' + num(hy.fan_floor_pct) + '%, mode ' + hy.mode + '.')];
  if (hy.call) {
    kids.push(h('p', null, 'Claude was asked this minute (' + hy.call.trigger + ')' + (hy.changed.length ? '; it changed ' + hy.changed.join(', ') : '; nothing changed') + '.'));
    if (hy.call.error) kids.push(h('p', 'bad', 'Its reply was not usable: ' + hy.call.error + '; the PID loop ran on as before.'));
  } else kids.push(h('p', 'dim', 'Claude was not asked this minute.'));
  const out = [h('div', 'blk', kids)];
  if (hy.call) out.push(replyBlock(hy.call, id, 'Claude\'s reply'));
  if (hy.pid) out.push(pidBlock(hy.pid, 'PID loop under Claude\'s target'), fanBlock(hy.fan));
  return out;
}

// Every piece of text in a node tree, with whether it is shown verbatim.
export function nodeTexts(n, out = [], verbatim = false) {
  const v = verbatim || !!(n.attrs && n.attrs.verbatim);
  if (n.text !== null) out.push({ text: n.text, verbatim: v });
  if (n.kids) n.kids.forEach(k => nodeTexts(k, out, v));
  return out;
}

// ---- guard and self yield results (data/guard/summary.json, tools/guard_check.mjs) ----
const pc = v => (typeof v === 'number' && Number.isFinite(v) ? fmt(100 * v, 1) + '%' : '-');
const runsN = n => n + (n === 1 ? ' run' : ' runs');
const GUARD_HEAD = ['Scenario', 'Runs', 'Claude alone, min over', 'MPC alone, min over', 'Guard, min over', 'Removed', 'Peak inlet, Claude / MPC / Guard, C', 'Energy, Claude / MPC / Guard, kWh',
  'Handoffs', 'Mean lead, min', 'False', 'Missed', 'Too late', 'Worse than Claude, minutes / energy'];
const guardCells = s => [String(s.n), f2(s.claude.minutes_over_limit), f2(s.mpc.minutes_over_limit), f2(s.guard.minutes_over_limit), s.claude_over_total_min > 0 ? pc(s.share_removed) : 'never over',
  [s.claude, s.mpc, s.guard].map(x => f1(x.peak_inlet_c)).join(' / '), [s.claude, s.mpc, s.guard].map(x => fmt(x.energy_kwh, 0)).join(' / '),
  s.handoffs + (s.handoff_min ? ', mean minute ' + f1(s.handoff_min.mean) : ''), s.lead_min ? f1(s.lead_min.mean) + ' (n ' + s.lead_min.n + ')' : '-',
  String(s.false_handoffs), String(s.missed_handoffs), String(s.late_handoffs), s.worse_minutes + ' / ' + s.worse_energy];
const YIELD_HEAD = ['Scenario', 'Runs', 'Self yield, min over', 'MPC alone, min over', 'Peak inlet, Self yield / MPC, C', 'Energy, Self yield / MPC, kWh', 'Yields', 'Before the guard', 'Guard rule fired', 'False',
  'Same seed as Claude alone: runs, Claude / Self yield min over', 'Worse than Claude'];
const yieldCells = s => [String(s.n), f2(s.selfyield.minutes_over_limit), f2(s.mpc.minutes_over_limit), f1(s.selfyield.peak_inlet_c) + ' / ' + f1(s.mpc.peak_inlet_c), fmt(s.selfyield.energy_kwh, 0) + ' / ' + fmt(s.mpc.energy_kwh, 0),
  s.yields + (s.yield_min ? ', mean minute ' + f1(s.yield_min.mean) : ''), String(s.before_guard), String(s.guard_would_fire), s.false_yields + (s.false_not_known ? ', ' + s.false_not_known + ' not known' : ''),
  s.paired.n ? s.paired.n + ', ' + f2(s.paired.claude.minutes_over_limit) + ' / ' + f2(s.paired.selfyield.minutes_over_limit) : 'none', String(s.paired.worse_minutes)];

function resultTable(head, group, cells, names) {
  const rows = Object.entries(group.scenarios).map(([id, s]) => [names[id] || id, ...cells(s)]);
  if (rows.length > 1) rows.push(['All', ...cells(group.all)]);
  return h('div', 'scroll', [h('table', 'tbl', [h('thead', null, [h('tr', null, head.map(t => h('th', null, t)))]), h('tbody', null, rows.map(r => h('tr', null, r.map(c => h('td', null, c)))))])]);
}

// Where a supervised lane did worse than Claude alone or worse than MPC alone, by scenario, in words.
function lossText(group, lane, names) {
  const S = Object.entries(group.scenarios), list = a => a.map(([id]) => names[id] || id).join(', ');
  const vsMpc = S.filter(([, s]) => s[lane].minutes_over_limit > s.mpc.minutes_over_limit);
  const worse = S.filter(([, s]) => (lane === 'guard' ? s.worse_minutes : s.paired.worse_minutes) > 0);
  return (worse.length ? 'More minutes over the limit than Claude alone in at least one run on: ' + list(worse) + '. ' : 'No run had more minutes over the limit than Claude alone. ') +
    (vsMpc.length ? 'Lost to MPC alone on mean minutes over the limit on: ' + list(vsMpc) + '.' : 'Not behind MPC alone on mean minutes over the limit on any scenario.');
}

export function resultNodes(g, scenarios) {
  const names = Object.fromEntries(scenarios.map(s => [s.id, s.name || s.id])), p = (t, cls) => h('p', cls || null, t), out = [];
  const guardPart = (title, x, held) => { // held: the held out scenarios
    const a = x.all; if (!a) return;
    out.push(h('h3', null, title), p((a.claude_over_total_min > 0 ? 'The guard removed ' + pc(a.share_removed) + ' of Claude\'s time over the limit (' + f1(a.claude_over_total_min) + ' to ' + f1(a.guard_over_total_min) + ' minutes over ' + runsN(a.n) + ').' :
      'Claude alone never went over the limit in ' + runsN(a.n) + ', so there was nothing to remove; the guard finished with ' + f1(a.guard_over_total_min) + ' minutes over.') +
      ' Handoffs: ' + a.handoffs + '. False: ' + a.false_handoffs + '. Missed: ' + a.missed_handoffs + '. Too late, at or after Claude alone had crossed: ' + a.late_handoffs + '. ' +
      'The bar set before any run was at least half removed with no run made worse on minutes: ' + (a.share_removed >= 0.5 && a.worse_minutes === 0 ? 'met.' : 'not met.') + (held ? ' One run per scenario, so this is thin evidence.' : '')),
    p(lossText(x, 'guard', names)), resultTable(GUARD_HEAD, x, guardCells, names));
  };
  const yieldPart = (title, x) => {
    const a = x.all; if (!a) return;
    out.push(h('h3', null, title), p((a.yields ? 'Claude yielded in ' + a.yields + ' of ' + runsN(a.n) + ', ' + a.before_guard + ' of them before the guard would have forced it.' : 'Claude never yielded, in ' + runsN(a.n) + ', so MPC never took over.') + ' Counting the runs where the guard rule fired or Claude went over, it yielded first in ' +
      a.counted_before + ' of ' + a.counted + '. False yields, where Claude alone on the same seed never went over: ' + a.false_yields + (a.false_not_known ? ' (' + a.false_not_known + ' more have no Claude alone run to compare)' : '') + '.'),
    p(lossText(x, 'selfyield', names)), resultTable(YIELD_HEAD, x, yieldCells, names));
  };
  guardPart('Guard on the eight scenarios its thresholds were picked on', g.guard.tuning, false);
  guardPart('Guard on the three held out scenarios', g.guard.held_out, true);
  yieldPart('Self yield on the eight scenarios', g.selfyield.tuning);
  yieldPart('Self yield on the three held out scenarios', g.selfyield.held_out);
  return out;
}
