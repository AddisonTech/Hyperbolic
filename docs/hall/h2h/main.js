// Head to head on the page: the controls, 2 to 4 lane halls on one canvas (one viewport each, one shared
// camera), the synced clock, the scoreboard, warnings and recovery, trend charts, the decision inspector, the
// export and the statistics table. All text goes in with textContent. Live lanes run in the browser; Claude and
// Hybrid replay recordings.

import * as P from '../sim/params.js';
import { Session, LANES, LANE_IDS, KIND_TEXT, statsRows } from './core.js';
import { buildLaneHall, QUALITY } from './hall3d.js';
import { TrendCharts } from './charts.js';
import { decisionAt, explain } from './inspect.js';
import { buildExport } from './export.js';
import { fitFov } from './camfit.js';

const $ = id => document.getElementById(id);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const mmss = s => { const m = Math.floor(s / 60); return m + ':' + String(Math.floor(s % 60)).padStart(2, '0'); };
const f1 = v => (v === null || v === undefined ? '-' : Number(v).toFixed(1));
const f2 = v => (v === null || v === undefined ? '-' : Number(v).toFixed(2));
const SPEEDS = [30, 60, 120, 300];
const VIEW_DIR = [13.2, 13.6, 19], FIT_DIST = 27; // the reset view: direction from the hall's center, and distance

const H = {
  data: null, scen: null, seed: 1, picks: ['rule', 'mpc', 'claude'], playing: false, speed: 60, session: null,
  recs: {}, halls: [], cells: [], selected: [], gl: null, cam: null, ctl: null, raf: 0, last: 0, uiT: 0, chartT: 0,
  frames: [], fps: 0, pr: 1, loading: null, errors: [], visible: false, building: false,
  why: false, whyKey: '', whyFocus: null, whyOpen: new Set(), commit: 'unknown', boardRows: null,
};
window.hallH2H = H; // read by the local browser checks

const fetchJson = url => fetch(url, { cache: 'no-cache' }).then(r => { if (!r.ok) throw new Error(url + ': HTTP ' + r.status); return r.json(); });

async function loadData() {
  const index = await fetchJson('faults/index.json');
  const scenarios = await Promise.all(index.scenarios.map(id => fetchJson('faults/' + id + '.json')));
  const [live, recorded, recovery] = await Promise.all([fetchJson('data/stats/live.json'), fetchJson('data/stats/recorded.json'), fetchJson('data/stats/recovery.json')]);
  H.data = { scenarios, live, recorded, recovery };
  H.scen = scenarios[0];
  try { const v = await fetchJson('version.json'); if (v && typeof v.commit === 'string') H.commit = v.commit; } catch (e) { /* stays 'unknown' */ }
}

function seedsFor(scenId, picks) {
  const rec = picks.filter(id => LANES[id].kind === 'recorded');
  if (!rec.length) return Array.from({ length: 30 }, (_, i) => i + 1);
  let s = null;
  for (const id of rec) { const v = H.data.recorded.scenarios[scenId] && H.data.recorded.scenarios[scenId][id]; const seeds = v ? v.seeds : [];
    s = s === null ? seeds.slice() : s.filter(x => seeds.includes(x)); }
  return s;
}

// ---- controls ----
function buildControls() {
  const sel = $('hhScen'); sel.textContent = '';
  H.data.scenarios.forEach(s => { const o = el('option', null, s.name || s.id); o.value = s.id; sel.append(o); });
  sel.addEventListener('change', () => { H.scen = H.data.scenarios.find(s => s.id === sel.value); refreshSeeds(); rebuild(); });
  $('hhSeed').addEventListener('change', e => { H.seed = +e.target.value; rebuild(); });
  const lb = $('hhLanes'); lb.textContent = '';
  LANE_IDS.forEach(id => { const b = el('button', 'lanebtn'); b.type = 'button'; b.dataset.lane = id;
    const sw = el('i', 'sw' + (LANES[id].dash ? ' dash' : '')); sw.style.background = LANES[id].color;
    b.append(sw, el('span', null, LANES[id].label), el('small', null, LANES[id].kind === 'live' ? 'live' : 'recorded'));
    b.addEventListener('click', () => togglePick(id)); lb.append(b); });
  $('hhPlay').addEventListener('click', () => { if (!H.session) return; if (H.session.done) { restart(); setPlaying(true); } else setPlaying(!H.playing); });
  $('hhRestart').addEventListener('click', () => { restart(); setPlaying(true); });
  const sp = $('hhSpeeds'); sp.textContent = '';
  SPEEDS.forEach(v => { const b = el('button', null, v + 'x'); b.type = 'button'; b.dataset.hhspeed = v; b.setAttribute('aria-pressed', v === H.speed);
    b.setAttribute('aria-label', v + ' simulated seconds per second'); b.addEventListener('click', () => { H.speed = v; sp.querySelectorAll('button').forEach(x => x.setAttribute('aria-pressed', x === b)); }); sp.append(b); });
  $('hhTime').addEventListener('input', e => seek(+e.target.value * 60));
  $('hhView').addEventListener('click', resetView);
  $('hhWhy').addEventListener('click', () => setWhy(!H.why));
  $('whyClose').addEventListener('click', () => setWhy(false));
  $('hhExpJson').addEventListener('click', () => doExport('json'));
  $('hhExpSeries').addEventListener('click', () => doExport('series'));
  $('hhExpBoard').addEventListener('click', () => doExport('board'));
  H.charts.onPick = m => { setPlaying(false); seek(m * 60); H.whyFocus = null; setWhy(true, true); };
  syncPickButtons(); refreshSeeds();
}

