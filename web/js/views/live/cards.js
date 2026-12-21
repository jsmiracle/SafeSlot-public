/**
 * Focal cards of the Live Run timeline:
 *   approvalCard  — DESIGN_SYSTEM §6.11: exact content, content_hash seal + fingerprint, Approve / Reject,
 *                   content-bound approval note (W4 · W11); collapses to a summary once decided. A run the server
 *                   closed while it waited says why; one closed by a restart (or its waiting time) offers
 *                   "다시 확인하고 이어 하기" (onResume → POST /api/runs/{id}/resume: a new run, checked again now).
 *   finalCard     — run status + outcome code, response text, semantic pills, "과업 완료 ≠ 호출 성공"; a write whose
 *                   answer was lost (OUTCOME_UNKNOWN) offers "실제로 기록됐는지 확인하기" (POST …/reconcile).
 *   clarifyCard   — WAITING_HUMAN / NEEDS_CLARIFICATION: the agent's question, the slots it needs, an answer box with
 *                   quick fills; the answer continues the same run (W1 · W9 — the Fixed workflow never asks).
 * All numbers come from the RunView (events, approval, world snapshots) and the page clock (book/limits.js pageClock:
 * /api/meta now, moving on when the API runs on the live clock).
 */
import { h } from '../../ui/dom.js';
import { icon } from '../../ui/icons.js';
import { jsonView } from '../../ui/json.js';
import { statusPill, outcomeTag, semChip, validationPills, controlBadge, kvChip, writeTag, weekChips, tag, actorLabel, actorSub } from '../../ui/pills.js';
import { button } from '../../ui/controls.js';
import { eventActor, proposerSub } from '../../ui/actors.js';
import { fingerprint, hashSeal, hashChip, shortHash } from '../../ui/fingerprint.js';
import { tr, fmtDate, fmtDateTimeKST, minutesBetween } from '../../i18n.js';
import { store } from '../../store.js';
import { L } from './i18n.js';
import { draftForCall, minutesBetweenIso, callSummary } from './model.js';
import { pageClock } from '../book/limits.js';
import { reconcileVerdict } from '../book/model.js';
import { fmtSec, ctlState } from './events.js';

function userName(id) {
  const u = ((store.get().meta || {}).users || []).find((x) => x.user_id === id);
  if (!u) return id || '—';
  return String(tr(u, 'display')).replace(/\s*\(.+\)\s*$/, '');
}

function durationText(start, end) {
  const m = start && end ? minutesBetween(start, end) : null;
  if (!Number.isFinite(m) || m <= 0) return '';
  return m % 60 === 0 ? L('ap_hours', { n: m / 60 }) : L('ap_minutes', { n: m });
}

/** "다시 확인하고 이어 하기" (contract §6): a new run from the closed run's stored request, checked again now. */
export function resumeButton({ runId, busy = false, onResume }) {
  return h('button', {
    type: 'button', class: 'btn btn-ok live-resume', 'data-tip': L('rs_resume_tip', { id: runId }), disabled: busy ? true : null,
    'aria-busy': busy ? 'true' : null, onClick: () => { if (!busy && onResume) onResume(); },
  }, busy ? h('span', { class: 'spinner', 'aria-hidden': 'true' }) : icon('refresh'), busy ? L('rs_busy') : L('rs_resume'));
}

/**
 * Approval card. opts: { ev (approval_requested), idx, run, decided (decision event|null), busy,
 *   onApprove(), onReject(), onResume() (given when a closed run can go on), resuming }.
 */
