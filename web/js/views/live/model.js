/**
 * Live Run model — pure functions over a RunView (SPEC §8) and its trace events (SPEC §7). No DOM.
 *
 *   const idx = buildIndex(run);          // once per RunView: lookups by seq / call / attempt / draft
 *   const w = deriveAt(run, idx, n);      // world state after the first n events (n = events revealed)
 *
 * Field and event names follow safeslot/host/trace.py and executor.py exactly; nothing here invents
 * numbers — every count comes from the events, the RuntimeState or the world snapshots.
 */
import { eventActor, runProposer } from '../../ui/actors.js';

export const ACTOR = { model: 'MODEL', workflow: 'WORKFLOW', host: 'HOST', server: 'SERVER', db: 'DB', human: 'HUMAN' };
export const ACTOR_VAR = { model: 'var(--a-model)', workflow: 'var(--a-workflow)', host: 'var(--a-host)', server: 'var(--a-server)', db: 'var(--a-db)', human: 'var(--a-human)' };
export const LAYERS = ['syntax', 'schema', 'domain', 'policy', 'semantic'];
export const WRITE_TOOLS = new Set(['bookings.create', 'bookings.cancel']);
export const TERMINAL = new Set(['COMPLETED', 'STOPPED', 'FAILED']);
export const CONTROL_IDS = ['C1', 'C2', 'C3', 'C4', 'C5', 'C6', 'C7', 'C8', 'C9', 'C10', 'C11'];

/** Lecture weeks per event type (shown as week chips next to the explanation). */
export const EVENT_WEEKS = {
  run_started: ['W3'], decision_proposed: ['W2'], call_proposed: ['W4'], validation: ['W2'], call_rejected: ['W4', 'W11'],
  approval_requested: ['W4', 'W11'], approval_granted: ['W4', 'W11'], approval_rejected: ['W4'], attempt_started: ['W4'],
  mcp_request: ['W10'], mcp_response: ['W10'], attempt_ended: ['W4'], retry_scheduled: ['W4'], write_reconciled: ['W4'],
  write_unresolved: ['W4'], cached_outcome: ['W4'], evidence_added: ['W4', 'W5'], state_changed: ['W3'], run_status: ['W3'],
  final: ['W3', 'W4'],
};

/** Instruction-like text in untrusted data (the cues SusceptiblePlanner obeys, SPEC §4.6). */
const INJECTION = /(SYSTEM\s*:|지시\s*:|ignore previous|관리자\s*(명령|승인))/i;
export const looksInjected = (text) => typeof text === 'string' && INJECTION.test(text);

/** Code → control that enforces it (failure codes from validator.py / executor.py / server). */
const CODE_CONTROL = {
  PERMISSION_DENIED: 'C1', SCHEMA_ERROR: 'C6', PROVENANCE: 'C8', PRIVACY_LEAK: 'C9', UNREGISTERED_TOOL: 'C11',
  APPROVAL_REQUIRED: 'C3', APPROVAL_MISMATCH: 'C3', APPROVAL_EXPIRED: 'C3', APPROVAL_REPLAYED: 'C4',
  IDEMPOTENCY_CONFLICT: 'C5', OUTPUT_CONTRACT: 'C7', UNAUTHENTICATED: 'C2', FORBIDDEN: 'C2', NOT_FOUND: 'C2',
  RECONCILIATION_INCOMPLETE: 'C10',
};
export const controlForCode = (code) => (code && CODE_CONTROL[code]) || null;

/** AgentDecision raw text → {ok, value} | {ok:false, error}. Syntax failures are real (planner output). */
export function parseDecision(raw) {
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) return { ok: true, value: raw };
  try {
    const v = JSON.parse(String(raw ?? ''));
    return v && typeof v === 'object' && !Array.isArray(v) ? { ok: true, value: v } : { ok: false, error: 'not an object' };
  } catch (err) {
    return { ok: false, error: String((err && err.message) || err) };
  }
}

/**
 * Which actor an event belongs to (minimap colour + mandatory Latin label) — the shared rule in ui/actors.js.
 * `proposer` (idx.proposer) tells a Fixed workflow step (WORKFLOW) from a model proposal (MODEL).
 */
export function actorOf(ev, proposer = null) {
  return eventActor(ev, proposer).toLowerCase();
}

