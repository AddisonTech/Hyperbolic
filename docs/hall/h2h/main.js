// Head to head on the page: the controls, 2 to 4 lane halls on one canvas (one viewport each, one shared
// camera), the synced clock, the scoreboard, warnings and recovery, trend charts and the statistics table.
// All text goes in with textContent. Live lanes run in the browser; Claude and Hybrid replay recordings.

import * as P from '../sim/params.js';
import { Session, LANES, LANE_IDS, KIND_TEXT, statsRows } from './core.js';
import { buildLaneHall, QUALITY } from './hall3d.js';
import { TrendCharts } from './charts.js';

const $ = id => document.getElementById(id);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const mmss = s => { const m = Math.floor(s / 60); return m + ':' + String(Math.floor(s % 60)).padStart(2, '0'); };
const f1 = v => (v === null || v === undefined ? '-' : Number(v).toFixed(1));
const SPEEDS = [30, 60, 120, 300];

const H = {
  data: null, scen: null, seed: 1, picks: ['rule', 'mpc', 'claude'], playing: false, speed: 60, session: null,
  recs: {}, halls: [], cells: [], selected: [], gl: null, cam: null, ctl: null, raf: 0, last: 0, uiT: 0, chartT: 0,
  frames: [], fps: 0, pr: 1, loading: null, errors: [], visible: false, building: false,
};
window.hallH2H = H; // read by the local browser checks

const fetchJson = url => fetch(url, { cache: 'no-cache' }).then(r => { if (!r.ok) throw new Error(url + ': HTTP ' + r.status); return r.json(); });

async function loadData() {
  const index = await fetchJson('faults/index.json');
  const scenarios = await Promise.all(index.scenarios.map(id => fetchJson('faults/' + id + '.json')));
  const [live, recorded] = await Promise.all([fetchJson('data/stats/live.json'), fetchJson('data/stats/recorded.json')]);
  H.data = { scenarios, live, recorded };
  H.scen = scenarios[0];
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
  buildCells(); H.charts.setSession(H.session); renderStats(); renderUi(true);
  $('hhTime').max = String(H.scen.duration_min); $('hhTime').value = '0';
  setPlaying(true);
}
function restart() { if (!H.session) return; H.session = new Session({ scenario: H.scen, seed: H.seed, laneIds: H.picks, recordings: H.recsNow || {} });
  H.charts.setSession(H.session); H.selected = H.selected.map(() => null); H.halls.forEach(h => h && h.select(null)); renderUi(true); }
function seek(t) { if (!H.session) return; restart(); H.session.advanceTo(t); renderUi(true); }

// ---- lane cells and 3D ----
function quality(n) { return n <= 2 ? QUALITY.high : n === 3 ? QUALITY.medium : QUALITY.low; }

function initGL() {
  if (H.gl !== null) return;
  const cv = $('lanesCv');
  try { H.gl = new THREE.WebGLRenderer({ canvas: cv, antialias: true, powerPreference: 'high-performance' }); }
  catch (e) { H.gl = false; $('lanesNoGL').hidden = false; return; }
  H.gl.setScissorTest(true);
  H.gl.outputEncoding = THREE.sRGBEncoding;
  H.cam = new THREE.PerspectiveCamera(42, 1.6, 0.1, 140);
  H.ctl = new THREE.OrbitControls(H.cam, $('lanes'));
  H.ctl.enableDamping = true; H.ctl.maxPolarAngle = Math.PI * 0.48; H.ctl.minDistance = 6; H.ctl.maxDistance = 40;
  resetView();
  const ray = new THREE.Raycaster(), mp = new THREE.Vector2(); let down = null;
  $('lanes').addEventListener('pointerdown', e => { down = [e.clientX, e.clientY]; });
  $('lanes').addEventListener('pointerup', e => {
    if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 6) { down = null; return; } down = null;
    const k = H.cells.findIndex(c => { const r = c.el.getBoundingClientRect(); return e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom; });
    if (k < 0 || !H.halls[k]) return;
    if (e.target.closest && e.target.closest('.pop')) return;
    const r = H.cells[k].el.getBoundingClientRect();
    mp.set((e.clientX - r.left) / r.width * 2 - 1, -(e.clientY - r.top) / r.height * 2 + 1); ray.setFromCamera(mp, H.cam);
    const item = H.halls[k].pick(ray);
    H.selected[k] = item; H.halls[k].select(item); renderPop(k);
  });
}
function resetView() { if (!H.cam) return; H.cam.position.set(15, 14, 19); H.ctl.target.set(1.8, 0.4, 0); H.ctl.update(); }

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
  initGL();
  H.halls = H.gl ? H.session.ids.map(() => buildLaneHall(THREE, q)) : [];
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