export function approvalCard({ ev, idx, run, decided = null, busy = false, onApprove, onReject, onResume = null, resuming = false }) {
  const d = ev.data || {};
  const pending = run && run.approval && run.approval.approval_id === d.approval_id ? run.approval : null;
  const content = { ...(d.content || {}), ...((pending && pending.content) || {}) };
  const action = content.action || (pending && pending.action) || (ev.tool_name === 'bookings.cancel' ? 'cancel' : 'create');
  const hash = d.args_digest || (pending && pending.content_hash) || '';
  const res = idx.resources.get(content.resource_id) || {};
  const resName = content.resource_name || res.name || content.resource_id || '—';
  const draft = action === 'create' ? draftForCall(idx, ev.call_id) : null;
  const sameAsDraft = draft ? shortHash(draft.content_hash) === shortHash(hash) : null;
  const principal = (pending && pending.principal) || ((d.binding || {}).user_id ? { user_id: d.binding.user_id, team: d.binding.team } : null);
  // the run clock now: /api/meta fixed_now, moving on with the wall clock when the API runs on the live clock
  const fixedNow = pageClock(store.get().meta || {}).iso();
  const draftLeft = draft && draft.expires_at ? minutesBetweenIso(fixedNow, draft.expires_at) : null;

  if (decided) return decidedApproval({ ev, d, decided, hash, resName, content });
  // the server closed the run while it waited (late, expired, superseded, world reset): nothing can be decided any more
  const closedWhy = run && run.resumable === false && run.closed_reason ? L(`cq_closed_${run.closed_reason}`) : '';

  const titleId = `live-ap-t-${ev.seq}`;
  const raw = h('details', { class: 'live-ap-raw' },
    h('summary', { class: 'live-ap-h' },
      h('span', { class: 'live-dot', 'aria-hidden': 'true' }),
      h('span', { class: 'live-ap-eb', id: titleId }, L('ap_now')),
      h('code', { class: 'ty' }, ev.event), writeTag(),
      h('span', { class: 'grow' }),
      h('code', { class: 'live-ap-id' }, d.approval_id),
      draftLeft !== null ? h('span', { class: 'live-ap-exp', 'data-tip': draft.expires_at }, icon('clock'), L('ap_draft_exp', { m: draftLeft })) : null,
      h('span', { class: 'live-tm hide-sm' }, fmtSec(ev.t_ms)),
      h('span', { class: 'live-xp', 'aria-hidden': 'true' }, icon('chev'), h('span', { class: 't' }, 'JSON'))),
    h('div', { class: 'live-ap-json' }, jsonView(pending || d, { mode: 'compact' })));

  const facts = [];
  if (action === 'create') {
    const cap = res.capacity;
    const okCap = Number.isFinite(cap) && Number.isFinite(content.attendees) ? content.attendees <= cap : null;
    facts.push(h('span', { class: 'live-fact' }, h('em', null, L('ap_people')), L('ap_people_n', { n: content.attendees ?? '—' }),
      okCap !== null ? h('span', { class: okCap ? 'okm' : 'nom' }, `${okCap ? '≤' : '>'} ${cap} ${okCap ? '✓' : '✕'}`) : null));
    if (content.purpose) facts.push(h('span', { class: 'live-fact' }, h('em', null, L('ap_purpose')), String(content.purpose)));
  } else if (content.booking_id) {
    facts.push(h('span', { class: 'live-fact' }, h('em', null, L('ap_booking')), h('code', null, content.booking_id)));
  }
  if (principal) facts.push(h('span', { class: 'live-fact hide-sm' }, h('em', null, L('ap_requester')), userName(principal.user_id)));

  const approveBtn = h('button', {
    type: 'button', class: 'btn btn-ok lg live-ap-ok', 'data-tip': L('approve_tip'), 'aria-keyshortcuts': 'A',
    disabled: busy || closedWhy ? true : null, onClick: () => onApprove && onApprove(),
  }, busy ? h('span', { class: 'spinner', 'aria-hidden': 'true' }) : icon('check'), busy ? L('ap_busy') : L('approve'), h('kbd', { class: 'hide-sm' }, 'A'));
  const rejectBtn = h('button', {
    type: 'button', class: 'btn btn-rej live-ap-no', 'data-tip': L('reject_tip'), 'aria-keyshortcuts': 'R',
    disabled: busy || closedWhy ? true : null, onClick: () => onReject && onReject(),
  }, icon('x'), L('reject'), h('kbd', { class: 'hide-sm' }, 'R'));

  const kbdId = `live-ap-k-${ev.seq}`;
  const card = h('article', { class: 'live-ap', 'aria-labelledby': titleId, 'aria-describedby': kbdId, tabindex: '-1' },
    h('span', { class: 'sr', id: kbdId }, L('ap_kbd_tip')),
    raw,
    sameAsDraft === false ? h('div', { class: 'live-ap-banner', role: 'alert' }, icon('x-circle'), L('ap_diff_banner')) : null,
    closedWhy ? h('div', { class: `live-ap-banner${onResume ? ' resumable' : ''}`, role: 'status' }, icon('clock'), h('span', { class: 'grow' }, closedWhy),
      onResume ? resumeButton({ runId: run.run_id, busy: resuming, onResume }) : null) : null,
    h('div', { class: 'live-ap-b' },
      h('div', { class: 'live-ap-c' },
        h('div', { class: 'live-ap-res' }, h('span', { class: 'n' }, resName),
          h('span', { class: 'm' }, [content.resource_id, Number.isFinite(res.capacity) ? L('ap_cap', { n: res.capacity }) : null, draft ? draft.draft_id : null].filter(Boolean).join(' · '))),
        content.date ? h('div', { class: 'live-ap-when' }, `${fmtDate(content.date)} ${content.start || ''} – ${content.end || ''}`, h('span', { class: 'dur' }, durationText(content.start, content.end))) : null,
        h('div', { class: 'live-facts' }, facts)),
      h('div', { class: 'live-seal', 'data-tip': hash },
        h('div', { class: 'live-seal-l' }, h('span', null, 'content_hash'), fingerprint(hash, { size: 'lg' })),
        hashSeal(hash),
        h('div', { class: 'live-seal-n' }, h('span', null, h('code', null, 'sha256'), ` ${L('ap_hash_note')}`),
          draft ? h('span', { class: `live-same${sameAsDraft ? '' : ' no'}`, 'data-tip': sameAsDraft ? L('ap_same_tip', { seq: draft.seq }) : L('ap_diff_banner') },
            icon(sameAsDraft ? 'check' : 'x'), sameAsDraft ? L('ap_same', { seq: draft.seq }) : L('ap_diff', { seq: draft.seq })) : null)),
      h('div', { class: 'live-ap-act' },
        h('div', { class: 'live-ap-q' }, action === 'cancel' ? L('ap_q_cancel') : L('ap_q_create')),
        approveBtn, rejectBtn)),
    h('footer', { class: 'live-ap-f' },
      h('span', { class: 'l' }, icon('lock'), h('span', null, L('ap_foot')), controlBadge('C3', { state: idx ? ctlState(idx, 'C3', 'cur') : 'cur' })),
      weekChips(['W4', 'W11']),
      h('span', { class: 'r hide-sm' }, L('ap_foot_r'), ' ', h('code', null, 'C4'), ' · ', h('code', null, d.operation_id || ''))));
  card.addEventListener('keydown', (e) => {
    if (e.target instanceof HTMLElement && ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName)) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === 'a' || e.key === 'A') { e.preventDefault(); approveBtn.click(); }
    if (e.key === 'r' || e.key === 'R') { e.preventDefault(); rejectBtn.click(); }
  });
  return card;
}

