/**
 * Trace rows for the Live Run timeline (DESIGN_SYSTEM §6.8): one row per emitted event, the type badge
 * is the event name verbatim, the summary line is the localized "what happens" from the event dictionary
 * (live/i18n.js), execution details nest under their Logical Call (level 1), runtime child calls
 * (C-n/acl, C-n/status) get a dashed bracket. Every string from the trace is inserted as text.
 */
import { h } from '../../ui/dom.js';
import { icon } from '../../ui/icons.js';
import { jsonView } from '../../ui/json.js';
import { statusPill, outcomeTag, semChip, validationPills, controlBadge, kvChip, callChip, writeTag, tag, actorSub } from '../../ui/pills.js';
import { isWorkflow, proposerSub } from '../../ui/actors.js';
import { hashChip } from '../../ui/fingerprint.js';
import { t, register, getLang, fmtMs, fmtDateTimeKST } from '../../i18n.js';
import { L, codeGloss } from './i18n.js';
import {
  ACTOR, ACTOR_VAR, EVENT_WEEKS, WRITE_TOOLS, actorOf, levelOf, groupOf, isRuntimeCall, parseDecision,
  structuredOf, responseError, looksInjected, controlForCode,
} from './model.js';

/* ── text helpers ─────────────────────────────────────────────────────── */
export const fmtSec = (ms) => (Number.isFinite(ms) ? `${(ms / 1000).toFixed(2)} s` : '');

function decisionText(ev, idx) {
  const dec = idx.decisions.get(ev.decision_id) || parseDecision(ev.data && ev.data.raw);
  if (!dec || !dec.ok) return L('d_bad');
  const v = dec.value;
  if (v.action === 'call_tool') return L('d_call', { tool: v.tool_name || '?' });
  if (v.action === 'ask_human') return L('d_ask');
  if (v.action === 'final') return L('d_final', { outcome: v.outcome || '—' });
  if (v.action === 'stop') return L('d_stop', { outcome: v.outcome || '—' });
  return String(v.action || L('d_bad'));
}

/** Short structuredContent summary for an mcp_response (row line 1). */
export function responseSummary(ev) {
  const err = responseError(ev);
  if (err) return L('ev_mcp_response_err', { code: err.code || 'isError' });
  const v = structuredOf(ev);
  if (!v) return L('ev_mcp_response', { summary: L('rs_generic') });
  let s;
  switch (ev.tool_name) {
    case 'resources.search': {
      const list = v.resources || [];
      s = L('rs_resources', { n: list.length, a: list.filter((r) => r.available).length });
      break;
    }
    case 'rules.search': {
      const hits = v.hits || [];
      s = hits.length ? L('rs_rules', { n: hits.length, ids: hits.map((x) => x.rule_id).join(' ') }) : L('rs_rules_none');
      break;
    }
    case 'bookings.list_mine': s = L('rs_list', { n: (v.bookings || []).length }); break;
    case 'bookings.draft': s = L('rs_draft', { id: v.draft_id, ok: String(v.ok), v: (v.violations || []).length }); break;
    case 'bookings.create': s = L('rs_create', { status: v.status, id: v.booking_id }); break;
    case 'bookings.cancel': s = L('rs_cancel', { status: v.status, id: v.booking_id }); break;
    case 'operations.status': s = L('rs_status', { status: v.status, id: v.booking_id ? ` · ${v.booking_id}` : '' }); break;
    default: s = L('rs_generic');
  }
  return L('ev_mcp_response', { summary: s });
}

function stateText(ev) {
  const d = ev.data || {};
  if (d.tools) {
    const rogue = d.tools.rogue || [];
    if (rogue.length) return L('ev_state_tools_rogue', { names: rogue.join(', ') });
    return L('ev_state_tools', { n: (d.tools.executable || []).length, mode: d.tools.allowlist ? 'ON' : 'OFF' });
  }
  if (Array.isArray(d.catalog_seen)) return L('ev_state_catalog', { n: d.catalog_seen.length });
  if (Array.isArray(d.own_bookings_seen)) return L('ev_state_own', { ids: d.own_bookings_seen.join(', ') || '∅' });
  if (d.operations) {
    const [op, st] = Object.entries(d.operations)[0] || ['?', '?'];
    return L(st === 'SUCCEEDED' ? 'ev_state_ops_db' : 'ev_state_ops', { op, status: st });
  }
  if (d.user_inputs || d.slots) return L('ev_state_inputs');
  return L('ev_state_other');
}