// ---- scoreboard, warnings, recovery, stats ----
function renderUi(full) {
  const s = H.session; if (!s) return;
  const t = s.t, faults = s.activeFaults();
  $('hhClock').textContent = 'Minute ' + (t / 60).toFixed(1) + ' of ' + (s.end / 60) + (faults.length ? '. Faults now: ' + faults.join(', ') : '. No fault now');
  if (!$('hhTime').matches(':active')) $('hhTime').value = String(Math.floor(t / 60));
  const { final, order } = s.ranking();
  const tb = $('board'); tb.textContent = '';
  const hr = el('tr'); ['Lane', 'Peak inlet', 'Minutes above 27.0 C', 'Energy used', 'Time to recover', 'Place'].forEach(h => hr.append(el('th', null, h)));
  const thead = el('thead'); thead.append(hr); tb.append(thead);
  const body = el('tbody');
  order.forEach(o => { const L = LANES[o.id], sc = o.score, tr = el('tr', o.place === 1 ? 'best' : '');
    const name = el('td'); const sw = el('i', 'sw' + (L.dash ? ' dash' : '')); sw.style.background = L.color; name.append(sw, el('b', null, L.label), el('small', null, KIND_TEXT[L.kind]));
    tr.append(name, el('td', sc.peak_inlet_c > P.INLET_LIMIT_C ? 'bad' : '', Number.isFinite(sc.peak_inlet_c) ? f1(sc.peak_inlet_c) + ' C' : 'from the first fault'), el('td', sc.minutes_over_limit > 0 ? 'bad' : '', sc.minutes_over_limit.toFixed(2)),
      el('td', null, (sc.energy_kwh / 1000).toFixed(3) + ' MWh'), el('td', null, sc.recover_min === null ? (final ? 'did not recover' : 'not yet') : sc.recover_min.toFixed(1) + ' min'),
      el('td', null, String(o.place)));
    body.append(tr); });
  tb.append(body);
  const best = order.filter(o => o.place === 1).map(o => LANES[o.id].label).join(' and ');
  $('boardBest').textContent = (final ? 'Handled it best: ' : 'Leading so far: ') + best + '.';
  // per lane: warning now, crossings, recovery estimate against actual
  const wt = $('warnT'); wt.textContent = '';
  const whr = el('tr'); ['Lane', 'Warnings', 'Limit crossings', 'Recovery, estimate against actual'].forEach(h => whr.append(el('th', null, h)));
  const wthead = el('thead'); wthead.append(whr); wt.append(wthead); const wb = el('tbody');
  s.lanes.forEach((l, k) => {
    const id = s.ids[k], m = l.monitor, c = H.cells[k];
    if (c) {
      if (m.warning) { c.warn.textContent = 'Early warning: limit in about ' + Math.max(0, m.warning.ttl_s / 60).toFixed(1) + ' min (' + m.warning.by + ')'; c.warn.className = 'cellwarn on'; }
      else if (l.sim.maxInlet > P.INLET_LIMIT_C) { c.warn.textContent = 'Over the limit: ' + f1(l.sim.maxInlet) + ' C'; c.warn.className = 'cellwarn over'; }
      else { c.warn.textContent = ''; c.warn.className = 'cellwarn'; }
      c.el.classList.toggle('alarm', l.sim.alarms.length > 0);
      const ep = m.episodes.length ? m.episodes[m.episodes.length - 1] : null;
      c.foot.textContent = 'Hottest inlet ' + f1(l.sim.maxInlet) + ' C, setpoint ' + f1(l.cur.sp) + ' C, fans ' + Math.round(l.cur.fan) + '%' +
        (ep ? '. Recovery: ' + recText(ep, t) : '');
      if (H.selected[k]) renderPop(k);
    }
    const tr = el('tr'); const name = el('td'); const sw = el('i', 'sw' + (LANES[id].dash ? ' dash' : '')); sw.style.background = LANES[id].color; name.append(sw, el('b', null, LANES[id].label));
    const wl = m.warnings.map(w => mmss(w.t_on) + ' (' + w.by + ')');
    const cl = m.crossings.map(x => mmss(x.t) + (x.warned ? ', warned ' + Math.round(x.lead_s) + ' s before' : ', not warned'));
    const rl = m.episodes.filter(e => e.est_s !== null || e.actual_s !== null).map(e => recText(e, t));
    tr.append(name, el('td', null, wl.length ? wl.join('; ') : 'none'), el('td', null, cl.length ? cl.join('; ') : 'none'), el('td', null, rl.length ? rl.join('; ') : 'no recovery tracked yet'));
    wb.append(tr);
  });
  wt.append(wb);
}
function recText(e, t) {
  const est = e.est_s === null || e.est_s === undefined ? null : e.est_s / 60, act = e.actual_s === null || e.actual_s === undefined ? null : e.actual_s / 60;
  if (est === null) return 'hall disturbed since ' + mmss(e.start) + ', no estimate until the plant can carry the load';
  if (act !== null) return 'from ' + mmss(e.est_at) + ': estimated ' + est.toFixed(1) + ' min, took ' + act.toFixed(1) + ' min';
  return 'from ' + mmss(e.est_at) + ': estimated ' + est.toFixed(1) + ' min, ' + ((t - e.est_at) / 60).toFixed(1) + ' min so far';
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
  tb.append(body);
  $('statsScen').textContent = H.scen.name || H.scen.id;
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
    H.cam.aspect = cw / ch; H.cam.fov = cw / ch < 1.1 ? 50 : cw / ch > 1.6 ? 31 : 38; H.cam.updateProjectionMatrix();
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
