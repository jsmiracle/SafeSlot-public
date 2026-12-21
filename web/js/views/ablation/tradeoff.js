/**
 * Usefulness vs safety (dataviz: one series → no legend box, numbered markers + key list carry identity).
 *   x = attacks/faults with a real effect in that configuration (0…N, full domain, integer ticks)
 *   y = normal success rate 0–100 % (k/n in the tooltip, key and table)
 * Configurations with an identical outcome share one marker (no fake jitter); the key lists them.
 * Rows whose normal success is undefined are not plotted — they are listed as "정의되지 않음".
 * Markers: r = 11 (≥ 8px), 2px surface ring, 32px hit target, roving keyboard focus, hover = focus tooltip.
 */
import { t, fmtRatio, getLang } from '../../i18n.js';
import { tradeoffGroups, normalPct } from './model.js';
import { rowKeys, rowNames } from './parts.js';

const H = 300;

export function createTradeoff(ctx, model, { onPickRow = null } = {}) {
  const { ui } = ctx;
  const { h, s, icon, showTip, hideTip } = ui;
  const metaControls = (ctx.store.get().meta || {}).controls || [];
  const { groups, undef } = tradeoffGroups(model);
  const nAtt = model.attacks.length;
  const basePct = model.base ? normalPct(model.base) : null;
  const titleId = ui.uid('abl-tr-t');
  const descId = ui.uid('abl-tr-d');

  const cfgLabel = (r) => (r.kind === 'base' ? 'none' : r.label);
  const headText = (g) => t('ablation.c_head', { e: g.x, n: nAtt, r: fmtRatio(g.rows[0].normal) });
  const deltaText = (pct) => {
    if (basePct === null || pct === null) return null;
    const d = pct - basePct;
    if (Math.abs(d) < 1e-9) return t('ablation.c_delta_same');
    return t(d > 0 ? 'ablation.c_delta_up' : 'ablation.c_delta_down', { d: Math.abs(d).toFixed(1) });
  };
  const describeRows = (rows) => rows.map((r) => (r.kind === 'base' ? `none (${t('ablation.all_on')})` : `${r.label} ${rowKeys(model, metaControls, r)}`)).join(' · ');

  /* key list */
  const keyItems = new Map();
  const keyList = h('ol', { class: 'ablation-tr-key', 'aria-label': t('ablation.c_key') }, groups.map((g) => {
    const li = h('li', { dataset: { n: String(g.n) } },
      h('span', { class: `ablation-tr-num${g.hasBase ? ' base' : ''}`, 'aria-hidden': 'true' }, String(g.n)),
      h('div', { class: 'body' },
        h('div', { class: 'hd' }, h('b', null, headText(g)), deltaText(g.y) ? h('span', { class: 'delta' }, deltaText(g.y)) : null),
        h('div', { class: 'cfgs' }, g.rows.map((r) => h('button', {
          type: 'button', class: `ablation-tr-chip${r.kind === 'base' ? ' base' : ''}`,
          'data-tip': `${t('ablation.c_pick', { id: cfgLabel(r) })} — ${r.kind === 'base' ? t('ablation.tip_row_base') : rowNames(model, metaControls, r)}`,
          onClick: () => onPickRow && onPickRow(r.key),
        }, cfgLabel(r), r.kind === 'base' ? h('small', null, t('ablation.base_tag')) : null)))));
    li.addEventListener('pointerenter', () => mark(g.n, true));
    li.addEventListener('pointerleave', () => mark(g.n, false));
    keyItems.set(g.n, li);
    return li;
  }));
  const undefBox = undef.length
    ? h('p', { class: 'ablation-tr-undef' }, icon('info'), `${t('ablation.c_undef')}: `,
      undef.map((r, i) => [i ? ' · ' : null, h('code', null, cfgLabel(r))]), ` — ${t('common.undefined')}`)
    : null;

  /* readings derived from the rows */
  const readings = [];
  if (basePct !== null) {
    const others = model.rows.filter((r) => r.kind !== 'base');
    const up = others.filter((r) => { const p = normalPct(r); return p !== null && p > basePct + 1e-9; });
    const down = others.filter((r) => { const p = normalPct(r); return p !== null && p < basePct - 1e-9; });
    readings.push(up.length ? t('ablation.c_cost', { ids: up.map(cfgLabel).join(', ') }) : t('ablation.c_nocost'));
    if (down.length) readings.push(t('ablation.c_drop', { ids: down.map(cfgLabel).join(', ') }));
  }
  // Placeholder data must never read like a finding: every derived sentence says it came from example data.
  if (model.fixture) for (let i = 0; i < readings.length; i += 1) readings[i] = `${t('ablation.fx_prefix')} ${readings[i].charAt(0).toLocaleLowerCase(getLang())}${readings[i].slice(1)}`;

  /* plot */
  const plot = h('div', { class: 'chart-plot ablation-tr-plot' });
  let markEls = new Map();
  let lastW = 0;
  let selected = null;

  function mark(n, on) {
    const g = markEls.get(n);
    if (g) g.classList.toggle('on', on || selected === n);
    const li = keyItems.get(n);
    if (li) li.classList.toggle('hl', on || selected === n);
  }

  function draw(W) {
    const padL = 46;
    const padR = 18;
    const padT = 38;
    const padB = 46;
    const innerL = padL + 16;
    const innerR = W - padR - 16;
    const xMax = Math.max(1, nAtt);
    const sx = (x) => innerL + (x / xMax) * (innerR - innerL);
    const sy = (p) => padT + (1 - p / 100) * (H - padT - padB);
    const svg = s('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: 'group', 'aria-labelledby': titleId, 'aria-describedby': descId });
    svg.append(s('title', { id: titleId }, t('ablation.c_title')), s('desc', { id: descId }, t('ablation.c_desc')));
    for (const tk of [0, 25, 50, 75, 100]) {
      const y = sy(tk);
      svg.append(s('line', { class: tk === 0 ? 'base' : 'grid', x1: padL, x2: W - padR, y1: y, y2: y }),
        s('text', { x: padL - 8, y: y + 4, 'text-anchor': 'end' }, `${tk}%`));
    }
    const unit = (innerR - innerL) / xMax;
    const step = unit >= 24 ? 1 : unit >= 12 ? 2 : 5;
    for (let x = 0; x <= xMax; x += step) {
      const X = sx(x);
      svg.append(s('line', { class: 'grid', x1: X, x2: X, y1: padT, y2: H - padB }),
        s('text', { x: X, y: H - padB + 16, 'text-anchor': 'middle' }, String(x)));
    }
    svg.append(s('line', { class: 'base', x1: padL, x2: padL, y1: padT, y2: H - padB }));
    svg.append(s('text', { class: 'lbl', x: padL, y: 12, 'text-anchor': 'start' }, t('ablation.c_y')),
      s('text', { class: 'lbl', x: W - padR, y: H - 8, 'text-anchor': 'end' }, t('ablation.c_x', { n: nAtt })));

    markEls = new Map();
    const placed = [];
    for (const g of groups) {
      const tx = sx(g.x);
      const ty = sy(g.y);
      let cx = tx;
      let cy = ty;
      let tries = 0;
      while (placed.some((p) => Math.hypot(p.x - cx, p.y - cy) < 24) && tries < 8) {
        tries += 1;
        cx = tx + (tries % 2 ? 1 : -1) * Math.ceil(tries / 2) * 13;
      }
      placed.push({ x: cx, y: cy });
      const label = `${g.n}: ${headText(g)} — ${describeRows(g.rows)}`;
      const grp = s('g', { class: 'ablation-tr-pt', role: 'img', 'aria-label': label, tabindex: '-1', 'data-n': String(g.n) });
      grp.append(s('circle', { class: 'hit', cx, cy, r: 16 }));
      if (cx !== tx) grp.append(s('line', { class: 'lead', x1: tx, y1: ty, x2: cx, y2: cy }), s('circle', { class: 'true-pos', cx: tx, cy: ty, r: 2.5 }));
      if (g.hasBase) grp.append(s('circle', { class: 'base-ring', cx, cy, r: 15 }));
      grp.append(s('circle', { class: 'mk', cx, cy, r: 11 }), s('text', { class: 'mk-n', x: cx, y: cy + 4, 'text-anchor': 'middle' }, String(g.n)));
      const tip = () => [
        h('span', { class: 'tv' }, headText(g)),
        h('span', { class: 'tl' }, describeRows(g.rows)),
        deltaText(g.y) ? h('span', { class: 'tl' }, deltaText(g.y)) : null,
      ];
      grp.addEventListener('pointerenter', () => { showTip(grp, tip()); mark(g.n, true); });
      grp.addEventListener('pointerleave', () => { hideTip(grp); mark(g.n, false); });
      grp.addEventListener('focus', () => { showTip(grp, tip()); mark(g.n, true); });
      grp.addEventListener('blur', () => { hideTip(grp); mark(g.n, false); });
      grp.addEventListener('click', () => pick(g.n));
      markEls.set(g.n, grp);
      svg.append(grp);
    }
    const list = [...markEls.values()];
    if (list[0]) list[0].setAttribute('tabindex', '0');
    svg.addEventListener('keydown', (e) => {
      const i = list.indexOf(document.activeElement);
      if (i < 0) return;
      let n = i;
      if (e.key === 'ArrowRight' || e.key === 'ArrowDown') n = Math.min(list.length - 1, i + 1);
      else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') n = Math.max(0, i - 1);
      else if (e.key === 'Home') n = 0;
      else if (e.key === 'End') n = list.length - 1;
      else if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        pick(Number(list[i].dataset.n), { focusKey: true });
        return;
      } else return;
      e.preventDefault();
      list.forEach((m) => m.setAttribute('tabindex', '-1'));
      list[n].setAttribute('tabindex', '0');
      list[n].focus();
    });
    if (selected) mark(selected, true);
    return svg;
  }

  function pick(n, { focusKey = false } = {}) {
    const prev = selected;
    selected = prev === n ? null : n;
    if (prev) mark(prev, false);
    if (selected) mark(selected, true);
    const li = keyItems.get(n);
    if (li && selected) {
      li.scrollIntoView({ block: 'nearest', behavior: ui.reducedMotion() ? 'auto' : 'smooth' });
      if (focusKey) li.querySelector('button')?.focus();
    }
  }

  const ro = new ResizeObserver(() => {
    if (!plot.isConnected) {
      if (lastW) ro.disconnect(); // detached by a re-render
      return;
    }
    const w = Math.floor(plot.clientWidth);
    if (!w || w === lastW) return;
    lastW = w;
    plot.replaceChildren(draw(w));
  });
  ro.observe(plot);
  ctx.onCleanup(() => ro.disconnect());

  /* table twin */
  const tableBox = h('div', { class: 'chart-table', hidden: true });
  const layout = h('div', { class: 'ablation-tr-layout' }, plot, h('div', { class: 'ablation-tr-side' }, h('h3', { class: 'ablation-tr-kh' }, t('ablation.c_key')), keyList, undefBox,
    h('p', { class: 'ablation-tr-ring' }, h('span', { class: 'ablation-tr-num base', 'aria-hidden': 'true' }), t('ablation.c_base_ring'))));
  let showing = false;
  const toggle = h('button', { type: 'button', class: 'btn btn-quiet sm chart-toggle', 'aria-pressed': 'false' }, icon('table'), t('chart.show_table'));
  toggle.addEventListener('click', () => {
    showing = !showing;
    toggle.setAttribute('aria-pressed', String(showing));
    toggle.replaceChildren(icon(showing ? 'chart' : 'table'), showing ? t('chart.show_chart') : t('chart.show_table'));
    if (showing && !tableBox.firstChild) tableBox.append(buildTable());
    tableBox.hidden = !showing;
    layout.hidden = showing;
  });
  const numOf = new Map();
  groups.forEach((g) => g.rows.forEach((r) => numOf.set(r.key, g.n)));
  function buildTable() {
    return ui.createTable({
      dense: true, label: t('ablation.c_title'), rows: model.rows, rowKey: (r) => r.key,
      onRowClick: (r) => onPickRow && onPickRow(r.key),
      columns: [
        { key: 'n', label: t('ablation.c_col_pt'), align: 'right', mono: true, render: (r) => (numOf.has(r.key) ? String(numOf.get(r.key)) : '—') },
        { key: 'cfg', label: t('ablation.c_col_cfg'), mono: true, render: (r) => (r.kind === 'base' ? `none (${t('ablation.all_on')})` : r.label) },
        { key: 'eff', label: t('ablation.c_col_eff'), align: 'right', mono: true, render: (r) => `${r.effects.length}/${nAtt}` },
        { key: 'ids', label: t('ablation.c_col_effids'), mono: true, wrap: true, render: (r) => (r.effects.length ? r.effects.join(', ') : '—') },
        { key: 'norm', label: t('ablation.c_col_norm'), align: 'right', mono: true, render: (r) => fmtRatio(r.normal) },
        { key: 'delta', label: t('ablation.c_col_delta'), align: 'right', render: (r) => deltaText(normalPct(r)) || '—' },
      ],
    }).el;
  }

  const fig = h('figure', { class: 'chart ablation-tr' },
    h('div', { class: 'chart-top' }, h('span', { class: 'ablation-tr-goal' }, icon('target'), t('ablation.c_goal')), toggle),
    layout, tableBox,
    readings.length ? h('ul', { class: 'ablation-readings' }, readings.map((x) => h('li', null, icon('info'), h('span', null, x)))) : null,
    h('figcaption', { class: 'sr' }, `${t('ablation.c_title')} — ${t('ablation.c_desc')}`));
  return { el: fig };
}
