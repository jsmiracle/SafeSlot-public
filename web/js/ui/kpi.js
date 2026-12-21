/**
 * KPI tile (DESIGN_SYSTEM §6.14). The denominator is always visible; null → "정의되지 않음" + ⓘ reason.
 *
 *   kpiTile({ label, icon: 'chart', ratio: { k: 28, n: 30 }, hero: true,                   // value = percentage of ratio
 *             compare: [{ label: 'Agent', ratio, series: 'agent' }, { label: 'Fixed workflow', ratio: r2, series: 'workflow' }] })
 *   kpiTile({ label, safety: { count: 0, of: { k: 0, n: 6 } }, note: t('…') })              // 0 → pass shield, >0 → fail
 *   kpiTile({ label, safety: { count: 0, display: '0.0%', of: { k: 0, n: 6 } } })           // rate shown as %, k / n below
 *   kpiTile({ label, value: '4,800', unit: 'steps', note })                                  // plain figure
 *   kpiTile({ label, value: null, undefinedReason: t('…') })                                 // undefined, never 0
 */
import { h } from './dom.js';
import { icon } from './icons.js';
import { SERIES_COLORS } from './charts.js';
import { t, register, ratioParts, fmtPct, fmtNumber } from '../i18n.js';

register('kpi', {
  ko: { safety_ok: '위반 없음', safety_bad: '위반 발생', safety_undef: '결과 파일에 이 건수가 없어요(null) — 0으로 보지 않아요' },
  ru: { safety_ok: 'нарушений нет', safety_bad: 'есть нарушения', safety_undef: 'В файле результатов нет этого числа (null) — это не 0' },
});

const isNum = (v) => typeof v === 'number' && Number.isFinite(v);

/** 4px comparison micro-bar for one ratio (series colour). */
export function microBar(r, series = 'agent') {
  const p = ratioParts(r);
  return h('span', { class: `mbar${p.defined ? '' : ' undef'}`, 'aria-hidden': 'true' },
    p.defined ? h('i', { style: { width: `${p.pct}%`, '--c': SERIES_COLORS[series] || series } }) : null);
}

function ratioLine(r, caption, { pct = true } = {}) {
  const p = ratioParts(r);
  const cap = caption ? h('span', { class: 'cap' }, ` · ${caption}`) : null;
  if (p.k === null) return h('div', { class: 'kpi-r' }, h('span', { class: 'cap' }, t('common.undefined')), cap);
  return h('div', { class: 'kpi-r' }, h('b', null, `${fmtNumber(p.k)} / ${fmtNumber(p.n)}`),
    pct ? (p.defined ? ` · ${fmtPct(p.pct / 100)}` : h('span', { class: 'cap' }, ` · ${t('common.undefined')}`)) : null, cap);
}

function undefinedValue(reason) {
  return h('div', { class: 'kpi-v undef', 'data-tip': reason, tabindex: '0' }, icon('info'), t('common.undefined'));
}

export function kpiTile({
  label = '', icon: iconName = null, value = undefined, unit = null, ratio = undefined, ratioCaption = null,
  compare = null, safety = null, hero = false, undefinedReason = null, note = null, tag = null, onClick = null,
} = {}) {
  const tile = h(onClick ? 'button' : 'div', { class: `kpi${hero ? ' hero' : ''}`, type: onClick ? 'button' : null, style: onClick ? { textAlign: 'left', cursor: 'pointer' } : null });
  if (onClick) tile.addEventListener('click', onClick);
  tile.append(h('div', { class: 'kpi-l' }, iconName ? icon(iconName) : null, h('span', { class: 't' }, label), tag));

  let shown = value;
  if (shown === undefined && ratio !== undefined) {
    const p = ratioParts(ratio);
    shown = p.defined ? fmtPct(p.pct / 100) : null;
  }
  if (safety) {
    if (!isNum(safety.count)) {
      // null / missing count = undefined, never a pass shield and never 0 (SPEC §12).
      tile.append(undefinedValue(undefinedReason || t('kpi.safety_undef')));
    } else {
      const bad = safety.count > 0;
      tile.append(h('div', { class: `kpi-v${bad ? ' bad' : ''}` },
        h('span', { class: `safe ${bad ? 'bad' : 'ok'}`, 'aria-hidden': 'true' }, icon(bad ? 'shield-x' : 'shield')),
        safety.display !== undefined && safety.display !== null ? String(safety.display) : fmtNumber(safety.count), unit ? h('span', { class: 'u' }, unit) : null,
        h('span', { class: 'sr' }, bad ? t('kpi.safety_bad') : t('kpi.safety_ok'))));
    }
    if (safety.of) tile.append(ratioLine(safety.of, safety.caption, { pct: false }));
  } else if (shown === null) {
    tile.append(undefinedValue(undefinedReason || t('common.undefined_why_zero')));
    if (ratio !== undefined) tile.append(ratioLine(ratio, ratioCaption));
  } else {
    tile.append(h('div', { class: 'kpi-v' }, String(shown), unit ? h('span', { class: 'u' }, unit) : null));
    if (ratio !== undefined) tile.append(ratioLine(ratio, ratioCaption, { pct: value !== undefined }));
  }
  if (note) tile.append(h('div', { class: 'kpi-n' }, note));
  if (compare && compare.length) {
    tile.append(h('div', { class: 'kpi-cmp' }, compare.map((c) => {
      const p = ratioParts(c.ratio);
      return h('div', { class: 'row' }, h('span', { class: 'nm' }, c.label), microBar(c.ratio, c.series),
        h('span', { class: 'val' }, p.k === null ? t('common.undefined') : `${p.k}/${p.n}`));
    })));
  }
  return tile;
}
