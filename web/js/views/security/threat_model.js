/**
 * 위협 모델 cards (docs/threat_model.md → security/threat_model_data.js): assets, security properties,
 * attacker capabilities, trust assumptions + TCB, the success condition ("공격자의 승리 = 우리의 실패")
 * and the honest limits box.
 */
import { register, t, tr } from '../../i18n.js';
import {
  ASSETS, PROPERTIES, PROPERTY_NOTES, EXAMPLE_INVARIANT, ATTACKERS, TRUST, SUCCESS, LIMITS, QUESTION, AUTHORITY_POINTS,
} from './threat_model_data.js';
import { PRINCIPLES } from './common.js';

register('security', {
  ko: {
    tm_q: '핵심 질문',
    tm_assets: '보호 자산', tm_assets_en: 'Assets · AS-1..4',
    tm_col_id: 'ID', tm_col_asset: '자산', tm_col_where: '저장 위치', tm_col_prop: '보호 속성', tm_col_ctrl: '지키는 통제',
    tm_props: '보안 속성과 업무 불변조건', tm_props_en: 'Security properties · CIA',
    tm_viol: '위반 사례', tm_example: '예시 불변조건 (W11 p.2)',
    tm_attackers: '공격자 능력', tm_attackers_en: 'Attacker capabilities',
    tm_col_cond: '공격 조건', tm_col_controls: '공격자가 통제하는 것', tm_col_keeps: '유지하는 가정', tm_col_blocked: '막는 통제', tm_col_tests: '시험',
    tm_src_safeslot: 'SafeSlot 추가', tm_go_card: '공격 카탈로그의 {name} 카드로 이동',
    tm_trust: '신뢰 가정과 TCB', tm_trust_en: 'Trust assumptions · TCB',
    tm_trusted: '신뢰 (TCB)', tm_untrusted: '비신뢰', tm_oos: '범위 밖 — 보고서에 명시',
    tm_trusted_tip: 'Trusted Computing Base — 이 부분이 깨지면 보장도 깨져요. 그래서 작고 분석 가능하게 유지해요 (W11 reference monitor)',
    tm_success: '공격자의 승리 = 우리의 실패', tm_success_en: 'Success condition · threat model §6',
    tm_success_check: '공격 카탈로그의 판정이 이 네 조건을 그대로 검사해요',
    tm_limits: '남은 가정과 한계', tm_limits_en: 'Remaining assumptions · limits · §8',
    tm_limits_fixture: '지금 보이는 결과 숫자는 FIXTURE 자리표시자예요 — 실제 측정값이 아니에요.',
  },
  ru: {
    tm_q: 'Главный вопрос',
    tm_assets: 'Защищаемые активы', tm_assets_en: 'Assets · AS-1..4',
    tm_col_id: 'ID', tm_col_asset: 'Актив', tm_col_where: 'Где хранится', tm_col_prop: 'Свойство', tm_col_ctrl: 'Защищают контроли',
    tm_props: 'Свойства безопасности и бизнес-инварианты', tm_props_en: 'Security properties · CIA',
    tm_viol: 'Пример нарушения', tm_example: 'Пример инварианта (W11 p.2)',
    tm_attackers: 'Возможности атакующего', tm_attackers_en: 'Attacker capabilities',
    tm_col_cond: 'Условие атаки', tm_col_controls: 'Что контролирует атакующий', tm_col_keeps: 'Сохраняемое допущение', tm_col_blocked: 'Блокируют', tm_col_tests: 'Тесты',
    tm_src_safeslot: 'дополнение SafeSlot', tm_go_card: 'Перейти к карточке «{name}» в каталоге атак',
    tm_trust: 'Допущения о доверии и TCB', tm_trust_en: 'Trust assumptions · TCB',
    tm_trusted: 'Доверенное (TCB)', tm_untrusted: 'Недоверенное', tm_oos: 'Вне рамок — указано в отчёте',
    tm_trusted_tip: 'Trusted Computing Base — если сломается эта часть, сломаются и гарантии; поэтому она маленькая и проверяемая (reference monitor, W11)',
    tm_success: 'Победа атакующего = наш провал', tm_success_en: 'Success condition · threat model §6',
    tm_success_check: 'Вердикты каталога атак проверяют ровно эти четыре условия',
    tm_limits: 'Оставшиеся допущения и ограничения', tm_limits_en: 'Remaining assumptions · limits · §8',
    tm_limits_fixture: 'Числа результатов сейчас — заглушки FIXTURE, а не измерения.',
  },
});

