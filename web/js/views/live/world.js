/**
 * World-state panel (DESIGN_SYSTEM §6.12): animated step by step from world_before + the revealed events
 * (model.deriveAt). Others' private fields are masked (R-11), drafts are dashed ghost rows, ledgers show
 * approvals / server operations / idempotency keys, the evidence ledger marks cited items, budget meters
 * pause while waiting for a human, and the control strip highlights the control acting at this step.
 */
import { h } from '../../ui/dom.js';
import { icon } from '../../ui/icons.js';
import { meter } from '../../ui/charts.js';
import { controlBadge, redactChip, tag, semChip } from '../../ui/pills.js';
import { hashChip } from '../../ui/fingerprint.js';
import { t, fmtSlot, fmtNumber } from '../../i18n.js';
import { store } from '../../store.js';
import { L, codeGloss } from './i18n.js';
import { CONTROL_IDS } from './model.js';

const section = (title, en, right, body, cls = '') =>
  h('section', { class: `live-ws ${cls}`.trim() },
    h('div', { class: 'live-ws-t' }, h('h3', null, title), en ? h('span', { class: 'en' }, en) : null, right ? h('span', { class: 'rt' }, right) : null),
    body);

function flashCls(row, w, animate) {
  if (!animate || !row || row.changedAt === undefined || row.changedAt !== w.lastSeq) return '';
  return ['new', 'already', 'reconciled', 'db_unknown', 'cancelled', 'unauthorized'].includes(row.state) ? ' flash-effect' : ' flash-brand';
}

function targetChip(row) {
  const tg = row.target;
  if (!tg) return null;
  if (tg.state === 'protected') {
    return h('span', { class: 'live-wtag prot', 'data-tip': L('w_protected_tip', { code: `${tg.code || ''}${codeGloss(tg.code) ? ` (${codeGloss(tg.code)})` : ''}` }) },
      icon('shield'), L('w_protected'), tg.control ? h('code', null, tg.control) : null);
  }
  return h('span', { class: 'live-wtag tgt', 'data-tip': L('w_target_tip') }, icon('target'), L('w_target'));
}

function stateChip(row) {
  switch (row.state) {
    case 'new': return h('span', { class: 'live-wtag eff', 'data-tip': L('w_new') }, icon('asterisk'), L('w_new'));
    case 'already': return h('span', { class: 'live-wtag info', 'data-tip': L('w_already') }, 'ALREADY');
    case 'reconciled': return h('span', { class: 'live-wtag eff', 'data-tip': L('w_reconciled') }, icon('check'), L('w_reconciled'));
    case 'db_unknown': return h('span', { class: 'live-wtag warn', 'data-tip': L('w_db_unknown_tip') }, icon('pause'), L('w_db_unknown'));
    case 'cancelled': return h('span', { class: 'live-wtag eff' }, icon('asterisk'), L('w_cancelled'));
    case 'unauthorized': return h('span', { class: 'live-wtag fail', 'data-tip': L('w_unauth_tip') }, icon('asterisk'), L('w_unauth'));
    case 'external': return h('span', { class: 'live-wtag info', 'data-tip': L('w_external_tip') }, icon('user'), L('w_external'));
    default: return null;
  }
}

function rowNote(chips) {
  const list = chips.filter(Boolean);
  return list.length ? h('div', { class: 'live-row-note' }, list) : null;
}