function togglePick(id) {
  const on = H.picks.includes(id);
  if (on && H.picks.length <= 2) return say('Head to head needs at least 2 lanes.');
  if (!on && H.picks.length >= 4) return say('Up to 4 lanes at once: turn one off first.');
  H.picks = on ? H.picks.filter(x => x !== id) : LANE_IDS.filter(x => x === id || H.picks.includes(x));
  syncPickButtons(); refreshSeeds(); rebuild();
}
function syncPickButtons() { document.querySelectorAll('#hhLanes button').forEach(b => b.setAttribute('aria-pressed', H.picks.includes(b.dataset.lane))); }
function say(t) { $('hhStatus').textContent = t; }

function refreshSeeds() {
  const seeds = seedsFor(H.scen.id, H.picks), s = $('hhSeed'); s.textContent = '';
  if (!seeds.length) { say('No recording has every recorded lane picked on this scenario.'); return; }
  if (!seeds.includes(H.seed)) H.seed = seeds[0];
  seeds.forEach(v => { const o = el('option', null, 'Run ' + v); o.value = v; if (v === H.seed) o.selected = true; s.append(o); });
  $('hhDesc').textContent = H.scen.description || '';
}

function setPlaying(p) { H.playing = p; $('hhPlay').textContent = p ? 'Pause' : H.session && H.session.done ? 'Replay' : 'Play'; $('hhPlay').setAttribute('aria-pressed', p); }

// ---- sessions ----
async function rebuild() {
  const token = {}; H.building = token;
  say('Loading...');
  try {
    const recs = {};
    for (const id of H.picks) if (LANES[id].kind === 'recorded') {
      const dir = id === 'claude' ? 'data/claude_scenarios/' : 'data/hybrid_scenarios/', key = id + ':' + H.scen.id + ':' + H.seed;
      recs[id] = H.recs[key] || (H.recs[key] = await fetchJson(dir + H.scen.id + '_seed' + H.seed + '.json'));
    }
    if (H.building !== token) return;
    H.recsNow = recs;
    H.session = new Session({ scenario: H.scen, seed: H.seed, laneIds: H.picks, recordings: recs });
    say('');
  } catch (e) { H.errors.push(String(e)); say('Could not start: ' + (e.message || e)); return; }
  buildCells(); H.charts.setSession(H.session); renderStats(); H.boardRows = null; H.whyKey = ''; renderUi(true);
  $('hhTime').max = String(H.scen.duration_min); $('hhTime').value = '0';
  setPlaying(true);
}
function restart() { if (!H.session) return; H.session = new Session({ scenario: H.scen, seed: H.seed, laneIds: H.picks, recordings: H.recsNow || {} });
  H.charts.setSession(H.session); H.selected = H.selected.map(() => null); H.halls.forEach(h => h && h.select(null)); H.whyKey = ''; renderUi(true); }
function seek(t) { if (!H.session) return; restart(); H.session.advanceTo(t); renderUi(true); H.charts.draw(); }

// ---- lane cells and 3D ----
function quality(n) { return n <= 2 ? QUALITY.high : n === 3 ? QUALITY.medium : QUALITY.low; }

function initGL() {
  if (H.gl !== null) return;
  const cv = $('lanesCv');
  try { H.gl = new THREE.WebGLRenderer({ canvas: cv, antialias: true, powerPreference: 'high-performance' }); }
  catch (e) { H.gl = false; $('lanesNoGL').hidden = false; return; }
  H.gl.setScissorTest(true);
  H.gl.outputEncoding = THREE.sRGBEncoding;
  H.cam = new THREE.PerspectiveCamera(40, 1.6, 0.1, 160);
  H.ctl = new THREE.OrbitControls(H.cam, $('lanes'));
  H.ctl.enableDamping = true; H.ctl.maxPolarAngle = Math.PI * 0.48; H.ctl.minDistance = 6; H.ctl.maxDistance = 48;
  const ray = new THREE.Raycaster(), mp = new THREE.Vector2(); let down = null;
  $('lanes').addEventListener('pointerdown', e => { down = [e.clientX, e.clientY]; });
  $('lanes').addEventListener('pointerup', e => {
    if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 6) { down = null; return; } down = null;
    const k = H.cells.findIndex(c => { const r = c.el.getBoundingClientRect(); return e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom; });
    if (k < 0 || !H.halls[k]) return;
    if (e.target.closest && e.target.closest('.pop')) return;
    const r = H.cells[k].el.getBoundingClientRect();
    H.cam.aspect = r.width / r.height; H.cam.fov = cellFov(k, r.width / r.height); H.cam.updateProjectionMatrix();
    mp.set((e.clientX - r.left) / r.width * 2 - 1, -(e.clientY - r.top) / r.height * 2 + 1); ray.setFromCamera(mp, H.cam);
    const item = H.halls[k].pick(ray);
    H.selected[k] = item; H.halls[k].select(item); renderPop(k);
  });
}

