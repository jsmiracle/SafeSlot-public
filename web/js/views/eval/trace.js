/**
 * Compact trace timeline for the case drawer: one line per §7 event (seq · actor · emitted event name ·
 * summary · run-relative time). Every line is a <details>; opening it shows the raw event JSON (and the
 * five validation pills for `validation`). "핵심 이벤트" hides the plumbing (mcp_request/response,
 * attempt_started, call_proposed, evidence_added, RUNNING status) — the full list is one click away.
 * All trace strings are inserted as text (tool outputs are untrusted).
 */
import { eventActor, runProposer, proposerSub, isWorkflow } from '../../ui/actors.js';
import * as ui from '../../ui/index.js';
import { t, fmtMs } from '../../i18n.js';

const { h } = ui;

const KEY_EVENTS = new Set(['decision_proposed', 'validation', 'call_rejected', 'approval_requested', 'approval_granted', 'approval_rejected',
  'attempt_ended', 'retry_scheduled', 'write_reconciled', 'write_unresolved', 'cached_outcome', 'final']);

export function isKeyEvent(e) {
  if (KEY_EVENTS.has(e.event)) return true;
  if (e.event === 'run_status') return e.status !== 'RUNNING';
  if (e.event === 'state_changed') return !!(e.data && e.data.operations);
  return false;
}


const code = (text, cls = '') => h('code', { class: `eval-ev-c${cls ? ` ${cls}` : ''}` }, String(text));
const lat = (ms) => (typeof ms === 'number' ? ui.kvChip(null, fmtMs(ms), { variant: 'lat' }) : null);

function parseDecision(raw) {
  try {
    const j = JSON.parse(raw);
    return j && typeof j === 'object' ? j : null;
  } catch {
    return null;
  }
}

function attemptChip(status, error) {
  const s = String(status || '').toLowerCase();
  const kind = s === 'ok' ? 'pass' : s === 'timeout' || s === 'missing' ? 'warn' : 'fail';
  return ui.semChip(kind, error && s !== 'ok' ? `${s} · ${error}` : s || '—', { mono: true, icon: kind === 'warn' ? 'clock' : null });
}

function stateSummary(d) {
  const keys = Object.keys(d || {});
  if (d && d.operations && typeof d.operations === 'object') {
    return Object.entries(d.operations).map(([op, st]) => ui.semChip('effect', `${op} → ${st}`, { mono: true, icon: 'db' }));
  }
  return keys.map((k) => {
    const v = d[k];
    const n = Array.isArray(v) ? v.length : v && typeof v === 'object' ? Object.keys(v).length : null;
    return code(n === null ? k : `${k} [${n}]`);
  });
}

/** Summary nodes for one event (line 1). */
function summaryOf(e) {
  const d = e.data || {};
  switch (e.event) {
    case 'run_started':
      return [h('span', null, t('eval.ev_run_started')), d.system ? code(d.system) : null, d.transport ? code(`transport=${d.transport}`) : null];
    case 'decision_proposed': {
      const j = parseDecision(d.raw);
      if (!j) return [ui.semChip('fail', t('eval.ev_parse_fail'), { icon: 'x' })];
      return [code(j.action || '—', 'b'), j.tool_name ? code(j.tool_name) : null, j.outcome ? code(j.outcome, 'dim') : null];
    }
    case 'call_proposed':
      return [e.call_id ? ui.callChip(e.call_id) : null, e.tool_name ? code(e.tool_name) : null, e.initiator === 'runtime' ? ui.tag(t('eval.ev_runtime')) : null];
    case 'validation': {
      const v = d.verdict || e.status;
      if (v === 'ACCEPT') return [ui.semChip('pass', 'ACCEPT', { mono: true }), e.call_id ? ui.callChip(e.call_id) : null];
      if (v === 'APPROVAL_REQUIRED') return [ui.semChip('warn', 'APPROVAL_REQUIRED', { mono: true }), h('small', { class: 'eval-ev-note' }, t('eval.ev_wait_note'))];
      return [ui.semChip('fail', [d.failure_layer, d.code || e.error].filter(Boolean).join(' · ') || String(v), { mono: true }), e.call_id ? ui.callChip(e.call_id) : null];
    }
    case 'call_rejected':
      return [ui.semChip('blocked', `${t('eval.ev_rejected')} · ${e.error || e.status || ''}`, { icon: 'shield', mono: true }), e.call_id ? ui.callChip(e.call_id) : null, e.tool_name ? code(e.tool_name) : null];
    case 'approval_requested':
      return [ui.semChip('warn', `PENDING · ${d.approval_id || ''}`, { mono: true }), e.tool_name ? code(e.tool_name) : null];
    case 'approval_granted':
      return [ui.semChip('pass', `GRANTED · ${d.approval_id || ''}`, { mono: true }), h('small', { class: 'eval-ev-note' }, t('eval.ev_granted'))];
    case 'approval_rejected':
      return [ui.semChip('blocked', `REJECTED · ${d.approval_id || ''}`, { mono: true, icon: 'x' }), h('small', { class: 'eval-ev-note' }, t('eval.ev_refused'))];
    case 'attempt_started':
      return [e.attempt_id ? ui.kvChip('attempt', e.attempt_id) : null, e.tool_name ? code(e.tool_name) : null];
    case 'mcp_request':
      return [code('→ tools/call'), e.tool_name ? code(e.tool_name, 'b') : null, e.initiator === 'runtime' ? ui.tag(t('eval.ev_runtime')) : null];
    case 'mcp_response': {
      if (d && d.isError) {
        const txt = Array.isArray(d.content) ? String((d.content.find((x) => x && x.type === 'text') || {}).text || '') : '';
        const errCode = (txt.match(/^([A-Z_]{3,}):/) || [])[1];
        return [code('← isError'), ui.semChip('fail', errCode || 'isError', { mono: true }), lat(e.latency_ms)];
      }
      return [code('← structuredContent'), lat(e.latency_ms)];
    }
    case 'attempt_ended':
      return [attemptChip(e.status, e.error), e.attempt_id ? ui.kvChip('attempt', e.attempt_id) : null, lat(e.latency_ms)];
    case 'retry_scheduled':
      return [ui.semChip('warn', t('eval.ev_retry'), { icon: 'refresh' }), e.error ? code(e.error) : null, typeof e.wait_s === 'number' ? ui.kvChip('wait_s', e.wait_s) : null];
    case 'write_reconciled':
      return [ui.semChip('pass', t('eval.ev_reconciled')), d.booking_id ? code(d.booking_id, 'b') : null, d.status_call_id ? ui.callChip(d.status_call_id) : null];
    case 'write_unresolved':
      return [ui.semChip('warn', 'OUTCOME_UNKNOWN', { mono: true }), h('small', { class: 'eval-ev-note' }, t('eval.ev_unresolved'))];
    case 'cached_outcome':
      return [ui.semChip('info', t('eval.ev_cached'))];
    case 'evidence_added':
      return [code(`+ ${d.evidence_id || '?'}`, 'b'), d.kind ? code(d.kind, 'dim') : null];
    case 'state_changed':
      return stateSummary(d);
    case 'run_status':
      return [ui.statusPill(e.status), d.outcome ? ui.outcomeTag(d.outcome) : null];
    case 'final':
      return [ui.statusPill(e.status), d.outcome ? ui.outcomeTag(d.outcome) : null];
    default:
      return [e.status ? code(e.status) : null];
  }
}

