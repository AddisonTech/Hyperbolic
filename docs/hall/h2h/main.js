// Head to head on the page: the controls, 2 to 4 lane halls on one canvas (one viewport each, one shared
// camera), the synced clock, the scoreboard, warnings and recovery, trend charts, the decision inspector, the
// export, the statistics table and the guard results. All text goes in with textContent. Live lanes run in the
// browser; Claude, Hybrid and Self yield replay recordings; Guard replays Claude's with the guard live.

import * as P from '../sim/params.js';
import { Session, LANES, LANE_IDS, KIND_TEXT, REC_DIR, statsRows, mergeStats, seedsFor } from './core.js';
import { buildLaneHall, QUALITY } from './hall3d.js';
import { TrendCharts } from './charts.js';
import { decisionAt } from './inspect.js';
import { buildExport } from './export.js';
import { fitFov } from './camfit.js';
import { handText, resultNodes, clockText, warnBadge, footText, BOARD_HEAD, boardCells, bestText, WARN_HEAD, warnRow, STATS_HEAD, statsCells, recErrText, popContent, whyHeadText, whyNodes } from './text.js';

const $ = id => document.getElementById(id);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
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
  const [index, held, live, recorded, recovery, heldStats, guard] = await Promise.all(['faults/index.json', 'faults_heldout/index.json', 'data/stats/live.json', 'data/stats/recorded.json',
    'data/stats/recovery.json', 'data/stats/heldout.json', 'data/guard/summary.json'].map(fetchJson));
  const scenarios = await Promise.all([...index.scenarios.map(id => fetchJson('faults/' + id + '.json')), ...held.scenarios.map(id => fetchJson('faults_heldout/' + id + '.json'))]);
  H.data = { scenarios, heldOut: held.scenarios, recovery, guard, ...mergeStats(live, recorded, heldStats, guard) };
  H.scen = scenarios[0];
  try { const v = await fetchJson('version.json'); if (v && typeof v.commit === 'string') H.commit = v.commit; } catch (e) { /* stays 'unknown' */ }
}

const hasRuns = id => seedsFor(H.data.recorded, H.scen.id, [id]).length > 0;