// The camera looks at the center of the hall's bounding box; each cell gets the field of view that keeps the
// whole box in frame at its own shape (camfit.js), so the reset view frames the hall in any layout.
function hallCenter() { const b = H.halls[0] && H.halls[0].bounds; return b ? [(b.min[0] + b.max[0]) / 2, (b.min[1] + b.max[1]) / 2, (b.min[2] + b.max[2]) / 2] : [0, 1, 0]; }
function resetView() {
  if (!H.cam) return;
  const c = hallCenter(), l = Math.hypot(...VIEW_DIR);
  H.cam.position.set(c[0] + VIEW_DIR[0] / l * FIT_DIST, c[1] + VIEW_DIR[1] / l * FIT_DIST, c[2] + VIEW_DIR[2] / l * FIT_DIST);
  H.ctl.target.set(c[0], c[1], c[2]); H.ctl.update();
}
function cellFov(k, aspect) {
  const b = H.halls[k].bounds, p = H.cam.position, t = H.ctl.target;
  return fitFov({ min: b.min, max: b.max, pos: [p.x, p.y, p.z], target: [t.x, t.y, t.z], aspect, dist: FIT_DIST });
}

function buildCells() {
  const box = $('laneCells'); box.textContent = '';
  const n = H.session.ids.length, q = quality(n);
  $('lanes').dataset.n = String(n); $('lanes').style.setProperty('--n', String(n));
  H.cells = H.session.ids.map((id, k) => {
    const L = LANES[id], c = el('div', 'cell'); c.style.setProperty('--lane', L.color);
    const head = el('div', 'cellhead'); const sw = el('i', 'sw' + (L.dash ? ' dash' : '')); sw.style.background = L.color;
    head.append(sw, el('b', null, L.label), el('span', 'kind', KIND_TEXT[L.kind]));
    const warn = el('div', 'cellwarn'); warn.setAttribute('role', 'status');
    const foot = el('div', 'cellfoot');
    const pop = el('div', 'pop'); pop.hidden = true; pop.addEventListener('pointerdown', e => e.stopPropagation()); pop.addEventListener('wheel', e => e.stopPropagation());
    c.append(head, warn, foot, pop); box.append(c);
    return { el: c, warn, foot, pop };
  });
  H.selected = H.session.ids.map(() => null);
  const first = H.gl === null;
  initGL();
  H.halls = H.gl ? H.session.ids.map(() => buildLaneHall(THREE, q)) : [];
  if (first && H.gl) resetView();
  H.prMax = Math.min(window.devicePixelRatio || 1, n > 2 ? 1 : 1.5); H.pr = H.prMax;
  H.frames = [];
}

function renderPop(k) {
  const c = H.cells[k], item = H.selected[k], sim = H.session.lanes[k].sim;
  if (!item) { c.pop.hidden = true; return; }
  c.pop.hidden = false; c.pop.textContent = '';
  const close = el('button', 'x', 'Close'); close.type = 'button';
  close.addEventListener('click', ev => { ev.stopPropagation(); H.selected[k] = null; H.halls[k] && H.halls[k].select(null); c.pop.hidden = true; });
  const rows = [];
  let title;
  if (item.type === 'rack') {
    const i = item.i, r = Math.floor(i / P.RACKS_PER_ROW), j = i % P.RACKS_PER_ROW, z = r * P.SEGS + Math.floor(j / 2), hz = P.podOfRow(r) * P.SEGS + Math.floor(j / 2);
    title = 'Row ' + (r + 1) + ', rack ' + (j + 1);
    rows.push(['Inlet air', f1(sim.inlet[i]) + ' C' + (sim.inlet[i] > P.INLET_LIMIT_C ? ', over the limit' : '')], ['IT power', f1(sim.itKw[i]) + ' kW'],
      ['Cold aisle zone air', f1(sim.cold[z]) + ' C'], ['Hot air recirculating', Math.round((sim.recirc[z] || 0) * 100) + '%'], ['Hot aisle behind it', f1(sim.hot[hz]) + ' C']);
  } else if (item.type === 'crah') {
    const u = sim.crah[item.i];
    title = u.id;
    rows.push(['Status', u.status], ['Fan speed', Math.round(u.fan * 100) + '%'], ['Supply air, true', u.status === 'run' ? f1(u.supply) + ' C' : '-'],
      ['Supply air, its sensor', u.status === 'run' ? f1(u.supply + u.drift) + ' C' + (Math.abs(u.drift) > 0.05 ? ' (drifting)' : '') : '-'],
      ['Return air', f1(u.ret) + ' C'], ['Coil heat removed', Math.round((u.q || 0) / 1000) + ' kW']);
  } else {
    const u = sim.ch[item.i];
    title = u.id;
    rows.push(['State', u.state], ['Plant capacity running', Math.round(sim.capW / 1000) + ' of ' + Math.round(P.RATED_W / 1000) + ' kW'],
      ['Chilled water', f1(sim.chw) + ' C (setpoint ' + f1(P.CHW_SETPOINT_C) + ' C)'], ['Coil load', Math.round(sim.qCoils / 1000) + ' kW'], ['Utility', sim.utility]);
  }
  c.pop.append(el('b', null, title + ' (' + LANES[H.session.ids[k]].label + ')'), close);
  const dl = el('dl'); rows.forEach(([a, b]) => dl.append(el('dt', null, a), el('dd', null, String(b)))); c.pop.append(dl);
}

