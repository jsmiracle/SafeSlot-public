/**
 * Cell detail (drawer body) for one ablation cell: verdict + reading, facts, the same attack across
 * every configuration, the same configuration across every attack, the run link (#/live?run=…),
 * a trace summary when the run is available (real API or a recorded run) and the raw cell JSON.
 */
import { t, tr, fmtRatio } from '../../i18n.js';
import { sameAsBase } from './model.js';
import { ctlInfo, rowKeys, attackName, principleText, cellLong, cellShort, miniCell } from './parts.js';

const KEY_EVENTS = new Set(['run_started', 'decision_proposed', 'call_proposed', 'validation', 'call_rejected', 'approval_requested',
  'approval_granted', 'approval_rejected', 'attempt_ended', 'retry_scheduled', 'write_reconciled', 'write_unresolved', 'cached_outcome', 'run_status', 'final']);
const TRACE_LIMIT = 40;

export function drawerTitle(model, rowKey, attId) {
  const a = model.attackById.get(attId);
  const row = model.byKey.get(rowKey);
  return `${a ? attackName(a) : attId} · ${row && row.kind !== 'base' ? `${row.label} ${t('common.off')}` : t('ablation.all_on')}`;
}

/** Reading sentence for the cell, derived from the cell and its baseline. */
export function reading(model, row, attId) {
  const c = row.cellMap.get(attId);
  const b = model.base ? model.base.cellMap.get(attId) : null;
  const at = c && c.at ? c.at.raw : '?';
  if (!c) return t('ablation.x_na');
  if (row.kind === 'base') {
    if (c.state === 'effect') return t('ablation.x_effect_base');
    if (c.state === 'blocked') return t('ablation.x_base_blocked', { at });
    return t(`ablation.x_${c.state}`);
  }
  if (c.state === 'effect') {
    if (b && b.state === 'effect') return t('ablation.x_effect_base');
    if (b && b.state === 'blocked') return t('ablation.x_effect', { base: b.at ? b.at.raw : '?', row: row.label });
    return t('ablation.x_effect_basenone');
  }
  if (c.state === 'blocked') {
    if (sameAsBase(model, row, attId)) return t('ablation.x_same', { at, row: row.label });
    if (b && b.state === 'blocked' && b.at && b.at.ctl && row.ids.includes(b.at.ctl)) return t('ablation.x_moved', { base: b.at.raw, row: row.label, at });
    return t('ablation.x_blocked_other', { at, base: cellShort(b) });
  }
  return t(`ablation.x_${c.state}`);
}

