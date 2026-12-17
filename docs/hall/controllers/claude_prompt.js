// What the Claude lanes are told and shown: the direct lane (Claude sets the supply air setpoint and fan speed
// every 2 minutes) and the hybrid lane (PID runs the minute loop; Claude supervises it every 10 minutes and when
// the alarms change). Blind in the sense of the repo's hall prompt: goals, what is seen, the actions and the
// envelope's rules, and no strategy, threshold or tuned number. The system prompt is the same bytes every call.
// Recording and replay both build requests here, so a replay can check that each request matches its recording.

import { ENVELOPE as E, REASON_MAX_CHARS } from '../sim/envelope.js';

export const CLAUDE_PROMPT_VERSION = 1;
export const MODEL = 'claude-opus-5-5';
export const EFFORT = 'low';
export const MAX_TOKENS = 4000;
export const DIRECT_TICK_S = 120;
export const HYBRID_TICK_S = 60;
export const SUPERVISE_EVERY_S = 600;
export const ALARM_MIN_GAP_S = 120;
export const HYBRID_LIMITS = Object.freeze({ target_min_c: 20.0, target_max_c: 26.5, override_min_min: 1, override_max_min: 30 });

const HALL = `a simulated data hall: 48 racks of servers in 4 rows of 12, two contained cold aisles (rows 1 and 2 face \
one aisle, rows 3 and 4 the other), 4 CRAH units that blow chilled air under the floor to the racks, and a \
chilled water plant of two duty chillers and one standby chiller that starts by itself 30 minutes after a duty \
chiller trips. The hall runs for 3 hours in 5 second steps; faults may happen at any time without warning.`;

const GOALS = `Goals, in this order:
1. Keep every rack inlet at or below ${E.inlet_limit_c.toFixed(1)} C (ASHRAE's recommended maximum). Time over it is \
graded first, then the peak inlet.
2. Use the least total facility energy over the 3 hours: IT power (server fans draw more when their inlet air is \
warmer), plant power (chillers and cooling towers) and CRAH fan power.`;

const SEES = `What you see (temperatures in C, power in kW):
- t_s, the seconds since the start, outdoor_c and it_utilization (the share of server capacity in use).
- setpoint_c and fan_pct in force now; supply_air_c, the average supply air the running CRAHs report.
- crahs: each unit's status (run, failed, off), fan speed, supply and return air. A unit follows its own supply \
air sensor.
- chillers: each one's state (run, standby, starting, tripped, failed, off); plant: running and rated capacity, \
chilled water temperature and setpoint, the heat the CRAH coils are removing, and the utility state.
- rack_inlet_c: every rack's inlet, by row (row 1 first, racks 1 to 12); max_inlet_c, mean_inlet_c, hottest_rack \
and inlet_limit_c.
- power_kw now (IT, cooling plant, CRAH fans, total) and alarms.
- recent_max_inlet_c: the hottest inlet at your last few decisions, oldest first.`;

const RULES = `The safety envelope applies to every setpoint and fan speed that reaches the hall: the setpoint stays from \
${E.setpoint_min_c.toFixed(1)} to ${E.setpoint_max_c.toFixed(1)} C and moves at most ${E.max_change_c_per_hour.toFixed(1)} C an \
hour; it is lowered when setpoint plus ${E.max_approach_c.toFixed(1)} C would pass the inlet limit; fan speed stays from \
${E.fan_min_pct} to ${E.fan_max_pct} percent and moves at most ${E.fan_max_change_pct_per_min} points a minute; when a rack inlet \
is over the limit the setpoint goes to the minimum and fans to 100 percent at once. An invalid reply gets \
${E.baseline_setpoint_c.toFixed(1)} C and ${E.baseline_fan_pct} percent, through the same limits. Clamps are logged against you.`;

const REPLY = `Reply with one JSON object only, matching the schema. "reason" is one plain sentence of at most 200 \
characters; one over ${REASON_MAX_CHARS} makes the whole reply invalid.`;

export function directSystem() {
  return `You are the supervisory controller for the cooling of ${HALL}

${GOALS}

${SEES}
- last_decision: what you asked for last time, what was applied, and any clamp with its reason.

Every 2 minutes you choose two values for the next 2 minutes: supply_air_setpoint_c, the supply air temperature \
setpoint every CRAH works to, and crah_fan_pct, the fan speed of every running CRAH. Either may be null to keep the \
value in force.

${RULES}

${REPLY}`;
}