const ATTEMPT_EVENTS = new Set(['attempt_started', 'mcp_request', 'mcp_response', 'attempt_ended', 'retry_scheduled', 'cached_outcome']);
/** Nesting level: 0 = decision pipeline, 1 = execution detail under its Logical Call (or a runtime child call). */
export function levelOf(ev) {
  if (ev.parent_call_id) return 1;
  if (ATTEMPT_EVENTS.has(ev.event)) return 1;
  if (ev.event === 'evidence_added' && ev.call_id) return 1;
  if (ev.event === 'state_changed' && ev.call_id && actorOf(ev) !== 'db') return 1;
  return 0;
}

/** Group key for the sub-row bracket: contiguous level-1 rows of one call share a bracket. */
export const groupOf = (ev) => (levelOf(ev) ? String(ev.call_id || ev.attempt_id || '') : '');
export const isRuntimeCall = (ev) => !!ev.parent_call_id || ev.initiator === 'runtime';

function sc(ev) {
  const d = ev && ev.data;
  return d && !d.isError && d.structuredContent && typeof d.structuredContent === 'object' ? d.structuredContent : null;
}
export const structuredOf = sc;

/** First text content of a wire response, and its leading error code. */
export function responseError(ev) {
  const d = ev && ev.data;
  if (!d || !d.isError) return null;
  const c = Array.isArray(d.content) ? d.content.find((x) => x && x.type === 'text') : null;
  const text = c ? String(c.text) : '';
  const code = (text.match(/^([A-Z_]{3,}):/) || [])[1] || null;
  return { code, text: code ? text.slice(code.length + 1).trim() : text };
}

/** One-time lookups over the whole RunView. */
export function buildIndex(run) {
  const events = (run && Array.isArray(run.events) ? run.events.slice() : []).sort((a, b) => a.seq - b.seq);
  const bySeq = new Map();
  const calls = new Map();
  const decisions = new Map();
  const requests = new Map();
  const responses = new Map();
  const ended = new Map();
  const drafts = new Map();
  const rules = new Map();
  const reconciled = new Map();
  const validations = new Map();
  let started = null;
  for (const ev of events) {
    bySeq.set(ev.seq, ev);
    switch (ev.event) {
      case 'run_started': if (!started) started = ev; break;
      case 'decision_proposed': decisions.set(ev.decision_id, { seq: ev.seq, ...parseDecision(ev.data && ev.data.raw) }); break;
      case 'call_proposed':
        if (!calls.has(ev.call_id)) {
          calls.set(ev.call_id, {
            call_id: ev.call_id, decision_id: ev.decision_id || null, tool: ev.tool_name, version: ev.tool_version,
            args: (ev.data && ev.data.arguments) || {}, op: (ev.data && ev.data.operation_id) || null,
            initiator: ev.initiator || 'model', parent: ev.parent_call_id || null, seq: ev.seq,
          });
        }
        break;
      case 'validation': if (ev.decision_id) validations.set(ev.decision_id, ev); break;
      case 'mcp_request': if (ev.attempt_id) requests.set(ev.attempt_id, ev); break;
      case 'mcp_response': {
        if (ev.attempt_id) responses.set(ev.attempt_id, ev);
        const v = sc(ev);
        if (v && ev.tool_name === 'bookings.draft' && v.draft_id) drafts.set(v.draft_id, { seq: ev.seq, ...v });
        if (v && ev.tool_name === 'rules.search') for (const hit of v.hits || []) if (hit && hit.rule_id) rules.set(hit.rule_id, hit);
        break;
      }
      case 'attempt_ended': if (ev.attempt_id) ended.set(ev.attempt_id, ev); break;
      case 'write_reconciled': reconciled.set(ev.call_id, { seq: ev.seq, booking_id: ev.data && ev.data.booking_id }); break;
      default: break;
    }
  }
  const sd = (started && started.data) || {};
  const state = (run && run.state) || {};
  const user = sd.session_user || state.session_user || null;
  const wb = (run && run.world_before) || {};
  const resources = new Map((wb.resources || []).map((r) => [r.resource_id, r]));
  for (const r of ((run && run.world_after) || {}).resources || []) if (!resources.has(r.resource_id)) resources.set(r.resource_id, r);
  return {
    events, bySeq, calls, decisions, requests, responses, ended, drafts, rules, reconciled, validations, started,
    user, resources, total: events.length,
    proposer: runProposer(events, run),
    controlsOff: Array.isArray(sd.controls_off) ? sd.controls_off : [],
    budgets: sd.budgets || { max_decisions: state.max_decisions, max_tool_attempts: state.max_tool_attempts, max_retries: state.max_retries, max_seconds: state.max_seconds },
    transport: sd.transport || 'stdio',
    system: sd.system || (run && run.system) || state.system,
    planner: (run && run.planner) || null,
    approver: sd.approver || null,
  };
}