// ---- recovery estimate text (the page's estimate, h2h/recovery.js) ----
function spread(e) {
  const lo = e.lo_s === null || e.lo_s === undefined ? null : e.lo_s / 60, hi = e.hi_s === null || e.hi_s === undefined ? null : e.hi_s / 60;
  if (lo === null) return '';
  return ' (' + f1(lo) + ' to ' + (hi === null ? 'open' : f1(hi)) + ')';
}
function recText(e, t) {
  if (e.at === null) return 'hall disturbed since ' + mmss(e.start) + ', no estimate yet';
  const est = e.est_s / 60, low = e.confidence === 'low' ? ', low confidence' : '';
  if (e.actual_s !== null) return 'from ' + mmss(e.at) + ': estimated ' + f1(est) + ' min' + spread(e) + low + ', took ' + f1(e.actual_s / 60) + ' min';
  return 'from ' + mmss(e.at) + ': estimated ' + f1(est) + ' min' + spread(e) + low + ', ' + f1((t - e.at) / 60) + ' min so far';
}
function recNow(est, t) {
  const n = est.now;
  if (n.state === 'normal') { const last = est.episodes[est.episodes.length - 1]; return last && last.actual_s !== null ? 'Recovery: ' + recText(last, t) : ''; }
  if (n.state === 'estimate') return 'Recovery: about ' + f1(n.s / 60) + ' min' + spread({ lo_s: n.lo, hi_s: Number.isFinite(n.hi) ? n.hi : null }) + (n.confidence === 'low' ? ', low confidence' : '');
  return 'Recovery: ' + n.text;
}

// ---- scoreboard, warnings, recovery, stats ----
function boardSkeleton() {
  const tb = $('board'); tb.textContent = '';
  const hr = el('tr'); ['Lane', 'Peak inlet', 'Minutes above 27.0 C', 'Energy used', 'Time to recover', 'Place'].forEach(h => hr.append(el('th', null, h)));
  const thead = el('thead'); thead.append(hr); tb.append(thead);
  const body = el('tbody'); tb.append(body);
  H.boardRows = {};
  H.session.ids.forEach(id => {
    const L = LANES[id], tr = el('tr', 'pick'); tr.dataset.lane = id;
    const name = el('td'); const sw = el('i', 'sw' + (L.dash ? ' dash' : '')); sw.style.background = L.color;
    const why = el('button', 'whybtn', 'Why, at its peak'); why.type = 'button'; why.setAttribute('aria-label', 'Show why ' + L.label + ' did what it did at its peak inlet');
    why.addEventListener('click', ev => { ev.stopPropagation(); jumpToPeak(id); });
    name.append(sw, el('b', null, L.label), el('small', null, KIND_TEXT[L.kind]), why);
    const tds = ['Peak inlet', 'Minutes above 27.0 C', 'Energy used', 'Time to recover', 'Place'].map(t => { const d = el('td'); d.dataset.label = t; return d; });
    tr.append(name, ...tds);
    tr.addEventListener('click', () => jumpToPeak(id));
    body.append(tr);
    H.boardRows[id] = { tr, tds };
  });
}

function jumpToPeak(id) {
  const s = H.session; if (!s) return;
  const k = s.ids.indexOf(id), l = s.lanes[k], m = l.maxSeries;
  const first = Math.min(...s.scenario.faults.map(f => f.at_min)) * 60 / P.DT_S;
  let at = -1, v = -Infinity; for (let i = first; i < m.length; i++) if (m[i] > v) { v = m[i]; at = i; }
  const t = at < 0 ? s.t : (at + 1) * P.DT_S;
  setPlaying(false); seek(t); H.whyFocus = id; setWhy(true, true);
}

