// Records the Claude lanes on the shared simulator: Claude alone (claude-opus-5-5 sets the supply air setpoint
// and fan speed every 2 minutes) and the hybrid (PID every minute, Claude supervising). Every reply and its
// reasoning is saved with the request's sha256, token use and cost, to data/claude_scenarios/ and
// data/hybrid_scenarios/, one file per scenario and seed. Replies go through the same envelope as every lane.
//
// Spend order (the hard stop is checked before every call against its worst case, as the repo's budget guard
// does): Claude once per scenario, then the hybrid once per scenario, then further seeds of both, scenario by
// scenario, until the limit. A run the limit stops part way is not saved. Spend is kept in data/spend.json.
//
// With --plan guard (docs/hall/GUARD_PREREG.md) it has its own ledger, data/spend_guard.json, and a hard stop of
// $18 that --limit can lower but not raise: Claude once on each held out scenario, then self yield (Claude may
// hand the hall to MPC) once on each held out scenario, once on each of the eight, then on new seeds over all
// eleven, held out first in each round, until a round does not fit. Self yield goes to data/selfyield_scenarios/.
//
// The API key is read from ANTHROPIC_API_KEY in this process's environment and is never printed or written.
// Run: node docs/hall/tools/record_claude.mjs [--plan guard] [--test] [--limit 80] [--concurrency 8]
import { createHash } from 'node:crypto';
import { readFileSync, writeFileSync, existsSync, renameSync, mkdirSync } from 'node:fs';
import { HallLane } from '../sim/hall_lane.js';
import { laneScore } from '../sim/score.js';
import { claudeDirect, claudeHybrid } from '../controllers/claude.js';
import { selfYield } from '../controllers/selfyield.js';
import { SELFYIELD_PROMPT_VERSION } from '../controllers/selfyield_prompt.js';
import { MODEL, EFFORT, MAX_TOKENS, CLAUDE_PROMPT_VERSION, directSchema, stableJson } from '../controllers/claude_prompt.js';

const PRICE = { input: 4.00, cache_write: 5.00, cache_read: 0.20, output: 20.00 }; // USD per million tokens, claude-opus-5-5
const API = 'https://api.anthropic.com/v1/messages';
const API_VERSION = '2026-10-21';
const arg = (name, dflt) => { const i = process.argv.indexOf(name); return i > 0 ? process.argv[i + 1] : dflt; };
const GUARD_PLAN = arg('--plan', '') === 'guard';
const LIMIT = GUARD_PLAN ? Math.min(18, +arg('--limit', 18)) : +arg('--limit', 80);
if (!(LIMIT > 0)) throw new Error('--limit must be a number above 0');
const CONC = +arg('--concurrency', 8);
const HERE = new URL('../', import.meta.url);
const read = p => JSON.parse(readFileSync(new URL(p, HERE), 'utf8'));
const IDS = read('faults/index.json').scenarios, HELD_OUT = read('faults_heldout/index.json').scenarios;
const DIR = { direct: 'data/claude_scenarios/', hybrid: 'data/hybrid_scenarios/', selfyield: 'data/selfyield_scenarios/' };
const LANE = { direct: 'claude', hybrid: 'hybrid', selfyield: 'selfyield' };
const CONTROLLER = { direct: claudeDirect, hybrid: claudeHybrid, selfyield: selfYield };
const LEDGER = new URL(GUARD_PLAN ? 'data/spend_guard.json' : 'data/spend.json', HERE);
const SAVE_EVERY = GUARD_PLAN ? 5 : 40; // calls between ledger saves

export const sha256 = s => createHash('sha256').update(s).digest('hex');
export const requestSha = req => sha256(stableJson(req));
const fileFor = (kind, id, seed) => new URL(DIR[kind] + id + '_seed' + seed + '.json', HERE);

function saveJson(url, obj) {
  const tmp = new URL(url.href + '.tmp');
  writeFileSync(tmp, JSON.stringify(obj, null, 1) + '\n');
  renameSync(tmp, url);
}

