// Shared by the guard tools: one scenario and seed under Claude alone, MPC alone and the guard, the metrics of
// docs/hall/GUARD_PREREG.md, and their summary over runs. No API calls: Claude's decisions are the recorded ones.
import { readFileSync, readdirSync, existsSync } from 'node:fs';
import * as P from '../sim/params.js';
import { HallLane } from '../sim/hall_lane.js';
import { laneScore } from '../sim/score.js';
import { claudeDirect, recordedAsk } from '../controllers/claude.js';
import { mpc } from '../controllers/mpc.js';
import { selfYield } from '../controllers/selfyield.js';
import { guarded, GuardRule } from '../controllers/guard.js';
import { loadScenario } from './replay_lib.mjs';

export const HERE = new URL('../', import.meta.url);
export const json = p => JSON.parse(readFileSync(new URL(p, HERE), 'utf8'));
export const TUNING = json('faults/index.json').scenarios;
export const HELD_OUT = json('faults_heldout/index.json').scenarios;

// Every [scenario, seed] with a recording in a folder, for the scenarios named, seeds in order.
export function claudeRuns(ids, dir = 'data/claude_scenarios/') {
  const files = existsSync(new URL(dir, HERE)) ? readdirSync(new URL(dir, HERE)) : [];
  return ids.flatMap(id => files.map(f => f.match(/^(.+)_seed(\d+)\.json$/)).filter(m => m && m[1] === id).map(m => +m[2])
    .sort((a, b) => a - b).map(seed => ({ id, seed })));
}

export const loadRun = ({ id, seed }) => ({ scenario: loadScenario(id), seed, rec: json('data/claude_scenarios/' + id + '_seed' + seed + '.json') });

export const runLane = (scenario, seed, controller) => new HallLane({ scenario, seed, controller }).runSync();
export const claudeFrom = rec => claudeDirect(recordedAsk(rec));

const pick = s => ({ minutes_over_limit: s.minutes_over_limit, peak_inlet_c: s.peak_inlet_c, energy_kwh: s.energy_kwh });
const r2 = v => Math.round(v * 100) / 100;

// The metrics for one run, from the three lanes' scores, the handoff record (or null) and the second Claude
// alone first crossed the limit (or null).
export function runMetrics({ id, seed, claude, mpcScore, guard, handoff, crossedAt }) {
  return {
    scenario: id, seed, claude: pick(claude), mpc: pick(mpcScore), guard: pick(guard), handoff,
    claude_crossed_min: crossedAt === null ? null : r2(crossedAt / 60),
    lead_min: handoff && crossedAt !== null ? r2((crossedAt - handoff.t_s) / 60) : null,
    false_handoff: !!handoff && claude.minutes_over_limit === 0,
    missed_handoff: !handoff && claude.minutes_over_limit > 0,
    late_handoff: !!handoff && crossedAt !== null && handoff.t_s >= crossedAt,
    worse_minutes: guard.minutes_over_limit > claude.minutes_over_limit,
    worse_peak: guard.peak_inlet_c > claude.peak_inlet_c + 0.1,
    worse_energy: guard.energy_kwh > claude.energy_kwh,
  };
}

export const guardRun = run => guardRunScored(run).run;
export function guardRunScored(run) {
  const { scenario, seed, rec } = loadRun(run);
  const alone = runLane(scenario, seed, claudeFrom(rec));
  const g = runLane(scenario, seed, guarded(claudeFrom(rec)));
  const m = runLane(scenario, seed, mpc());
  const c = alone.monitor.crossings[0];
  const score = laneScore(g);
  return { score, run: runMetrics({ ...run, claude: laneScore(alone), mpcScore: laneScore(m), guard: score, handoff: g.controller.handoff, crossedAt: c ? c.t : null }) };
}

// One self yield recording: its own score, when and why Claude yielded, the guard rule watching the same run
// without acting (up to the yield, after which the lane is MPC's), and Claude alone and MPC alone on the same
// scenario and seed (Claude alone only where that recording exists).
export const selfYieldRun = run => selfYieldRunScored(run).run;
export function selfYieldRunScored({ id, seed }) {
  const scenario = loadScenario(id), rec = json('data/selfyield_scenarios/' + id + '_seed' + seed + '.json');
  const rule = new GuardRule(), ctrl = selfYield(recordedAsk(rec)), lane = new HallLane({ scenario, seed, controller: ctrl });
  while (!lane.done) {
    if (!ctrl.handoff) rule.check(lane); // before the decision due at this step, as the guard would
    lane.advanceTo(lane.t + P.DT_S);
  }
  const aloneFile = 'data/claude_scenarios/' + id + '_seed' + seed + '.json';
  const alone = existsSync(new URL(aloneFile, HERE)) ? json(aloneFile) : null;
  const claude = alone ? laneScore(runLane(scenario, seed, claudeFrom(alone))) : null;
  const h = ctrl.handoff, g = rule.fired, c = lane.monitor.crossings[0], score = laneScore(lane);
  const overBeforeYield = !!c && (!h || c.t < h.t_s), aloneOver = !!claude && claude.minutes_over_limit > 0;
  return { score, run: {
    scenario: id, seed, selfyield: pick(score), mpc: pick(laneScore(runLane(scenario, seed, mpc()))), claude: claude && pick(claude),
    handoff: h, guard_would: g && { minute: g.minute, reason: g.reason },
    // before: the rule had not fired by the yield; same_step, after: it had; never: Claude kept the hall
    order: !h ? 'never' : !g ? 'before' : h.t_s === g.t_s ? 'same_step' : 'after',
    counted: !!g || overBeforeYield || aloneOver, // the runs the pre-registered reading is taken over
    first_crossed_min: c ? r2(c.t / 60) : null,
    yielded_before_crossing: h ? !c || h.t_s < c.t : null,
    false_yield: h ? (claude ? claude.minutes_over_limit === 0 : null) : false,
    worse_than_claude: claude ? score.minutes_over_limit > claude.minutes_over_limit : null,
  } };
}

