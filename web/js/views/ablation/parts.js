/**
 * Small rendering helpers shared by the ablation matrix, drawer, chart and reading guide.
 * All data strings go in through textContent (ui.h); ids and layer names stay verbatim.
 */
import { t, tr, getLang } from '../../i18n.js';
import { PRINCIPLE_KEYS } from './strings.js';

/** Control info: results file names first, then /api/meta (layer, protects, lecture basis). */
export function ctlInfo(model, metaControls, id) {
  const fromRes = model.ctlInfo.get(id) || null;
  const fromMeta = (metaControls || []).find((c) => c.id === id) || null;
  if (!fromRes && !fromMeta) return null;
  return { ...(fromMeta || {}), ...(fromRes || {}) };
}

/** 'host_acl' for C1, 'host_acl+server_auth' for C1+C2, '' for none. */
export function rowKeys(model, metaControls, row) {
  return row.ids.map((id) => (ctlInfo(model, metaControls, id) || {}).key || '?').join('+');
}

/** Localised name(s) of the removed control(s). */
export function rowNames(model, metaControls, row) {
  return row.ids.map((id) => tr(ctlInfo(model, metaControls, id) || { name_ko: id })).join(' + ');
}

/** W11 principle term (verbatim Korean) plus the Russian gloss in RU. */
export function principleText(p) {
  if (!p) return '';
  const key = PRINCIPLE_KEYS[p];
  const gloss = key && getLang() === 'ru' ? t(`ablation.${key}`) : '';
  return gloss ? `${p} · ${gloss}` : p;
}

export const attackName = (a) => (a ? tr(a) || a.id : '');

/** Short cell text for tables and chips: '✱ 효과' · 'policy·C1' · '—' · '미실행'. */
export function cellShort(cell) {
  if (!cell) return t('chart.legend_na');
  switch (cell.state) {
    case 'effect': return `✱ ${t('chart.effect')}`;
    case 'blocked': return cell.at ? cell.at.raw : t('chart.blocked_short');
    case 'held': return t('ablation.held_short');
    case 'none': return '—';
    default: return t('chart.legend_na');
  }
}

/** One-line state explanation (tooltip / drawer verdict). */
export function cellLong(cell) {
  if (!cell) return t('ablation.st_na');
  if (cell.state === 'blocked') return t('ablation.st_blocked', { at: cell.at ? cell.at.raw : '?' });
  return t(`ablation.st_${cell.state}`);
}

const STATE_ICON = { effect: 'asterisk', blocked: 'shield', held: 'shield-plain', none: 'minus' };

/**
 * Mini state cell (same colours as the matrix) used in strips and chains. As a button when onClick is set.
 * opts: { label (prefix text), current, onClick, tip }
 */
export function miniCell(ui, cell, { label = null, current = false, onClick = null, tip = null } = {}) {
  const { h, icon } = ui;
  const st = cell ? cell.state : 'na';
  const inner = [];
  if (STATE_ICON[st]) inner.push(icon(STATE_ICON[st]));
  inner.push(h('span', { class: 'ablation-mini-v' }, st === 'effect' ? t('chart.effect') : st === 'blocked' ? (cell.at ? cell.at.raw : '') : st === 'held' ? t('ablation.held_short') : st === 'none' ? '—' : t('ablation.g_untested')));
  const attrs = {
    class: ['ablation-mini', st, current ? 'cur' : ''].filter(Boolean).join(' '),
    'data-tip': tip || cellLong(cell),
    'aria-current': current ? 'true' : null,
  };
  const body = [label ? h('span', { class: 'ablation-mini-lb' }, label) : null, h('span', { class: 'ablation-mini-sw' }, inner)];
  if (!onClick) return h('span', attrs, body);
  return h('button', { ...attrs, type: 'button', onClick }, body);
}