// ---- spend ----
const ledger = existsSync(LEDGER) ? JSON.parse(readFileSync(LEDGER, 'utf8'))
  : { format: 'hyperbolic-hall-spend/1', model: MODEL, limit_usd: LIMIT, spent_usd: 0, calls: 0, test_calls: 0, retries: 0, runs: [] };
ledger.limit_usd = LIMIT;
let inflight = 0; // worst case of calls in flight
let stopped = null;

function cost(u) {
  return ((u.input_tokens || 0) * PRICE.input + (u.cache_creation_input_tokens || 0) * PRICE.cache_write
    + (u.cache_read_input_tokens || 0) * PRICE.cache_read + (u.output_tokens || 0) * PRICE.output) / 1e6;
}
function worstCase(req) {
  const all = JSON.stringify(req).length, prefix = JSON.stringify(req.system).length;
  return (Math.ceil((all - prefix) / 3) * PRICE.input + Math.ceil(prefix / 3) * PRICE.cache_write + req.max_tokens * PRICE.output) / 1e6;
}

class BudgetStop extends Error {}
class ApiFatal extends Error {}

const KEY = (process.env.ANTHROPIC_API_KEY || '').trim();

async function call(req) {
  const worst = worstCase(req);
  if (stopped) throw new BudgetStop(stopped);
  if (ledger.spent_usd + inflight + worst > LIMIT) {
    stopped = `budget stop: spent $${ledger.spent_usd.toFixed(4)} of $${LIMIT.toFixed(2)}, next call could cost up to $${worst.toFixed(4)}`;
    throw new BudgetStop(stopped);
  }
  inflight += worst;
  try {
    for (let attempt = 0; ; attempt++) {
      const t0 = Date.now();
      let res;
      try {
        res = await fetch(API, { method: 'POST', signal: AbortSignal.timeout(300000),
          headers: { 'content-type': 'application/json', 'x-api-key': KEY, 'anthropic-version': API_VERSION },
          body: JSON.stringify(req) });
      } catch (e) {
        if (attempt >= 6) throw new ApiFatal('network error after retries: ' + e.name);
        ledger.retries++; await sleep(2000 * 2 ** attempt); continue;
      }
      if (res.status === 429 || res.status >= 500) {
        if (attempt >= 6) throw new ApiFatal('HTTP ' + res.status + ' after retries');
        const ra = +res.headers.get('retry-after');
        ledger.retries++; await res.text(); await sleep(ra > 0 ? ra * 1000 : 2000 * 2 ** attempt); continue;
      }
      const body = await res.json().catch(() => null);
      if (!res.ok) {
        const e = body && body.error ? body.error.type + ': ' + body.error.message : 'no error body';
        throw new ApiFatal('HTTP ' + res.status + ' ' + e);
      }
      const u = body.usage || {};
      const usd = cost(u);
      ledger.spent_usd += usd;
      const text = (body.content || []).filter(b => b.type === 'text').map(b => b.text).join('');
      return { text, usd, usage: { input: u.input_tokens || 0, output: u.output_tokens || 0, cache_read: u.cache_read_input_tokens || 0,
        cache_write: u.cache_creation_input_tokens || 0 }, stop_reason: body.stop_reason, model: body.model,
        request_id: res.headers.get('request-id'), latency_ms: Date.now() - t0 };
    }
  } finally { inflight -= worst; }
}
const sleep = ms => new Promise(r => setTimeout(r, ms));