function decidedApproval({ ev, d, decided, hash, resName, content }) {
  const ok = decided.event === 'approval_granted';
  const exp = decided.data && decided.data.expires_at;
  const clock = pageClock(store.get().meta || {});
  const liveClock = clock.live;
  const left = exp ? minutesBetweenIso(clock.iso(), exp) : null;
  return h('div', { class: `live-ap-done ${ok ? 'ok' : 'no'}` },
    h('div', { class: 'live-l1' },
      h('span', { class: 'ac' }, 'HOST'),
      h('code', { class: 'ty' }, ev.event),
      h('span', { class: 'live-sm' }, L('ev_approval_requested', { ap: d.approval_id, tool: ev.tool_name })),
      h('span', { class: 'live-kvs' }, writeTag(), hashChip(hash, { label: 'content_hash' }),
        ok ? semChip('pass', 'GRANTED', { mono: true }) : semChip('blocked', 'REJECTED', { mono: true, icon: 'shield' })),
      h('span', { class: 'live-tm' }, fmtSec(ev.t_ms))),
    h('div', { class: 'live-l2' },
      h('span', { class: 'live-ap-mini' }, h('b', null, resName), content.date ? ` ${fmtDate(content.date)} ${content.start || ''}–${content.end || ''}` : '',
        Number.isFinite(content.attendees) ? ` · ${L('ap_people')} ${content.attendees}` : '',
        content.purpose ? ` · ${content.purpose}` : '', content.booking_id ? ` · ${content.booking_id}` : ''),
      h('span', { class: 'live-gloss' }, ok ? L('ap_done_ok', { ap: d.approval_id, time: exp ? fmtDateTimeKST(exp, { date: false }) : '—' }) : L('ap_done_no', { ap: d.approval_id })),
      ok && left !== null ? h('span', { class: 'live-ap-exp', 'data-tip': L(liveClock ? 'ap_left_live_tip' : 'ap_left_tip') }, icon('clock'), L(liveClock ? 'ap_left_live' : 'ap_left', { m: left })) : null));
}