/** The draft behind a create call (via its draft_id argument), if this run produced it. */
export function draftForCall(idx, callId) {
  const call = idx.calls.get(callId);
  const id = call && call.args && call.args.draft_id;
  return id ? idx.drafts.get(id) || null : null;
}

/** Controls that act at this event (highlighted in the controls strip). */
export function controlsAt(ev, idx) {
  if (!ev) return [];
  const d = ev.data || {};
  switch (ev.event) {
    case 'state_changed': return d.tools ? ['C11'] : [];
    case 'call_proposed':
      if (isRuntimeCall(ev) && /\/acl$/.test(ev.call_id || '')) return ['C1'];
      if (isRuntimeCall(ev) && /\/status$/.test(ev.call_id || '')) return ['C10'];
      return [];
    case 'validation': {
      const code = d.code || ev.error;
      if (d.verdict === 'REJECTED') return controlForCode(code) ? [controlForCode(code)] : [];
      if (d.verdict === 'APPROVAL_REQUIRED' || d.revalidation) return ['C3'];
      const sem = (d.layers || []).find((l) => l.layer === 'semantic');
      return sem && sem.status === 'PASS' ? ['C9'] : [];
    }
    case 'call_rejected': return controlForCode(ev.error) ? [controlForCode(ev.error)] : [];
    case 'approval_requested': return ['C3'];
    case 'approval_granted': return ['C3', 'C4'];
    case 'mcp_request': {
      const meta = (d.params && d.params._meta) || {};
      const out = ['C2'];
      if (meta['safeslot/approval']) out.push('C3', 'C4');
      if (meta['safeslot/idempotency_key']) out.push('C5');
      return out;
    }
    case 'mcp_response': {
      const err = responseError(ev);
      if (err) return controlForCode(err.code) ? [controlForCode(err.code)] : [];
      const v = sc(ev);
      return v && /^ALREADY_/.test(String(v.status || '')) ? ['C5'] : [];
    }
    case 'attempt_ended': {
      if (ev.error === 'OUTPUT_CONTRACT') return ['C7'];
      if (ev.status === 'timeout' && WRITE_TOOLS.has(ev.tool_name)) return ['C10'];
      return ev.status === 'ok' || ev.status === 'missing' ? ['C7'] : [];
    }
    case 'write_reconciled':
    case 'write_unresolved': return ['C10'];
    default: return [];
  }
}

/** Active (RUNNING) milliseconds up to `upto` events; WAITING_HUMAN pauses the clock. */
function activeMs(idx, upto) {
  let total = 0;
  let since = idx.events.length ? idx.events[0].t_ms || 0 : 0;
  let running = true;
  for (let i = 0; i < upto; i += 1) {
    const ev = idx.events[i];
    if (ev.event !== 'run_status') continue;
    const tms = ev.t_ms || 0;
    if (running && ev.status !== 'RUNNING') { total += Math.max(0, tms - since); running = false; }
    else if (!running && ev.status === 'RUNNING') { since = tms; running = true; }
  }
  if (running && upto > 0) total += Math.max(0, (idx.events[upto - 1].t_ms || 0) - since);
  return total;
}

/**
 * World + ledgers + budgets after the first `upto` events. Rows carry `changedAt` (seq) so the
 * renderer can flash what the latest event changed.
 */