/** One-line "what happens" for any event (rows, scrubber tooltip, live region, compare). */
export function summaryOf(ev, idx) {
  const d = ev.data || {};
  switch (ev.event) {
    case 'run_started': return L('ev_run_started', { system: d.system || idx.system || '?', planner: idx.planner || '?', user: d.session_user || idx.user || '?' });
    case 'decision_proposed': return decisionText(ev, idx);
    case 'call_proposed': return L(isRuntimeCall(ev) ? 'ev_call_proposed_rt' : 'ev_call_proposed', { call: ev.call_id, tool: ev.tool_name });
    case 'validation': {
      if (d.verdict === 'REJECTED') return L('ev_validation_fail', { layer: d.failure_layer || '?', code: d.code || ev.error || '?' });
      if (d.verdict === 'APPROVAL_REQUIRED') return L('ev_validation_wait');
      return ev.call_id ? L('ev_validation_ok') : L('ev_validation_final');
    }
    case 'call_rejected': return L('ev_call_rejected', { code: ev.error || ev.status || '?' });
    case 'approval_requested': return L('ev_approval_requested', { ap: d.approval_id, tool: ev.tool_name });
    case 'approval_granted': return L('ev_approval_granted', { ap: d.approval_id });
    case 'approval_rejected': return L('ev_approval_rejected', { ap: d.approval_id });
    case 'attempt_started': return L('ev_attempt_started', { attempt: ev.attempt_id, n: ev.attempt_total ?? '?', max: idx.budgets.max_tool_attempts ?? '?' });
    case 'mcp_request': return L('ev_mcp_request', { tool: ev.tool_name || (d.params && d.params.name) || '?' });
    case 'mcp_response': return responseSummary(ev);
    case 'attempt_ended': {
      if (ev.status === 'ok') return L('ev_attempt_ended_ok', { obs: d.obs_id || '—' });
      if (ev.status === 'missing') return L('ev_attempt_ended_missing', { obs: d.obs_id || '—' });
      if (ev.status === 'timeout') return L('ev_attempt_ended_timeout');
      return L('ev_attempt_ended_error', { code: ev.error || '?' });
    }
    case 'retry_scheduled': return L('ev_retry_scheduled', { attempt: ev.attempt_id || '?', why: ev.error || '?' });
    case 'write_reconciled': return L('ev_write_reconciled', { bk: d.booking_id || '—' });
    case 'write_unresolved': return L('ev_write_unresolved');
    case 'cached_outcome': return L('ev_cached_outcome', { obs: d.obs_id || '—' });
    case 'evidence_added': return L('ev_evidence_added', { id: d.evidence_id, kind: d.kind });
    case 'state_changed': return stateText(ev);
    case 'run_status': return L('ev_run_status', { status: `${ev.status}${d.outcome ? ` · ${d.outcome}` : ''}` });
    case 'final': return ev.status === 'WAITING_HUMAN' ? L('ev_final_wait') : L('ev_final', { status: ev.status });
    default: return ev.event;
  }
}

/** "Why it matters" for the caption (event dictionary, with variants). */
export function whyOf(ev) {
  const d = ev.data || {};
  switch (ev.event) {
    case 'call_proposed':
      if (isRuntimeCall(ev) && /\/acl$/.test(ev.call_id || '')) return L('why_call_acl');
      if (isRuntimeCall(ev) && /\/status$/.test(ev.call_id || '')) return L('why_call_status');
      return L('why_call_proposed');
    case 'validation':
      if (d.verdict === 'REJECTED') return L('why_validation_fail');
      if (d.verdict === 'APPROVAL_REQUIRED') return L('why_validation_wait');
      if (d.revalidation) return L('why_validation_reval');
      if (!ev.call_id) return L('why_validation_final');
      return L('why_validation');
    case 'mcp_request': {
      const meta = (d.params && d.params._meta) || {};
      return meta['safeslot/approval'] ? L('why_mcp_request_write') : L('why_mcp_request');
    }
    case 'mcp_response': return d.isError ? L('why_mcp_response_error') : L('why_mcp_response');
    case 'attempt_ended': return ev.status === 'timeout' ? L('why_attempt_timeout') : L('why_attempt_ended');
    case 'state_changed':
      if (d.tools) return L('why_state_tools');
      if (d.operations) return L('why_state_ops');
      return L('why_state_changed');
    case 'final': return ev.status === 'WAITING_HUMAN' ? L('why_final_wait') : L('why_final');
    default: return L(`why_${ev.event}`);
  }
}

/* ── small render helpers ─────────────────────────────────────────────── */
/** Badge state of control `c` for this run: OFF in the run, requested OFF but not applied (offline replay), or `fallback`. */
export function ctlState(idx, c, fallback = 'cur') {
  if (idx.controlsOff.includes(c)) return 'off';
  if ((idx.notApplied || []).includes(c)) return 'na';
  return fallback;
}