function renderUi(full) {
  const s = H.session; if (!s) return;
  const t = s.t, faults = s.activeFaults();
  $('hhClock').textContent = 'Minute ' + (t / 60).toFixed(1) + ' of ' + (s.end / 60) + (faults.length ? '. Faults now: ' + faults.join(', ') : '. No fault now');
  if (!$('hhTime').matches(':active')) $('hhTime').value = String(Math.floor(t / 60));
  const { final, order } = s.ranking();
  if (!H.boardRows) boardSkeleton();
  const body = $('board').tBodies[0];
  order.forEach(o => { const sc = o.score, row = H.boardRows[o.id], d = row.tds;
    row.tr.className = 'pick' + (o.place === 1 ? ' best' : '');
    d[0].textContent = Number.isFinite(sc.peak_inlet_c) ? f1(sc.peak_inlet_c) + ' C' : 'from the first fault'; d[0].className = sc.peak_inlet_c > P.INLET_LIMIT_C ? 'bad' : '';
    d[1].textContent = sc.minutes_over_limit.toFixed(2); d[1].className = sc.minutes_over_limit > 0 ? 'bad' : '';
    d[2].textContent = (sc.energy_kwh / 1000).toFixed(3) + ' MWh';
    d[3].textContent = sc.recover_min === null ? (final ? 'did not recover' : 'not yet') : sc.recover_min.toFixed(1) + ' min';
    d[4].textContent = String(o.place); });
  if ([...body.rows].map(r => r.dataset.lane).join() !== order.map(o => o.id).join()) order.forEach(o => body.append(H.boardRows[o.id].tr));
  const best = order.filter(o => o.place === 1).map(o => LANES[o.id].label).join(' and ');
  $('boardBest').textContent = (final ? 'Handled it best: ' : 'Leading so far: ') + best + '.';
  // per lane: warning now, crossings, recovery estimate against actual
  const wt = $('warnT'); wt.textContent = '';
  const whr = el('tr'); ['Lane', 'Warnings', 'Limit crossings', 'Recovery, estimate against actual'].forEach(h => whr.append(el('th', null, h)));
  const wthead = el('thead'); wthead.append(whr); wt.append(wthead); const wb = el('tbody');
  s.lanes.forEach((l, k) => {
    const id = s.ids[k], m = l.monitor, c = H.cells[k], est = l.trace.est;
    if (c) {
      if (m.warning) { c.warn.textContent = 'Early warning: limit in about ' + Math.max(0, m.warning.ttl_s / 60).toFixed(1) + ' min (' + m.warning.by + ')'; c.warn.className = 'cellwarn on'; }
      else if (l.sim.maxInlet > P.INLET_LIMIT_C) { c.warn.textContent = 'Over the limit: ' + f1(l.sim.maxInlet) + ' C'; c.warn.className = 'cellwarn over'; }
      else { c.warn.textContent = ''; c.warn.className = 'cellwarn'; }
      c.el.classList.toggle('alarm', l.sim.alarms.length > 0);
      const rn = recNow(est, t);
      c.foot.textContent = 'Hottest inlet ' + f1(l.sim.maxInlet) + ' C, setpoint ' + f1(l.cur.sp) + ' C, fans ' + Math.round(l.cur.fan) + '%' + (rn ? '. ' + rn : '');
      if (H.selected[k]) renderPop(k);
    }
    const tr = el('tr'); const name = el('td'); const sw = el('i', 'sw' + (LANES[id].dash ? ' dash' : '')); sw.style.background = LANES[id].color; name.append(sw, el('b', null, LANES[id].label));
    const wl = m.warnings.map(w => mmss(w.t_on) + ' (' + w.by + ')');
    const cl = m.crossings.map(x => mmss(x.t) + (x.warned ? ', warned ' + Math.round(x.lead_s) + ' s before' : ', not warned'));
    const rl = est.episodes.map(e => recText(e, t));
    if (est.now.state === 'waiting' || est.now.state === 'settling') rl.push('now: ' + est.now.text);
    tr.append(name, el('td', null, wl.length ? wl.join('; ') : 'none'), el('td', null, cl.length ? cl.join('; ') : 'none'), el('td', null, rl.length ? rl.join('; ') : 'no recovery tracked yet'));
    wb.append(tr);
  });
  wt.append(wb);
  if (H.why) renderWhy(full);
}

function renderStats() {
  const rows = statsRows(H.data.live, H.data.recorded, H.scen.id), tb = $('statsT'); tb.textContent = '';
  const hr = el('tr'); ['Controller', 'Runs', 'Peak inlet, C', 'Minutes above 27.0 C', 'Energy, kWh', 'Time to recover, min'].forEach(h => hr.append(el('th', null, h)));
  const th = el('thead'); th.append(hr); tb.append(th); const body = el('tbody');
  const cell = m => m.n ? m.mean.toFixed(2) + ' ± ' + m.sd.toFixed(2) + ' (worst ' + m.worst.toFixed(2) + ', n ' + m.n + ')' : 'no runs';
  rows.forEach(r => { const tr = el('tr'); const name = el('td'); const sw = el('i', 'sw' + (LANES[r.id].dash ? ' dash' : '')); sw.style.background = LANES[r.id].color;
    name.append(sw, el('b', null, r.label), el('small', null, KIND_TEXT[r.kind]));
    const rec = r.s.recover_min;
    tr.append(name, el('td', null, String(r.n)), el('td', null, cell(r.s.peak_inlet_c)), el('td', null, cell(r.s.minutes_over_limit)),
      el('td', null, r.s.energy_kwh.mean.toFixed(0) + ' ± ' + r.s.energy_kwh.sd.toFixed(0) + ' (worst ' + r.s.energy_kwh.worst.toFixed(0) + ', n ' + r.s.energy_kwh.n + ')'),
      el('td', null, rec.n ? rec.mean.toFixed(2) + ' (n ' + rec.n + (rec.not_recovered ? ', ' + rec.not_recovered + ' did not recover' : '') + ')' : 'none recovered'));
    body.append(tr); });
  // recovery estimate error on this scenario, every lane and run (tools/recovery_eval.mjs)
  const re = H.data.recovery.scenarios[H.scen.id];
  if (re) {
    const tr = el('tr', 'recerr'), a = el('td', null, 'Recovery estimate error'), b = el('td');
    b.colSpan = 5;
    const d = re.display, df = re.display_forward, m = re.monitor;
    b.textContent = 'Estimated minus actual, every lane and run: mean absolute error ' + f2(d.meanAbs) + ' min, median ' + f2(d.medianAbs) + ', 90th percentile ' + f2(d.p90abs) + ', n ' + d.n +
      (df.n ? ' (of these, ' + df.n + ' made while the hall was still above its target: mean absolute error ' + f2(df.meanAbs) + ' min)' : ' (none made while the hall was still above its target)') +
      '. The monitor\'s estimate in the scores: mean absolute error ' + f2(m.meanAbs) + ' min, n ' + m.n + '.';
    tr.append(a, b); body.append(tr);
  }
  tb.append(body);
  $('statsScen').textContent = H.scen.name || H.scen.id;
}

