// Export of one head-to-head run, built in the browser (or in Node for the tests): the full record as JSON,
// and the per-step time series and the scoreboard as CSV. Everything comes from what the lanes recorded.

import * as P from '../sim/params.js';
import { rank } from '../sim/score.js';
import { LANES, KIND_TEXT } from './core.js';
import { explain } from './inspect.js';

export const SERIES_COLUMNS = ['lane', 'kind', 't_s', 'max_inlet_c', 'mean_inlet_c', 'it_power_kw', 'cooling_capacity_kw', 'coil_load_kw',
  'chilled_water_c', 'setpoint_c', 'fan_pct', 'supply_air_c'];
const SERIES_KEYS = ['max', 'mean', 'it', 'cap', 'coil', 'chw', 'sp', 'fan', 'supply'];
const SCORE_KEYS = ['peak_inlet_c', 'minutes_over_limit', 'energy_kwh', 'cooling_kwh', 'it_kwh', 'recover_min', 'pre_fault_inlet_c', 'decisions',
  'clamped', 'fallback', 'warnings', 'crossings', 'crossings_warned', 'min_lead_s'];

const r = (v, k) => (v === null || v === undefined || !Number.isFinite(v) ? v : Math.round(v * 10 ** k) / 10 ** k);

export function exportHeader(session, commit) {
  return {
    scenario: session.scenario.id, scenario_name: session.scenario.name, seed: session.seed,
    lanes: session.ids.map(id => ({ id, label: LANES[id].label, kind: KIND_TEXT[LANES[id].kind] })),
    page_commit: commit || 'unknown', sim_step_s: P.DT_S, sim_time_s: session.t, duration_s: session.end, complete: session.done,
  };
}

export function buildExport(session, { commit } = {}) {
  const header = exportHeader(session, commit);
  const scores = session.scores(), order = rank(scores);
  const scoreboard = order.map(o => ({ rank: o.place, lane: o.id, label: LANES[o.id].label, kind: KIND_TEXT[LANES[o.id].kind], ...o.score }));
  const lanes = session.lanes.map((l, k) => {
    const id = session.ids[k], st = l.trace.steps, m = l.monitor;
    const series = {};
    SERIES_KEYS.forEach(key => { series[key] = st[key].slice(); });
    series.t = st.t.slice();
    return {
      id, label: LANES[id].label, kind: KIND_TEXT[LANES[id].kind], series,
      warnings: m.warnings.map(w => ({ ...w })), crossings: m.crossings.map(c => ({ ...c })),
      recovery_estimates: {
        monitor: m.episodes.map(e => ({ start_s: e.start, estimated_at_s: e.est_at, estimate_s: e.est_s, recovered_at_s: e.recovered_at, actual_s: e.actual_s })),
        display: l.trace.est.episodes.map(e => ({ start_s: e.start, estimated_at_s: e.at, estimate_s: e.est_s, low_s: e.lo_s, high_s: e.hi_s,
          confidence: e.confidence, basis: e.basis, recovered_at_s: e.recovered_at, actual_s: e.actual_s })),
      },
      decisions: l.decisions.map((d, i) => explain(l, id, i)),
    };
  });
  const json = {
    header, scoreboard,
    faults: { scheduled: session.scenario.faults.map(f => ({ ...f })), log: session.lanes[0].faultLog.map(([t, ids]) => ({ t_s: t, active: ids ? ids.split(',') : [] })) },
    lanes,
    notes: {
      series: 'one row per ' + P.DT_S + ' s simulator step, after the step',
      recovery_estimates: 'monitor: the estimate the scores and recordings hold; display: the page\'s estimate, made from what a controller could know at the time',
    },
  };
  return { json, seriesCsv: seriesCsv(header, lanes), scoreboardCsv: scoreboardCsv(header, scoreboard) };
}

function headerLines(h) {
  return ['# scenario: ' + h.scenario + ' (' + h.scenario_name + ')', '# seed: ' + h.seed,
    ...h.lanes.map(l => '# lane ' + l.id + ': ' + l.label + ', ' + l.kind), '# page commit: ' + h.page_commit,
    '# simulator time: ' + h.sim_time_s + ' of ' + h.duration_s + ' s' + (h.complete ? '' : ' (run not finished)')];
}

const cell = v => (v === null || v === undefined ? '' : typeof v === 'string' ? (/[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v) : String(v));

function seriesCsv(h, lanes) {
  const out = headerLines(h);
  out.push(SERIES_COLUMNS.join(','));
  const dig = { max: 3, mean: 3, it: 2, cap: 2, coil: 2, chw: 3, sp: 4, fan: 4, supply: 3 };
  for (const l of lanes) {
    const s = l.series;
    for (let i = 0; i < s.t.length; i++) out.push([l.id, l.kind, s.t[i], ...SERIES_KEYS.map(k => r(s[k][i], dig[k]))].map(cell).join(','));
  }
  return out.join('\n') + '\n';
}

function scoreboardCsv(h, rows) {
  const out = headerLines(h);
  out.push(['rank', 'lane', 'label', 'kind', ...SCORE_KEYS].join(','));
  for (const row of rows) out.push([row.rank, row.lane, row.label, row.kind, ...SCORE_KEYS.map(k => row[k])].map(cell).join(','));
  return out.join('\n') + '\n';
}