/** The decision that ended the run: last decision_proposed with a non-call action. */
function finalDecision(idx) {
  let last = null;
  for (const [id, dec] of idx.decisions) if (dec.ok && dec.value.action !== 'call_tool') last = { id, ...dec };
  return last;
}

/**
 * Final card (terminal or a non-approval WAITING_HUMAN). opts: { ev (final), idx, run, onTrace, onCopy, onRerun, onEdit,
 *   reconcile: { record, busy, onCheck } | null — a write whose answer was lost (OUTCOME_UNKNOWN): the server's own
 *   record, asked by POST /api/runs/{id}/reconcile (contract §11) }.
 */
export function finalCard({ ev, idx, run, onTrace, onCopy, onRerun, onEdit, reconcile = null }) {
  const d = ev.data || {};
  const status = ev.status || (run && run.status);
  const outcome = d.outcome || (run && run.outcome);
  const response = d.response || (run && run.response) || '';
  const fd = finalDecision(idx);
  const val = fd ? idx.validations.get(fd.id) : null;
  const refs = fd && Array.isArray(fd.value.evidence_refs) ? fd.value.evidence_refs : [];
  const sum = callSummary(run, idx);
  const blocked = idx.events.filter((e) => e.event === 'call_rejected' && e.error !== 'APPROVAL_REJECTED').length;
  const relevant = (status === 'COMPLETED' && (sum.ok.length < sum.n || sum.attemptsOk < sum.attempts)) || (status !== 'COMPLETED' && sum.ok.length > 0);
  const kind = status === 'COMPLETED' ? 'done' : status === 'FAILED' ? 'failed' : status === 'WAITING_HUMAN' ? 'wait' : 'stopped';
  const notes = [];
  if (outcome === 'NEEDS_CLARIFICATION') notes.push(h('div', { class: 'live-fin-note info' }, icon('info'), L('fin_clarify')));
  if (outcome === 'OUTCOME_UNKNOWN') notes.push(h('div', { class: 'live-fin-note warn' }, icon('pause'), L('fin_unknown')));
  if (outcome === 'OUTCOME_UNKNOWN' && reconcile) notes.push(reconcileBlock(run, reconcile));
  if (blocked) notes.push(h('div', { class: 'live-fin-note blocked' }, icon('shield'), L('fin_blocked', { n: blocked })));
  if (relevant) {
    notes.push(h('div', { class: 'live-tvc', 'data-tip': L('fin_tvc_tip', { list: sum.ok.map((c) => `${c.id} ${c.tool}`).join(', ') || '—' }) },
      h('b', null, icon('info'), L('fin_tvc')),
      h('span', null, L('fin_tvc_body', { ok: sum.ok.length, n: sum.n, status })),
      sum.attempts ? h('code', { class: 'kv' }, `Attempt ok ${sum.attemptsOk}/${sum.attempts}`) : null,
      weekChips(['W4'])));
  }
  const actions = [
    h('button', { type: 'button', class: 'btn sm', onClick: () => onTrace && onTrace() }, icon('doc'), L('fin_trace')),
    h('button', { type: 'button', class: 'btn sm btn-quiet', onClick: () => onCopy && onCopy() }, icon('copy'), L('fin_copy')),
  ];
  if (outcome === 'NEEDS_CLARIFICATION') actions.push(h('button', { type: 'button', class: 'btn sm btn-quiet', 'data-tip': L('fin_edit_tip'), onClick: () => onEdit && onEdit() }, icon('arrow-left'), L('fin_edit')));
  else actions.push(h('button', { type: 'button', class: 'btn sm btn-quiet', onClick: () => onRerun && onRerun() }, icon('refresh'), L('fin_rerun')));
  return h('article', { class: `live-fin ${kind}`, 'aria-label': `${L('fin_title')} — ${status} ${outcome || ''}` },
    h('header', { class: 'live-fin-h' },
      h('span', { class: 'ac' }, 'HOST'),
      h('code', { class: 'ty' }, ev.event),
      statusPill(status), outcomeTag(outcome),
      h('span', { class: 'live-fin-t' }, L('fin_title')),
      h('span', { class: 'grow' }),
      h('span', { class: 'live-tm' }, fmtSec(ev.t_ms))),
    h('div', { class: 'live-fin-b' },
      response ? h('blockquote', { class: 'live-fin-q' }, response) : null,
      h('div', { class: 'live-fin-meta' },
        val ? validationPills((val.data || {}).layers || [], { note: false }) : null,
        h('span', { class: 'live-fin-ev' }, h('span', { class: 'k' }, L('fin_evidence')),
          refs.length ? refs.map((r) => tag(String(r), 'cite')) : h('span', { class: 'muted' }, L('fin_none'))),
        fd && fd.value.claim_status ? kvChip(L('claim'), fd.value.claim_status) : null,
        d.stop_reason ? h('span', { class: 'live-gloss' }, `stop_reason: ${d.stop_reason}`) : null),
      notes),
    h('footer', { class: 'live-fin-f' }, actions));
}


