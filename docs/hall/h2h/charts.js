// Trend charts under the lanes: hottest rack inlet, IT power and cooling capacity over the scenario, one line
// per lane on shared axes (time 0 to the scenario's end; each chart's value axis is shared by every lane).
// Lines are 2px; recorded lanes are dashed, and solid after a handoff to MPC, which is marked on the line; each line is named at its end; faults are shaded bands; the
// inlet chart has the 27.0 C limit. Hover shows a crosshair and every lane's value at that minute.

import { LANES, handoffOf } from './core.js';
import * as P from '../sim/params.js';

const fin = v => typeof v === 'number' && Number.isFinite(v);
export const CHARTS = [
  { key: 'max', title: 'Hottest rack inlet', unit: 'C', fmt: v => (fin(v) ? v.toFixed(1) + ' C' : 'no reading'), floor: 18, limit: P.INLET_LIMIT_C },
  { key: 'it', title: 'IT power', unit: 'kW', fmt: v => (fin(v) ? Math.round(v) + ' kW' : 'no reading') },
  { key: 'cap', title: 'Cooling capacity available', unit: 'kW', fmt: v => (fin(v) ? Math.round(v) + ' kW' : 'no reading'), zero: true },
];

// The tooltip at minute m on chart k: every lane's value there, or 'not reached' past where the lane is now.
export function tipRows(s, k, m) {
  const c = CHARTS[k];
  return s.lanes.map((l, i) => { const j = Math.min(l.hist.t.length - 1, Math.round(m * 60 / 15));
    return j >= 0 && l.hist.t[j] !== undefined && l.hist.t[j] / 60 <= m + 0.25 ? [LANES[s.ids[i]], c.fmt(l.hist[c.key][j])] : [LANES[s.ids[i]], 'not reached']; });
}
const INK = '#e9f2f3', DIM = '#93a8ad', GRID = 'rgba(255,255,255,.08)', BAND = 'rgba(255,255,255,.06)', SURFACE = '#0b1216';
const PAD = { l: 52, r: 74, t: 22, b: 22 };

function niceRange(lo, hi, zero) {
  if (zero) lo = 0;
  if (hi - lo < 1e-6) { hi += 1; lo -= 1; }
  const span = hi - lo, step = Math.pow(10, Math.floor(Math.log10(span / 4)));
  const st = [1, 2, 2.5, 5, 10].map(m => m * step).find(s => span / s <= 5) || step * 10;
  return { lo: Math.floor(lo / st) * st, hi: Math.ceil(hi / st) * st, step: st };
}

export class TrendCharts {
  constructor(container, tooltip) {
    this.box = container; this.tip = tooltip; this.cvs = [];
    container.textContent = '';
    for (const c of CHARTS) {
      const wrap = document.createElement('figure'); wrap.className = 'chart';
      const cap = document.createElement('figcaption'); cap.textContent = c.title + ' (' + c.unit + ')';
      const cv = document.createElement('canvas'); cv.setAttribute('role', 'img'); cv.setAttribute('aria-label', c.title + ' over time, one line per lane; click a minute to see why each lane did what it did then');
      wrap.append(cap, cv); container.append(wrap); this.cvs.push(cv);
      cv.addEventListener('pointermove', e => { this.hoverX = e.offsetX; this.hoverOn = cv; this.draw(); });
      cv.addEventListener('pointerleave', () => { this.hoverOn = null; this.tip.hidden = true; this.draw(); });
      // a click jumps the clock to that minute and opens the decision inspector (main.js sets onPick)
      cv.addEventListener('click', e => { if (!this.onPick || !this.session) return; const w = cv.clientWidth, end = this.session.end / 60;
        this.onPick(Math.max(0, Math.min(end, (e.offsetX - PAD.l) / (w - PAD.l - PAD.r) * end))); });
    }
    this.session = null;
  }

  setSession(s) { this.session = s; this.ranges = null; this.draw(); }

