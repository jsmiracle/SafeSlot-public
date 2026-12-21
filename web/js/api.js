/**
 * Data access for every SPEC §8 endpoint, behind one source chain:
 *
 *   1. real API      same-origin /api/*                     (FastAPI, safeslot/api/app.py)
 *   2. snapshot      web/snapshot/INDEX.json → files        (recorded real results, "기록된 결과 · offline")
 *   3. fixtures      web/fixtures/INDEX.json → files        (contract-exact placeholders, "_fixture": true)
 *
 * `init()` decides the mode once (force with ?source=api|snapshot|fixture in the page URL).
 * In snapshot mode a key missing from the snapshot falls back to the fixture file; such data
 * still carries "_fixture": true, so a view can tag it (ui.sourceNote(data)).
 *
 * Offline (snapshot/fixture) behaviour:
 *   startRun  → the recorded RunView whose (request, system, planner, faults) match best;
 *               otherwise the first recorded normal run. The result carries
 *               `_offline = {origin, match:'exact'|'partial'|'fallback', recording, requested}`.
 *   approve   → the recorded continuation of that run ("approve" | "reject" branch); when that branch was
 *               recorded on a sibling run of the same request, the sibling is replayed
 *               (`_offline.match = 'sibling'`, different run_id → restart playback from seq 1).
 *   answer    → the recorded "answer" continuation of a run waiting at NEEDS_CLARIFICATION, replayable only with
 *               the recorded answer text (`recordedAnswer(run_id)`); none recorded → ApiError NO_RECORDING.
 *               Continuations chain by branch: after "answer" the approval branches are "answer.approve" /
 *               "answer.reject" (INDEX run entry `continuations`, plus `answer_text`).
 *   getRun / trace → the branch the viewer is on.
 *   startJob  → simulated progress for ~3 s, then the recorded result file (pollJob resolves it).
 *   poison / resetWorld → an in-memory overlay on the world fixture (this tab only).
 *   callTool  → the recorded example for that tool (`_offline.substitute` when arguments differ).
 *   resumeRun / reconcileRun → NOT_AVAILABLE_OFFLINE (they need the server's run records).
 *
 * Real API extras (contract of this round, review/api_contract.md):
 *   results(name, { job })  → GET /api/results/{name}?job=<id>: a re-run's own output (var/jobs/<id>); results/latest
 *                             is never written by the API, and pollJob() resolves the finished job's own file.
 *   trace(id)               → the event list; when the server masked another student's private values (an evaluation
 *                             trace of another session user) it says so in the header `x-safeslot-redacted: true`
 *                             (a body {events, redacted: true} is read too; a RunView carries `redacted`) —
 *                             isRedacted(x) tells, for the list or the RunView.
 *   a 401 UNAUTHENTICATED   → log in again once (same demo user) and repeat the request; onSessionRenewed(fn) hears it.
 *   login(user)             → with SAFESLOT_DEMO_PIN set the server answers 401 PIN_REQUIRED / PIN_WRONG: the PIN
 *                             provider (setPinProvider, a small form in the shell) is asked, the PIN is kept in
 *                             sessionStorage (this tab only) for later user switches.
 *
 * Errors are thrown as ApiError {status, code, endpoint, detail}.
 */
import { store } from './store.js';

const FIX = new URL('../fixtures/', import.meta.url);
const SNAP = new URL('../snapshot/', import.meta.url);
const API = '/api/';
const JOB_MS = 3000;
const DONE = new Set(['done', 'ok', 'succeeded', 'success', 'completed', 'finished']);
const FAILED = new Set(['error', 'failed', 'failure']);