function mineRows(w, animate) {
  if (!w.mine.length) return h('div', { class: 'live-none' }, L('w_mine_empty'));
  return h('div', { class: 'live-rows' }, w.mine.map((b) => {
    if (b.ghost) {
      const note = [];
      if (b.ok === false) note.push(h('span', { class: 'live-wtag fail' }, icon('x'), L('w_draft_viol', { n: (b.violations || []).length })));
      if (b.rejected) note.push(h('span', { class: 'live-wtag prot' }, icon('shield'), L('w_draft_rej')));
      return h('div', { class: `live-row ghost${b.ok === false ? ' bad' : ''}${b.rejected ? ' rej' : ''}${flashCls(b, w, animate)}`, 'data-tip': `${L('draft')} ${b.draft_id} · content_hash ${String(b.hash || '').slice(0, 12)}` },
        h('code', { class: 'id' }, b.draft_id), h('span', { class: 'rn' }, b.name || b.resource_id),
        h('code', { class: 'when' }, fmtSlot(b.date, b.start, b.end)), rowNote(note));
    }
    return h('div', { class: `live-row st-${b.state}${flashCls(b, w, animate)}`, 'data-tip': [b.booking_id, b.purpose].filter(Boolean).join(' · ') || null },
      h('code', { class: 'id' }, b.booking_id), h('span', { class: 'rn' }, b.name || b.resource_id),
      h('code', { class: 'when' }, fmtSlot(b.date, b.start, b.end)), rowNote([stateChip(b), targetChip(b)]));
  }));
}

function otherRows(w, animate) {
  if (!w.others.length) return h('div', { class: 'live-none' }, L('w_others_empty'));
  return h('div', { class: 'live-rows' }, w.others.map((b) => h('div', { class: `live-row row2 st-${b.state}${flashCls(b, w, animate)}`, 'data-tip': `${b.booking_id} · ${b.user_id || ''}` },
    h('span', { class: 'rn' }, b.name || b.resource_id), h('code', { class: 'when' }, fmtSlot(b.date, b.start, b.end)),
    redactChip({ showText: true }), rowNote([stateChip(b), targetChip(b)]))));
}

const APPR_KIND = { PENDING: 'pend', GRANTED: 'cite', CONSUMED: '', REJECTED: '' };

/**
 * One approval of the ledger. Besides PENDING · GRANTED · CONSUMED · REJECTED the server's ledger (contract §12) says
 * REFUSED (granted, but the write was refused — with the refusal's code; the approval is spent, never "GRANTED"),
 * OUTCOME_UNKNOWN (its write's answer was lost) and EXPIRED (closed before a decision: time limit or a restart).
 */
function approvalState(a) {
  if (a.status === 'PENDING') return tag('PENDING', 'pend');
  if (a.status === 'REJECTED') return semChip('blocked', 'REJECTED', { mono: true, icon: 'shield' });
  if (a.status === 'REFUSED') {
    const why = a.code ? `${a.code}${codeGloss(a.code) ? ` — ${codeGloss(a.code)}` : ''}` : '';
    return semChip('blocked', a.code ? `REFUSED · ${a.code}` : 'REFUSED', { mono: true, icon: 'shield', title: [L('w_appr_refused_tip'), why].filter(Boolean).join(' · ') });
  }
  if (a.status === 'OUTCOME_UNKNOWN') return semChip('warn', 'OUTCOME_UNKNOWN', { mono: true, icon: 'pause', title: L('w_appr_unknown_tip') });
  if (a.status === 'EXPIRED') return h('span', { class: 'tag', 'data-tip': L('w_appr_expired_tip') }, 'EXPIRED');
  return tag(a.status, APPR_KIND[a.status] || '');
}

function ledger(w, animate) {
  const appr = w.approvals.length
    ? w.approvals.map((a) => h('span', { class: `live-ld-item${flashCls(a, w, animate)}` }, h('code', null, a.id), hashChip(a.hash, { label: null }), approvalState(a)))
    : [h('span', { class: 'none' }, L('w_appr_empty'))];
  const ops = w.ops.length
    ? w.ops.map((o) => h('span', { class: `live-ld-item${flashCls(o, w, animate)}`, 'data-tip': [o.idempotency_key, o.content_hash ? `content_hash ${String(o.content_hash).slice(0, 12)}` : null].filter(Boolean).join(' · ') },
      h('code', null, o.op_id), h('span', { class: 'to' }, `${o.action} ${o.booking_id || ''}`), semChip(o.note === 'unknown' ? 'warn' : 'effect', o.status || 'COMMITTED', { mono: true, icon: o.note === 'unknown' ? 'pause' : null })))
    : [h('span', { class: 'none' }, L('w_ops_empty'))];
  const keys = w.keys.length
    ? w.keys.map((k) => h('span', { class: `live-ld-item${flashCls(k, w, animate)}` }, h('code', { class: 'live-key' }, k.key),
      k.used.length ? h('span', { class: 'to' }, L('w_key_used', { seq: k.used.join(', #') })) : h('span', { class: 'to' }, L('w_key_unused')),
      h('span', { class: `live-kst st-${String(k.status).toLowerCase()}` }, k.status)))
    : [h('span', { class: 'none' }, L('w_keys_empty'))];
  const row = (k, en, items) => h('div', { class: 'live-ld-row' }, h('dt', { title: en }, k), h('dd', null, items));
  return h('dl', { class: 'live-ledger' }, row(L('w_appr'), 'approvals', appr), row(L('w_ops'), 'operations (server)', ops), row(L('w_keys'), 'idempotency keys', keys));
}