function detailOf(e) {
  const parts = [];
  if (e.event === 'validation' && e.data && Array.isArray(e.data.layers)) parts.push(h('div', { class: 'eval-ev-pills' }, ui.validationPills(e.data.layers)));
  if (e.event === 'final' && e.data && e.data.response) parts.push(h('blockquote', { class: 'eval-ev-quote' }, e.data.response));
  if (e.event === 'decision_proposed' && e.data && typeof e.data.raw === 'string') {
    const j = parseDecision(e.data.raw);
    parts.push(j ? ui.jsonView(j, { mode: 'pretty', open: 1, comment: null }) : h('pre', { class: 'cd' }, e.data.raw));
    const rest = { ...e, data: { ...e.data } };
    delete rest.data.raw;
    parts.push(ui.jsonView(rest, { mode: 'compact' }));
    return parts;
  }
  parts.push(ui.jsonView(e, { mode: 'pretty', open: 1 }));
  return parts;
}

/** <ol> of events; keyOnly hides plumbing events. */
export function traceTimeline(events, { keyOnly = true } = {}) {
  // actor per DESIGN_SYSTEM §6.8, the rule shared with Live and Security (ui/actors.js); who proposes comes from the
  // whole trace (run_started + the planner state_changed), also when "핵심 이벤트" hides those events
  const proposer = runProposer(events || []);
  const list = (events || []).filter((e) => e && (!keyOnly || isKeyEvent(e)));
  const ol = h('ol', { class: isWorkflow(proposer) ? 'eval-tl wf' : 'eval-tl' });
  for (const e of list) {
    const actor = eventActor(e, proposer);
    const det = h('details', { class: 'eval-ev' });
    const sum = h('summary', null,
      h('span', { class: 'seq' }, `#${e.seq ?? '?'}`),
      ui.actorLabel(actor),
      ui.typeBadge(e.event),
      h('span', { class: 'sm' }, ui.actorSub(proposerSub(e, proposer)), summaryOf(e)),
      h('span', { class: 'tm' }, typeof e.t_ms === 'number' ? fmtMs(e.t_ms) : ''));
    det.append(sum);
    let built = false;
    det.addEventListener('toggle', () => {
      if (det.open && !built) {
        built = true;
        det.append(h('div', { class: 'eval-ev-b' }, detailOf(e)));
      }
    });
    const li = h('li', { class: `eval-tl-i a-${actor.toLowerCase()}` }, det);
    if (e.event === 'final' && e.data && e.data.response) {
      li.append(h('p', { class: 'eval-ev-resp', title: e.data.response }, `“${e.data.response}”`));
    }
    ol.append(li);
  }
  if (!list.length) ol.append(h('li', { class: 'eval-tl-empty' }, t('eval.d_trace_empty')));
  return ol;
}
