// What the self yield lane is told: the Claude lane's own system prompt (claude_prompt.js, unchanged) with one
// more choice, to yield the hall to MPC for the rest of the run. Same observation, tick, model, effort and
// envelope. It says what MPC is and does not say how any controller has scored.

import { directSystem, buildRequest } from './claude_prompt.js';

export const SELFYIELD_PROMPT_VERSION = 1;

const YIELD = `At any decision you may instead yield the hall to MPC for the rest of the run. MPC is a conventional controller, \
model predictive control: every minute it uses a reduced linear model of this hall, fitted in advance, to predict the \
hottest rack inlet over the next 15 minutes for each pair of setpoint and fan speed it could move toward, and takes the \
first step of the pair with the lowest cost, which is energy plus a penalty as the inlet nears the limit. It sees the \
same readings you do and goes through the same safety envelope. Yielding is one way: MPC takes over at once, you are \
not asked again and you cannot take the hall back.

Every reply names an action. "set": the two values above apply for the next 2 minutes. "yield": MPC takes over, and \
both values must be null. Give your reason either way.

`;
const BEFORE = 'The safety envelope applies to every setpoint';

export function selfYieldSystem() {
  const s = directSystem(), i = s.indexOf(BEFORE);
  if (i < 0 || s.indexOf(BEFORE, i + 1) >= 0) throw new Error('the Claude lane\'s prompt has changed');
  return s.slice(0, i) + YIELD + s.slice(i);
}

export function selfYieldRequest(observation) {
  const req = buildRequest('direct', observation), schema = req.output_config.format.schema;
  req.system = [{ ...req.system[0], text: selfYieldSystem() }];
  req.output_config = { ...req.output_config, format: { type: 'json_schema', schema: { ...schema,
    properties: { reason: schema.properties.reason, action: { type: 'string', enum: ['set', 'yield'] },
      supply_air_setpoint_c: schema.properties.supply_air_setpoint_c, crah_fan_pct: schema.properties.crah_fan_pct },
    required: ['reason', 'action', 'supply_air_setpoint_c', 'crah_fan_pct'] } } };
  return req;
}
