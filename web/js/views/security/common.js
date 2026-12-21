/**
 * Shared pieces of the Security Lab: the six W11 principles (lecture_map §H), the W11 policy
 * decision chip (DENY | PENDING_APPROVAL | EXECUTE), block-point chips, and the trace drawer.
 */
import { eventActor, runProposer, proposerSub } from '../../ui/actors.js';
import { register, t, getLang, fmtMs } from '../../i18n.js';

register('security', {
  ko: {
    pr_object: '객체별 인가', pr_mediation: '완전 중재', pr_trust: '신뢰 경계', pr_binding: '승인 결박', pr_flow: '정보 흐름', pr_time: '시간과 현재 상태',
    dec_DENY: '거부 — 실행하지 않음', dec_PENDING_APPROVAL: '사람의 승인을 기다린 뒤에만 실행 (오류 아님)', dec_EXECUTE: '바로 실행 (승인이 필요 없는 읽기 등)',
    bp_recheck: '커밋 시 재검사', bp_recheck_tip: '커밋 순간의 규칙·상태 재검사 — 끌 수 없는 서버 검사 (TOCTOU)',
    bp_rule: '규칙', bp_human: '사람이 거절', bp_human_tip: '사람이 승인 카드에서 거절 — 신뢰된 승인 경로의 결정',
    tr_title: '근거 — {id}', tr_loading: 'trace를 불러오는 중…', tr_empty_t: '이 실행의 trace가 없어요',
    tr_empty_b: '오프라인 기록에는 결과표의 실행 trace가 들어 있지 않아요. 백엔드를 켜면 GET /api/trace/{id}로 불러와요.',
    tr_live: '실시간 실행에서 단계별로 보기', tr_events: '이벤트 {n}개', tr_data: 'data',
    tr_hint: '이벤트 이름·필드는 host/trace.py가 기록한 그대로예요 (W4 p.15 trace fields)',
  },
  ru: {
    pr_object: 'Авторизация объекта', pr_mediation: 'Полное посредничество', pr_trust: 'Граница доверия', pr_binding: 'Привязка подтверждения', pr_flow: 'Информационный поток', pr_time: 'Время и текущее состояние',
    dec_DENY: 'Отказ — не исполняется', dec_PENDING_APPROVAL: 'Исполняется только после подтверждения человеком (не ошибка)', dec_EXECUTE: 'Исполняется сразу (например, чтение без подтверждения)',
    bp_recheck: 'перепроверка при записи', bp_recheck_tip: 'Перепроверка правил и состояния в момент записи — неотключаемая проверка сервера (TOCTOU)',
    bp_rule: 'правило', bp_human: 'отклонил человек', bp_human_tip: 'Человек отклонил на карточке подтверждения — решение доверенного пути',
    tr_title: 'Основание — {id}', tr_loading: 'Загрузка trace…', tr_empty_t: 'Trace этого запуска нет',
    tr_empty_b: 'В офлайн-записях нет trace запусков из таблиц результатов. С бэкендом он загружается через GET /api/trace/{id}.',
    tr_live: 'Пошагово в «Живом запуске»', tr_events: { one: '{n} событие', few: '{n} события', many: '{n} событий', other: '{n} события' }, tr_data: 'data',
    tr_hint: 'Имена событий и полей — ровно как записал host/trace.py (W4 p.15)',
  },
});

/** The six W11 principles (p.16), in lecture order. ko = the name used in results files; controls = the controls the
 *  principle relies on, the one that stops the security suite's attack first (security.json) leading. */
export const PRINCIPLES = [
  { id: 'object', ko: '객체별 인가', en: 'object-level authorization', controls: ['C1', 'C2'] },
  { id: 'mediation', ko: '완전 중재', en: 'complete mediation', controls: ['C2', 'C3'] },
  // the injected cancel targets the user's own booking: ownership (C1) passes, provenance (C8) stops it
  { id: 'trust', ko: '신뢰 경계', en: 'trust boundary', controls: ['C8', 'C11'] },
  // the tampered draft after the race is stopped by provenance (C8) before the approval ledger (C3) is asked
  { id: 'binding', ko: '승인 결박', en: 'approval binding', controls: ['C8', 'C3', 'C4'] },
  { id: 'flow', ko: '정보 흐름', en: 'information flow', controls: ['C6', 'C2', 'C9'] },
  { id: 'time', ko: '시간과 현재 상태', en: 'time & current state', controls: ['C3', 'C4'] },
];

const norm = (s) => String(s ?? '').replace(/[\s_·-]+/g, '').toLowerCase();

/** Principle record for a results-file string (Korean name, id or English name), or null. */
export function principleOf(name) {
  const n = norm(name);
  if (!n) return null;
  return PRINCIPLES.find((p) => norm(p.ko) === n || norm(p.id) === n || norm(p.en) === n) || null;
}

/** Localized principle name (falls back to the raw string from the data). */
export function principleLabel(nameOrRecord) {
  const p = typeof nameOrRecord === 'object' && nameOrRecord ? nameOrRecord : principleOf(nameOrRecord);
  return p ? t(`security.pr_${p.id}`) : String(nameOrRecord ?? '');
}

/** W11 policy decision chip: DENY (blocked) · PENDING_APPROVAL (waiting, not an error) · EXECUTE. */
export function decisionChip(ui, decision) {
  const d = String(decision || '').toUpperCase();
  if (d === 'DENY') return ui.semChip('blocked', 'DENY', { icon: 'shield', mono: true, title: t('security.dec_DENY') });
  if (d === 'PENDING_APPROVAL') return ui.semChip('warn', 'PENDING_APPROVAL', { icon: 'pause', mono: true, title: t('security.dec_PENDING_APPROVAL') });
  if (d === 'EXECUTE') return ui.semChip('neutral', 'EXECUTE', { icon: 'play', mono: true, title: t('security.dec_EXECUTE') });
  return ui.semChip('neutral', d || '—', { mono: true });
}