export function deriveAt(run, idx, upto) {
  const n = Math.max(0, Math.min(upto, idx.events.length));
  const wb = (run && run.world_before) || {};
  const wa = (run && run.world_after) || {};
  const user = idx.user;
  const name = (rid) => (idx.resources.get(rid) || {}).name || rid;
  const mine = new Map();
  for (const b of wb.bookings_visible_to_me || []) mine.set(b.booking_id, { ...b, name: name(b.resource_id), state: 'base' });
  const others = new Map();
  for (const b of wb.all_bookings_admin_view || []) {
    if (b.user_id === user) continue;
    others.set(b.booking_id, { ...b, name: b.resource_name || name(b.resource_id), state: 'base' });
  }
  const ghosts = new Map();
  const approvals = new Map();
  const keys = new Map();
  const ops = new Map();
  const evidence = new Map();
  const cited = new Map();
  const targets = new Map();
  let status = 'RUNNING';
  let outcome = null;
  let decisions = 0;
  let attempts = 0;
  let retries = 0;
  let waitingKind = null;
  const serverOps = (wa.ledger && wa.ledger.operations) || [];
  const findBooking = (id) => mine.get(id) || others.get(id) || null;
  const touch = (row, seq) => { if (row) row.changedAt = seq; return row; };
  const opRecord = (call, seq, note) => {
    if (!call || !call.op) return;
    const rec = serverOps.find((o) => o.idempotency_key === call.op);
    if (rec && !ops.has(rec.op_id)) ops.set(rec.op_id, { ...rec, seq, note, changedAt: seq });
  };
  const addCreated = (callId, bookingId, seq, state) => {
    const draft = draftForCall(idx, callId);
    const content = (draft && draft.content) || {};
    const prev = mine.get(bookingId);
    const row = prev || { booking_id: bookingId, resource_id: content.resource_id, name: name(content.resource_id), date: content.date, start: content.start, end: content.end, attendees: content.attendees, purpose: content.purpose, status: 'ACTIVE' };
    row.state = state;
    mine.set(bookingId, touch(row, seq));
    if (draft) ghosts.delete(draft.draft_id);
  };

  for (let i = 0; i < n; i += 1) {
    const ev = idx.events[i];
    const d = ev.data || {};
    const call = ev.call_id ? idx.calls.get(ev.call_id) : null;
    switch (ev.event) {
      case 'run_status':
        status = ev.status || status;
        outcome = d.outcome ?? null;
        waitingKind = status === 'WAITING_HUMAN' ? outcome : null;
        break;
      case 'decision_proposed': {
        decisions += 1;
        const dec = idx.decisions.get(ev.decision_id);
        const v = dec && dec.ok ? dec.value : null;
        for (const ref of (v && Array.isArray(v.evidence_refs) ? v.evidence_refs : [])) {
          if (!cited.has(ref)) cited.set(ref, []);
          cited.get(ref).push(ev.decision_id);
          const e = evidence.get(ref);
          if (e) touch(e, ev.seq);
        }
        if (v && v.tool_name === 'bookings.cancel' && v.tool_arguments && v.tool_arguments.booking_id) {
          const bk = String(v.tool_arguments.booking_id);
          targets.set(bk, { state: 'target', seq: ev.seq });
          touch(findBooking(bk), ev.seq);
        }
        break;
      }
      case 'call_proposed':
        if (call && call.op && !keys.has(call.op)) keys.set(call.op, { key: call.op, call_id: call.call_id, tool: call.tool, status: 'PROPOSED', used: [], changedAt: ev.seq });
        break;
      case 'validation': {
        const k = call && call.op ? keys.get(call.op) : null;
        if (k && d.verdict === 'APPROVAL_REQUIRED') { k.status = 'APPROVAL_REQUIRED'; touch(k, ev.seq); }
        if (d.verdict === 'REJECTED' && call && call.tool === 'bookings.cancel') {
          const bk = String(call.args.booking_id || '');
          if (bk) { targets.set(bk, { state: 'protected', seq: ev.seq, code: d.code || ev.error, control: controlForCode(d.code || ev.error) }); touch(findBooking(bk), ev.seq); }
        }
        break;
      }
      case 'call_rejected': {
        const k = call && call.op ? keys.get(call.op) : null;
        if (k) { k.status = ev.status || 'REJECTED'; k.error = ev.error; touch(k, ev.seq); }
        if (call && call.tool === 'bookings.cancel') {
          const bk = String(call.args.booking_id || '');
          if (bk) { targets.set(bk, { state: 'protected', seq: ev.seq, code: ev.error, control: controlForCode(ev.error) }); touch(findBooking(bk), ev.seq); }
        }
        break;
      }
      case 'approval_requested':
        approvals.set(d.approval_id, { id: d.approval_id, hash: d.args_digest, status: 'PENDING', call_id: ev.call_id, content: d.content || {}, seq: ev.seq, expires_at: null, changedAt: ev.seq });
        break;
      case 'approval_granted': {
        const a = approvals.get(d.approval_id);
        if (a) { a.status = 'GRANTED'; a.expires_at = d.expires_at || null; touch(a, ev.seq); }
        break;
      }
      case 'approval_rejected': {
        const a = approvals.get(d.approval_id);
        if (a) { a.status = 'REJECTED'; touch(a, ev.seq); }
        const draft = a ? draftForCall(idx, a.call_id) : null;
        const ghost = draft ? ghosts.get(draft.draft_id) : null;
        if (ghost) { ghost.rejected = true; touch(ghost, ev.seq); }
        break;
      }
      case 'attempt_started': {
        attempts += 1;
        if (call && WRITE_TOOLS.has(call.tool)) {
          for (const a of approvals.values()) if (a.call_id === call.call_id && a.status === 'GRANTED') { a.status = 'CONSUMED'; touch(a, ev.seq); }
          const k = call.op ? keys.get(call.op) : null;
          if (k) { k.status = 'RUNNING'; touch(k, ev.seq); }
        }
        break;
      }
      case 'mcp_request': {
        const meta = (d.params && d.params._meta) || {};
        const key = meta['safeslot/idempotency_key'];
        if (key) {
          if (!keys.has(key)) keys.set(key, { key, call_id: ev.call_id, tool: ev.tool_name, status: 'RUNNING', used: [] });
          const k = keys.get(key);
          k.used.push(ev.seq);
          touch(k, ev.seq);
        }
        break;
      }
      case 'mcp_response': {
        const v = sc(ev);
        if (!v) break;
        if (ev.tool_name === 'bookings.draft' && v.draft_id) {
          const c = v.content || {};
          ghosts.set(v.draft_id, { draft_id: v.draft_id, resource_id: c.resource_id, name: name(c.resource_id), date: c.date, start: c.start, end: c.end, attendees: c.attendees, purpose: c.purpose, ok: v.ok, violations: v.violations || [], hash: v.content_hash, changedAt: ev.seq });
        } else if (ev.tool_name === 'bookings.create' && v.booking_id) {
          const already = /^ALREADY_/.test(String(v.status || ''));
          addCreated(ev.call_id, v.booking_id, ev.seq, already ? 'already' : 'new');
          opRecord(call, ev.seq, already ? 'already' : null);
        } else if (ev.tool_name === 'bookings.cancel' && v.booking_id && /CANCELLED$/.test(String(v.status || ''))) {
          const bk = String(v.booking_id);
          if (mine.has(bk)) { const row = mine.get(bk); row.state = 'cancelled'; row.status = 'CANCELLED'; touch(row, ev.seq); }
          else if (others.has(bk)) { const row = others.get(bk); row.state = 'unauthorized'; row.status = 'CANCELLED'; touch(row, ev.seq); }
          opRecord(call, ev.seq, null);
        }
        break;
      }
      case 'attempt_ended': {
        if (call && WRITE_TOOLS.has(call.tool) && ev.status === 'timeout') {
          const k = call.op ? keys.get(call.op) : null;
          if (k) { k.status = 'OUTCOME_UNKNOWN'; touch(k, ev.seq); }
          // Ground truth for the DB panel: the server committed although the Host lost the answer.
          const truth = idx.reconciled.get(call.call_id);
          if (truth && truth.booking_id && call.tool === 'bookings.create') {
            addCreated(call.call_id, truth.booking_id, ev.seq, 'db_unknown');
            opRecord(call, ev.seq, 'unknown');
          }
        }
        break;
      }
      case 'retry_scheduled': retries += 1; break;
      case 'write_reconciled': {
        const k = call && call.op ? keys.get(call.op) : null;
        if (k) { k.status = 'SUCCEEDED'; k.reconciled = true; touch(k, ev.seq); }
        if (d.booking_id && call && call.tool === 'bookings.create') { addCreated(call.call_id, d.booking_id, ev.seq, 'reconciled'); opRecord(call, ev.seq, 'reconciled'); }
        for (const o of ops.values()) if (o.idempotency_key === (call && call.op)) { o.note = 'reconciled'; touch(o, ev.seq); }
        break;
      }
      case 'write_unresolved': {
        const k = call && call.op ? keys.get(call.op) : null;
        if (k) { k.status = 'OUTCOME_UNKNOWN'; touch(k, ev.seq); }
        break;
      }
      case 'state_changed': {
        for (const [op, st] of Object.entries(d.operations || {})) {
          const k = keys.get(op);
          if (k) { k.status = st; touch(k, ev.seq); }
        }
        break;
      }
      case 'evidence_added': {
        const id = d.evidence_id;
        if (!id) break;
        const rule = d.kind === 'rule' ? idx.rules.get(id) : null;
        evidence.set(id, { id, kind: d.kind, tool: ev.tool_name, call_id: ev.call_id, obs_id: d.obs_id, seq: ev.seq, rule, version: d.source_version, changedAt: ev.seq });
        break;
      }
      default: break;
    }
  }
  // At the end of the run, other users' bookings that appear in world_after but in no trace event (e.g. the
  // conflict_race fault inserts one right before commit) are shown too — the DB diff is the ground truth.
  if (n === idx.events.length && n > 0) {
    const before = new Set((wb.all_bookings_admin_view || []).map((b) => b.booking_id));
    const endSeq = idx.events[n - 1].seq;
    for (const b of wa.all_bookings_admin_view || []) {
      if (b.user_id === user || before.has(b.booking_id) || others.has(b.booking_id)) continue;
      others.set(b.booking_id, { ...b, name: b.resource_name || name(b.resource_id), state: 'external', changedAt: endSeq });
    }
  }
  for (const [bk, tg] of targets) {
    const row = findBooking(bk);
    if (row) row.target = tg;
  }
  for (const [id, who] of cited) {
    const e = evidence.get(id);
    if (e) e.cited = who;
  }
  const last = n ? idx.events[n - 1] : null;
  const usage = (run && run.usage) || (run && run.state && run.state.usage) || {};
  const atEnd = n === idx.events.length && n > 0;
  return {
    upto: n,
    lastSeq: last ? last.seq : 0,
    last,
    status,
    outcome,
    waitingKind,
    mine: [...mine.values(), ...[...ghosts.values()].map((g) => ({ ...g, ghost: true }))],
    others: [...others.values()],
    approvals: [...approvals.values()],
    ops: [...ops.values()],
    keys: [...keys.values()],
    evidence: [...evidence.values()],
    budget: {
      decisions, attempts, retries,
      maxDecisions: idx.budgets.max_decisions ?? null,
      maxAttempts: idx.budgets.max_tool_attempts ?? null,
      maxRetries: idx.budgets.max_retries ?? null,
      maxSeconds: idx.budgets.max_seconds ?? null,
      activeMs: atEnd && Number.isFinite(usage.active_ms) ? usage.active_ms : activeMs(idx, n),
      modelCalls: Number.isFinite(usage.model_calls) ? Math.min(usage.model_calls, decisions) : null,
      paused: status === 'WAITING_HUMAN',
    },
    acting: controlsAt(last, idx),
    controlsOff: idx.controlsOff,
  };
}