  draw() {
    const s = this.session; if (!s) return;
    const end = s.end / 60, dpr = Math.min(2, window.devicePixelRatio || 1);
    const faults = s.scenario.faults;
    let tipLines = null;
    CHARTS.forEach((c, k) => {
      const cv = this.cvs[k], w = cv.clientWidth, h = cv.clientHeight;
      if (!w || !h) return;
      if (cv.width !== Math.round(w * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); }
      const g = cv.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, h);
      let lo = c.floor ?? Infinity, hi = c.limit ? c.limit + 1 : -Infinity;
      for (const l of s.lanes) for (const v of l.hist[c.key]) { if (!fin(v)) continue; if (v < lo) lo = v; if (v > hi) hi = v; }
      const R = niceRange(lo, hi, c.zero);
      const X = m => PAD.l + (w - PAD.l - PAD.r) * m / end, Y = v => PAD.t + (h - PAD.t - PAD.b) * (1 - (v - R.lo) / (R.hi - R.lo));
      // faults
      g.font = '11px "IBM Plex Sans",sans-serif'; g.textBaseline = 'top';
      faults.forEach(f => { g.fillStyle = BAND; g.fillRect(X(f.at_min), PAD.t, X(f.until_min) - X(f.at_min), h - PAD.t - PAD.b);
        if (k === 0) { g.fillStyle = DIM; g.fillText(f.kind.replace(/_/g, ' '), X(f.at_min) + 3, 4); } });
      // grid and axes
      g.strokeStyle = GRID; g.lineWidth = 1; g.fillStyle = DIM; g.textBaseline = 'middle'; g.textAlign = 'right';
      for (let v = R.lo; v <= R.hi + 1e-9; v += R.step) { const y = Math.round(Y(v)) + 0.5; g.beginPath(); g.moveTo(PAD.l, y); g.lineTo(w - PAD.r, y); g.stroke();
        g.fillText(c.unit === 'C' ? v.toFixed(0) : String(Math.round(v)), PAD.l - 6, y); }
      g.textAlign = 'center'; g.textBaseline = 'top';
      for (let m = 0; m <= end; m += 30) g.fillText(m + ' min', X(m), h - PAD.b + 5);
      if (c.limit) { const y = Y(c.limit); g.strokeStyle = INK; g.setLineDash([4, 4]); g.beginPath(); g.moveTo(PAD.l, y); g.lineTo(w - PAD.r, y); g.stroke(); g.setLineDash([]);
        g.fillStyle = INK; g.textAlign = 'left'; g.textBaseline = 'bottom'; g.fillText('limit 27.0 C', PAD.l + 4, y - 2); }
      // lines and end labels
      const ends = [], marks = [];
      s.lanes.forEach((l, i) => { const id = s.ids[i], L = LANES[id], hs = l.hist, n = hs.t.length; if (!n) return;
        const ho = handoffOf(l), path = (a, b) => { g.beginPath(); for (let j = a; j <= b; j++) { const x = X(hs.t[j] / 60), y = Y(hs[c.key][j]); j > a ? g.lineTo(x, y) : g.moveTo(x, y); } g.stroke(); };
        let cut = n - 1; if (ho) { cut = hs.t.findIndex(t => t >= ho.t_s); if (cut < 0) cut = n - 1; }
        g.strokeStyle = L.color; g.lineWidth = 2; g.lineJoin = 'round'; g.setLineDash(L.dash ? [6, 3] : []); path(0, cut); g.setLineDash([]);
        if (ho) { path(cut, n - 1); marks.push({ x: X(hs.t[cut] / 60), y: Y(hs[c.key][cut]), color: L.color, text: L.label + ' to MPC, min ' + Math.round(ho.minute) }); }
        ends.push({ y: Y(hs[c.key][n - 1]), x: X(hs.t[n - 1] / 60), label: L.label, color: L.color }); });
      ends.sort((a, b) => a.y - b.y); for (let j = 1; j < ends.length; j++) if (ends[j].y - ends[j - 1].y < 12) ends[j].y = ends[j - 1].y + 12;
      g.textAlign = 'left'; g.textBaseline = 'middle';
      ends.forEach(e => { g.fillStyle = e.color; g.fillRect(e.x + 4, e.y - 1, 6, 2); g.fillStyle = INK; g.fillText(e.label, e.x + 12, e.y); });
      // handoffs: a line down the chart and a diamond on the lane's line; named on the first chart
      marks.forEach((m, j) => { g.strokeStyle = m.color; g.lineWidth = 1; g.beginPath(); g.moveTo(Math.round(m.x) + 0.5, PAD.t); g.lineTo(Math.round(m.x) + 0.5, h - PAD.b); g.stroke();
        g.fillStyle = m.color; g.strokeStyle = SURFACE; g.lineWidth = 2; g.beginPath(); g.moveTo(m.x, m.y - 6); g.lineTo(m.x + 6, m.y); g.lineTo(m.x, m.y + 6); g.lineTo(m.x - 6, m.y); g.closePath(); g.stroke(); g.fill();
        if (k === 0) { const tw = g.measureText(m.text).width, left = m.x + 6 + tw > w - PAD.r; g.fillStyle = INK; g.textBaseline = 'bottom'; g.textAlign = left ? 'right' : 'left'; g.fillText(m.text, m.x + (left ? -5 : 5), h - PAD.b - 4 - 14 * j); g.textAlign = 'left'; } });
      // hover
      if (this.hoverOn === cv) {
        const m = Math.max(0, Math.min(end, (this.hoverX - PAD.l) / (w - PAD.l - PAD.r) * end));
        g.strokeStyle = 'rgba(255,255,255,.35)'; g.beginPath(); g.moveTo(X(m) + 0.5, PAD.t); g.lineTo(X(m) + 0.5, h - PAD.b); g.stroke();
        tipLines = { m, k, rows: tipRows(s, k, m), cv, x: X(m) };
      }
    });
    if (tipLines) this.showTip(tipLines); else if (this.tip) this.tip.hidden = true;
  }

  showTip({ m, k, rows, cv, x }) {
    const t = this.tip; t.textContent = '';
    const head = document.createElement('div'); head.className = 'tiphead'; head.textContent = CHARTS[k].title + ', minute ' + m.toFixed(1); t.append(head);
    rows.forEach(([L, v]) => { const r = document.createElement('div'); r.className = 'tiprow'; const sw = document.createElement('i'); sw.style.background = L.color;
      if (L.dash) sw.className = 'dash'; r.append(sw, document.createTextNode(L.label + ': ' + v)); t.append(r); });
    t.hidden = false;
    const br = cv.getBoundingClientRect(), pr = t.offsetParent ? t.offsetParent.getBoundingClientRect() : { left: 0, top: 0 };
    const left = br.left - pr.left + x + 12, maxL = (t.offsetParent ? t.offsetParent.clientWidth : 9999) - t.offsetWidth - 8;
    t.style.left = Math.min(left, maxL) + 'px'; t.style.top = (br.top - pr.top + (t.offsetParent ? t.offsetParent.scrollTop : 0) + 8) + 'px';
  }
}