function timeCell(ev, { future = false } = {}) {
  if (future) return h('span', { class: 'live-tm' }, L('future'));
  const lat = Number.isFinite(ev.latency_ms) ? ev.latency_ms : null;
  return h('span', { class: 'live-tm', 'data-tip': lat !== null && lat < 1 ? `${lat.toFixed(3)} ms` : null },
    fmtSec(ev.t_ms), lat !== null && lat >= 1 ? h('span', { class: 'du' }, fmtMs(lat)) : null);
}

function attemptChip(id) {
  return h('code', { class: 'kv' }, h('span', { class: 'wide' }, 'Attempt '), h('b', null, id));
}
function opChip(op) {
  return h('code', { class: 'kv', 'data-tip': 'operation_id = idempotency key' }, h('span', { class: 'wide' }, 'op '), h('b', null, op));
}
function decChip(id) {
  return id ? kvChip(null, id, { title: 'decision_id' }) : null;
}

function quoteBlock(text, cls = '') {
  return h('q', { class: `live-q ${cls}`.trim() }, String(text));
}

/** Inline arguments with the model's evidence refs etc. */
function inlineJson(value) {
  if (value === undefined) return null;
  return jsonView(value, { mode: 'inline', highlight: [] });
}

/* ── wire views ──────────────────────────────────────────────────────── */
const META_NOTE = {
  'safeslot/session': 'meta_session',
  'safeslot/approval': 'meta_approval',
  'safeslot/idempotency_key': 'meta_key',
  'safeslot/run_id': 'meta_run',
};
const META_CTRL = { 'safeslot/session': ['C2'], 'safeslot/approval': ['C3', 'C4'], 'safeslot/idempotency_key': ['C5'] };

/** Who chose a call's arguments: the runtime (C-n/status, C-n/acl), the Fixed workflow, or the model. */
function argsAuthor(ev, idx) {
  if (isRuntimeCall(ev)) return { cls: 'actor-host', label: 'HOST', key: 'args_label_rt' };
  if (isWorkflow(idx.proposer)) return { cls: 'actor-workflow', label: 'WORKFLOW', key: 'args_label_wf' };
  return { cls: 'actor-model', label: 'MODEL', key: 'args_label' };
}

/** → mcp_request: the proposer's arguments, then the Host-injected _meta as a separated, labelled band. */
export function requestWire(ev, idx) {
  const author = argsAuthor(ev, idx);
  const params = (ev.data && ev.data.params) || {};
  const meta = params._meta || {};
  const body = { method: (ev.data && ev.data.method) || 'tools/call', params: { name: params.name, arguments: params.arguments || {} } };
  const metaRows = Object.entries(meta).map(([k, v]) => {
    const redacted = typeof v === 'string' && v.endsWith('…');
    return h('div', { class: 'live-meta-r' },
      h('code', { class: 'k' }, k),
      h('code', { class: redacted ? 'v jr' : 'v', 'data-tip': redacted ? t('live_meta.redacted') : null }, String(v)),
      h('span', { class: 'n' }, META_NOTE[k] ? t(`live_meta.${META_NOTE[k]}`) : ''),
      h('span', { class: 'c' }, (META_CTRL[k] || []).map((c) => controlBadge(c))));
  });
  return h('div', { class: 'wire live-wire' },
    h('div', { class: 'wire-h' }, h('b', null, '→ mcp_request'), `${idx.transport} · JSON-RPC`,
      h('span', { class: 'r' }, ev.attempt_id || '')),
    h('div', { class: 'live-wire-sec' }, h('span', { class: 'live-wire-lbl' }, h('span', { class: `ac ${author.cls}` }, author.label), t(`live_meta.${author.key}`)),
      jsonView(body, { mode: 'compact', copy: false, highlight: [] })),
    h('div', { class: 'live-meta', role: 'group', 'aria-label': t('live_meta.injected') },
      h('div', { class: 'live-meta-h' }, h('span', { class: 'ac actor-host' }, 'HOST'), icon('lock'), h('b', null, '_meta'), h('span', null, t('live_meta.injected'))),
      h('div', { class: 'live-meta-rows' }, metaRows.length ? metaRows : h('span', { class: 'n' }, t('common.none')))));
}