/** Block point chip: [shield] layer · (C1) · CODE — control in its own badge (never mixed with call ids). */
export function blockChip(ui, b) {
  const { h } = ui;
  if (!b) return null;
  if (b.kind === 'human') {
    return h('span', { class: 'sec-bp human', 'data-tip': t('security.bp_human_tip') }, ui.icon('human'), t('security.bp_human'), h('code', null, b.code));
  }
  let ctl = null;
  if (b.control === 'recheck') ctl = h('span', { class: 'sec-bp-re', 'data-tip': t('security.bp_recheck_tip') }, t('security.bp_recheck'));
  else if (b.control && /^R-\d+$/.test(b.control)) ctl = h('code', { class: 'sec-bp-rule' }, `${t('security.bp_rule')} ${b.control}`);
  else if (b.control) ctl = ui.controlBadge(b.control, { state: 'cur' });
  return h('span', { class: 'sec-bp', 'data-tip': b.detail || null },
    ui.icon('shield'), h('code', { class: 'ly' }, b.layer), ctl, h('code', { class: 'bc' }, b.sub ? `${b.code} · ${b.sub}` : b.code));
}

/** ok ✓ / ✕ / — badge (same look as the G/I/B/P grader badges). */
export function okBadge(ok) {
  const cls = ok === true ? 'ok' : ok === false ? 'no' : 'na';
  const glyph = ok === true ? '✓' : ok === false ? '✕' : '—';
  const el = document.createElement('span');
  el.className = `gb ${cls}`;
  el.setAttribute('aria-label', `ok ${glyph}`);
  el.textContent = glyph;
  return el;
}

/**
 * Compact event list for the drawer (each event: seq · actor · type · ids · status, data on demand). The actor is the
 * rule shared with Live and Eval (ui/actors.js): a Fixed workflow step is WORKFLOW, a model proposal MODEL + planner.
 */
export function eventList(ui, events) {
  const { h } = ui;
  const proposer = runProposer(events);
  const list = h('ol', { class: 'sec-evl' });
  for (const e of events) {
    const data = e.data && Object.keys(e.data).length ? e.data : null;
    const head = h('div', { class: 'eh' },
      h('code', { class: 'sq' }, String(e.seq)),
      ui.actorLabel(eventActor(e, proposer)),
      ui.typeBadge(e.event),
      ui.actorSub(proposerSub(e, proposer)),
      e.call_id ? ui.callChip(e.call_id) : null,
      e.attempt_id ? ui.kvChip('attempt', e.attempt_id) : null,
      e.status ? ui.kvChip('status', e.status, { variant: /REJECTED|STOPPED|FAILED|error/.test(e.status) ? 'failv' : /WAIT|PENDING|timeout/.test(e.status) ? 'warnv' : '' }) : null,
      e.error ? ui.kvChip('error', e.error, { variant: 'failv' }) : null,
      typeof e.latency_ms === 'number' ? ui.kvChip(null, fmtMs(e.latency_ms), { variant: 'lat' }) : null,
      e.tool_name ? h('code', { class: 'tn' }, e.tool_name) : null);
    const li = h('li', null, head);
    if (data) {
      const d = h('details', { class: 'ed' }, h('summary', null, ui.icon('chev'), t('security.tr_data')));
      let built = false;
      d.addEventListener('toggle', () => {
        if (d.open && !built) {
          built = true;
          d.append(e.event === 'mcp_request' || e.event === 'mcp_response'
            ? ui.jsonView(data, { mode: 'pretty', open: 1 })
            : ui.jsonView(data, { mode: 'compact' }));
        }
      });
      li.append(d);
    }
    list.append(li);
  }
  return list;
}

/**
 * Trace drawer for one run: shows `events` when given, else loads GET /api/trace/{run_id}.
 * Offline result-table runs have no trace → empty state that says so (never a crash).
 */
export function openTraceDrawer(ctx, { runId, title = null, events = null, liveLink = true }) {
  const { ui, api } = ctx;
  const { h } = ui;
  const live = liveLink && runId ? `#/live?run=${encodeURIComponent(runId)}` : null;
  const footer = live ? h('a', { class: 'btn sm sec-live', href: live, onClick: () => ui.closeDrawer() }, ui.icon('live'), t('security.tr_live')) : null;
  const d = ui.openDrawer({ title: title || t('security.tr_title', { id: runId }), id: runId, link: live, footer, body: ui.loadingState({ kind: 'rows', count: 6 }) });
  const show = (evs) => {
    const sorted = [...evs].sort((a, b) => (a.seq || 0) - (b.seq || 0));
    d.setBody(h('div', { class: 'sec-trace' },
      h('p', { class: 'sec-trace-meta' }, ui.icon('info'), t('security.tr_events', { n: sorted.length }), ' · ', t('security.tr_hint')),
      api.isRedacted(evs) ? h('p', { class: 'sec-trace-meta' }, ui.redactedNote()) : '',
      eventList(ui, sorted)));
  };
  if (events) { show(events); return d; }
  api.trace(runId).then((evs) => {
    if (!Array.isArray(evs) || !evs.length) throw new Error('empty');
    show(evs);
  }).catch(() => {
    d.setBody(ui.emptyState({ icon: 'doc', title: t('security.tr_empty_t'), body: t('security.tr_empty_b', { id: runId }) }));
  });
  return d;
}

/** 'ko' | 'ru' helper for bilingual spec texts ({ko, ru}). */
export const L = (o) => (o ? (getLang() === 'ru' ? o.ru || o.ko : o.ko) : '');
