// Summary statistics over runs of one controller on one scenario: n, mean, standard deviation (sample), min,
// max and the worst case (the highest, since every metric here is better lower). recover_min is null for a run
// that did not recover in the scenario: those runs are counted apart and left out of its mean.
export const METRICS = ['peak_inlet_c', 'minutes_over_limit', 'energy_kwh', 'recover_min'];

export function summarize(runs) {
  const out = { n: runs.length };
  for (const m of METRICS) {
    const v = runs.map(r => r[m]).filter(x => x !== null && x !== undefined);
    const n = v.length;
    const mean = n ? v.reduce((a, b) => a + b, 0) / n : null;
    const sd = n > 1 ? Math.sqrt(v.reduce((a, b) => a + (b - mean) * (b - mean), 0) / (n - 1)) : n === 1 ? 0 : null;
    out[m] = { n, mean: rnd(mean), sd: rnd(sd), min: n ? rnd(Math.min(...v)) : null, max: n ? rnd(Math.max(...v)) : null,
      worst: n ? rnd(Math.max(...v)) : null };
    if (m === 'recover_min') out[m].not_recovered = runs.length - n;
  }
  const lead = runs.flatMap(r => (r.min_lead_s === null ? [] : [r.min_lead_s]));
  out.crossings = runs.reduce((a, r) => a + r.crossings, 0);
  out.crossings_warned = runs.reduce((a, r) => a + r.crossings_warned, 0);
  out.min_warning_lead_s = lead.length ? Math.min(...lead) : null;
  return out;
}

function rnd(v) { return v === null ? null : Math.round(v * 1000) / 1000; }