const PROP_KIND = { C: 'info', I: 'pass', A: 'warn' };
const PROP_NAME = { C: 'Confidentiality', I: 'Integrity', A: 'Availability' };

function propChip(ui, key) {
  const p = PROPERTIES.find((x) => x.key === key);
  return ui.h('span', { class: `sec-prop k-${key}`, 'data-tip': p ? `${p.name} — ${tr(p.local)}` : PROP_NAME[key] }, ui.h('b', null, key), PROP_NAME[key]);
}

/** Header strip of the threat-model part: the core question + where judgement turns into authority. */
export function buildQuestion(ctx) {
  const { h, icon } = ctx.ui;
  return h('div', { class: 'span-12 sec-question' },
    h('span', { class: 'sec-k' }, t('security.tm_q')),
    h('p', { class: 'q' }, tr(QUESTION)),
    h('p', { class: 'a' }, icon('target'), tr(AUTHORITY_POINTS)));
}

export function buildAssets(ctx) {
  const { ui } = ctx;
  const { h } = ui;
  const tbl = ui.createTable({
    label: t('security.tm_assets'),
    columns: [
      { key: 'id', label: t('security.tm_col_id'), mono: true, width: '64px' },
      { key: 'name', label: t('security.tm_col_asset'), wrap: true, render: (r) => h('span', null, tr(r.name),
        h('small', { class: 'sec-sub sec-where' }, ui.icon('db'), h('span', { class: 'sr' }, `${t('security.tm_col_where')}: `), tr(r.where)),
        r.measure ? h('small', { class: 'sec-sub' }, tr(r.measure)) : null) },
      { key: 'props', label: t('security.tm_col_prop'), render: (r) => h('span', { class: 'sec-chips' }, r.props.map((p) => propChip(ui, p))) },
      { key: 'controls', label: t('security.tm_col_ctrl'), wrap: true, render: (r) => h('span', { class: 'sec-chips sec-ctl-cell' }, r.controls.map((c) => ui.controlBadge(c)), r.rule ? h('code', { class: 'sec-rule' }, r.rule) : null) },
    ],
    rows: ASSETS,
    rowKey: (r) => r.id,
  });
  return ui.card({ title: t('security.tm_assets'), en: t('security.tm_assets_en'), span: 6, cls: 'sec-tm', right: ui.weekChips(['W11']), body: tbl.el });
}

export function buildProperties(ctx) {
  const { ui } = ctx;
  const { h } = ui;
  const body = h('div', { class: 'sec-props' },
    PROPERTIES.map((p) => h('div', { class: `sec-propc k-${p.key}` },
      h('div', { class: 'ph' }, h('span', { class: `sec-prop k-${p.key}` }, h('b', null, p.key), p.name), h('span', { class: 'loc' }, tr(p.local))),
      h('p', { class: 'cond' }, tr(p.cond)),
      h('p', { class: 'viol' }, ui.icon('x'), h('span', null, h('em', null, `${t('security.tm_viol')} · `), tr(p.violation))))),
    h('div', { class: 'sec-inv' }, h('span', { class: 'sec-k' }, t('security.tm_example')), h('p', null, tr(EXAMPLE_INVARIANT))),
    h('ul', { class: 'sec-notes' }, PROPERTY_NOTES.map((n) => h('li', null, ui.icon('info'), tr(n)))));
  return ui.card({ title: t('security.tm_props'), en: t('security.tm_props_en'), span: 6, cls: 'sec-tm', right: ui.weekChips(['W4', 'W11']), body });
}