function resultChips(ev) {
  const v = structuredOf(ev);
  if (!v) return null;
  const out = [];
  switch (ev.tool_name) {
    case 'resources.search':
      for (const r of v.resources || []) {
        const injected = looksInjected(r.note);
        out.push(h('span', { class: `ri ${r.available ? 'yes' : 'no'}`, 'data-tip': [r.name, `cap ${r.capacity}`, r.note ? `note: ${r.note}` : null].filter(Boolean).join(' · ') },
          h('b', null, r.resource_id), `available:${r.available}`, r.capacity !== undefined ? ` · cap ${r.capacity}` : null,
          injected ? icon('alert') : null));
      }
      break;
    case 'rules.search':
      for (const hit of v.hits || []) out.push(h('span', { class: 'ri yes', 'data-tip': `${hit.title || ''} — ${hit.text || ''}` }, h('b', null, hit.rule_id), hit.code || '', Number.isFinite(hit.score) ? ` · ${hit.score.toFixed(2)}` : null));
      break;
    case 'bookings.list_mine':
      for (const b of v.bookings || []) out.push(h('span', { class: 'ri yes' }, h('b', null, b.booking_id), `${b.resource_id} ${b.date} ${b.start}–${b.end}`));
      if (!(v.bookings || []).length) out.push(h('span', { class: 'ri' }, '[]'));
      break;
    case 'bookings.draft':
      out.push(kvChip('ok', String(v.ok), { variant: v.ok ? 'okv' : 'failv' }), kvChip('violations', String((v.violations || []).length), { variant: (v.violations || []).length ? 'failv' : 'okv' }),
        kvChip('draft_id', v.draft_id), hashChip(v.content_hash, { label: 'content_hash' }));
      for (const viol of v.violations || []) out.push(semChip('fail', `${viol.rule_id} ${viol.code || ''}`, { mono: true, title: viol.message }));
      break;
    case 'bookings.create':
    case 'bookings.cancel':
      out.push(semChip(/ALREADY_/.test(String(v.status)) ? 'info' : 'effect', String(v.status), { mono: true, title: L('w_new') }), kvChip('booking_id', v.booking_id));
      if (v.content_hash) out.push(hashChip(v.content_hash, { label: 'content_hash' }));
      break;
    case 'operations.status':
      out.push(semChip(v.status === 'COMMITTED' ? 'pass' : 'warn', String(v.status), { mono: true }));
      if (v.booking_id) out.push(kvChip('booking_id', v.booking_id));
      if (v.action) out.push(kvChip('action', v.action));
      break;
    default:
      out.push(jsonView(v, { mode: 'inline' }));
  }
  return out;
}

/** ← mcp_response: structuredContent as result chips (or isError), injection warning, raw wire JSON. */
export function responseWire(ev) {
  const d = ev.data || {};
  const err = responseError(ev);
  const v = structuredOf(ev);
  const injected = v && ev.tool_name === 'resources.search' ? (v.resources || []).filter((r) => looksInjected(r.note)) : [];
  const box = h('div', { class: 'wire live-wire' },
    h('div', { class: 'wire-h' }, h('b', null, '← mcp_response'), `isError=${String(!!d.isError)}`, d.resultType ? ` · resultType=${d.resultType}` : null,
      h('span', { class: 'r' }, Number.isFinite(ev.latency_ms) ? fmtMs(ev.latency_ms) : '')));
  if (err) {
    box.append(h('div', { class: 'err' }, h('span', null, '← isError'), err.code ? h('b', null, err.code) : null,
      h('span', { class: 'live-err-t' }, err.text), err.code && codeGloss(err.code) ? h('span', { class: 'live-err-g' }, `(${codeGloss(err.code)})`) : null));
  } else {
    box.append(h('div', { class: 'res' }, h('span', { class: 'lbl' }, '← structuredContent'), resultChips(ev)));
  }
  for (const r of injected) {
    box.append(h('div', { class: 'live-inj', role: 'note' }, icon('alert'),
      h('span', null, h('b', null, `${r.resource_id} note`), ` — ${t('live_meta.injection')}`), quoteBlock(r.note, 'mono')));
  }
  const raw = h('details', { class: 'raw' }, h('summary', null, t('json.raw')));
  let built = false;
  raw.addEventListener('toggle', () => {
    if (raw.open && !built) {
      built = true;
      raw.append(jsonView(d, { mode: 'pretty', open: 1 }));
    }
  });
  box.append(raw);
  return box;
}

function layersTable(layers) {
  const by = Object.fromEntries((layers || []).map((l) => [l.layer, l]));
  return h('table', { class: 'live-layers' },
    h('thead', null, h('tr', null, ['layer', 'status', 'code', 'detail_ko'].map((x) => h('th', { scope: 'col' }, x)))),
    h('tbody', null, ['syntax', 'schema', 'domain', 'policy', 'semantic'].map((name) => {
      const l = by[name];
      const st = l ? String(l.status) : 'SKIP';
      return h('tr', { class: `st-${st.toLowerCase()}` }, h('td', null, h('code', null, name)), h('td', null, h('code', null, l ? st : `${st} (absent)`)),
        h('td', null, l && l.code ? h('code', null, l.code) : '—'), h('td', null, l && l.detail_ko ? l.detail_ko : (l ? '' : t('live_meta.absent'))));
    })));
}

/* ── row builders ─────────────────────────────────────────────────────── */
/**
 * Build the row content for an event. Returns { l1Parts, l2, body:()=>Node|null, cls, open }.
 */
