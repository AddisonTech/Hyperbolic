// Fits the JS hall model's IT and cooling power to the recorded SustainDC month in docs/hall/datahall.json.
// Prints the coefficients that docs/hall/sim/params.js carries, with the fit error on every clean hour.
// Run: node docs/hall/tools/calibrate.mjs
import { readFileSync } from 'node:fs';

const d = JSON.parse(readFileSync(new URL('../datahall.json', import.meta.url), 'utf8'));
const s = d.steps;
const n = s.time.length;
const faulty = i => s.faults[i] !== '' ;

// Least squares by normal equations, small systems only.
function lstsq(X, y) {
  const k = X[0].length, A = Array.from({ length: k }, () => new Array(k + 1).fill(0));
  X.forEach((r, i) => { for (let a = 0; a < k; a++) { for (let b = 0; b < k; b++) A[a][b] += r[a] * r[b]; A[a][k] += r[a] * y[i]; } });
  for (let c = 0; c < k; c++) {
    let p = c; for (let r = c + 1; r < k; r++) if (Math.abs(A[r][c]) > Math.abs(A[p][c])) p = r;
    [A[c], A[p]] = [A[p], A[c]];
    for (let r = 0; r < k; r++) if (r !== c) { const f = A[r][c] / A[c][c]; for (let j = c; j <= k; j++) A[r][j] -= f * A[c][j]; }
  }
  return A.map((r, i) => r[k] / r[i]);
}
const rows = [];
for (let i = 0; i < n; i++) {
  if (faulty(i)) continue;
  for (const p of ['b', 'm']) {
    const sup = s[p + '_supply'][i];
    if (Math.max(...sup) - Math.min(...sup) > 0.05) continue; // supply moved inside the hour
    rows.push({ u: s.util[i], t: sup[0] - 18, out: s.outdoor_c[i], it: s[p + '_it_kw'][i], cool: s[p + '_cool_kw'][i] });
  }
}
// IT power for the whole hall in kW, a polynomial in utilization u and t = supply air - 18 C.
const fx = r => [1, r.u, r.t, r.u * r.t, r.t * r.t, r.u * r.t * r.t];
const it = lstsq(rows.map(fx), rows.map(r => r.it));
// Plant power (SustainDC's chiller compressors plus tower fans) in kW, proportional to the heat removed q in MW
// (here the IT power, the plant at full capacity): q * (c0 + c1 outdoor + c2 outdoor^2 + c3 q + c4 t). In the
// JS model the c3 term takes the heat over the running share of the plant, so a trip raises the part load.
const fc = r => { const q = r.it / 1000; return [q, q * r.out, q * r.out * r.out, q * q, q * r.t]; };
const cool = lstsq(rows.map(fc), rows.map(r => r.cool));
const err = (f, c, key) => {
  let se = 0, mx = 0;
  rows.forEach(r => { const e = f(r).reduce((a, x, j) => a + x * c[j], 0) - r[key]; se += e * e; mx = Math.max(mx, Math.abs(e)); });
  return { rmse_kw: +(Math.sqrt(se / rows.length)).toFixed(2), max_kw: +mx.toFixed(2) };
};
// Rack shares of IT power at the baseline, SustainDC's 20 racks.
const shares = new Array(20).fill(0);
let tot = 0;
for (let i = 0; i < n; i++) if (!faulty(i)) s.b_rack_kw[i].forEach((v, k) => { shares[k] += v; tot += v; });
const util = s.util, outdoor = s.outdoor_c;
console.log(JSON.stringify({
  hours_used: rows.length,
  it_coef: it.map(v => +v.toFixed(6)), it_fit: err(fx, it, 'it'),
  plant_coef: cool.map(v => +v.toFixed(6)), plant_fit: err(fc, cool, 'cool'),
  rack_share: shares.map(v => +(v / tot).toFixed(5)),
  util_range: [Math.min(...util), Math.max(...util)], outdoor_range: [Math.min(...outdoor), Math.max(...outdoor)],
}, null, 1));