/** The server's record of a write whose answer was lost: the verdict once asked, and the button that asks. */
function reconcileBlock(run, { record = null, busy = false, onCheck = null }) {
  const v = reconcileVerdict(record);
  const text = !v ? null : v.state === 'booked' ? L('rc_booked', { id: v.booking_id || '' }) : v.state === 'cancelled' ? L('rc_cancelled', { id: v.booking_id || '' }) : L('rc_none');
  const btn = onCheck ? h('button', {
    type: 'button', class: `btn sm${v ? ' btn-quiet' : ' btn-ok'} live-rc-btn`, 'data-tip': L('rc_check_tip', { id: run ? run.run_id : '' }), disabled: busy ? true : null,
    'aria-busy': busy ? 'true' : null, onClick: () => { if (!busy) onCheck(); },
  }, busy ? h('span', { class: 'spinner', 'aria-hidden': 'true' }) : icon('search'), busy ? L('rc_busy') : L('rc_check')) : null;
  return h('div', { class: `live-rc${v ? ` ${v.state === 'none' ? 'none' : 'yes'}` : ''}`, role: 'status' },
    v ? h('span', { class: 'live-rc-v' }, icon(v.state === 'none' ? 'shield' : 'check-circle'), h('b', null, text), v.code ? h('code', { class: 'kv' }, v.code) : null,
      record && record.checked_at ? h('small', { class: 'live-gloss' }, L('rc_at', { time: fmtDateTimeKST(record.checked_at, { date: false }) })) : null) : null,
    btn);
}

/**
 * Clarification card — the run waits at WAITING_HUMAN / NEEDS_CLARIFICATION for the user's answer.
 * opts: { ev (final), idx, clar (clarificationOf), recorded ({text}|null: offline, only this answer replays),
 *   disabledReason (string|null), busy, onAnswer(text), onTrace(), onCopy(), onEdit(),
 *   onResume() (a run closed by a restart that can go on), resuming, runId }.
 */