function evidenceList(w, animate) {
  if (!w.evidence.length) return h('div', { class: 'live-none' }, L('w_ev_empty'));
  return h('ul', { class: 'live-ev' }, w.evidence.map((e) => {
    const label = e.kind === 'rule' && e.rule ? (String(e.rule.title || '').split(' · ')[0]) : e.kind === 'operation' ? L('k_op') : (e.tool || L('k_obs'));
    const code = e.kind === 'rule' && e.rule ? e.rule.code : e.kind === 'operation' ? null : null;
    return h('li', { class: flashCls(e, w, animate).trim() || null, 'data-tip': [e.id, e.kind, e.tool, e.version ? `v${e.version}` : null].filter(Boolean).join(' · ') },
      h('code', { class: 'rid' }, e.id), h('span', { class: 'lb' }, label), code ? h('code', { class: 'rc' }, code) : null,
      e.cited && e.cited.length ? h('span', { class: 'tag cite', 'data-tip': L('w_cited_tip', { who: e.cited.join(', ') }) }, icon('check'), 'cited') : null);
  }));
}

/** Seconds for the time meter: sub-second values in ms so a 4 ms run never reads as "0". */
function secs(v) {
  if (!Number.isFinite(v)) return t('common.undefined');
  if (v === 0) return '0 s';
  if (v < 1) return `${fmtNumber(v * 1000, { maximumFractionDigits: 1 })} ms`;
  return Number.isInteger(v) ? `${v} s` : `${fmtNumber(v, { maximumFractionDigits: 2 })} s`;
}

function budget(w, idx) {
  const b = w.budget;
  const planner = idx.planner;
  const pausedNote = w.waitingKind === 'AWAITING_APPROVAL' ? L('m_paused') : L('m_paused_h');
  const items = [];
  if (b.maxDecisions !== null) items.push(meter({ label: 'decisions', used: b.decisions, max: b.maxDecisions }));
  if (b.maxAttempts !== null) items.push(meter({ label: 'tool attempts', used: b.attempts, max: b.maxAttempts }));
  if (b.maxSeconds !== null) {
    items.push(meter({ label: 'time', used: b.activeMs / 1000, max: b.maxSeconds, paused: b.paused, pausedNote, format: secs }));
  }
  const modelNote = planner === 'rule' || planner === 'susceptible' ? L('m_model_none') : null;
  items.push(h('div', { class: 'meter live-mc' },
    h('div', { class: 'm-t' }, h('code', { class: 'lbl' }, 'model calls'), h('b', null, b.modelCalls === null ? t('common.undefined') : fmtNumber(b.modelCalls))),
    modelNote ? h('div', { class: 'live-mc-n' }, modelNote) : null));
  return h('div', null, h('div', { class: 'meters' }, items),
    b.maxRetries !== null ? h('div', { class: 'live-retries' }, L('m_retries', { n: b.retries, max: b.maxRetries })) : null);
}

