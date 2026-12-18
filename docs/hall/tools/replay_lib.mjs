// Replays a Claude or hybrid recording in the simulator from its saved replies and checks it against what was
// recorded: the same requests (by sha256), the same decisions, history and score.
import { createHash } from 'node:crypto';
import { readFileSync, readdirSync, existsSync } from 'node:fs';
import { HallLane } from '../sim/hall_lane.js';
import { laneScore } from '../sim/score.js';
import { claudeDirect, claudeHybrid, recordedAsk } from '../controllers/claude.js';
import { selfYield } from '../controllers/selfyield.js';
import { stableJson } from '../controllers/claude_prompt.js';

const HERE = new URL('../', import.meta.url);
const sha256 = s => createHash('sha256').update(s).digest('hex');
export const DIRS = { claude: 'data/claude_scenarios/', hybrid: 'data/hybrid_scenarios/', selfyield: 'data/selfyield_scenarios/' };
const CONTROLLER = { claude: claudeDirect, hybrid: claudeHybrid, selfyield: selfYield };

export function loadScenario(id) {
  const u = new URL('faults_heldout/' + id + '.json', HERE);
  return JSON.parse(readFileSync(existsSync(u) ? u : new URL('faults/' + id + '.json', HERE), 'utf8'));
}

export function listRecordings() {
  const out = [];
  for (const [lane, d] of Object.entries(DIRS)) {
    const u = new URL(d, HERE);
    if (!existsSync(u)) continue;
    for (const f of readdirSync(u).filter(f => f.endsWith('.json')).sort()) {
      out.push({ lane, file: d + f, rec: JSON.parse(readFileSync(new URL(f, u), 'utf8')) });
    }
  }
  return out;
}

export function replay(rec) {
  const ask = recordedAsk(rec);
  const ctrl = CONTROLLER[rec.lane](ask);
  const lane = new HallLane({ scenario: loadScenario(rec.scenario), seed: rec.seed, controller: ctrl }).runSync();
  const problems = [];
  if (ask.seen.length !== rec.calls.length) problems.push('asked ' + ask.seen.length + ' times, recorded ' + rec.calls.length);
  ask.seen.forEach((s, i) => {
    const c = rec.calls[i];
    if (!c || c.t !== s.t) problems.push('call ' + i + ' at t=' + s.t + ' not in the recording');
    else if (sha256(stableJson(s.req)) !== c.request_sha256) problems.push('request at t=' + s.t + ' differs from the recorded one');
  });
  const score = laneScore(lane);
  if (JSON.stringify(score) !== JSON.stringify(rec.score)) problems.push('score differs');
  if (rec.handoff !== undefined && JSON.stringify(ctrl.handoff) !== JSON.stringify(rec.handoff)) problems.push('handoff differs');
  if (sha256(JSON.stringify(lane.decisions)) !== rec.check.decisions_sha256) problems.push('decisions differ');
  if (sha256(JSON.stringify(lane.hist)) !== rec.check.hist_sha256) problems.push('history differs');
  return { ok: problems.length === 0, problems, score };
}
