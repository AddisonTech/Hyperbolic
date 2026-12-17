// Identifies the MPC's reduced linear model from the hall simulator and writes docs/hall/controllers/mpc_model.js.
// Steady states: the hall held at fixed setpoints and fan speeds (no envelope) at three loads, and with one
// CRAH down, 45 minutes each, the last 10 averaged. From them: g_max and g_mean, the hottest and the mean rack
// inlet over the supply air as a function of the airflow ratio (rack air demand over CRAH airflow), binned;
// and the facility power's slope in the setpoint and in the inlets' rise (least squares, CRAH fans apart).
// Dynamics: first-order time constants of the supply air and of the hottest inlet after a setpoint step.
// Run: node docs/hall/tools/identify.mjs
import { writeFileSync } from 'node:fs';
import { HallSim } from '../sim/sim.js';
import * as P from '../sim/params.js';

const LOADS = [{ day: 9, hour: 12 }, { day: 13, hour: 12 }, { day: 11, hour: 12 }]; // utilization about 0.2, 0.55, 0.85
const SPS = [15, 16.5, 18, 19.5, 21];
const FANS = [40, 50, 60, 70, 80, 90, 100];
const rows = [];
for (const [li, start] of LOADS.entries()) for (const crahDown of [false, true]) for (const sp of SPS) for (const fan of FANS) {
  const faults = crahDown ? [{ id: 'x', kind: 'crah_failure', at_min: 0, until_min: 999, params: { crah: 'CRAH-3' } }] : [];
  const sim = new HallSim({ start, duration_min: 45, faults }, { seed: 0 });
  sim.setActuators(sp, fan);
  const acc = { sup: 0, max: 0, mean: 0, tot: 0, fans: 0, dem: 0, flow: 0, n: 0 };
  while (!sim.done) {
    sim.step();
    if (sim.t > 35 * 60) {
      const run = sim.crah.filter(c => c.status === 'run');
      acc.sup += run.reduce((a, c) => a + c.supply, 0) / run.length;
      acc.max += sim.maxInlet; acc.mean += sim.inlet.reduce((a, b) => a + b, 0) / sim.inlet.length;
      acc.tot += sim.power.total; acc.fans += sim.power.fans;
      acc.dem += sim.power.it * 1000 / (P.CP_AIR * P.SERVER_DT_C); acc.flow += run.length * P.CRAH_MAX_KG_S * fan / 100; acc.n++;
    }
  }
  const a = Object.fromEntries(Object.entries(acc).map(([k, v]) => [k, v / acc.n]));
  rows.push({ li, down: crahDown, sp, fan, ratio: a.dem / a.flow, gmax: a.max - a.sup, gmean: a.mean - a.sup, p: a.tot - a.fans });
}
function table(key) {
  const x0 = 0.5, dx = 0.1, n = 19, sum = new Array(n).fill(0), cnt = new Array(n).fill(0);
  rows.forEach(r => { const i = Math.round((r.ratio - x0) / dx); if (i >= 0 && i < n) { sum[i] += r[key]; cnt[i]++; } });
  let y = sum.map((s, i) => (cnt[i] ? s / cnt[i] : null));
  for (let i = 0; i < n; i++) if (y[i] === null) { // fill gaps linearly from the nearest bins with data
    let a = i - 1; while (a >= 0 && y[a] === null) a--;
    let b = i + 1; while (b < n && y[b] === null) b++;
    if (a >= 0 && b < n) y[i] = y[a] + (y[b] - y[a]) * (i - a) / (b - a); else if (a >= 0) y[i] = a > 0 ? y[a] + (y[a] - y[a - 1]) * (i - a) : y[a]; else y[i] = null;
  }
  const firstKnown = y.find(v => v !== null);
  y = y.map(v => (v === null ? firstKnown : v));
  for (let i = 1; i < n; i++) if (y[i] < y[i - 1]) y[i] = y[i - 1]; // never cooler with less airflow
  return { x0, dx, y: y.map(v => +v.toFixed(3)) };
}
// power: p = c_load + p_sp (sp - 18) + p_rise * gmean, a constant per load and per CRAH count
function lstsq(X, y) {
  const k = X[0].length, A = Array.from({ length: k }, () => new Array(k + 1).fill(0));
  X.forEach((r, i) => { for (let a = 0; a < k; a++) { for (let b = 0; b < k; b++) A[a][b] += r[a] * r[b]; A[a][k] += r[a] * y[i]; } });
  for (let c = 0; c < k; c++) { let p = c; for (let r = c + 1; r < k; r++) if (Math.abs(A[r][c]) > Math.abs(A[p][c])) p = r; [A[c], A[p]] = [A[p], A[c]];
    for (let r = 0; r < k; r++) if (r !== c) { const f = A[r][c] / A[c][c]; for (let j = c; j <= k; j++) A[r][j] -= f * A[c][j]; } }
  return A.map((r, i) => r[k] / r[i]);
}
// fitted where a controller operates: airflow ratio up to 1.2 (past it the IT curve is held at its edge)
const fitRows = rows.filter(r => r.ratio <= 1.2);
const X = fitRows.map(r => [...[0, 1, 2].map(k => (r.li === k && !r.down ? 1 : 0)), ...[0, 1, 2].map(k => (r.li === k && r.down ? 1 : 0)), r.sp - 18, r.gmean]);
const c = lstsq(X, fitRows.map(r => r.p));
let se = 0; fitRows.forEach((r, i) => { const e = X[i].reduce((a, x, j) => a + x * c[j], 0) - r.p; se += e * e; });
// dynamics: a step from 18.0 to 15.0 C at full fans, mid load
const sim = new HallSim({ start: LOADS[1], duration_min: 30, faults: [] }, { seed: 0 });
const T0 = sim.maxInlet, S0 = sim.crah[0].supply;
sim.setActuators(15, 100);
const series = [];
while (!sim.done) { sim.step(); series.push([sim.t, sim.maxInlet, sim.crah[0].supply]); }
const Tend = series[series.length - 1][1], Send = series[series.length - 1][2];
const tau = (k, v0, v1) => { const hit = series.find(s => (s[k] - v0) / (v1 - v0) >= 1 - 1 / Math.E); return hit ? hit[0] : 60; };
const tauT = tau(1, T0, Tend), tauS = tau(2, S0, Send);
const model = {
  server_dt_c: P.SERVER_DT_C, crah_max_kg_s: P.CRAH_MAX_KG_S, fan_kw: P.CRAH_FAN_KW, chw_capacitance_j_per_k: P.CHW_CAPACITANCE_J_PER_K,
  g_max: table('gmax'), g_mean: table('gmean'),
  p_sp: +c[6].toFixed(3), p_rise: +c[7].toFixed(3), power_fit_rmse_kw: +Math.sqrt(se / fitRows.length).toFixed(2), power_fit_states: fitRows.length,
  tau_supply_s: tauS, tau_inlet_s: tauT,
  supply_alpha: +(1 - Math.exp(-60 / tauS)).toFixed(4), inlet_alpha: +(1 - Math.exp(-60 / tauT)).toFixed(4),
  steady_states: rows.length,
};
writeFileSync(new URL('../controllers/mpc_model.js', import.meta.url),
  '// Generated by docs/hall/tools/identify.mjs from the hall simulator. Do not edit by hand.\nexport const MODEL = ' + JSON.stringify(model, null, 1) + ';\n');
console.log(JSON.stringify(model));