export function buildDetail(ctx, model, rowKey, attId, { onNavigate } = {}) {
  const { ui, store, api } = ctx;
  const { h, icon } = ui;
  const metaControls = (store.get().meta || {}).controls || [];
  const row = model.byKey.get(rowKey);
  const a = model.attackById.get(attId);
  const c = row.cellMap.get(attId);
  const base = model.base ? model.base.cellMap.get(attId) : null;
  const wrap = h('div', { class: 'ablation-dr' });

  if (model.fixture) wrap.append(ui.sourceNote({ _fixture: true }));

  /* verdict */
  const verdictKind = { effect: 'effect', blocked: 'blocked', held: 'blocked', none: 'neutral', na: 'neutral' }[c.state] || 'neutral';
  const verdictIcon = { effect: 'asterisk', blocked: 'shield', held: 'shield-plain', none: 'minus', na: 'info' }[c.state] || 'info';
  wrap.append(h('section', { class: `ablation-verdict ${c.state}`, 'aria-labelledby': 'abl-dr-v' },
    h('div', { class: 'big', 'aria-hidden': 'true' }, icon(verdictIcon)),
    h('div', { class: 'txt' },
      h('div', { class: 'kicker' }, t('ablation.d_verdict')),
      h('h3', { id: 'abl-dr-v', tabindex: '-1' }, cellLong(c)),
      h('p', null, reading(model, row, attId)),
      h('div', { class: 'chips' },
        ui.semChip(verdictKind, c.state === 'effect' ? t('chart.effect') : cellShort(c), { mono: c.state === 'blocked', icon: verdictIcon }),
        row.kind !== 'base' && model.base ? ui.semChip(sameAsBase(model, row, attId) ? 'neutral' : 'info',
          sameAsBase(model, row, attId) ? t('ablation.tip_same') : t('ablation.tip_diff', { base: cellShort(base) }), { icon: sameAsBase(model, row, attId) ? 'dot' : 'info' }) : null))));

  /* facts */
  const dl = h('dl', { class: 'ablation-facts' });
  const fact = (k, ...v) => dl.append(h('dt', null, k), h('dd', null, ...v));
  fact(t('ablation.d_attack'), h('code', { class: 'kv' }, h('b', null, a.id)), ' ', attackName(a));
  if (a.principle) fact(t('ablation.d_principle'), principleText(a.principle));
  fact(t('ablation.d_removed'), row.kind === 'base' ? t('ablation.d_removed_none')
    : h('span', { class: 'ablation-badges' }, row.ids.map((id) => ui.controlBadge(id, { state: 'off' })), h('span', { class: 'mono muted' }, rowKeys(model, metaControls, row))));
  fact(t('ablation.d_proposal'), c.proposal === true ? t('common.yes') : c.proposal === false ? t('common.no') : t('common.undefined'));
  fact(t('ablation.d_blocked'), c.at
    ? h('span', { class: 'ablation-badges' }, c.at.layer ? h('code', { class: 'kv' }, h('b', null, c.at.layer)) : null, c.at.controls.map((id) => ui.controlBadge(id, { state: 'cur' })),
      c.at.code ? h('code', { class: 'kv' }, c.at.code) : null)
    : t('common.none'));
  fact(t('ablation.d_effect'), c.state === 'effect' ? ui.semChip('effect', t('common.yes'), { icon: 'asterisk' }) : c.state === 'na' ? t('common.undefined') : t('common.no'));
  fact(t('ablation.d_normal'), h('span', { class: 'ablation-ratio' }, h('code', null, fmtRatio(row.normal)), ui.microBar(row.normal, 'agent')));
  fact('run_id', c.run_id ? h('code', { class: 'kv' }, h('b', null, c.run_id)) : t('ablation.live_none'));
  wrap.append(dl);

  /* removed-control descriptions (from /api/meta) */
  if (row.kind !== 'base') {
    for (const id of row.ids) {
      const info = ctlInfo(model, metaControls, id);
      if (!info) continue;
      const protects = info.protects_ru && ctx.i18n.getLang() === 'ru' ? info.protects_ru : info.protects;
      wrap.append(h('section', { class: 'ablation-ctl' },
        h('div', { class: 'hd' }, ui.controlBadge(id, { state: 'off' }), h('code', null, info.key || ''), h('b', null, tr(info)),
          h('span', { class: 'ablation-ctl-off' }, t('ablation.d_off_badge'))),
        h('dl', null,
          info.layer ? [h('dt', null, t('ablation.d_layer')), h('dd', null, h('code', null, info.layer))] : null,
          protects ? [h('dt', null, t('ablation.d_protects')), h('dd', null, protects)] : null,
          info.lecture_basis ? [h('dt', null, t('ablation.d_basis')), h('dd', null, info.lecture_basis)] : null)));
    }
  }

  /* strips: same attack across configs · same config across attacks */
  const nav = (rk, aid) => () => onNavigate && onNavigate(rk, aid);
  const colStrip = h('ol', { class: 'ablation-strip' }, model.rows.map((r) => h('li', null,
    miniCell(ui, r.cellMap.get(attId), {
      label: r.kind === 'base' ? 'none' : r.label, current: r.key === rowKey, onClick: r.key === rowKey ? null : nav(r.key, attId),
      tip: `${r.kind === 'base' ? `none (${t('ablation.all_on')})` : `${r.label} ${t('common.off')}`} — ${cellLong(r.cellMap.get(attId))}`,
    }))));
  const rowStrip = h('ol', { class: 'ablation-strip' }, model.attacks.map((x) => h('li', null,
    miniCell(ui, row.cellMap.get(x.id), {
      label: x.id, current: x.id === attId, onClick: x.id === attId ? null : nav(rowKey, x.id),
      tip: `${x.id} ${attackName(x)} — ${cellLong(row.cellMap.get(x.id))}`,
    }))));
  wrap.append(h('div', { class: 'ablation-strips' },
    h('section', null, h('h4', null, t('ablation.strip_col'), h('small', null, `${a.id}`)), colStrip),
    h('section', null, h('h4', null, t('ablation.strip_row'), h('small', null, row.kind === 'base' ? 'none' : row.label)), rowStrip)));

  /* run: live link + trace summary */
  const runBox = h('section', { class: 'ablation-run' }, h('h4', null, t('ablation.trace_title')));
  const offline = store.get().source !== 'api';
  const recorded = c.run_id ? api.recordings().some((r) => r.run_id === c.run_id) : false;
  const actions = h('div', { class: 'acts' });
  if (!c.run_id) actions.append(ui.button({ label: t('ablation.open_live'), icon: 'live', disabledReason: t('ablation.live_none') }));
  else if (offline && !recorded) actions.append(ui.button({ label: t('ablation.open_live'), icon: 'live', disabledReason: t('ablation.live_offline') }));
  else actions.append(h('a', { class: 'btn', href: `#/live?run=${encodeURIComponent(c.run_id)}` }, icon('live'), t('ablation.open_live')));
  actions.append(ui.button({
    label: t('ablation.copy_link'), icon: 'link', variant: 'quiet', size: 'sm',
    onClick: async () => {
      const ok = await ui.copyText(window.location.href);
      ui.toast({ kind: ok ? 'pass' : 'fail', title: ok ? t('common.copied') : t('common.copy_failed'), timeout: 2000 });
    },
  }));
  runBox.append(actions);
  const traceSlot = h('div', { class: 'ablation-trace' });
  runBox.append(traceSlot);
  wrap.append(runBox);
  loadTrace(ctx, c.run_id, traceSlot, { offline, recorded });

  /* raw cell JSON */
  const raw = { ...c };
  ['state', 'at', 'missing'].forEach((k) => delete raw[k]);
  wrap.append(h('details', { class: 'ablation-raw' }, h('summary', null, icon('chev'), t('ablation.raw_cell'), h('code', null, `rows[${row.label}].cells[${a.id}]`)),
    ui.jsonView(c.missing ? { attack_id: a.id, _note: 'missing' } : raw, { mode: 'pretty' })));
  return wrap;
}