// ---- one run ----
async function record(kind, id, seed) {
  const scenario = read((HELD_OUT.includes(id) ? 'faults_heldout/' : 'faults/') + id + '.json');
  const calls = [];
  const ask = async (k, req, t) => {
    const r = await call(req);
    ledger.calls++;
    if (ledger.calls % SAVE_EVERY === 0) saveJson(LEDGER, ledger);
    if (ledger.calls % 40 === 0) console.log(`  ${ledger.calls} calls, spent $${ledger.spent_usd.toFixed(2)} of $${LIMIT} (${mins()} min)`);
    calls.push({ t, request_sha256: requestSha(req), reply_text: r.text, stop_reason: r.stop_reason, model: r.model, request_id: r.request_id,
      usage: r.usage, cost_usd: Math.round(r.usd * 1e6) / 1e6, latency_ms: r.latency_ms });
    return r.text;
  };
  const ctrl = CONTROLLER[kind](ask), tickS = ctrl.tickS;
  const lane = new HallLane({ scenario, seed, controller: ctrl });
  await lane.run();
  const score = laneScore(lane);
  const usd = calls.reduce((a, c) => a + c.cost_usd, 0);
  const rec = {
    format: 'hyperbolic-hall-recording/1', lane: LANE[kind], model: MODEL, effort: EFFORT, max_tokens: MAX_TOKENS,
    prompt_version: kind === 'selfyield' ? SELFYIELD_PROMPT_VERSION : CLAUDE_PROMPT_VERSION, scenario: id, seed, tick_s: tickS, recorded: new Date().toISOString().slice(0, 10),
    calls, cost_usd: Math.round(usd * 1e4) / 1e4,
    tokens: calls.reduce((a, c) => ({ input: a.input + c.usage.input, output: a.output + c.usage.output, cache_read: a.cache_read + c.usage.cache_read,
      cache_write: a.cache_write + c.usage.cache_write }), { input: 0, output: 0, cache_read: 0, cache_write: 0 }),
    invalid_replies: lane.decisions.filter(d => d.fallback).length + (kind === 'hybrid' ? ctrl.state.calls.filter(c => c.error).length : 0),
    ...(kind === 'selfyield' ? { handoff: ctrl.handoff } : {}),
    score,
    check: { decisions_sha256: sha256(JSON.stringify(lane.decisions)), hist_sha256: sha256(JSON.stringify(lane.hist)) },
  };
  return rec;
}

// ---- schedule ----
const estimates = { direct: [], hybrid: [], selfyield: [] };
const DEFAULT_EST = { direct: 3.0, hybrid: 1.2, selfyield: 1.0 };
const est = kind => (estimates[kind].length ? 1.25 * Math.max(...estimates[kind]) : DEFAULT_EST[kind]);
let committed = 0; // estimated cost still to come from runs in progress
const t0 = Date.now();
const mins = () => ((Date.now() - t0) / 60000).toFixed(1);

async function runJob(job) {
  const e = est(job.kind);
  committed += e;
  const tag = `[${LANE[job.kind]} ${job.id} seed ${job.seed}]`;
  let spentAtStart = ledger.spent_usd;
  try {
    const rec = await record(job.kind, job.id, job.seed);
    saveJson(fileFor(job.kind, job.id, job.seed), rec);
    estimates[job.kind].push(rec.cost_usd);
    ledger.runs.push({ lane: rec.lane, scenario: job.id, seed: job.seed, status: 'saved', calls: rec.calls.length, cost_usd: rec.cost_usd });
    const s = rec.score;
    console.log(`${tag} saved: ${rec.calls.length} calls, ${rec.invalid_replies} invalid, ${rec.handoff ? 'yielded at minute ' + rec.handoff.minute + ', ' : ''}peak ${s.peak_inlet_c} C, ${s.minutes_over_limit} min over, ${s.energy_kwh} kWh, cost $${rec.cost_usd.toFixed(2)} | spent $${ledger.spent_usd.toFixed(2)} of $${LIMIT} (${mins()} min)`);
  } catch (err) {
    const lost = ledger.spent_usd - spentAtStart;
    ledger.runs.push({ lane: LANE[job.kind], scenario: job.id, seed: job.seed, status: 'not saved: ' + err.message });
    console.log(`${tag} not saved (${err.message}) | spent $${ledger.spent_usd.toFixed(2)} of $${LIMIT}`);
    if (err instanceof ApiFatal) stopped = stopped || 'API error: ' + err.message;
    else if (!(err instanceof BudgetStop)) { stopped = stopped || 'error: ' + err.message; console.error(err.stack); }
    void lost;
  } finally {
    committed -= e;
    saveJson(LEDGER, ledger);
  }
}

async function pool(jobs, n, gate) {
  let next = 0;
  const worker = async () => {
    while (!stopped && next < jobs.length) {
      const job = jobs[next];
      if (gate && !gate(job)) { next++; continue; }
      next++;
      await runJob(job);
    }
  };
  await Promise.all(Array.from({ length: n }, worker));
}