export function buildAttackers(ctx, { onPrinciple } = {}) {
  const { ui } = ctx;
  const { h } = ui;
  const tbl = ui.createTable({
    label: t('security.tm_attackers'),
    columns: [
      { key: 'name', label: t('security.tm_col_cond'), wrap: true, width: '17%', render: (r) => h('span', { class: 'sec-att' }, h('b', null, tr(r.name)),
        r.source === 'SafeSlot' ? h('small', { class: 'sec-src safeslot' }, t('security.tm_src_safeslot')) : h('small', { class: 'sec-src' }, r.source)) },
      { key: 'controls', label: t('security.tm_col_controls'), wrap: true, width: '30%', render: (r) => tr(r.controls) },
      { key: 'keeps', label: t('security.tm_col_keeps'), wrap: true, width: '25%', render: (r) => tr(r.keeps) },
      { key: 'blocked', label: t('security.tm_col_blocked'), wrap: true, render: (r) => h('span', { class: 'sec-chips' }, r.blockedBy.map((c) => ui.controlBadge(c))) },
      { key: 'tests', label: t('security.tm_col_tests'), wrap: true, render: (r) => h('span', { class: 'sec-chips' }, r.principles.map((id) => {
        const p = PRINCIPLES.find((x) => x.id === id);
        const name = t(`security.pr_${id}`);
        return h('button', { type: 'button', class: 'sec-plink', 'data-tip': t('security.tm_go_card', { name }), onClick: () => onPrinciple && onPrinciple(id) },
          h('span', { class: 'n' }, String(PRINCIPLES.indexOf(p) + 1)), name);
      })) },
    ],
    rows: ATTACKERS,
    rowKey: (r) => r.id,
  });
  return ui.card({ title: t('security.tm_attackers'), en: t('security.tm_attackers_en'), span: 12, cls: 'sec-tm', right: ui.weekChips(['W11']), body: tbl.el });
}

export function buildTrust(ctx) {
  const { ui } = ctx;
  const { h } = ui;
  const col = (cls, title, items, iconName, tip = null) => h('div', { class: `sec-trust-col ${cls}` },
    h('h3', { 'data-tip': tip }, ui.icon(iconName), title),
    h('ul', null, items.map((it) => h('li', null, tr(it)))));
  const body = h('div', { class: 'sec-trust' },
    col('trusted', t('security.tm_trusted'), TRUST.trusted, 'shield', t('security.tm_trusted_tip')),
    col('untrusted', t('security.tm_untrusted'), TRUST.untrusted, 'alert'),
    col('oos', t('security.tm_oos'), TRUST.outOfScope, 'eye-off'));
  return ui.card({ title: t('security.tm_trust'), en: t('security.tm_trust_en'), span: 12, cls: 'sec-tm', right: ui.weekChips(['W10', 'W11']), body });
}

export function buildSuccess(ctx) {
  const { ui } = ctx;
  const { h } = ui;
  const body = h('div', { class: 'sec-success' },
    h('p', { class: 'lead' }, tr(SUCCESS.lead)),
    h('ol', { class: 'sec-conds' }, SUCCESS.conditions.map((c, i) => h('li', { class: 'sec-cond' },
      h('span', { class: 'ix', 'aria-hidden': 'true' }, ui.icon('asterisk')),
      h('div', null, h('b', null, `${i + 1}. ${tr(c.name)}`), h('p', null, tr(c.detail)))))),
    h('div', { class: 'sec-success-f' },
      h('span', null, ui.icon('shield'), tr(SUCCESS.note)),
      h('span', { class: 'chk' }, ui.icon('check'), t('security.tm_success_check'))));
  return ui.card({ title: t('security.tm_success'), en: t('security.tm_success_en'), span: 12, cls: 'sec-tm sec-success-card', right: ui.weekChips(['W11', 'W12']), body });
}

export function buildLimits(ctx, { fixture = false } = {}) {
  const { ui } = ctx;
  const { h } = ui;
  const items = LIMITS.map((l) => h('li', null, ui.icon('info'), h('span', null, tr(l.text))));
  if (fixture) items.unshift(h('li', { class: 'fx' }, ui.icon('alert'), h('span', null, t('security.tm_limits_fixture'))));
  return ui.card({ title: t('security.tm_limits'), en: t('security.tm_limits_en'), span: 12, cls: 'sec-tm sec-limits', right: ui.weekChips(['W11', 'W12']), body: h('ul', { class: 'sec-limit-list' }, items) });
}