// ---- decision inspector ----
function setWhy(on, scroll) {
  H.why = on; $('why').hidden = !on; $('hhWhy').setAttribute('aria-pressed', on); $('hhWhy').textContent = on ? 'Hide why' : 'Why: each lane\'s decision now';
  H.whyKey = '';
  if (on) { renderWhy(true); if (scroll) $('why').scrollIntoView({ block: 'nearest' }); }
}

function kv(dl, a, b) { dl.append(el('dt', null, a), el('dd', null, String(b))); }

function renderWhy() {
  const s = H.session; if (!s || !H.why) return;
  const idx = s.lanes.map(l => decisionAt(l, s.t));
  const key = s.scenario.id + ':' + s.seed + ':' + s.ids.join(',') + ':' + idx.join(',') + ':' + (H.whyFocus || '');
  $('whyHead').textContent = 'Why, at minute ' + (s.t / 60).toFixed(1) + ': the last decision each lane made';
  if (key === H.whyKey) return;
  // keep open any "readings given" boxes the reader opened
  document.querySelectorAll('#whyCards details[data-k]').forEach(d => { if (d.open) H.whyOpen.add(d.dataset.k); else H.whyOpen.delete(d.dataset.k); });
  H.whyKey = key;
  const box = $('whyCards'); box.textContent = '';
  s.lanes.forEach((l, k) => {
    const id = s.ids[k], L = LANES[id], i = idx[k];
    const card = el('article', 'whycard' + (H.whyFocus === id ? ' focus' : '')); card.style.setProperty('--lane', L.color);
    const head = el('div', 'whyhead'); const sw = el('i', 'sw' + (L.dash ? ' dash' : '')); sw.style.background = L.color;
    head.append(sw, el('b', null, L.label), el('span', 'kind', KIND_TEXT[L.kind]));
    card.append(head);
    const x = i >= 0 ? explain(l, id, i) : null;
    if (!x) { card.append(el('p', 'dim', 'No decision yet.')); box.append(card); return; }
    card.append(el('p', 'when', 'Decision at minute ' + (x.t_s / 60).toFixed(0) + ' (' + mmss(x.t_s) + ')'));
    whyBody(card, x, id);
    // readings at that step
    const rd = el('details'); rd.dataset.k = id + ':readings'; rd.open = H.whyOpen.has(rd.dataset.k);
    rd.append(el('summary', null, 'Readings at that step'));
    const dl = el('dl'); const r = x.readings;
    kv(dl, 'Hottest inlet', f2(r.max_inlet_c) + ' C, ' + r.hottest_rack); kv(dl, 'Mean inlet', f2(r.mean_inlet_c) + ' C');
    kv(dl, 'Supply air', r.supply_air_c === null ? 'no unit running' : f2(r.supply_air_c) + ' C'); kv(dl, 'Setpoint, fans', f2(r.setpoint_c) + ' C, ' + r.fan_pct + '%');
    kv(dl, 'IT power', r.it_kw + ' kW'); kv(dl, 'Plant', r.capacity_kw + ' kW running, coil load ' + r.coil_load_kw + ' kW');
    kv(dl, 'Chilled water', f2(r.chilled_water_c) + ' C, utility ' + r.utility); kv(dl, 'Alarms', r.alarms.length ? r.alarms.join('; ') : 'none');
    rd.append(dl); card.append(rd);
    // envelope
    const env = el('div', 'env');
    env.append(el('b', null, 'Safety envelope'));
    const asked = x.asked.setpoint_c === null && x.asked.fan_pct === null ? 'no usable request' : 'asked ' + (x.asked.setpoint_c === null ? 'no setpoint change' : f2(x.asked.setpoint_c) + ' C') + ', ' + (x.asked.fan_pct === null ? 'no fan change' : f1(x.asked.fan_pct) + '%');
    env.append(el('p', null, asked + '; applied ' + f2(x.applied.setpoint_c) + ' C, ' + f1(x.applied.fan_pct) + '%.'));
    if (x.fallback) env.append(el('p', 'bad', 'Fallback: ' + x.fallback));
    if (x.envelope.length) { const ul = el('ul'); x.envelope.forEach(c => ul.append(el('li', null, c.field + ': ' + c.rule + ' limit, ' + c.why + ' (asked ' + c.asked + ', set ' + c.set + ')'))); env.append(ul); }
    else if (!x.fallback) env.append(el('p', 'dim', 'The envelope changed nothing.'));
    card.append(env);
    box.append(card);
  });
}

