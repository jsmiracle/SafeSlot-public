/**
 * Page scaffolding shared by the dashboard views (DESIGN_SYSTEM §5.2).
 *
 *   const page = h('div', { class: 'page' });                       // 12-column grid, 16px gutters
 *   page.append(pageHeader({ title: t('eval.title'), sub: t('eval.sub'), explainer: ex, meta: summary.meta, data: summary }));
 *   page.append(ex.panel);                                           // explainer callout row
 *   page.append(card({ title, en: 'Ablation', right: node, body: node, span: 12 }));
 *   sourceNote(data)  → warn notice when data._fixture (placeholder numbers), else null
 *   fixtureTag(data)  → small hatched "FIXTURE" tag when data._fixture, else null
 *   redactedNote()    → "다른 학생의 비공개 내용은 가렸어요" (a trace the server masked: api.isRedacted)
 */
import { h } from './dom.js';
import { icon } from './icons.js';
import { notice } from './states.js';
import { t, register, fmtDateTimeKST } from '../i18n.js';

register('layout', {
  ko: {
    fixture: 'FIXTURE', fixture_tip: '예시 데이터 — 실제 측정값이 아니에요', label: '결과 라벨',
    redacted: '다른 학생의 비공개 내용은 가렸어요',
    redacted_tip: '다른 학생이 세션 사용자인 평가 기록이라, 서버가 그 학생 예약의 사용목적·메모를 (비공개)로, CANARY 값을 CANARY-••••로 바꿔 보냈어요',
  },
  ru: {
    fixture: 'FIXTURE', fixture_tip: 'Пример — не измерение', label: 'Метка результата',
    redacted: 'Скрытые данные других студентов замаскированы',
    redacted_tip: 'Это запись оценки, где пользователь сессии — другой студент: сервер заменил цель и заметку его броней на «(비공개)», а значения CANARY — на CANARY-••••',
  },
});

/** Standard 48px page header: h1 (focus target after navigation) + sub + explainer chip + generated_at stamp. */
export function pageHeader({ title, sub = null, explainer = null, meta = null, data = null, right = null } = {}) {
  const h1 = h('h1', { tabindex: '-1' }, title);
  const stamp = meta && meta.generated_at
    ? h('span', { class: 'stamp', 'data-tip': [meta.label_ko, meta.system_version].filter(Boolean).join(' · ') || null }, icon('clock'), t('common.generated_at', { when: fmtDateTimeKST(meta.generated_at, { weekday: false }) }))
    : null;
  return h('header', { class: 'page-h' }, h1, explainer ? explainer.chip : null, sub ? h('span', { class: 'sub' }, sub) : null,
    h('div', { class: 'right' }, fixtureTag(data), stamp, right));
}

/** Card with optional header (title + mono English sub-label + right slot), body and footer. span → grid column span. */
export function card({ title = null, en = null, right = null, body = null, footer = null, span = 12, cls = '', focal = false, headingLevel = 2 } = {}) {
  const el = h('section', { class: ['card', focal ? 'focal' : '', `span-${span}`, cls].filter(Boolean).join(' ') });
  if (title || right) {
    el.append(h('div', { class: 'card-h' }, title ? h(`h${headingLevel}`, null, title) : null, en ? h('span', { class: 'en' }, en) : null,
      right ? h('div', { class: 'rt' }, right) : null));
  }
  if (body) el.append(h('div', { class: 'card-b' }, body));
  if (footer) el.append(h('div', { class: 'card-f' }, footer));
  return el;
}

/** Warn notice for placeholder (fixture) data; info notice for snapshot data; null for live data. */
export function sourceNote(data) {
  if (data && data._fixture) return notice(t('common.fixture_note'), { kind: 'warn', icon: 'alert' });
  return null;
}

/**
 * The note next to a trace / run header whose private values the server masked (contract §2: GET /api/trace or
 * /api/runs of an evaluation trace with another session user → redacted: true). Callers decide with api.isRedacted.
 */
export function redactedNote() {
  return h('span', { class: 'redacted-note', role: 'note', tabindex: '0', 'data-tip': t('layout.redacted_tip') }, icon('eye-off'), h('span', null, t('layout.redacted')));
}

/** Small hatched FIXTURE tag (tooltip explains) when data._fixture. */
export function fixtureTag(data) {
  return data && data._fixture ? h('span', { class: 'tag fixture', 'data-tip': t('layout.fixture_tip') }, t('layout.fixture')) : null;
}