export function clarifyCard({ ev, idx, clar, recorded = null, disabledReason = null, busy = false, onAnswer, onTrace, onCopy, onEdit, onResume = null, resuming = false, runId = '' }) {
  const titleId = `live-cq-t-${ev.seq}`;
  const askEv = idx.events.find((e) => e.decision_id === clar.decision_id && e.event === 'decision_proposed') || { event: 'decision_proposed' };
  const locked = !!disabledReason || !!recorded;
  const input = h('input', {
    type: 'text', class: 'live-cq-in', maxlength: '300', 'aria-labelledby': titleId, autocomplete: 'off', spellcheck: 'false',
    placeholder: L('cq_ph'), value: recorded ? recorded.text : '', readonly: recorded ? true : null, disabled: disabledReason ? true : null,
  });
  if (recorded) input.value = recorded.text;
  const send = () => {
    const text = input.value.trim();
    if (!text) { input.focus(); return; }
    if (onAnswer) onAnswer(text);
  };
  const sendBtn = button({
    label: busy ? L('cq_busy') : recorded ? L('cq_replay') : L('cq_send'), icon: busy ? null : recorded ? 'play' : 'arrow', variant: 'ok',
    cls: 'live-cq-send', disabledReason, onClick: () => { if (!busy) send(); },
  });
  if (busy) { sendBtn.prepend(h('span', { class: 'spinner', 'aria-hidden': 'true' })); sendBtn.setAttribute('aria-busy', 'true'); }
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.isComposing && !busy && !disabledReason) { e.preventDefault(); send(); }
  });
  const fillTip = locked ? (disabledReason || L('cq_fill_locked')) : L('cq_fill_tip');
  const fills = clar.fills.map((f) => {
    const chip = h('button', { type: 'button', class: 'chip live-cq-fill', 'data-tip': fillTip, 'data-field': f.field }, f.label);
    if (locked) chip.setAttribute('aria-disabled', 'true');
    chip.addEventListener('click', () => {
      if (locked) return;
      const parts = input.value.split(',').map((x) => x.trim()).filter(Boolean);
      if (!parts.includes(f.text)) parts.push(f.text);
      input.value = parts.join(', ');
      input.focus();
    });
    return chip;
  });
  const need = clar.needed.length
    ? h('div', { class: 'live-cq-need' }, h('span', { class: 'k' }, L('cq_need')), clar.needed.map((f) => kvChip(null, L(`cq_f_${f}`), { variant: 'warnv', title: f })))
    : null;
  return h('article', { class: 'live-cq', 'aria-labelledby': titleId },
    h('header', { class: 'live-cq-h' },
      h('span', { class: 'live-dot', 'aria-hidden': 'true' }),
      h('span', { class: 'live-cq-eb', id: titleId }, L('cq_title')),
      statusPill('WAITING_HUMAN'), outcomeTag('NEEDS_CLARIFICATION'),
      h('span', { class: 'grow' }),
      weekChips(['W1', 'W9']),
      h('span', { class: 'live-tm' }, fmtSec(ev.t_ms))),
    h('div', { class: 'live-cq-b' },
      h('div', { class: 'live-cq-q' }, actorLabel(eventActor(askEv, idx.proposer)), actorSub(proposerSub(askEv, idx.proposer)),
        h('code', { class: 'ty' }, 'ask_human'), h('blockquote', null, clar.question)),
      need,
      h('div', { class: 'live-cq-row' }, input, sendBtn),
      fills.length ? h('div', { class: 'live-cq-fills' }, h('span', { class: 'k' }, L('cq_fills')), fills) : null,
      disabledReason ? h('p', { class: 'live-cq-why' }, icon('lock'), h('span', { class: 'grow' }, disabledReason),
        onResume ? resumeButton({ runId, busy: resuming, onResume }) : null)
        : recorded ? h('p', { class: 'live-cq-why' }, icon('db'), L('cq_recorded')) : null,
      h('p', { class: 'live-cq-note' }, icon('info'), L('cq_note'))),
    h('footer', { class: 'live-fin-f' },
      h('button', { type: 'button', class: 'btn sm', onClick: () => onTrace && onTrace() }, icon('doc'), L('fin_trace')),
      h('button', { type: 'button', class: 'btn sm btn-quiet', onClick: () => onCopy && onCopy() }, icon('copy'), L('fin_copy')),
      h('button', { type: 'button', class: 'btn sm btn-quiet', 'data-tip': L('fin_edit_tip'), onClick: () => onEdit && onEdit() }, icon('arrow-left'), L('fin_edit'))));
}