function pidBlock(card, p, title) {
  const b = el('div', 'blk'); b.append(el('b', null, title));
  const dl = el('dl');
  kv(dl, 'Inlet target', f2(p.setpoint_target_c) + ' C'); kv(dl, 'Measured, hottest inlet', f2(p.measured_c) + ' C'); kv(dl, 'Error', f2(p.error_c) + ' C');
  kv(dl, 'P term', (p.first_step ? 'none on the first step' : signed(p.p_c) + ' C') + ' (gain ' + p.kp + ')'); kv(dl, 'I term', signed(p.i_c) + ' C (reset time ' + p.ti_s + ' s)');
  kv(dl, 'D term', '0 C (no derivative gain)'); kv(dl, 'Setpoint before', f2(p.setpoint_before_c) + ' C'); kv(dl, 'Output', f2(p.output_c) + ' C');
  kv(dl, 'Clamp on the output', p.clamp || 'none');
  b.append(dl); card.append(b);
}
function fanBlock(card, f) {
  const b = el('div', 'blk'); b.append(el('b', null, 'Fans'));
  b.append(el('p', null, f.bound === 'alarm' ? 'An equipment alarm is up, so fans at ' + f.output_pct + '%.' :
    f.rule + ': ' + f.follow_pct + '%' + (f.floor_pct !== null ? ', fan floor ' + f.floor_pct + '%' : '') + ', so ' + f.output_pct + '%' + (f.bound ? ' (' + f.bound + ')' : '') + '.'));
  card.append(b);
}
const signed = v => (v >= 0 ? '+' : '') + Number(v).toFixed(3);

function replyBlock(card, c, laneId, title) {
  const b = el('div', 'blk'); b.append(el('b', null, title));
  if (c.reply_text === null) b.append(el('p', 'dim', 'No reply was recorded for this step.'));
  else { b.append(el('p', 'dim', 'Exactly as recorded' + (c.model ? ' from ' + c.model : '') + ':')); b.append(el('pre', 'reply', c.reply_text)); }
  if (c.note) b.append(el('p', 'bad', c.note.charAt(0).toUpperCase() + c.note.slice(1) + '.'));
  const g = el('details'); g.dataset.k = laneId + ':given:' + title; g.open = H.whyOpen.has(g.dataset.k);
  g.append(el('summary', null, 'Readings Claude was given'));
  g.append(el('pre', 'given', c.readings_given === null ? 'not available' : JSON.stringify(c.readings_given, null, 1)));
  b.append(g); card.append(b);
}

function whyBody(card, x, id) {
  if (id === 'rule') {
    const b = el('div', 'blk'); b.append(el('b', null, 'Rule that set the output'));
    b.append(el('p', null, x.rule.fired + '.'));
    const r = x.rule.readings;
    b.append(el('p', 'dim', 'Hottest inlet ' + f2(r.max_inlet_c) + ' C against the ' + f1(r.inlet_limit_c) + ' C limit; supply air ' + (r.supply_air_c === null ? 'not measured' : f2(r.supply_air_c) + ' C') + '.'));
    card.append(b);
  } else if (id === 'pid') {
    pidBlock(card, x.pid, 'PID loop on the supply air setpoint'); fanBlock(card, x.fan);
  } else if (id === 'mpc') {
    const m = x.mpc, b = el('div', 'blk'); b.append(el('b', null, 'MPC, ' + m.horizon_min + ' minute horizon'));
    b.append(el('p', null, 'Chosen: toward ' + m.chosen.toward_setpoint_c + ' C and fans ' + m.chosen.toward_fan_pct + '%; this minute ' + f2(m.chosen.first_setpoint_c) + ' C and ' + f1(m.chosen.first_fan_pct) + '%. Predicted hottest inlet ' + f2(m.chosen.predicted_inlet_end_c) + ' C at the end.'));
    b.append(el('p', null, 'Cost ' + m.cost.total + ': energy ' + m.cost.energy + ', soft inlet penalty ' + m.cost.soft_penalty + ', hard inlet penalty ' + m.cost.hard_penalty + '.'));
    b.append(el('p', null, 'Binding: ' + m.binding.join('; ') + '.'));
    b.append(el('p', 'dim', 'Model offset ' + m.model.offset_c + ' C, chilled water warming ' + m.model.chilled_water_warming_c_per_min + ' C per minute, ' + m.model.running_crahs + ' cooling units running.'));
    const pd = el('details'); pd.dataset.k = 'mpc:prediction'; pd.open = H.whyOpen.has(pd.dataset.k); pd.append(el('summary', null, 'Prediction, minute by minute'));
    const t = el('table', 'mini'); const hr = el('tr'); ['Minute', 'Setpoint, C', 'Fans, %', 'Hottest inlet, C'].forEach(h => hr.append(el('th', null, h))); t.append(hr);
    m.prediction.forEach(p => { const tr = el('tr'); [p.minute, f2(p.setpoint_c), f1(p.fan_pct), f2(p.inlet_c)].forEach(v => tr.append(el('td', null, String(v)))); t.append(tr); });
    pd.append(t); b.append(pd); card.append(b);
  } else if (id === 'claude') {
    replyBlock(card, x.claude, id, 'Claude\'s reply');
  } else if (id === 'hybrid') {
    const h = x.hybrid, b = el('div', 'blk'); b.append(el('b', null, 'Which layer moved'));
    b.append(el('p', null, h.layer + '.'));
    b.append(el('p', 'dim', 'Supervisor now: inlet target ' + f1(h.target_c) + ' C, fan floor ' + h.fan_floor_pct + '%, mode ' + h.mode + '.'));
    if (h.call) {
      b.append(el('p', null, 'Claude was asked this minute (' + h.call.trigger + ')' + (h.changed.length ? '; it changed ' + h.changed.join(', ') : '; nothing changed') + '.'));
      if (h.call.error) b.append(el('p', 'bad', 'Its reply was not usable: ' + h.call.error + '; the PID loop ran on as before.'));
    } else b.append(el('p', 'dim', 'Claude was not asked this minute.'));
    card.append(b);
    if (h.call) replyBlock(card, h.call, id, 'Claude\'s reply');
    if (h.pid) { pidBlock(card, h.pid, 'PID loop under Claude\'s target'); fanBlock(card, h.fan); }
  }
}