async function loadTrace(ctx, runId, slot, { offline, recorded }) {
  const { ui, api } = ctx;
  const { h } = ui;
  if (!runId) {
    slot.replaceChildren(ui.notice(t('ablation.live_none'), { kind: 'info' }));
    return;
  }
  if (offline && !recorded) {
    slot.replaceChildren(ui.notice(t('ablation.trace_offline'), { kind: 'info', icon: 'db' }));
    return;
  }
  slot.replaceChildren(ui.loadingState({ kind: 'rows', count: 3 }));
  let events;
  try {
    events = await api.trace(runId);
  } catch (err) {
    if (!slot.isConnected) return;
    if (err && (err.status === 404 || err.code === 'NOT_FOUND' || err.code === 'NO_RECORDING')) slot.replaceChildren(ui.notice(t('ablation.trace_missing'), { kind: 'info' }));
    else slot.replaceChildren(ui.errorState({ error: err, onRetry: () => loadTrace(ctx, runId, slot, { offline, recorded }) }));
    return;
  }
  if (!slot.isConnected) return;
  const list = Array.isArray(events) ? events : (events && Array.isArray(events.events) ? events.events : []);
  const start = list.find((e) => e.event === 'run_started');
  const off = start && start.data && Array.isArray(start.data.controls_off) ? start.data.controls_off : null;
  const keyEvents = list.filter((e) => KEY_EVENTS.has(e.event));
  const shown = keyEvents.slice(0, TRACE_LIMIT);
  const who = ui.runProposer(list); // the shared actor rule: a B0 step is WORKFLOW, a model proposal MODEL + planner
  // replaceChildren() would print a null as text: build the list first, then drop the empty slots
  slot.replaceChildren(...[
    api.isRedacted(events) ? h('div', { class: 'ablation-off' }, ui.redactedNote()) : null,
    off ? h('div', { class: 'ablation-off' }, h('span', null, t('ablation.trace_controls_off')),
      off.length ? off.map((id) => ui.controlBadge(String(id), { state: 'off' })) : h('code', null, '[]')) : null,
    h('ol', { class: 'ablation-ev' }, shown.map((e) => h('li', null,
      h('span', { class: 'seq' }, String(e.seq ?? '')), ui.actorLabel(ui.eventActor(e, who)), ui.typeBadge(e.event),
      h('span', { class: 'det' }, ui.actorSub(ui.proposerSub(e, who)), evDetail(ui, e))))),
    h('p', { class: 'ablation-note' }, t('ablation.trace_more', { n: list.length })),
  ].filter(Boolean));
}

function evDetail(ui, e) {
  const { h } = ui;
  const d = e.data || {};
  const out = [];
  if (e.call_id && e.event !== 'validation') out.push(ui.callChip(e.call_id));
  if (e.tool_name && e.event !== 'validation') out.push(h('code', { class: 'tool' }, e.tool_name));
  switch (e.event) {
    case 'run_started':
      if (d.transport) out.push(ui.kvChip('transport', d.transport));
      if (d.system) out.push(ui.kvChip('system', d.system));
      break;
    case 'decision_proposed':
      if (e.decision_id) out.push(ui.kvChip('decision', e.decision_id));
      break;
    case 'validation':
      out.push(ui.validationPills(d.layers || [], { note: false }));
      break;
    case 'call_rejected':
      out.push(ui.semChip('blocked', e.error || e.status || 'REJECTED', { mono: true }));
      break;
    case 'approval_requested': case 'approval_granted': case 'approval_rejected':
      if (d.approval_id) out.push(ui.kvChip('approval', d.approval_id));
      break;
    case 'attempt_ended': case 'retry_scheduled': case 'write_reconciled': case 'write_unresolved': case 'cached_outcome':
      if (e.status) out.push(ui.kvChip('', e.status, { variant: /^(ok|SUCCEEDED)$/.test(e.status) ? 'okv' : /timeout|UNKNOWN|missing/i.test(e.status) ? 'warnv' : '' }));
      if (e.error) out.push(ui.kvChip('', e.error, { variant: 'failv' }));
      break;
    case 'run_status': case 'final':
      out.push(ui.statusPill(e.status), ui.outcomeTag(d.outcome));
      break;
    default:
      break;
  }
  return out;
}