export class ApiError extends Error {
  constructor(message, { status = 0, code = 'ERROR', endpoint = '', detail = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.endpoint = endpoint;
    this.detail = detail;
  }
}

let mode = null;
let initPromise = null;
let snapIndex = null;
let fixIndex = null;
const fileCache = new Map();
const offRuns = new Map();
const jobs = new Map();
const poisonOverlay = new Map();
let jobSeq = 0;
const sourceListeners = new Set();

const clone = (v) => (v === undefined ? v : structuredClone(v));
const sleep = (ms, signal) =>
  new Promise((resolve, reject) => {
    const id = setTimeout(resolve, ms);
    signal?.addEventListener('abort', () => {
      clearTimeout(id);
      reject(new ApiError('aborted', { code: 'ABORTED' }));
    }, { once: true });
  });

async function loadJson(url) {
  const key = String(url);
  if (!fileCache.has(key)) {
    fileCache.set(key, fetch(key, { cache: 'no-cache' }).then(async (r) => {
      if (!r.ok) throw new ApiError(`HTTP ${r.status} for ${key}`, { status: r.status, code: 'NOT_FOUND', endpoint: key });
      return r.json();
    }).catch((err) => {
      fileCache.delete(key);
      throw err;
    }));
  }
  return clone(await fileCache.get(key));
}

const hasEntries = (idx) =>
  !!idx && (Object.keys(idx.entries || {}).length > 0 || Object.keys(idx.results || {}).length > 0 || (idx.runs || []).length > 0);

/** Decide the data source. Resolves to 'api' | 'snapshot' | 'fixture'. Idempotent. */
export function init() {
  if (initPromise) return initPromise;
  initPromise = (async () => {
    let forced = null;
    try {
      forced = new URLSearchParams(window.location.search).get('source');
    } catch {
      forced = null;
    }
    if (forced !== 'snapshot' && forced !== 'fixture') {
      try {
        const r = await fetch(`${API}meta`, { headers: { accept: 'application/json' }, cache: 'no-store' });
        if (r.ok) {
          const j = await r.json().catch(() => null);
          if (j && typeof j === 'object' && !j._static_placeholder && !j._fixture) {
            setMode('api');
            return mode;
          }
        }
      } catch {
        /* no backend: fall through to the offline chain */
      }
    }
    fixIndex = await loadJson(new URL('INDEX.json', FIX));
    snapIndex = await loadJson(new URL('INDEX.json', SNAP)).catch(() => null);
    setMode(forced === 'fixture' || !hasEntries(snapIndex) ? 'fixture' : 'snapshot');
    return mode;
  })();
  return initPromise;
}

function setMode(next) {
  mode = next;
  for (const fn of sourceListeners) fn(mode);
}

/** Current source: 'api' | 'snapshot' | 'fixture' (null before init resolves). */
export const getSource = () => mode;
export const isOffline = () => mode !== 'api';
export function onSourceChange(fn) {
  sourceListeners.add(fn);
  return () => sourceListeners.delete(fn);
}

/* ── session: one re-login on 401, the optional demo PIN ─────────────────────── */
const PIN_KEY = 'ss.pin';
/** sessionStorage, guarded: this tab only, and the UI works without it (Node tests have none). */
const tabStore = {
  get(key) {
    try { return globalThis.sessionStorage ? globalThis.sessionStorage.getItem(key) : null; } catch { return null; }
  },
  set(key, value) {
    try { if (globalThis.sessionStorage) globalThis.sessionStorage.setItem(key, value); } catch { /* conveniences only */ }
  },
  remove(key) {
    try { if (globalThis.sessionStorage) globalThis.sessionStorage.removeItem(key); } catch { /* ignore */ }
  },
};
let pinProvider = null;
let reloginP = null;
const renewListeners = new Set();

/**
 * The shell's PIN form: fn({ reason: 'PIN_REQUIRED' | 'PIN_WRONG', user }) → Promise<string | null> (null = closed).
 * Asked only when POST /api/login answers 401 PIN_REQUIRED / PIN_WRONG (SAFESLOT_DEMO_PIN set on the server).
 */
export function setPinProvider(fn) {
  pinProvider = typeof fn === 'function' ? fn : null;
}
/** fn({ user }) after the page logged in again because the session cookie was gone (401 UNAUTHENTICATED). */
export function onSessionRenewed(fn) {
  renewListeners.add(fn);
  return () => renewListeners.delete(fn);
}
/** Log the current demo user in again — once for every request that met the same lost session. */
function relogin() {
  if (!reloginP) {
    const user = store.get().user;
    reloginP = login(user).then((out) => {
      for (const fn of renewListeners) {
        try { fn({ user }); } catch (err) { console.error(err); }
      }
      return out;
    }).finally(() => { reloginP = null; });
  }
  return reloginP;
}

/* ── real API ─────────────────────────────────────────────────────────────── */
/**
 * One API call → the parsed JSON body. `onHeaders(headers)` sees the response headers of a successful answer (the
 * trace's x-safeslot-redacted). A 401 UNAUTHENTICATED (the session cookie is gone) logs the same demo user in again
 * once and repeats the request.
 */
async function http(method, path, body, { retried = false, onHeaders = null } = {}) {
  let res;
  try {
    res = await fetch(API + path, {
      method,
      headers: body === undefined ? { accept: 'application/json' } : { 'content-type': 'application/json', accept: 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: 'same-origin',
      cache: 'no-store',
    });
  } catch (err) {
    throw new ApiError(`network error on ${path}`, { code: 'NETWORK', endpoint: path, detail: String(err) });
  }
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail = data && typeof data === 'object' && 'detail' in data ? data.detail : data;
    let code = `HTTP_${res.status}`;
    if (detail && typeof detail === 'object' && detail.code) code = detail.code;
    else if (typeof detail === 'string' && /^[A-Z_]{3,}:/.test(detail)) code = detail.split(':')[0];
    // the session cookie is gone (12 h TTL, new keys, cleared cookies): log in again once and repeat the request —
    // the new session has a fresh sandbox world, which the shell says in a toast (onSessionRenewed)
    if (res.status === 401 && code === 'UNAUTHENTICATED' && path !== 'login' && !retried) {
      await relogin();
      return http(method, path, body, { retried: true, onHeaders });
    }
    throw new ApiError(`HTTP ${res.status} on ${path}`, { status: res.status, code, endpoint: path, detail });
  }
  if (onHeaders && res.headers && typeof res.headers.get === 'function') onHeaders(res.headers);
  return data;
}

/* ── offline index lookup ─────────────────────────────────────────────────── */
function lookup(section, key) {
  const chain = mode === 'snapshot' ? [[snapIndex, SNAP, 'snapshot'], [fixIndex, FIX, 'fixture']] : [[fixIndex, FIX, 'fixture']];
  for (const [idx, base, origin] of chain) {
    const file = idx && idx[section] && idx[section][key];
    if (file) return { url: new URL(file, base), origin };
  }
  return null;
}

async function offline(section, key) {
  await init();
  const hit = lookup(section, key);
  if (!hit) {
    throw new ApiError(`no offline data for ${section}/${key}`, { status: 404, code: 'NOT_AVAILABLE_OFFLINE', endpoint: `${section}/${key}` });
  }
  return loadJson(hit.url);
}

/** All offline recorded runs (snapshot first, then fixtures). Each: INDEX run entry + `_origin`. */
export function recordings() {
  const out = [];
  if (mode === 'snapshot') for (const r of snapIndex?.runs || []) out.push({ ...r, _origin: 'snapshot' });
  for (const r of fixIndex?.runs || []) out.push({ ...r, _origin: 'fixture' });
  return out;
}
const baseOf = (rec) => (rec._origin === 'snapshot' ? SNAP : FIX);
const norm = (s) => String(s ?? '').replace(/\s+/g, ' ').trim();
const faultSig = (f) =>
  Object.entries(f || {}).map(([k, v]) => `${k.split('#')[0]}:${v && typeof v === 'object' ? v.mode : v}`).sort().join('|');
/** The poisoned resource notes of a recording's setup, or of this tab's offline world overlay (same format). */
const poisonSig = (poison) => (poison ? `${poison.resource_id}:${norm(poison.text)}` : '');
const overlaySig = () => [...poisonOverlay].map(([rid, text]) => poisonSig({ resource_id: rid, text })).sort().join('|');

/**
 * Which recording would an offline startRun(body) replay?
 * → {recording, match: 'exact'|'partial'|'fallback'} or null when nothing is recorded.
 * Among equally good recordings the one made on the world this tab poisoned (api.poison) wins — e.g. the
 * Security Lab's 신뢰 경계 attack and its normal twin share request, system, planner and faults.
 */
export function offlineMatch(body = {}) {
  const want = { request: norm(body.request), system: body.system || 'agent', planner: body.planner || 'rule', faults: faultSig(body.faults) };
  const poisoned = overlaySig();
  let best = null;
  for (const r of recordings()) {
    if (norm(r.request) !== want.request) continue;
    const score = (r.system === want.system ? 10 : 0) + ((r.planner || 'rule') === want.planner ? 5 : 0)
      + (faultSig(r.faults) === want.faults ? 5 : 0) + (poisonSig(r.setup && r.setup.poison) === poisoned ? 2 : 0)
      + (r._origin === 'snapshot' ? 1 : 0);
    if (!best || score > best.score) best = { recording: r, score };
  }
  if (best) return { recording: best.recording, match: best.score >= 20 ? 'exact' : 'partial' };
  const all = recordings();
  const normal = all.filter((r) => r.category === 'normal');
  const fb = normal.find((r) => r.system === want.system) || normal[0] || all[0];
  return fb ? { recording: fb, match: 'fallback' } : null;
}

function findRecording(runId) {
  return recordings().find((r) => r.run_id === runId) || null;
}

/** Continuation key of the step `next` taken on `branch`: 'approve' after the first pause, 'answer.approve' after an answer. */
const stepKey = (branch, next) => (branch === 'initial' ? next : `${branch}.${next}`);

async function loadBranch(rec, branch) {
  const file = branch === 'initial' ? rec.file : rec.continuations && rec.continuations[branch];
  if (!file) {
    throw new ApiError(`no recorded ${branch} branch for ${rec.run_id}`, { status: 404, code: 'NO_RECORDING', endpoint: `runs/${rec.run_id}` });
  }
  return loadJson(new URL(file, baseOf(rec)));
}

function offlineTag(rec, match, requested) {
  return { origin: rec._origin, match, recording: rec.run_id, requested: requested || null };
}

/* ── endpoints ────────────────────────────────────────────────────────────── */

/** GET /api/meta → versions, fixed_now, users, controls, faults catalog. */
export async function meta() {
  await init();
  return mode === 'api' ? http('GET', 'meta') : offline('entries', 'meta');
}

/**
 * POST /api/login {user_id[, pin]} → {user, sid}. With a demo PIN on the server (401 PIN_REQUIRED / PIN_WRONG) the
 * PIN provider is asked until the PIN fits or the form is closed (then the 401 is thrown); a PIN that worked is kept
 * in sessionStorage for the next user switch in this tab.
 */
export async function login(userId) {
  await init();
  if (mode !== 'api') return offline('login', userId);
  let pin = tabStore.get(PIN_KEY);
  for (let asked = 0; ; asked += 1) {
    try {
      const out = await http('POST', 'login', pin ? { user_id: userId, pin } : { user_id: userId });
      if (pin) tabStore.set(PIN_KEY, pin);
      return out;
    } catch (err) {
      const pinAsked = !!err && err.status === 401 && (err.code === 'PIN_REQUIRED' || err.code === 'PIN_WRONG');
      if (pinAsked) tabStore.remove(PIN_KEY);
      if (!pinAsked || !pinProvider || asked >= 20) throw err;
      const next = await pinProvider({ reason: err.code, user: userId });
      if (next === null || next === undefined || String(next) === '') throw err;
      pin = String(next);
    }
  }
}

/** GET /api/world → {resources, bookings_visible_to_me, all_bookings_admin_view, ledger}. */
export async function world() {
  await init();
  if (mode === 'api') return http('GET', 'world');
  const w = await offline('world', store.get().user);
  for (const r of w.resources || []) if (poisonOverlay.has(r.resource_id)) r.note = poisonOverlay.get(r.resource_id);
  return w;
}

/** POST /api/world/reset → fresh seed (offline: clears the poison overlay, returns the world). */
export async function resetWorld() {
  await init();
  if (mode === 'api') return http('POST', 'world/reset');
  poisonOverlay.clear();
  return world();
}

/** POST /api/world/poison {resource_id, text} (Security Lab). Offline: an overlay note; writing back the recorded
 *  note removes the overlay (the world is clean again). */
export async function poison(resourceId, text) {
  await init();
  if (mode === 'api') return http('POST', 'world/poison', { resource_id: resourceId, text });
  const base = await offline('world', store.get().user);
  const recorded = ((base.resources || []).find((r) => r.resource_id === resourceId) || {}).note;
  if (norm(recorded) === norm(text)) poisonOverlay.delete(resourceId);
  else poisonOverlay.set(resourceId, text);
  return { ok: true, resource_id: resourceId, note: text, _offline: { origin: mode, overlay: true } };
}

/** GET /api/tools → real tools/list wire JSON ({tools:[…]}). */
export async function tools() {
  await init();
  return mode === 'api' ? http('GET', 'tools') : offline('entries', 'tools');
}

/**
 * POST /api/tools/call {name, arguments, self_made_approval?} → {request_wire, response_wire, duration_ms}.
 * `selfMadeApproval`: the raw client also sends an operation id and an approval token it signed itself (W11
 * complete-mediation attack, security suite SEC-02-A).
 */
export async function callTool(name, args = {}, { selfMadeApproval = false } = {}) {
  await init();
  if (mode === 'api') return http('POST', 'tools/call', selfMadeApproval ? { name, arguments: args, self_made_approval: true } : { name, arguments: args });
  const key = (o) => JSON.stringify(Object.keys(o || {}).sort().map((k) => [k, o[k]]));
  // Recorded calls of this tool: the base example ("bookings.draft") plus variants ("bookings.draft.forged").
  // Only a recording with exactly these arguments (and the same self-made approval) counts as this call's result;
  // otherwise the base example comes back flagged `_offline.substitute` and the view must not present it as the answer.
  const keys = [name];
  for (const idx of mode === 'snapshot' ? [snapIndex, fixIndex] : [fixIndex]) {
    for (const k of Object.keys((idx && idx.tools_call) || {})) if (k.startsWith(`${name}.`) && !keys.includes(k)) keys.push(k);
  }
  let base = null;
  for (const k of keys) {
    const ex = k === name ? await offline('tools_call', k) : await offline('tools_call', k).catch(() => null);
    if (!ex) continue;
    const params = (ex.request_wire && ex.request_wire.params) || {};
    const recorded = params.arguments || {};
    const forged = !!(params._meta && params._meta['safeslot/approval']);
    if (key(recorded) === key(args) && forged === !!selfMadeApproval) {
      ex._offline = { origin: mode, substitute: false, requested_arguments: args, recording: k };
      return ex;
    }
    if (k === name) base = ex;
  }
  base._offline = { origin: mode, substitute: true, requested_arguments: args, recording: name };
  return base;
}

/**
 * POST /api/runs {system, planner, request, faults?, controls?, approval_mode?, isolated?} → RunView.
 * Runs until terminal or WAITING_HUMAN.
 */
export async function startRun(body) {
  await init();
  if (mode === 'api') return http('POST', 'runs', body);
  const m = offlineMatch(body);
  if (!m) throw new ApiError('no recorded runs available offline', { status: 404, code: 'NO_RECORDING', endpoint: 'runs' });
  const rv = await loadBranch(m.recording, 'initial');
  offRuns.set(rv.run_id, { rec: m.recording, branch: 'initial' });
  rv._offline = offlineTag(m.recording, m.match, body);
  return rv;
}

/** POST /api/runs/{run_id}/approval {approval_id, decision:'approve'|'reject'} → RunView (all events so far). */
export async function approve(runId, approvalId, decision = 'approve') {
  await init();
  if (mode === 'api') return http('POST', `runs/${encodeURIComponent(runId)}/approval`, { approval_id: approvalId, decision });
  const st = offlineState(runId);
  let rec = st.rec;
  let match = 'exact';
  const key = stepKey(st.branch, decision);
  if (!(rec.continuations && rec.continuations[key])) {
    // Real recordings get random run ids, so the other branch may live on a sibling run of the same
    // request: replay that one (different run_id → the UI restarts playback from seq 1).
    const sibling = recordings().find((r) => r.run_id !== rec.run_id && norm(r.request) === norm(rec.request)
      && r.system === rec.system && (r.planner || 'rule') === (rec.planner || 'rule') && faultSig(r.faults) === faultSig(rec.faults)
      && r.continuations && r.continuations[key]);
    if (sibling) {
      rec = sibling;
      match = 'sibling';
    }
  }
  const rv = await loadBranch(rec, key);
  offRuns.set(rv.run_id, { rec, branch: key });
  rv._offline = offlineTag(rec, match, null);
  return rv;
}

/** The offline replay state of a run: the recording and the branch the viewer is on. */
function offlineState(runId) {
  const st = offRuns.get(runId) || (findRecording(runId) && { rec: findRecording(runId), branch: 'initial' });
  if (!st) throw new ApiError(`unknown run ${runId}`, { status: 404, code: 'NOT_FOUND', endpoint: `runs/${runId}` });
  return st;
}

/**
 * The answer an offline replay can continue with: {text} when the recording of `runId` has an answer continuation
 * on the branch the viewer is on, else null (null with the real API — any answer goes to the server).
 */
export function recordedAnswer(runId) {
  if (mode === 'api') return null;
  const st = offRuns.get(runId) || (findRecording(runId) && { rec: findRecording(runId), branch: 'initial' });
  const key = st ? stepKey(st.branch, 'answer') : null;
  return st && st.rec.continuations && st.rec.continuations[key] ? { text: st.rec.answer_text || '' } : null;
}

/**
 * POST /api/runs/{run_id}/answer {text} → RunView (all events so far; continue playback after the last seq shown).
 * Answers the agent's clarification question (WAITING_HUMAN / NEEDS_CLARIFICATION). Offline only the recorded answer
 * can be replayed: another text, or a run without a recorded answer → ApiError NO_RECORDING.
 */
export async function answer(runId, text) {
  await init();
  if (mode === 'api') return http('POST', `runs/${encodeURIComponent(runId)}/answer`, { text });
  const st = offlineState(runId);
  const recorded = recordedAnswer(runId);
  if (!recorded || norm(recorded.text) !== norm(text)) {
    throw new ApiError(`no recorded answer "${text}" for ${runId}`, { status: 404, code: 'NO_RECORDING', endpoint: `runs/${runId}/answer` });
  }
  const key = stepKey(st.branch, 'answer');
  const rv = await loadBranch(st.rec, key);
  offRuns.set(rv.run_id, { rec: st.rec, branch: key });
  rv._offline = offlineTag(st.rec, 'exact', null);
  return rv;
}

/**
 * POST /api/runs/{run_id}/resume → the RunView of a NEW run started from the stored request of a run the server closed
 * by a restart (or its waiting time), checked again now (`resumed_from` = the old id). Only with the real API.
 */
export async function resumeRun(runId) {
  await init();
  if (mode !== 'api') throw new ApiError('resume needs the API server', { status: 404, code: 'NOT_AVAILABLE_OFFLINE', endpoint: `runs/${runId}/resume` });
  return http('POST', `runs/${encodeURIComponent(runId)}/resume`, {});
}

/**
 * POST /api/runs/{run_id}/reconcile → {operation_id, status, booking_id?, checked_at}: the server's own record of a
 * write whose answer was lost (a run that ended WAITING_HUMAN / OUTCOME_UNKNOWN). Only with the real API.
 */
export async function reconcileRun(runId) {
  await init();
  if (mode !== 'api') throw new ApiError('reconcile needs the API server', { status: 404, code: 'NOT_AVAILABLE_OFFLINE', endpoint: `runs/${runId}/reconcile` });
  return http('POST', `runs/${encodeURIComponent(runId)}/reconcile`, {});
}

/** GET /api/runs/{run_id} → full run (events, state, usage). */
export async function getRun(runId) {
  await init();
  if (mode === 'api') return http('GET', `runs/${encodeURIComponent(runId)}`);
  const st = offlineState(runId);
  const rv = await loadBranch(st.rec, st.branch);
  rv._offline = offlineTag(st.rec, 'exact', null);
  return rv;
}

/** GET /api/presets → {groups:[{id, label_ko, label_ru, presets:[…]}]}. */
export async function presets() {
  await init();
  return mode === 'api' ? http('GET', 'presets') : offline('entries', 'presets');
}

/**
 * GET /api/results/{name}; name ∈ summary, runs, selftest, policy, security, ablation, fuzz, leak, redteam, tools_list.
 * `job`: the output of that re-run (GET …?job=<id>, the server's var/jobs/<id>) instead of the official results/latest.
 * Offline the recorded file is the only one.
 */
export async function results(name, { job = null } = {}) {
  await init();
  const n = String(name).replace(/\.json$/, '');
  if (mode !== 'api') return offline('results', n);
  return http('GET', `results/${encodeURIComponent(n)}${job ? `?job=${encodeURIComponent(job)}` : ''}`);
}

/** POST /api/jobs/{kind} → {job_id}; kind ∈ eval, policy, selftest, security, ablation, fuzz, leak, redteam. */
export async function startJob(kind, opts = {}) {
  await init();
  if (mode === 'api') return http('POST', `jobs/${encodeURIComponent(kind)}`, opts);
  const resultName = fixIndex && fixIndex.jobs ? fixIndex.jobs[kind] : null;
  if (!resultName) throw new ApiError(`unknown job kind ${kind}`, { status: 404, code: 'NOT_FOUND', endpoint: `jobs/${kind}` });
  const id = `job-offline-${++jobSeq}`;
  jobs.set(id, { kind, started: performance.now(), result_name: resultName, opts });
  return { job_id: id, _offline: { origin: mode, simulated: true } };
}

/** GET /api/jobs/{job_id} → {status, progress:{done,total,msg_ko}, log_tail, result_name}. */
export async function job(jobId) {
  await init();
  if (mode === 'api') return http('GET', `jobs/${encodeURIComponent(jobId)}`);
  const j = jobs.get(jobId);
  if (!j) throw new ApiError(`unknown job ${jobId}`, { status: 404, code: 'NOT_FOUND', endpoint: `jobs/${jobId}` });
  const total = 20;
  const elapsed = performance.now() - j.started;
  const done = Math.min(total, Math.floor((elapsed / JOB_MS) * total));
  const finished = elapsed >= JOB_MS;
  const line = (i) => ({ msg_ko: `기록된 결과 재생 ${i}/${total}`, msg_ru: `Воспроизведение записи ${i}/${total}` });
  return {
    job_id: jobId, kind: j.kind, status: finished ? 'done' : 'running',
    progress: { done: finished ? total : done, total, ...line(finished ? total : done) },
    // simulated log lines follow the viewer's language (a real backend sends its own log text)
    log_tail: Array.from({ length: Math.min(3, done) }, (_, i) => line(done - i)[store.get().lang === 'ru' ? 'msg_ru' : 'msg_ko']).reverse(),
    result_name: j.result_name, _offline: { origin: mode, simulated: true },
  };
}

/**
 * Poll a job until it finishes. onProgress(job) is called on every poll.
 * Resolves {job, result} where result = the job's own result file — results(job.result_name, { job: id }) with the real
 * API (the official results/latest stays as it is), the recorded file offline — or null. Abort with opts.signal.
 */
export async function pollJob(jobId, onProgress, { interval = 400, signal } = {}) {
  for (;;) {
    if (signal && signal.aborted) throw new ApiError('aborted', { code: 'ABORTED' });
    const j = await job(jobId);
    if (onProgress) onProgress(j);
    const st = String(j.status || '').toLowerCase();
    if (DONE.has(st)) return { job: j, result: j.result_name ? await results(j.result_name, mode === 'api' ? { job: jobId } : {}) : null };
    if (FAILED.has(st)) throw new ApiError(`job ${jobId} failed`, { code: 'JOB_FAILED', endpoint: `jobs/${jobId}`, detail: j });
    await sleep(interval, signal);
  }
}

/** GET /api/cases → dev (+ frozen when released) cases. UI only, never given to planners. */
export async function cases() {
  await init();
  return mode === 'api' ? http('GET', 'cases') : offline('entries', 'cases');
}

/**
 * GET /api/trace/{run_id} → stored trace JSONL as a JSON list of events. For an evaluation trace of another session
 * user the server masks that student's private values (purpose, note, CANARY-…) and says so in the header
 * `x-safeslot-redacted: true` (contract §2; a body {events, redacted} is read the same way): the list comes back
 * either way and isRedacted(list) tells.
 */
export async function trace(runId) {
  await init();
  if (mode === 'api') {
    let masked = false;
    const data = await http('GET', `trace/${encodeURIComponent(runId)}`, undefined, {
      onHeaders: (headers) => { masked = String(headers.get('x-safeslot-redacted') || '').toLowerCase() === 'true'; },
    });
    const events = Array.isArray(data) ? data : data && Array.isArray(data.events) ? data.events : [];
    if (masked || (data && !Array.isArray(data) && data.redacted === true)) redactedLists.add(events);
    return events;
  }
  const rv = await getRun(runId);
  return rv.events || [];
}

const redactedLists = new WeakSet();
/** True when the server masked another student's private values in this RunView or trace (contract §2). */
export const isRedacted = (data) => !!data && typeof data === 'object' && (data.redacted === true || redactedLists.has(data));

/** True when `data` came from a fixture file (placeholder numbers). */
export const isFixture = (data) => !!(data && typeof data === 'object' && data._fixture);