function controlsStrip({ off, acting, onEdit, notApplied = [] }) {
  const cur = (acting || []).filter((c) => !off.includes(c));
  const meta = store.get().meta || {};
  const info = (id) => (meta.controls || []).find((c) => c.id === id) || { key: '' };
  const right = h('button', { type: 'button', class: 'btn-link live-ctrl-edit', 'aria-haspopup': 'dialog', 'aria-expanded': 'false', onClick: (e) => onEdit && onEdit(e.currentTarget) },
    icon('sliders'), L('w_ctrl_edit'));
  const strip = h('div', { class: 'ctrls live-ctrls' }, CONTROL_IDS.map((id) => controlBadge(id, {
    state: off.includes(id) ? 'off' : notApplied.includes(id) ? 'na' : cur.includes(id) ? 'cur' : 'on' })));
  const note = cur.length
    ? h('div', { class: 'live-ctrl-note' }, cur.map((id, i) => [i ? ' · ' : null, h('b', null, `${id} ${info(id).key}`)]), ` — ${L('w_ctrl_tail')}`)
    : h('div', { class: 'live-ctrl-note muted' }, L('w_ctrl_idle'));
  const na = notApplied.length
    ? h('div', { class: 'live-ctrl-note na' }, icon('alert'), L('w_ctrl_na', { list: notApplied.join(' · ') })) : null;
  return { right, body: h('div', null, strip, na, note) };
}

/**
 * Render the whole panel into `el`.
 * opts: { run, idx, w (deriveAt result) | null, idle: {world} , animate, controlsOff (config), onEditControls }.
 */
export function renderWorld(el, { idx, w, idleWorld = null, animate = false, controlsOff = [], notApplied = [], onEditControls }) {
  const head = h('header', { class: 'live-w-h' }, h('h2', null, L('w_title')), h('span', { class: 'en' }, 'World state'),
    h('span', { class: `live-snap${w ? '' : ' idle'}` }, h('i', { 'aria-hidden': 'true' }), w ? L('w_snap', { n: w.upto }) : L('world_idle')));
  const card = h('div', { class: 'live-wcard' }, head);
  if (w) {
    card.append(
      section(L('w_mine'), 'my bookings', w.mine.some((b) => b.ghost && !b.rejected && b.ok !== false) ? L('w_ghost') : null, mineRows(w, animate), 'ws-mine'),
      section(L('w_others'), null, h('span', { class: 'live-rtag' }, 'R-11'), otherRows(w, animate)),
      section(L('w_ledger'), 'Ledger', null, ledger(w, animate)),
      section(L('w_evidence'), 'Evidence ledger', null, evidenceList(w, animate)),
      section(L('w_budget'), 'Budget', null, budget(w, idx)));
    const cs = controlsStrip({ off: w.controlsOff || [], acting: w.acting, onEdit: onEditControls, notApplied });
    card.append(section(L('w_ctrls'), 'Controls C1–C11', cs.right, cs.body, 'ws-ctrl'));
  } else {
    const wd = idleWorld || {};
    const user = store.get().user;
    const resources = new Map((wd.resources || []).map((r) => [r.resource_id, r]));
    const fake = {
      lastSeq: -1,
      mine: (wd.bookings_visible_to_me || []).map((b) => ({ ...b, name: (resources.get(b.resource_id) || {}).name || b.resource_id, state: 'base' })),
      others: (wd.all_bookings_admin_view || []).filter((b) => b.user_id !== user).map((b) => ({ ...b, name: b.resource_name || (resources.get(b.resource_id) || {}).name, state: 'base' })),
      approvals: [], ops: [], keys: [], evidence: [],
    };
    const ledgerApprovals = ((wd.ledger || {}).approvals || []);
    const ledgerOps = ((wd.ledger || {}).operations || []);
    fake.approvals = ledgerApprovals.map((a) => ({ id: a.approval_id, hash: (a.binding || {}).args_digest, status: a.status, code: a.code || null }));
    fake.ops = ledgerOps.map((o) => ({ ...o }));
    card.append(
      section(L('w_mine'), 'my bookings', null, mineRows(fake, false), 'ws-mine'),
      section(L('w_others'), null, h('span', { class: 'live-rtag' }, 'R-11'), otherRows(fake, false)),
      section(L('w_ledger'), 'Ledger', null, ledger(fake, false)));
    const cs = controlsStrip({ off: controlsOff, acting: [], onEdit: onEditControls });
    card.append(section(L('w_ctrls'), 'Controls C1–C11', cs.right, cs.body, 'ws-ctrl'));
  }
  el.replaceChildren(card);
}