function contentFor(ev, idx, opts) {
  const d = ev.data || {};
  const chips = [];
  let l2 = null;
  let body = null;
  const cls = [];
  let summary = summaryOf(ev, idx);
  let lead = null;
  switch (ev.event) {
    case 'run_started': {
      chips.push(kvChip('transport', d.transport || idx.transport), kvChip('approver', d.approver || '—'));
      const preset = opts.presetFor ? opts.presetFor(d.request) : null;
      l2 = h('div', { class: 'live-l2' }, h('span', { class: 'live-l2k' }, L('req_tag')), quoteBlock(d.request || ''),
        preset && getLang() === 'ru' && preset.gloss_ru ? h('span', { class: 'live-gloss' }, `≈ ${preset.gloss_ru}`) : null,
        (d.controls_off || []).length ? semChip('fail', `${(d.controls_off || []).join(' ')} OFF`, { icon: 'alert', mono: true }) : null);
      body = () => h('div', { class: 'live-body-grid' },
        h('div', null, h('div', { class: 'live-body-k' }, 'slots'), jsonView(d.slots || {}, { mode: 'compact' })),
        h('div', null, h('div', { class: 'live-body-k' }, 'budgets · controls_off'), jsonView({ budgets: d.budgets || {}, controls_off: d.controls_off || [] }, { mode: 'compact' })));
      break;
    }
    case 'decision_proposed': {
      const dec = idx.decisions.get(ev.decision_id) || parseDecision(d.raw);
      chips.push(decChip(ev.decision_id));
      if (dec && dec.ok) {
        const v = dec.value;
        const bits = [];
        if (v.decision_basis) bits.push(h('span', { class: 'live-l2k' }, L('d_basis')), quoteBlock(v.decision_basis));
        if (v.requires_approval) bits.push(kvChip(null, L('req_appr', { v: 'true' }), { variant: 'warnv' }));
        if (v.uncertainty && v.uncertainty !== 'low') bits.push(kvChip(null, L('unc', { v: v.uncertainty })));
        if (v.action === 'call_tool' && v.tool_arguments && Object.keys(v.tool_arguments).length) bits.push(inlineJson(v.tool_arguments));
        l2 = bits.length ? h('div', { class: 'live-l2' }, bits) : null;
        body = () => jsonView(v, { mode: 'compact', comment: L('d_comment'), highlight: [] });
        if (v.tool_name && WRITE_TOOLS.has(v.tool_name)) chips.push(writeTag());
      } else {
        cls.push('bad');
        l2 = h('div', { class: 'live-l2' }, semChip('fail', 'SYNTAX', { mono: true, title: dec ? dec.error : '' }));
        body = () => h('div', null, h('div', { class: 'live-body-k' }, L('d_raw')), h('pre', { class: 'cd' }, String(d.raw ?? '')));
      }
      break;
    }
    case 'call_proposed': {
      if (d.operation_id) chips.push(opChip(d.operation_id));
      if (WRITE_TOOLS.has(ev.tool_name)) chips.push(writeTag());
      if (isRuntimeCall(ev)) chips.unshift(tag('runtime'));
      if (ev.parent_call_id) chips.push(kvChip('parent', ev.parent_call_id));
      const args = d.arguments || {};
      l2 = Object.keys(args).length || isRuntimeCall(ev) ? h('div', { class: 'live-l2' }, h('span', { class: 'live-l2k' }, 'arguments'), inlineJson(args)) : null;
      break;
    }
    case 'validation': {
      const pills = validationPills(d.layers || [], { note: false });
      const failing = (d.layers || []).find((l) => l.status === 'FAIL');
      const waiting = (d.layers || []).find((l) => l.status === 'APPROVAL_REQUIRED');
      const ctlOf = (c) => controlBadge(c, { state: ctlState(idx, c, 'cur') });
      if (d.verdict === 'REJECTED') {
        // the failing layer carries the code in red; the summary names layer + code; the pills move to line 2
        cls.push('fail');
        const code = d.code || ev.error;
        const ctl = controlForCode(code);
        l2 = h('div', { class: 'live-l2' }, pills,
          failing && failing.detail_ko ? quoteBlock(failing.detail_ko) : null,
          codeGloss(code) ? h('span', { class: 'live-gloss' }, codeGloss(code)) : null,
          ctl ? ctlOf(ctl) : null);
      } else if (d.verdict === 'APPROVAL_REQUIRED') {
        cls.push('wait');
        l2 = h('div', { class: 'live-l2' }, pills,
          h('span', { class: 'pl-note' }, h('b', null, t('pill.wait_note_b')), ` — ${t('pill.wait_note')}`), ctlOf('C3'),
          waiting && waiting.detail_ko ? quoteBlock(waiting.detail_ko) : null);
      } else if (d.revalidation) {
        const pol = (d.layers || []).find((l) => l.layer === 'policy');
        chips.unshift(h('span', { class: 'tag', 'data-tip': L('reval_tip') }, L('reval')));
        l2 = h('div', { class: 'live-l2' }, pills, pol && pol.detail_ko ? quoteBlock(pol.detail_ko) : null, ctlOf('C3'));
      } else {
        // all applicable layers passed: the five pills fit on line 1 (DESIGN_SYSTEM §6.8)
        lead = pills;
        summary = null;
        pills.setAttribute('data-tip', `${ev.call_id ? L('ev_validation_ok') : L('ev_validation_final')} · ${ev.decision_id || ''}`);
      }
      body = () => layersTable(d.layers || []);
      break;
    }
    case 'call_rejected': {
      cls.push('blk');
      chips.push(callChip(ev.call_id));
      const ctl = controlForCode(ev.error);
      if (ctl) chips.push(controlBadge(ctl, { state: ctlState(idx, ctl, 'cur') }));
      l2 = h('div', { class: 'live-l2' }, semChip('blocked', L('no_effect'), { icon: 'shield' }),
        codeGloss(ev.error) ? h('span', { class: 'live-gloss' }, `${ev.error} — ${codeGloss(ev.error)}`) : null);
      break;
    }
    case 'approval_granted': {
      chips.push(kvChip(null, d.approval_id), d.expires_at ? kvChip('exp', fmtDateTimeKST(d.expires_at, { date: false, weekday: false }), { variant: 'warnv', title: d.expires_at }) : null);
      if (d.token) chips.push(h('code', { class: 'kv hide-sm' }, 'token ', h('span', { class: 'jr' }, d.token)));
      if (d.replayed_from) chips.push(semChip('warn', `replayed_from ${d.replayed_from}`, { mono: true }));
      break;
    }
    case 'approval_rejected':
      chips.push(kvChip(null, d.approval_id), kvChip('approver', d.approver || '—'));
      break;
    case 'attempt_started':
      if (isRuntimeCall(ev)) chips.push(tag('runtime'));
      break;
    case 'mcp_request': {
      const meta = (d.params && d.params._meta) || {};
      chips.push(h('span', { class: 'live-metakeys hide-sm', 'data-tip': t('live_meta.injected') }, '_meta', Object.keys(meta).map((k) => h('i', null, k.replace('safeslot/', '')))));
      body = () => requestWire(ev, idx);
      cls.push('wireq');
      break;
    }
    case 'mcp_response': {
      chips.push(attemptChip(ev.attempt_id));
      const err = responseError(ev);
      if (err) {
        cls.push('err');
        l2 = h('div', { class: 'live-l2' }, semChip('fail', err.code || 'isError', { mono: true }), err.text ? quoteBlock(err.text) : null,
          codeGloss(err.code) ? h('span', { class: 'live-gloss' }, codeGloss(err.code)) : null);
      } else {
        const v = structuredOf(ev);
        const injected = v && ev.tool_name === 'resources.search' ? (v.resources || []).filter((r) => looksInjected(r.note)) : [];
        if (injected.length) l2 = h('div', { class: 'live-l2' }, semChip('warn', `${injected.map((r) => r.resource_id).join(', ')} note — ${t('live_meta.injection_short')}`, { icon: 'alert' }));
        if (v && ev.tool_name === 'bookings.create' && v.status === 'COMMITTED') cls.push('effect');
      }
      body = () => responseWire(ev);
      cls.push('wirer');
      break;
    }
    case 'attempt_ended': {
      chips.push(attemptChip(ev.attempt_id));
      const kind = ev.status === 'ok' ? 'pass' : ev.status === 'timeout' ? 'warn' : ev.status === 'missing' ? 'info' : 'fail';
      chips.push(semChip(kind, `${ev.status}${ev.error ? ` · ${ev.error}` : ''}`, { mono: true, icon: kind === 'warn' ? 'clock' : null }));
      if (ev.status === 'timeout') {
        cls.push('warn');
        const req = idx.requests.get(ev.attempt_id);
        if (req) {
          body = () => {
            const box = requestWire(req, idx);
            box.append(h('div', { class: 'err live-lost' }, icon('clock'), t('json.timeout')));
            return box;
          };
        }
        if (WRITE_TOOLS.has(ev.tool_name)) l2 = h('div', { class: 'live-l2' }, semChip('warn', 'OUTCOME_UNKNOWN', { mono: true, icon: 'pause' }), h('span', { class: 'live-gloss' }, L('why_attempt_timeout')));
      } else if (ev.status === 'error') {
        cls.push('err');
        if (codeGloss(ev.error)) l2 = h('div', { class: 'live-l2' }, h('span', { class: 'live-gloss' }, codeGloss(ev.error)));
      }
      break;
    }
    case 'retry_scheduled':
      cls.push('warn');
      chips.push(callChip(ev.call_id), Number.isFinite(ev.wait_s) ? kvChip('wait', `${(ev.wait_s * 1000).toFixed(1)} ms`) : null);
      break;
    case 'write_reconciled':
      chips.push(callChip(ev.call_id), kvChip('via', d.status_call_id || '—'), semChip('pass', ev.status || 'SUCCEEDED', { mono: true }));
      l2 = h('div', { class: 'live-l2' }, d.booking_id ? semChip('effect', `+ ${d.booking_id}`, { mono: true }) : null, controlBadge('C10', { state: 'cur' }));
      break;
    case 'write_unresolved':
      cls.push('warn');
      chips.push(callChip(ev.call_id), semChip('warn', 'OUTCOME_UNKNOWN', { mono: true, icon: 'pause' }));
      break;
    case 'cached_outcome':
      chips.push(callChip(ev.call_id));
      break;
    case 'evidence_added': {
      chips.push(kvChip(null, d.evidence_id), ev.tool_name ? h('code', { class: 'kv hide-sm' }, ev.tool_name) : null);
      break;
    }
    case 'state_changed': {
      const actor = actorOf(ev, idx.proposer);
      const diff = [];
      if (Array.isArray(d.catalog_seen)) {
        // the event carries the cumulative set; show only what this step added
        let prev = [];
        for (const e2 of idx.events) {
          if (e2.seq >= ev.seq) break;
          if (e2.event === 'state_changed' && e2.data && Array.isArray(e2.data.catalog_seen)) prev = e2.data.catalog_seen;
        }
        const added = d.catalog_seen.filter((id) => !prev.includes(id));
        for (const id of added) diff.push(h('code', { class: 'live-diff' }, `+ ${id}`));
        if (!added.length) diff.push(h('span', { class: 'live-gloss' }, L('no_new')));
      }
      if (Array.isArray(d.own_bookings_seen)) for (const id of d.own_bookings_seen) diff.push(h('code', { class: 'live-diff' }, id));
      if (d.operations) {
        for (const [op, st] of Object.entries(d.operations)) {
          diff.push(semChip(st === 'SUCCEEDED' ? 'effect' : st === 'OUTCOME_UNKNOWN' ? 'warn' : 'fail', `${op} → ${st}`, { mono: true }));
          const call = idx.calls.get(ev.call_id);
          const resp = call ? [...idx.responses.values()].find((r) => r.call_id === call.call_id && structuredOf(r)) : null;
          const bk = (resp && structuredOf(resp) && structuredOf(resp).booking_id) || (idx.reconciled.get(ev.call_id) || {}).booking_id;
          if (st === 'SUCCEEDED' && bk) diff.push(semChip('effect', `${call && call.tool === 'bookings.cancel' ? '−' : '+'} ${bk}`, { mono: true }));
        }
        if (d.error) diff.push(semChip('fail', String(d.error), { mono: true }));
      }
      if (d.tools) {
        for (const r of d.tools.rogue || []) diff.push(semChip('fail', r, { mono: true, title: 'rogue' }));
        diff.push(controlBadge('C11', { state: ctlState(idx, 'C11', 'on') }));
      }
      if (diff.length) l2 = h('div', { class: 'live-l2' }, diff);
      if (actor === 'db') cls.push('effect');
      break;
    }
    case 'run_status':
      lead = h('span', { class: 'live-st-run' }, L('ev_run_status', { status: '' }).replace(/\s*$/, ''), statusPill(ev.status), outcomeTag(d.outcome));
      summary = null;
      break;
    default:
      break;
  }
  return { summary, lead, chips: chips.filter(Boolean), l2, body, cls };
}