// ---- export ----
function download(name, text, type) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = el('a'); a.href = url; a.download = name; document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}
function doExport(what) {
  const s = H.session; if (!s) return;
  const x = buildExport(s, { commit: H.commit });
  const base = 'hall-h2h_' + s.scenario.id + '_seed' + s.seed + '_' + s.ids.join('-') + '_min' + Math.floor(s.t / 60);
  if (what === 'json') download(base + '.json', JSON.stringify(x.json, null, 1), 'application/json');
  else if (what === 'series') download(base + '_series.csv', x.seriesCsv, 'text/csv');
  else download(base + '_scoreboard.csv', x.scoreboardCsv, 'text/csv');
  say('Exported ' + (what === 'json' ? 'the full record' : what === 'series' ? 'the time series' : 'the scoreboard') + ' at minute ' + Math.floor(s.t / 60) + (s.done ? '' : ' (the run is not finished)') + '.');
}

// ---- loop ----
function frame(now) {
  H.raf = requestAnimationFrame(frame);
  const dt = Math.min(0.1, (now - (H.last || now)) / 1000); H.last = now;
  const s = H.session; if (!s) return;
  try {
    if (H.playing && !s.done) { s.play(dt * H.speed); if (s.done) setPlaying(false); }
    if (H.gl && H.halls.length) draw(dt, now);
    H.uiT += dt; if (H.uiT > 0.25) { H.uiT = 0; renderUi(false); }
    H.chartT += dt; if (H.chartT > 0.5) { H.chartT = 0; H.charts.draw(); }
  } catch (e) { H.errors.push(String(e && e.stack || e)); setPlaying(false); say('Stopped: ' + (e.message || e)); }
}

function draw(dt, now) {
  const wrap = $('lanes'), cv = $('lanesCv'), w = wrap.clientWidth, h = wrap.clientHeight;
  if (cv.width !== Math.round(w * H.pr) || cv.height !== Math.round(h * H.pr)) { H.gl.setPixelRatio(H.pr); H.gl.setSize(w, h, false); }
  const wr = wrap.getBoundingClientRect();
  if (wr.bottom < 0 || wr.top > window.innerHeight) return; // scrolled out of view
  H.ctl.update();
  H.gl.setScissorTest(false); H.gl.setClearColor(0x06090b, 1); H.gl.clear(); H.gl.setScissorTest(true);
  H.cells.forEach((c, k) => {
    const r = c.el.getBoundingClientRect(), x = r.left - wr.left, y = r.top - wr.top, cw = r.width, ch = r.height;
    if (cw < 2 || ch < 2) return;
    H.halls[k].update(H.session.lanes[k].sim, dt, now);
    H.cam.aspect = cw / ch; H.cam.fov = cellFov(k, cw / ch); H.cam.updateProjectionMatrix();
    H.gl.setViewport(x, h - y - ch, cw, ch); H.gl.setScissor(x, h - y - ch, cw, ch);
    H.gl.render(H.halls[k].scene, H.cam);
  });
  // frame rate, and fewer pixels if it is not keeping up
  H.frames.push(dt); if (H.frames.length > 90) H.frames.shift();
  if (H.frames.length === 90) { const avg = H.frames.reduce((a, b) => a + b, 0) / 90; H.fps = 1 / avg;
    if (avg > 1 / 40 && H.pr > 0.6) { H.pr = Math.max(0.6, H.pr - 0.2); H.frames = []; }
    else if (avg < 1 / 55 && H.pr < H.prMax) { H.pr = Math.min(H.prMax, H.pr + 0.1); H.frames = []; } }
  $('hhFps').textContent = H.fps ? Math.round(H.fps) + ' fps, ' + H.cells.length + ' halls' : '';
}

// ---- mode ----
async function show(on) {
  H.visible = on; $('h2h').hidden = !on;
  if (!on) { cancelAnimationFrame(H.raf); H.raf = 0; setPlaying(false); return; }
  if (!H.data) {
    try { H.loading = H.loading || loadData(); await H.loading; }
    catch (e) { H.errors.push(String(e)); say('Could not load the scenarios (' + (e.message || e) + ').'); return; }
    H.charts = new TrendCharts($('charts'), $('chartTip'));
    buildControls(); await rebuild();
  } else if (H.session && !H.session.done) setPlaying(true);
  if (!H.raf) { H.last = 0; H.raf = requestAnimationFrame(frame); }
}
document.addEventListener('hall-mode', e => show(e.detail === 'h2h'));
if (document.body.classList.contains('h2h')) show(true);
window.addEventListener('resize', () => H.charts && H.charts.draw());