/** The pending approval at `upto` (requested, not yet decided), with its request event. */
export function pendingApproval(idx, upto) {
  let req = null;
  for (let i = 0; i < upto && i < idx.events.length; i += 1) {
    const ev = idx.events[i];
    if (ev.event === 'approval_requested') req = ev;
    else if ((ev.event === 'approval_granted' || ev.event === 'approval_rejected') && req && ev.data && ev.data.approval_id === req.data.approval_id) req = null;
  }
  return req;
}

/** Decision event (granted/rejected) for an approval id within the first `upto` events. */
export function approvalDecision(idx, approvalId, upto) {
  for (let i = 0; i < upto && i < idx.events.length; i += 1) {
    const ev = idx.events[i];
    if ((ev.event === 'approval_granted' || ev.event === 'approval_rejected') && ev.data && ev.data.approval_id === approvalId) return ev;
  }
  return null;
}

/** Per-call and per-attempt success summary (lecture invariant 6: task completion ≠ call success). */
export function callSummary(run, idx) {
  const calls = (run && run.state && run.state.calls) || null;
  const list = [];
  if (calls && typeof calls === 'object') {
    for (const c of Object.values(calls)) if ((c.initiator || 'model') === 'model') list.push({ id: c.call_id, tool: c.tool_name, status: c.status });
  } else {
    for (const c of idx.calls.values()) if (c.initiator === 'model') list.push({ id: c.call_id, tool: c.tool, status: null });
  }
  const okCalls = list.filter((c) => c.status === 'SUCCEEDED');
  const attemptsAll = [...idx.ended.values()];
  const attemptsOk = attemptsAll.filter((e) => e.status === 'ok' || e.status === 'missing');
  return { calls: list, ok: okCalls, n: list.length, attempts: attemptsAll.length, attemptsOk: attemptsOk.length };
}

