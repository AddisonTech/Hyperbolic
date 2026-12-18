// Head to head: 2 to 4 lanes on one scenario and one seed, on one clock. No DOM here, so Node tests drive the
// same code the page does. Live lanes (rule based, PID, MPC) run their controller in the browser; recorded
// lanes (Claude, Hybrid, Self yield) replay Claude's recorded replies through the same prompt code, envelope and
// simulator. Guard replays the Claude recording with the guard, and MPC after a handoff, running live.

import * as P from '../sim/params.js';
import { HallLane } from '../sim/hall_lane.js';
import { laneScore, rank } from '../sim/score.js';
import { ruleBased } from '../controllers/rule.js';
import { pid } from '../controllers/pid.js';
import { mpc } from '../controllers/mpc.js';
import { claudeDirect, claudeHybrid, recordedAsk } from '../controllers/claude.js';
import { guarded } from '../controllers/guard.js';
import { selfYield } from '../controllers/selfyield.js';
import { attachTrace } from './trace.js';

// Colors: the validated dark categorical palette, one fixed hue per controller (a lane keeps its color in
// every combination). Recorded lanes are also drawn dashed, so identity never rests on color alone; Guard and
// Self yield turn solid at a handoff, where MPC runs live. `rec` is the recording a lane needs.
export const LANES = {
  rule: { label: 'Rule based', kind: 'live', color: '#338ced', dash: false },
  pid: { label: 'PID', kind: 'live', color: '#e76624', dash: false },
  mpc: { label: 'MPC', kind: 'live', color: '#00a888', dash: false },
  claude: { label: 'Claude', kind: 'recorded', color: '#d28e05', dash: true, rec: 'claude' },
  hybrid: { label: 'Hybrid', kind: 'recorded', color: '#e24d8b', dash: true, rec: 'hybrid' },
  guard: { label: 'Guard', kind: 'guard', color: '#7c6cf0', dash: true, rec: 'claude' },
  selfyield: { label: 'Self yield', kind: 'recorded', color: '#c8503c', dash: true, rec: 'selfyield' },
};
export const LANE_IDS = Object.keys(LANES);
export const KIND_TEXT = { live: 'live simulation', recorded: 'recorded Claude decisions on this simulator',
  guard: 'recorded Claude decisions with a live guard and live MPC after handoff' };
export const REC_DIR = { claude: 'data/claude_scenarios/', hybrid: 'data/hybrid_scenarios/', selfyield: 'data/selfyield_scenarios/' };

export function makeController(id, recording) {
  if (id === 'rule') return ruleBased();
  if (id === 'pid') return pid();
  if (id === 'mpc') return mpc();
  if (!recording) throw new Error('no recording for ' + id);
  const ask = recordedAsk(recording);
  const c = id === 'hybrid' ? claudeHybrid(ask) : id === 'selfyield' ? selfYield(ask) : id === 'guard' ? guarded(claudeDirect(ask)) : claudeDirect(ask);
  c.recording = recording; c.ask = ask; // for the decision inspector: the recorded replies and the requests made
  return c;
}

export class Session {
  // recordings: { claude, hybrid, selfyield }, the ones the lanes in laneIds need (LANES[id].rec)
  constructor({ scenario, seed, laneIds, recordings = {} }) {
    if (laneIds.length < 2 || laneIds.length > 4) throw new Error('pick 2 to 4 lanes');
    this.scenario = scenario;
    this.seed = seed;
    this.ids = laneIds.slice();
    this.lanes = laneIds.map(id => {
      const rec = recordings[LANES[id].rec];
      if (rec && (rec.scenario !== scenario.id || rec.seed !== seed)) throw new Error('recording does not match the scenario and seed');
      const lane = new HallLane({ scenario, seed, controller: makeController(id, rec) });
      attachTrace(lane);
      return lane;
    });
    this.end = scenario.duration_min * 60;
    this.t = 0;
    this.goal = 0; // the clock target, kept fractional; lanes step to the last whole 5 s step under it
  }

  get done() { return this.t >= this.end; }

  // Every lane to the same simulator time (a multiple of the 5 s step), so the lanes never drift apart.
  advanceTo(t) {
    const tq = Math.min(this.end, Math.floor(t / P.DT_S) * P.DT_S);
    if (tq <= this.t) return false;
    for (const lane of this.lanes) lane.advanceTo(tq);
    this.t = tq;
    return true;
  }

  // Play: move the clock target by dtSim simulated seconds (any fraction of a step) and bring every lane to it.
  play(dtSim) { this.goal = Math.min(this.end, Math.max(this.goal, this.t) + dtSim); return this.advanceTo(this.goal); }

  clockSkew() { // 0 when every lane is on the same step
    let lo = Infinity, hi = -Infinity;
    for (const l of this.lanes) { lo = Math.min(lo, l.t); hi = Math.max(hi, l.t); }
    return hi - lo;
  }

  activeFaults() { return this.lanes[0].sim.active.map(f => f.id); }

  scores() { return this.lanes.map((l, i) => ({ id: this.ids[i], score: laneScore(l) })); }

  // Best lane by the pre-set rule (score.js RANK_RULE); `final` is false while the scenario is still running.
  ranking() { return { final: this.done, order: rank(this.scores()) }; }
}

// The handoff to MPC in a lane so far, or null: the guard's record, or Claude's yield.
export const handoffOf = lane => lane.controller.handoff || null;

// The statistics files as one { live, recorded } pair: the eight scenarios, the held out ones (heldout.json) and
// the Guard and Self yield lanes (data/guard/summary.json).
export function mergeStats(live, recorded, heldout, guard) {
  const L = { ...live.scenarios }, R = { ...recorded.scenarios };
  for (const [id, row] of Object.entries(heldout.scenarios)) { const { claude, ...rest } = row; L[id] = rest; R[id] = claude ? { claude } : {}; }
  for (const [id, row] of Object.entries(guard.stats)) R[id] = { ...R[id], ...row };
  return { live: { scenarios: L }, recorded: { scenarios: R } };
}

// The seeds every lane in laneIds can run on a scenario: 1 to 30 for live lanes, the recorded ones otherwise.
export function seedsFor(recorded, scenarioId, laneIds) {
  let s = Array.from({ length: 30 }, (_, i) => i + 1);
  for (const id of laneIds) {
    if (LANES[id].kind === 'live') continue;
    const v = recorded.scenarios[scenarioId] && recorded.scenarios[scenarioId][id], have = v ? v.seeds : [];
    s = s.filter(x => have.includes(x));
  }
  return s;
}

// Statistics for one scenario: live lanes over their seeds, recorded lanes with their real sample counts.
export function statsRows(live, recorded, scenarioId) {
  const rows = [];
  for (const id of LANE_IDS) {
    const src = LANES[id].kind === 'live' ? live : recorded;
    const s = src && src.scenarios[scenarioId] && src.scenarios[scenarioId][id];
    if (s) rows.push({ id, label: LANES[id].label, kind: LANES[id].kind, n: s.n, s });
  }
  return rows;
}