const sum = (a, f) => a.reduce((s, x) => s + f(x), 0);
const round = (v, n = 3) => (v === null ? null : Math.round(v * 10 ** n) / 10 ** n);

export function summarizeRuns(runs) {
  const n = runs.length, mean = f => round(sum(runs, f) / n);
  const lane = k => ({ minutes_over_limit: mean(r => r[k].minutes_over_limit), peak_inlet_c: mean(r => r[k].peak_inlet_c),
    worst_peak_c: Math.max(...runs.map(r => r[k].peak_inlet_c)), energy_kwh: mean(r => r[k].energy_kwh) });
  const handed = runs.filter(r => r.handoff), lead = runs.filter(r => r.lead_min !== null).map(r => r.lead_min);
  const overC = sum(runs, r => r.claude.minutes_over_limit), overG = sum(runs, r => r.guard.minutes_over_limit);
  return {
    n, claude: lane('claude'), mpc: lane('mpc'), guard: lane('guard'),
    claude_over_total_min: round(overC, 2), guard_over_total_min: round(overG, 2),
    share_removed: overC > 0 ? round(1 - overG / overC, 4) : null,
    claude_went_over: runs.filter(r => r.claude.minutes_over_limit > 0).length,
    handoffs: handed.length,
    handoff_min: handed.length ? { mean: round(sum(handed, r => r.handoff.minute) / handed.length, 1), min: Math.min(...handed.map(r => r.handoff.minute)), max: Math.max(...handed.map(r => r.handoff.minute)) } : null,
    lead_min: lead.length ? { n: lead.length, mean: round(lead.reduce((a, b) => a + b, 0) / lead.length, 2), min: Math.min(...lead), max: Math.max(...lead) } : null,
    false_handoffs: runs.filter(r => r.false_handoff).length, missed_handoffs: runs.filter(r => r.missed_handoff).length,
    late_handoffs: runs.filter(r => r.late_handoff).length,
    worse_minutes: runs.filter(r => r.worse_minutes).length, worse_peak: runs.filter(r => r.worse_peak).length, worse_energy: runs.filter(r => r.worse_energy).length,
  };
}

export function summarizeYields(runs) {
  const n = runs.length, count = f => runs.filter(f).length, mean = (a, f) => (a.length ? round(sum(a, f) / a.length) : null);
  const lane = (k, a) => (a.length ? { n: a.length, minutes_over_limit: mean(a, r => r[k].minutes_over_limit), peak_inlet_c: mean(a, r => r[k].peak_inlet_c), energy_kwh: mean(a, r => r[k].energy_kwh) } : null);
  const paired = runs.filter(r => r.claude), yields = runs.filter(r => r.handoff), counted = runs.filter(r => r.counted);
  const overC = sum(paired, r => r.claude.minutes_over_limit), overS = sum(paired, r => r.selfyield.minutes_over_limit);
  return {
    n, selfyield: lane('selfyield', runs), mpc: lane('mpc', runs),
    paired: { n: paired.length, claude: lane('claude', paired), selfyield: lane('selfyield', paired), claude_over_total_min: round(overC, 2), selfyield_over_total_min: round(overS, 2),
      share_removed: overC > 0 ? round(1 - overS / overC, 4) : null, worse_minutes: count(r => r.worse_than_claude) },
    selfyield_went_over: count(r => r.selfyield.minutes_over_limit > 0),
    yields: yields.length,
    yield_min: yields.length ? { mean: round(sum(yields, r => r.handoff.minute) / yields.length, 1), min: Math.min(...yields.map(r => r.handoff.minute)), max: Math.max(...yields.map(r => r.handoff.minute)) } : null,
    before_guard: count(r => r.order === 'before'), same_step: count(r => r.order === 'same_step'), after_guard: count(r => r.order === 'after'),
    guard_would_fire: count(r => r.guard_would),
    counted: counted.length, counted_before: counted.filter(r => r.order === 'before').length,
    yields_before_crossing: count(r => r.yielded_before_crossing === true),
    false_yields: count(r => r.false_yield === true), false_not_known: count(r => r.false_yield === null),
  };
}