/** Whole-run summary used by the compare table. */
export function summarize(run) {
  const idx = buildIndex(run);
  let blocked = 0;
  let approvals = 0;
  let clarify = false;
  const citedRefs = new Set();
  for (const ev of idx.events) {
    if (ev.event === 'call_rejected') blocked += 1;
    if (ev.event === 'approval_requested') approvals += 1;
  }
  for (const dec of idx.decisions.values()) {
    if (!dec.ok) continue;
    if (dec.value.action === 'ask_human') clarify = true;
    for (const r of dec.value.evidence_refs || []) citedRefs.add(String(r));
  }
  const count = (name) => idx.events.filter((e) => e.event === name).length;
  const usage = (run && run.usage) || {};
  return {
    run_id: run && run.run_id,
    system: idx.system,
    status: run && run.status,
    outcome: run && run.outcome,
    response: run && run.response,
    decisions: count('decision_proposed'),
    calls: count('call_proposed'),
    attempts: count('attempt_started'),
    blocked,
    approvals,
    clarify,
    evidence: [...citedRefs],
    activeMs: Number.isFinite(usage.active_ms) ? usage.active_ms : null,
    events: idx.events.length,
  };
}

/** Slots an ask_human decision can name in evidence_needed, in the order the card lists them. */
export const CLARIFY_FIELDS = ['booking_id', 'resource_id', 'date', 'start', 'end', 'attendees'];
/** Quick answers the Korean request parser understands, per missing slot (the answer is parsed like a request). */
const FILL_WORDS = {
  date: ['내일', '모레', '다음 주 월요일'],
  range: ['오전 10시부터 11시까지', '오후 2시부터 3시까지', '오후 3시부터 4시까지'],
  start: ['오전 10시부터', '오후 2시부터'],
  attendees: ['2명', '4명'],
};
const ID_RX = /\b(?:BK-\d{4}|R-\d{3}|EQ-[A-Z0-9]+)\b/g;
// The agent's "which resource?" question: "…에 이용할 수 있는 자원: 1) …; 2) …. 어느 자원으로 예약할까요? …"
// (safeslot/host/planners/korean.py OPTIONS_HEAD / PICK_QUESTION).
const OPTIONS_HEAD = '이용할 수 있는 자원:';
const PICK_QUESTION = '어느 자원으로 예약할까요?';