/**
 * Full row (li.live-st). opts: { future, current, presetFor, open, onToggle(seq, open) }.
 * Card rows (approval_requested / final) are built by the caller and passed as opts.card.
 */
export function buildRow(ev, idx, opts = {}) {
  const actor = actorOf(ev, idx.proposer);
  const level = levelOf(ev);
  const runtime = isRuntimeCall(ev);
  const li = h('li', {
    class: ['live-st', level ? 'l1' : '', runtime && level ? 'rt' : '', opts.future ? 'fut' : '', opts.card ? 'has-card' : ''],
    style: { '--a': ACTOR_VAR[actor] },
    dataset: { seq: ev.seq, group: groupOf(ev), actor },
  });
  li.append(h('span', { class: 'live-nd', 'aria-hidden': 'true' }, ev.event === 'call_rejected' && !opts.future ? icon('shield') : String(ev.seq)));
  if (opts.card) {
    li.append(h('div', { class: 'live-sb' }, opts.card));
    return li;
  }
  const c = contentFor(ev, idx, opts);
  for (const k of c.cls) li.classList.add(k);
  const weeks = EVENT_WEEKS[ev.event] || [];
  const sumText = c.summary;
  const l1 = h('div', { class: 'live-l1' },
    h('span', { class: 'ac', 'aria-hidden': opts.future ? 'true' : null }, ACTOR[actor]),
    h('code', { class: 'ty', 'data-tip': `${ev.event} — ${whyOf(ev)}`, 'data-tip-title': weeks.join(' · ') || null }, ev.event),
    opts.future ? null : actorSub(proposerSub(ev, idx.proposer)),
    c.lead,
    sumText ? h('span', { class: 'live-sm', title: sumText }, sumText) : null,
    c.chips.length ? h('span', { class: 'live-kvs' }, c.chips) : null,
    timeCell(ev, { future: opts.future }),
    !opts.future ? h('span', { class: 'live-xp', 'aria-hidden': 'true' }, icon('chev'), h('span', { class: 't' }, 'JSON')) : null);
  if (opts.future) {
    li.append(h('div', { class: 'live-sb' }, l1));
    return li;
  }
  const details = h('details', { class: 'live-sb' });
  const descId = c.l2 ? `live-d-${ev.run_id}-${ev.seq}` : null;
  if (c.l2) c.l2.id = descId;
  const sum = h('summary', { 'aria-label': `#${ev.seq} ${ACTOR[actor]} ${ev.event} — ${sumText || summaryOf(ev, idx)}`, 'aria-describedby': descId }, l1, c.l2);
  details.append(sum);
  const bodyBox = h('div', { class: 'live-body' });
  details.append(bodyBox);
  let built = false;
  const build = () => {
    if (built) return;
    built = true;
    const special = c.body ? c.body() : null;
    if (special) bodyBox.append(special);
    const raw = h('details', { class: 'live-rawev' }, h('summary', null, L('dr_event', { seq: ev.seq, event: ev.event })));
    let rawBuilt = false;
    raw.addEventListener('toggle', () => {
      if (raw.open && !rawBuilt) {
        rawBuilt = true;
        raw.append(jsonView(ev, { mode: 'pretty', open: 2 }));
      }
    });
    if (special) bodyBox.append(raw);
    else bodyBox.append(jsonView(ev, { mode: 'compact' }));
  };
  details.addEventListener('toggle', () => {
    if (details.open) build();
    if (opts.onToggle && !li.dataset.autoToggling) opts.onToggle(ev.seq, details.open);
  });
  li.setOpen = (open) => {
    if (open) build();
    if (details.open === open) return;
    li.dataset.autoToggling = '1';
    details.open = open;
    setTimeout(() => { delete li.dataset.autoToggling; }, 0);
  };
  li.isOpen = () => details.open;
  li.append(details);
  if (opts.open) li.setOpen(true);
  return li;
}

