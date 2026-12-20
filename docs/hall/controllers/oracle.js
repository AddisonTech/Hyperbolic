// The oracle of docs/hall/ORACLE_PREREG.md: an advisor that knows everything, in the advisor lane with no checker.
//
// unchecked(advisor) is the advisor lane of advisor.js (same call schedule and alarm rule, a suggestion acting on
// MPC's targets through advisedRequest, in force until the next call, ended at once when the alarms change) with
// the checker and its recheck left out: what the advisor suggests goes straight into force. advisor.js and the
// checker are not changed; their exports are used as they are.
//
// oracle(...) is the advisor. At each call it tries every option on its grid by replaying the whole run in the
// simulator from minute 0 (its own earlier choices at their calls, this option now, nothing later), to the end
// of the run, and picks the option with the lowest energy among those that are safe against MPC alone.

import { mpc } from './mpc.js';
import { alarmKey, ADVISE_EVERY_S, ADVISE_MIN_GAP_S } from './advisor.js';
import { advisedRequest } from './advisor_check.js';
import { HallLane } from '../sim/hall_lane.js';
import { laneScore } from '../sim/score.js';

const isNone = s => !s || (!s.precool && !s.setpoint_offset_c && !s.fan_bias_pct);
export const NONE = Object.freeze({ setpoint_offset_c: 0, fan_bias_pct: 0, precool: false });

// The grid: no suggestion first, then every pair in the order listed, then precool (both numbers 0).
export function gridOf({ offsets = [], biases = [], precool = false } = {}) {
  const out = [NONE];
  for (const o of offsets) for (const b of biases) if (o !== 0 || b !== 0) out.push({ setpoint_offset_c: o, fan_bias_pct: b, precool: false });
  if (precool) out.push({ setpoint_offset_c: 0, fan_bias_pct: 0, precool: true });
  return out;
}
export const REGISTERED_GRID = gridOf({ offsets: [-1, -0.5, 0, 0.5, 1], biases: [-20, -10, 0, 10, 20], precool: true });
export const EXPLORATORY_GRID = gridOf({ offsets: [-2, -1.5, -1, -0.5, 0, 0.5, 1, 1.5, 2], biases: [-40, -30, -20, -10, 0, 10, 20, 30, 40], precool: true });

// The advisor lane without its checker. advisor.advise({ t_s, trigger, obs }) returns a suggestion or null.
export function unchecked(advisor) {
  const ctrl = mpc();
  let st;
  return {
    id: 'unchecked_' + advisor.id, kind: 'live', tickS: 60, advisor,
    get log() { return { calls: st.calls, events: st.events }; },
    reset(ctx) { st = { lastAsk: null, alarms: null, active: null, calls: [], events: [] }; ctrl.reset(ctx); if (advisor.reset) advisor.reset(ctx); },
    decide(obs, ctx) {
      const t = obs.t_s, key = alarmKey(obs.alarms);
      let trigger = null;
      if (st.lastAsk === null || t - st.lastAsk >= ADVISE_EVERY_S) trigger = 'scheduled';
      else if (key !== st.alarms && t - st.lastAsk >= ADVISE_MIN_GAP_S) trigger = 'alarms changed';
      if (st.active && (key !== st.alarms || trigger)) {
        st.events.push({ t, suggestion_at: st.active.t, why: key !== st.alarms ? 'the alarms changed' : 'its window is over' });
        st.active = null;
      }
      if (trigger) {
        st.lastAsk = t; st.alarms = key;
        const s = advisor.advise({ t_s: t, trigger, obs });
        st.calls.push({ t, trigger, suggestion: isNone(s) ? null : s });
        if (!isNone(s)) st.active = { t, s };
      }
      return st.active ? advisedRequest(obs, st.active.s).request : ctrl.decide(obs, ctx);
    },
  };
}

// Suggestions fixed in advance, by call time.
export const planned = plan => ({ id: 'plan', advise: ({ t_s }) => plan.get(t_s) || null });

export function replay(scenario, seed, plan) {
  return new HallLane({ scenario, seed, controller: unchecked(planned(plan)) }).runSync();
}

const r2 = v => Math.round(v * 100) / 100;

// The oracle for one scenario and seed. base: MPC alone's score there (sim/score.js). Its calls are kept in .calls.
export function oracle({ scenario, seed, base, grid = REGISTERED_GRID }) {
  const plan = new Map(), calls = [];
  return {
    id: 'oracle', calls, plan,
    reset() { plan.clear(); calls.length = 0; },
    advise({ t_s, trigger }) {
      const tried = grid.map(s => {
        const p = new Map(plan);
        if (!isNone(s)) p.set(t_s, s);
        const lane = replay(scenario, seed, p), sc = laneScore(lane);
        return { s, energy: lane.sim.energy.total, score: sc, safe: sc.minutes_over_limit <= base.minutes_over_limit && sc.peak_inlet_c <= base.peak_inlet_c };
      });
      let best = null;
      for (const x of tried) if (x.safe && (best === null || x.energy < best.energy)) best = x;
      const none = tried[0], safe = tried.filter(x => x.safe).length;
      let why;
      if (!best) why = 'no option is safe: nothing';
      else if (best === none) why = 'no safe option uses less energy than no suggestion (' + safe + ' of ' + tried.length + ' safe)';
      else why = 'lowest energy of the ' + safe + ' safe options, ' + r2(none.energy - best.energy) + ' kWh under no suggestion';
      const pick = best && best !== none ? best.s : null;
      if (pick) plan.set(t_s, pick);
      calls.push({ t: t_s, trigger, picked: pick, why, energy_none_kwh: r2(none.energy), energy_picked_kwh: r2((best || none).energy),
        // every option: [offset C, bias points, precool 1 or 0, energy kWh, minutes over, peak C, safe 1 or 0]
        options: tried.map(x => [x.s.setpoint_offset_c, x.s.fan_bias_pct, x.s.precool ? 1 : 0, r2(x.energy), x.score.minutes_over_limit, x.score.peak_inlet_c, x.safe ? 1 : 0]) });
      return pick;
    },
  };
}

// One oracle run: MPC with the oracle suggesting, and what it is judged on.
export function oracleRun(scenario, seed, base, grid = REGISTERED_GRID) {
  const adv = oracle({ scenario, seed, base, grid });
  const lane = new HallLane({ scenario, seed, controller: unchecked(adv) }).runSync();
  return { lane, oracle: adv, score: laneScore(lane), energy: lane.sim.energy.total };
}