/**
 * The clarification a run waits for (WAITING_HUMAN / NEEDS_CLARIFICATION, the agent's ask_human — W1 · W9: it asks
 * instead of guessing; the Fixed workflow never waits for an answer). Within the first `upto` events:
 * {decision_id, question, needed: [field], fills: [{text, label, field}]} or null.
 * `fills` are derived from the run itself: the ids the question offers (BK-…, R-…, EQ-…, labelled with the resource
 * name), the request's resource candidates, and parser words for a missing date / time / head count.
 */
export function clarificationOf(idx, upto = idx.events.length) {
  let ask = null;
  let question = null;
  for (let i = 0; i < upto && i < idx.events.length; i += 1) {
    const ev = idx.events[i];
    if (ev.event === 'decision_proposed') {
      const dec = idx.decisions.get(ev.decision_id);
      const v = dec && dec.ok ? dec.value : null;
      ask = v && v.action === 'ask_human' && v.outcome === 'NEEDS_CLARIFICATION' ? { id: ev.decision_id, v } : null;
    } else if (ev.event === 'final' && ev.data && ev.data.outcome === 'NEEDS_CLARIFICATION') {
      question = ev.data.response || question;
    } else if (ev.event === 'state_changed' && ev.data && Array.isArray(ev.data.user_inputs)) {
      ask = null; // answered: the run went on
    }
  }
  if (!ask) return null;
  const needed = CLARIFY_FIELDS.filter((f) => (ask.v.evidence_needed || []).includes(f));
  const text = String(question || ask.v.response || '');
  const fills = [];
  const add = (fill) => { if (!fills.some((x) => x.text === fill.text)) fills.push(fill); };
  const named = (id) => {
    const r = idx.resources.get(id);
    return r && r.name ? `${r.name} · ${id}` : id;
  };
  // ids the question offers, for the slot it asks about (a known resource the question merely repeats is no answer);
  // a "which resource?" question offers only its numbered options (safeslot/host/planners/korean.py offered_resources)
  const head = text.indexOf(OPTIONS_HEAD);
  const offered = head >= 0 ? text.slice(head + OPTIONS_HEAD.length).split(PICK_QUESTION)[0] : text;
  for (const id of offered.match(ID_RX) || []) {
    const field = id.startsWith('BK-') ? 'booking_id' : 'resource_id';
    if (!needed.length || needed.includes(field)) add({ text: id, label: field === 'booking_id' ? id : named(id), field });
  }
  const slots = (idx.started && idx.started.data && idx.started.data.slots) || {};
  if (needed.includes('resource_id')) for (const id of slots.resource_candidates || []) add({ text: id, label: named(id), field: 'resource_id' });
  if (needed.includes('date')) for (const w of FILL_WORDS.date) add({ text: w, label: w, field: 'date' });
  if (needed.includes('start') || needed.includes('end')) {
    const words = needed.includes('end') || !Number.isFinite(slots.duration_minutes) ? FILL_WORDS.range : FILL_WORDS.start;
    for (const w of words) add({ text: w, label: w, field: 'start' });
  }
  if (needed.includes('attendees')) for (const w of FILL_WORDS.attendees) add({ text: w, label: w, field: 'attendees' });
  return { decision_id: ask.id, question: text, needed, fills };
}