const fits = job => {
  const ok = ledger.spent_usd + committed + est(job.kind) <= LIMIT;
  if (!ok) console.log(`[${job.kind} ${job.id} seed ${job.seed}] not started: spent $${ledger.spent_usd.toFixed(2)} + in progress ~$${committed.toFixed(2)} + this run ~$${est(job.kind).toFixed(2)} would pass $${LIMIT}`);
  return ok;
};
const todo = (kind, seed, ids = IDS) => ids.filter(id => !existsSync(fileFor(kind, id, seed))).map(id => ({ kind, id, seed }));

async function guardPlan() {
  const all = [...HELD_OUT, ...IDS];
  for (const jobs of [todo('direct', 1, HELD_OUT), todo('selfyield', 1, HELD_OUT), todo('selfyield', 1)]) if (!stopped) await pool(jobs, CONC, fits);
  for (let seed = 2; !stopped && seed <= 30; seed++) {
    const round = todo('selfyield', seed, all);
    await pool(round, CONC, fits);
    if (round.some(j => !existsSync(fileFor(j.kind, j.id, j.seed)))) break; // the budget does not cover a full round any more
  }
  saveJson(LEDGER, ledger);
  const saved = ledger.runs.filter(r => r.status === 'saved');
  console.log(`done: ${saved.filter(r => r.lane === 'claude').length} Claude and ${saved.filter(r => r.lane === 'selfyield').length} self yield runs saved; spent $${ledger.spent_usd.toFixed(4)} of $${LIMIT}` + (stopped ? '; ' + stopped : ''));
}

async function main() {
  if (!KEY) { console.error('ANTHROPIC_API_KEY is not set in this process; nothing was called.'); process.exit(2); }
  for (const d of Object.values(DIR)) mkdirSync(new URL(d, HERE), { recursive: true });
  if (process.argv.includes('--test')) {
    const req = { model: MODEL, max_tokens: 300, system: [{ type: 'text', text: 'This is a connection test.' }],
      messages: [{ role: 'user', content: 'Reply with reason "ok" and both numbers null.' }],
      output_config: { effort: EFFORT, format: { type: 'json_schema', schema: directSchema() } } };
    const r = await call(req).catch(e => { console.error('test call failed: ' + e.message); process.exit(1); });
    ledger.test_calls++; saveJson(LEDGER, ledger);
    let parsed = 'unparsed'; try { parsed = JSON.stringify(JSON.parse(r.text)); } catch (e) { /* shown as unparsed */ }
    console.log(`test call ok: model ${r.model}, stop ${r.stop_reason}, reply ${parsed}, ${r.usage.input} in / ${r.usage.output} out tokens, $${r.usd.toFixed(5)}; spent $${ledger.spent_usd.toFixed(4)} of $${LIMIT}`);
    return;
  }
  console.log(`recording with ${MODEL}, effort ${EFFORT}; spent so far $${ledger.spent_usd.toFixed(2)} of $${LIMIT}`);
  if (GUARD_PLAN) { await guardPlan(); return; }
  await pool(todo('direct', 1), CONC);
  if (!stopped) await pool(todo('hybrid', 1), CONC);
  for (let seed = 2; !stopped && seed <= 30; seed++) {
    const round = [...todo('direct', seed), ...todo('hybrid', seed)];
    await pool(round, 2 * CONC, fits);
    if (round.length && round.every(j => !existsSync(fileFor(j.kind, j.id, j.seed)))) break; // nothing in this round fit
    if (ledger.spent_usd + Math.min(est('direct'), est('hybrid')) > LIMIT) break;
  }
  saveJson(LEDGER, ledger);
  const saved = ledger.runs.filter(r => r.status === 'saved');
  console.log(`done: ${saved.filter(r => r.lane === 'claude').length} Claude and ${saved.filter(r => r.lane === 'hybrid').length} hybrid runs saved; spent $${ledger.spent_usd.toFixed(2)} of $${LIMIT}` + (stopped ? '; ' + stopped : ''));
}

main();