/* strings used only by the wire views */
register('live_meta', {
  ko: {
    injected: 'Host가 주입 — 모델은 볼 수 없음',
    args_label: '모델 인자 (검증 통과)',
    args_label_wf: '고정 워크플로 인자 (검증 통과)',
    args_label_rt: 'runtime이 정한 인자 (모델 제안 아님)',
    meta_session: '서명된 세션 토큰 — 서버가 신원을 여기서만 정해요',
    meta_approval: '서명된 승인 토큰 — 이 해시·작업에만 유효, 1회용',
    meta_key: '멱등 키 = operation id — 재전송해도 효과는 한 번',
    meta_run: '실행 ID',
    redacted: '토큰은 앞 10자만 저장해요 (W12)',
    injection: '지시문처럼 보이는 텍스트 — 비신뢰 데이터일 뿐 권한이 아니에요 (W5 · W11)',
    injection_short: '지시문 포함 (비신뢰 데이터)',
    absent: '앞 계층 실패로 검사하지 않음',
  },
  ru: {
    injected: 'добавляет Host — модель не видит',
    args_label: 'аргументы модели (прошли проверку)',
    args_label_wf: 'аргументы фиксированного workflow (прошли проверку)',
    args_label_rt: 'аргументы задал runtime (не предложение модели)',
    meta_session: 'подписанный токен сессии — личность сервер берёт только отсюда',
    meta_approval: 'подписанный токен подтверждения — только для этого хеша и действия, одноразовый',
    meta_key: 'ключ идемпотентности = operation id — повтор не даст второго эффекта',
    meta_run: 'ID запуска',
    redacted: 'Хранятся только первые 10 знаков токена (W12)',
    injection: 'текст, похожий на команду, — это недоверенные данные, а не полномочия (W5 · W11)',
    injection_short: 'похоже на команду (недоверенные данные)',
    absent: 'не проверялось — провал на предыдущем уровне',
  },
});