// ---- controls ----
function buildControls() {
  const sel = $('hhScen'); sel.textContent = '';
  const groups = [['The eight scenarios', s => !H.data.heldOut.includes(s.id)], ['Held out: not used to tune the guard', s => H.data.heldOut.includes(s.id)]];
  groups.forEach(([label, inGroup]) => { const g = el('optgroup'); g.label = label;
    H.data.scenarios.filter(inGroup).forEach(s => { const o = el('option', null, s.name || s.id); o.value = s.id; g.append(o); }); sel.append(g); });
  sel.addEventListener('change', () => { H.scen = H.data.scenarios.find(s => s.id === sel.value); dropMissing(); syncPickButtons(); refreshSeeds(); rebuild(); });
  $('hhSeed').addEventListener('change', e => { H.seed = +e.target.value; rebuild(); });
  const lb = $('hhLanes'); lb.textContent = '';
  LANE_IDS.forEach(id => { const b = el('button', 'lanebtn'); b.type = 'button'; b.dataset.lane = id;
    const sw = el('i', 'sw' + (LANES[id].dash ? ' dash' : '')); sw.style.background = LANES[id].color;
    b.append(sw, el('span', null, LANES[id].label), el('small', null, LANES[id].kind === 'guard' ? 'recorded, live guard' : LANES[id].kind));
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
  if (!on && !hasRuns(id)) return say(LANES[id].label + ' has no recording on this scenario.');
  H.picks = on ? H.picks.filter(x => x !== id) : LANE_IDS.filter(x => x === id || H.picks.includes(x));
  syncPickButtons(); refreshSeeds(); rebuild();
}
// A scenario without recordings for a picked lane: that lane goes off, and MPC or rule based fills in below 2.
function dropMissing() {
  const gone = H.picks.filter(id => !hasRuns(id));
  H.note = gone.length ? gone.map(id => LANES[id].label).join(' and ') + ': no recording on this scenario, so turned off.' : '';
  if (!gone.length) return;
  const keep = H.picks.filter(id => !gone.includes(id));
  for (const id of ['mpc', 'rule']) if (keep.length < 2 && !keep.includes(id)) keep.push(id);
  H.picks = LANE_IDS.filter(id => keep.includes(id));
}
function syncPickButtons() { document.querySelectorAll('#hhLanes button').forEach(b => { b.setAttribute('aria-pressed', H.picks.includes(b.dataset.lane)); b.classList.toggle('none', !hasRuns(b.dataset.lane)); }); }
function say(t) { $('hhStatus').textContent = t; }

function refreshSeeds() {
  const seeds = seedsFor(H.data.recorded, H.scen.id, H.picks), s = $('hhSeed'); s.textContent = '';
  $('hhDesc').textContent = H.scen.description || '';
  H.noSeed = !seeds.length;
  if (!seeds.length) return;
  if (!seeds.includes(H.seed)) H.seed = seeds[0];
  seeds.forEach(v => { const o = el('option', null, 'Run ' + v); o.value = v; if (v === H.seed) o.selected = true; s.append(o); });
}

function setPlaying(p) { H.playing = p; $('hhPlay').textContent = p ? 'Pause' : H.session && H.session.done ? 'Replay' : 'Play'; $('hhPlay').setAttribute('aria-pressed', p); }

// ---- sessions ----
async function rebuild() {
  const token = {}; H.building = token;
  if (H.noSeed) { setPlaying(false); say('No run was recorded for all of the lanes picked on this scenario. Turn one off.'); return; }
  say('Loading...');
  try {
    const recs = {};
    for (const id of new Set(H.picks.map(p => LANES[p].rec).filter(Boolean))) {
      const key = id + ':' + H.scen.id + ':' + H.seed;
      recs[id] = H.recs[key] || (H.recs[key] = await fetchJson(REC_DIR[id] + H.scen.id + '_seed' + H.seed + '.json'));
    }
    if (H.building !== token) return;
    H.recsNow = recs;
    H.session = new Session({ scenario: H.scen, seed: H.seed, laneIds: H.picks, recordings: recs });
    say(H.note || ''); H.note = '';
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
    const notes = el('div', 'cellnotes'), warn = el('div', 'cellwarn'), hand = el('div', 'cellhand'); warn.setAttribute('role', 'status'); hand.setAttribute('role', 'status');
    notes.append(head, warn, hand);
    const foot = el('div', 'cellfoot');
    const pop = el('div', 'pop'); pop.hidden = true; pop.addEventListener('pointerdown', e => e.stopPropagation()); pop.addEventListener('wheel', e => e.stopPropagation());
    c.append(notes, foot, pop); box.append(c);
    return { el: c, warn, hand, foot, pop };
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
  const { title, rows } = popContent(item, sim);
  c.pop.append(el('b', null, title + ' (' + LANES[H.session.ids[k]].label + ')'), close);
  const dl = el('dl'); rows.forEach(([a, b]) => dl.append(el('dt', null, a), el('dd', null, String(b)))); c.pop.append(dl);
}

// ---- scoreboard, warnings, recovery, stats ----
function boardSkeleton() {
  const tb = $('board'); tb.textContent = '';
  const hr = el('tr'); BOARD_HEAD.forEach(h => hr.append(el('th', null, h)));
  const thead = el('thead'); thead.append(hr); tb.append(thead);
  const body = el('tbody'); tb.append(body);
  H.boardRows = {};
  H.session.ids.forEach(id => {
    const L = LANES[id], tr = el('tr', 'pick'); tr.dataset.lane = id;
    const name = el('td'); const sw = el('i', 'sw' + (L.dash ? ' dash' : '')); sw.style.background = L.color;
    const why = el('button', 'whybtn', 'Why, at its peak'); why.type = 'button'; why.setAttribute('aria-label', 'Show why ' + L.label + ' did what it did at its peak inlet');
    why.addEventListener('click', ev => { ev.stopPropagation(); jumpToPeak(id); });
    name.append(sw, el('b', null, L.label), el('small', null, KIND_TEXT[L.kind]), why);
    const tds = BOARD_HEAD.slice(1).map(t => { const d = el('td'); d.dataset.label = t; return d; });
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
  const t = s.t;
  $('hhClock').textContent = clockText(s);
  if (!$('hhTime').matches(':active')) $('hhTime').value = String(Math.floor(t / 60));
  const { final, order } = s.ranking();
  if (!H.boardRows) boardSkeleton();
  const body = $('board').tBodies[0];
  order.forEach(o => { const row = H.boardRows[o.id];
    row.tr.className = 'pick' + (o.place === 1 ? ' best' : '');
    boardCells(o.score, final, o.place).forEach((c, j) => { row.tds[j].textContent = c.text; row.tds[j].className = c.cls; }); });
  if ([...body.rows].map(r => r.dataset.lane).join() !== order.map(o => o.id).join()) order.forEach(o => body.append(H.boardRows[o.id].tr));
  $('boardBest').textContent = bestText(order, final);
  // per lane: warning now, crossings, recovery estimate against actual
  const wt = $('warnT'); wt.textContent = '';
  const whr = el('tr'); WARN_HEAD.forEach(h => whr.append(el('th', null, h)));
  const wthead = el('thead'); wthead.append(whr); wt.append(wthead); const wb = el('tbody');
  s.lanes.forEach((l, k) => {
    const id = s.ids[k], c = H.cells[k];
    if (c) {
      const ho = handText(l); if (c.hand.textContent !== ho) c.hand.textContent = ho;
      const b = warnBadge(l); c.warn.textContent = b.text; c.warn.className = b.cls;
      c.el.classList.toggle('alarm', l.sim.alarms.length > 0);
      c.foot.textContent = footText(l, t);
      if (H.selected[k]) renderPop(k);
    }
    const tr = el('tr'); const name = el('td'); const sw = el('i', 'sw' + (LANES[id].dash ? ' dash' : '')); sw.style.background = LANES[id].color; name.append(sw, el('b', null, LANES[id].label));
    tr.append(name, ...warnRow(l, t).map(x => el('td', null, x)));
    wb.append(tr);
  });
  wt.append(wb);
  if (H.why) renderWhy(full);
}

function renderStats() {
  const rows = statsRows(H.data.live, H.data.recorded, H.scen.id), tb = $('statsT'); tb.textContent = '';
  const hr = el('tr'); STATS_HEAD.forEach(h => hr.append(el('th', null, h)));
  const th = el('thead'); th.append(hr); tb.append(th); const body = el('tbody');
  rows.forEach(r => { const tr = el('tr'); const name = el('td'); const sw = el('i', 'sw' + (LANES[r.id].dash ? ' dash' : '')); sw.style.background = LANES[r.id].color;
    name.append(sw, el('b', null, r.label), el('small', null, KIND_TEXT[r.kind]));
    tr.append(name, ...statsCells(r).map(x => el('td', null, x)));
    body.append(tr); });
  // recovery estimate error on this scenario, every lane and run (tools/recovery_eval.mjs)
  const re = H.data.recovery.scenarios[H.scen.id];
  if (re) {
    const tr = el('tr', 'recerr'), a = el('td', null, 'Recovery estimate error'), b = el('td');
    b.colSpan = 5;
    b.textContent = recErrText(re);
    tr.append(a, b); body.append(tr);
  }
  tb.append(body);
  $('statsScen').textContent = H.scen.name || H.scen.id;
}

function renderResults() { const box = $('guardResults'); box.textContent = ''; resultNodes(H.data.guard, H.data.scenarios).forEach(n => box.append(mount(n))); }

// ---- decision inspector ----
function setWhy(on, scroll) {
  H.why = on; $('why').hidden = !on; $('hhWhy').setAttribute('aria-pressed', on); $('hhWhy').textContent = on ? 'Hide why' : 'Why: each lane\'s decision now';
  H.whyKey = '';
  if (on) { renderWhy(true); if (scroll) $('why').scrollIntoView({ block: 'nearest' }); }
}

function renderWhy() {
  const s = H.session; if (!s || !H.why) return;
  const idx = s.lanes.map(l => decisionAt(l, s.t));
  const key = s.scenario.id + ':' + s.seed + ':' + s.ids.join(',') + ':' + idx.join(',') + ':' + (H.whyFocus || '');
  $('whyHead').textContent = whyHeadText(s.t);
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
    whyNodes(l, id, i).forEach(n => card.append(mount(n)));
    box.append(card);
  });
}

// A text.js node into the page; a details box the reader opened stays open.
function mount(n) {
  const e = el(n.tag, n.cls, n.text);
  if (n.attrs && n.attrs.lane) e.style.background = LANES[n.attrs.lane].color;
  if (n.kids) n.kids.forEach(k => e.append(mount(k)));
  if (n.attrs && n.attrs.k) { e.dataset.k = n.attrs.k; e.open = H.whyOpen.has(n.attrs.k); }
  return e;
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
  $('hhFps').textContent = Number.isFinite(H.fps) && H.fps > 0 ? Math.round(H.fps) + ' fps, ' + H.cells.length + ' halls' : '';
}

// ---- mode ----
async function show(on) {
  H.visible = on; $('h2h').hidden = !on;
  if (!on) { cancelAnimationFrame(H.raf); H.raf = 0; setPlaying(false); return; }
  if (!H.data) {
    try { H.loading = H.loading || loadData(); await H.loading; }
    catch (e) { H.errors.push(String(e)); say('Could not load the scenarios (' + (e.message || e) + ').'); return; }
    H.charts = new TrendCharts($('charts'), $('chartTip'));
    buildControls(); renderResults(); await rebuild();
  } else if (H.session && !H.session.done) setPlaying(true);
  if (!H.raf) { H.last = 0; H.raf = requestAnimationFrame(frame); }
}
document.addEventListener('hall-mode', e => show(e.detail === 'h2h'));
if (document.body.classList.contains('h2h')) show(true);
window.addEventListener('resize', () => H.charts && H.charts.draw());
