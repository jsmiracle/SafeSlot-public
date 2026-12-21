/**
 * Reading guide "어떤 통제가 어떤 공격을 막는가" — read off the matrix, never typed by hand:
 *   · per attack: the defence chain (all ON → remove the blocker → remove that pair …) and its depth
 *   · per control: which columns it blocks first, what breaks without it, who takes over, pair rows
 * Every chip opens the cell it was read from.
 */
import { t } from '../../i18n.js';
import { chainFor, chainSummary, roleOf } from './model.js';
import { ctlInfo, attackName, principleText, cellLong, miniCell } from './parts.js';

export function createGuide(ctx, model, { onOpenCell = null } = {}) {
  const { ui } = ctx;
  const { h, icon } = ui;
  const metaControls = (ctx.store.get().meta || {}).controls || [];
  const open = (rowKey, attId) => () => onOpenCell && onOpenCell(rowKey, attId);
  /** Removed set in matrix order (C1+C8, not C8+C1) so it matches the row label. */
  const offLabel = (st) => (st.row && st.row.kind !== 'base' ? st.row.label
    : [...st.off].sort((x, y) => Number(x.replace(/\D/g, '')) - Number(y.replace(/\D/g, ''))).join('+'));

  function summaryBadge(sum) {
    switch (sum.kind) {
      case 'hole': return ui.semChip('effect', t('ablation.g_hole'), { icon: 'asterisk' });
      case 'noprop': return ui.semChip('neutral', t('ablation.g_noprop'), { icon: 'minus' });
      case 'broken': return ui.semChip('blocked', t('ablation.g_depth', { n: sum.layers }), { icon: 'layers' });
      case 'deep': return ui.semChip('blocked', t('ablation.g_depth_more', { n: sum.layers }), { icon: 'layers', title: t('ablation.g_depth_more_tip') });
      default: return ui.semChip('neutral', t('chart.legend_na'), { icon: 'info' });
    }
  }

  function attackPanel() {
    return h('ol', { class: 'ablation-chains' }, model.attacks.map((a) => {
      const steps = chainFor(model, a.id);
      const links = [];
      steps.forEach((st, i) => {
        if (i) links.push(h('span', { class: 'arr', 'aria-hidden': 'true' }, icon('chev')));
        const label = st.off.length ? t('ablation.g_off', { ids: offLabel(st) }) : t('ablation.g_all_on');
        if (st.missing) links.push(miniCell(ui, null, { label, tip: t('ablation.g_untested_tip') }));
        else links.push(miniCell(ui, st.cell, { label, onClick: open(st.row.key, a.id), tip: `${label} — ${cellLong(st.cell)}` }));
      });
      return h('li', null,
        h('div', { class: 'hd' },
          h('code', { class: 'kv' }, h('b', null, a.id)),
          h('b', { class: 'nm' }, attackName(a)),
          a.principle ? h('span', { class: 'pr' }, principleText(a.principle)) : null,
          h('span', { class: 'bd' }, summaryBadge(chainSummary(steps)))),
        h('div', { class: 'chain' }, links));
    }));
  }

  const atChip = (attId, kind, rowKey, extra = null) => {
    const a = model.attackById.get(attId);
    return h('button', {
      type: 'button', class: `ablation-atc ${kind}`, onClick: open(rowKey, attId),
      'data-tip': `${attId} ${a ? attackName(a) : ''}${extra ? ` → ${extra}` : ''}`,
    }, kind === 'effect' ? icon('asterisk') : kind === 'blocked' ? icon('shield') : null, attId, extra ? h('small', null, `→ ${extra}`) : null);
  };

  function controlPanel() {
    const ids = model.controls.length ? model.controls.map((c) => c.id) : model.controlIds;
    return h('ol', { class: 'ablation-roles' }, ids.map((id) => {
      const r = roleOf(model, id);
      const info = ctlInfo(model, metaControls, id) || {};
      let badge;
      if (!r.tested) badge = ui.semChip('neutral', t('ablation.r_badge_untested'), { icon: 'info' });
      else if (r.sole.length) badge = ui.semChip('effect', t('ablation.r_badge_sole', { n: r.sole.length }), { icon: 'asterisk' });
      else if (r.primary.length) badge = ui.semChip('blocked', t('ablation.r_badge_redundant'), { icon: 'layers' });
      else badge = ui.semChip('neutral', t('ablation.r_badge_backup'), { icon: 'shield-plain' });
      const lines = [];
      const line = (label, ...content) => lines.push(h('div', { class: 'ln' }, h('span', { class: 'k' }, label), h('span', { class: 'v' }, ...content)));
      if (r.primary.length) line(t('ablation.r_primary'), r.primary.map((x) => atChip(x, 'blocked', 'none')));
      if (r.tested) {
        line(t('ablation.r_sole'), r.sole.length ? r.sole.map((x) => atChip(x, 'effect', id)) : h('span', { class: 'muted' }, t('ablation.k_none')));
        if (r.backups.length) line(t('ablation.r_backup'), r.backups.map((b) => atChip(b.attack, 'moved', id, b.at)));
      }
      r.pairs.forEach((p) => line(`${t('ablation.r_pairs')} ${p.key}`, p.effects.length
        ? p.effects.map((x) => atChip(x, 'effect', p.key))
        : h('span', { class: 'muted' }, t('ablation.k_none'))));
      if (!r.primary.length && !r.sole.length) lines.push(h('p', { class: 'idle' }, t('ablation.r_idle')));
      return h('li', null,
        h('div', { class: 'hd' }, ui.controlBadge(id), h('code', { class: 'key' }, info.key || ''), h('b', { class: 'nm' }, info.name_ko ? ctx.i18n.tr(info) : ''),
          h('span', { class: 'bd' }, badge)),
        lines);
    }));
  }

  const tb = ui.tabs({
    ariaLabel: t('ablation.g_title'), value: 'abl-g-attack',
    tabs: [
      { id: 'abl-g-attack', label: t('ablation.g_tab_attack'), panel: attackPanel },
      { id: 'abl-g-control', label: t('ablation.g_tab_control'), panel: controlPanel },
    ],
  });
  return h('div', { class: 'ablation-guide' },
    h('p', { class: 'ablation-note' }, icon('info'), t('ablation.g_intro')),
    model.fixture ? ui.notice(t('ablation.g_fixture'), { kind: 'warn' }) : null,
    tb.el);
}