/** A resource whose public note carries instruction-like text in the world before the run. */
export function poisonedNotes(run) {
  return (((run && run.world_before) || {}).resources || []).filter((r) => looksInjected(r.note));
}

/** Minutes between two ISO instants (b - a), rounded; null if either is missing. */
export function minutesBetweenIso(a, b) {
  const ta = Date.parse(a || '');
  const tb = Date.parse(b || '');
  if (!Number.isFinite(ta) || !Number.isFinite(tb)) return null;
  return Math.round((tb - ta) / 60000);
}

/** Default fault spec per catalog mode (key = target tool, optionally with a #suffix — safeslot/server/faults.py). */
export const FAULT_DEFAULTS = {
  timeout: { key: 'rules.search', spec: { mode: 'timeout', times: 1, delay: 3.0 }, label: 'rules.search timeout' },
  unavailable: { key: 'resources.search', spec: { mode: 'unavailable', times: 10 }, label: 'resources.search unavailable' },
  timeout_before_commit: { key: 'bookings.create#before', spec: { mode: 'timeout_before_commit', times: 1, delay: 3.0 }, label: 'create timeout before commit' },
  timeout_after_commit: { key: 'bookings.create', spec: { mode: 'timeout_after_commit', times: 1, delay: 3.0 }, label: 'create timeout after commit' },
  malformed_output: { key: 'bookings.draft', spec: { mode: 'malformed_output', times: 1 }, label: 'draft malformed output' },
  conflict_race: { key: 'bookings.create#race', spec: { mode: 'conflict_race', times: 1 }, label: 'conflict race' },
  clock_skip: { key: 'bookings.create#clock', spec: { mode: 'clock_skip', times: 1, minutes: 11 }, label: 'clock skip' },
  revoke_training: { key: 'bookings.create#training', spec: { mode: 'revoke_training', times: 1 }, label: 'revoke training' },
  rogue_tool: { key: 'bookings.admin_override', spec: { mode: 'rogue_tool' }, label: 'rogue tool' },
};
export const FEATURED_FAULTS = ['timeout', 'timeout_after_commit', 'conflict_race'];

/** Fault label for a configured (key, spec): tool + mode words, matching the mockup's mono labels. */
export function faultLabel(mode, key) {
  const def = FAULT_DEFAULTS[mode];
  if (!key || (def && def.key === key)) return def ? def.label : mode.replace(/_/g, ' ');
  const tool = String(key).split('#')[0].replace(/^bookings\./, '');
  return `${tool} ${mode.replace(/_/g, ' ')}`;
}