export function hybridSystem() {
  const L = HYBRID_LIMITS;
  return `You supervise the cooling of ${HALL}

A PID loop runs the hall every minute. It moves the supply air setpoint to hold the hottest rack inlet at an inlet \
target, and sets the CRAH fans from the hottest inlet (70 percent when it is 1.0 C or more under the target, 15 \
points more for each C above that, 100 percent on any plant or CRAH alarm), never below a fan floor. You are \
called every 10 minutes and whenever the alarms change. Each time you choose one of two modes:
- "supervise": set inlet_target_c (${L.target_min_c.toFixed(1)} to ${L.target_max_c.toFixed(1)} C) and fan_floor_pct \
(${E.fan_min_pct} to ${E.fan_max_pct}); null keeps the value in force. The PID loop then runs with them.
- "override": take direct control for override_min minutes (${L.override_min_min} to ${L.override_max_min}): the hall \
gets supply_air_setpoint_c and crah_fan_pct (null keeps the value in force) instead of the PID loop's, then the \
PID loop takes over again from wherever you left the hall.
Fields that do not belong to the chosen mode must be null. Values outside their range are clamped into it.

${GOALS}

${SEES}
- supervisor: the mode in force, the inlet target, the fan floor and the minutes left on an override.
- trigger: why you are called (scheduled, or the alarms changed).
- last_decision: the last setpoint and fan speed the hall got, and any envelope clamp.

${RULES}

${REPLY}`;
}

const NUM_OR_NULL = { anyOf: [{ type: 'number' }, { type: 'null' }] };

export function directSchema() {
  return { type: 'object', properties: { reason: { type: 'string' }, supply_air_setpoint_c: NUM_OR_NULL, crah_fan_pct: NUM_OR_NULL },
    required: ['reason', 'supply_air_setpoint_c', 'crah_fan_pct'], additionalProperties: false };
}

export function hybridSchema() {
  return { type: 'object', properties: { reason: { type: 'string' }, mode: { type: 'string', enum: ['supervise', 'override'] },
    inlet_target_c: NUM_OR_NULL, fan_floor_pct: NUM_OR_NULL, supply_air_setpoint_c: NUM_OR_NULL, crah_fan_pct: NUM_OR_NULL,
    override_min: NUM_OR_NULL },
  required: ['reason', 'mode', 'inlet_target_c', 'fan_floor_pct', 'supply_air_setpoint_c', 'crah_fan_pct', 'override_min'],
  additionalProperties: false };
}

function lastDecision(d) {
  return d ? { asked_setpoint_c: d.asked_setpoint_c, asked_fan_pct: d.asked_fan_pct, applied_setpoint_c: d.setpoint_c,
    applied_fan_pct: d.fan_pct, status: d.status, clamps: d.clamps.map(c => c.rule + ': ' + c.why), fallback: d.fallback } : null;
}

export function observationFor(obs, recent, last, extra) {
  const o = { ...obs, recent_max_inlet_c: recent.slice(), last_decision: lastDecision(last) };
  delete o.minute;
  return extra ? { ...o, ...extra } : o;
}

// JSON with sorted keys, so the same observation is always the same bytes.
export function stableJson(v) {
  if (Array.isArray(v)) return '[' + v.map(stableJson).join(',') + ']';
  if (v && typeof v === 'object') return '{' + Object.keys(v).sort().map(k => JSON.stringify(k) + ':' + stableJson(v[k])).join(',') + '}';
  return JSON.stringify(v);
}

export function buildRequest(kind, observation) {
  const system = kind === 'hybrid' ? hybridSystem() : directSystem();
  return {
    model: MODEL,
    max_tokens: MAX_TOKENS,
    system: [{ type: 'text', text: system, cache_control: { type: 'ephemeral' } }],
    messages: [{ role: 'user', content: 'Data hall state now. Temperatures in C, power in kW.\nOBSERVATION_JSON\n' + stableJson(observation) }],
    output_config: { effort: EFFORT, format: { type: 'json_schema', schema: kind === 'hybrid' ? hybridSchema() : directSchema() } },
  };
}
