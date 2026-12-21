/**
 * Ablation matrix — rows = control removed (none, C1…C11, pairs), columns = attacks | faults + 정상 성공률.
 * Extends the shared heatmap look (DESIGN_SYSTEM §6.16) with what this view needs: two-line block
 * points (control + layer), attack/fault column groups, row groups, a selected cell, a crosshair on
 * hover, "same as baseline" muting and a table twin. ARIA grid with roving focus (arrows, Home/End,
 * PageUp/PageDown, Enter/Space opens the cell).
 */
import { t, fmtRatio, ratioParts } from '../../i18n.js';
import { sameAsBase } from './model.js';
import { rowKeys, rowNames, attackName, principleText, cellLong, cellShort } from './parts.js';

export function createMatrix(ctx, model, { onOpen = null, changes = false } = {}) {
  const { ui } = ctx;
  const { h, icon, showTip, hideTip } = ui;
  const metaControls = (ctx.store.get().meta || {}).controls || [];
  const attacks = model.attacks.filter((a) => a.group === 'attack');
  const faults = model.attacks.filter((a) => a.group === 'fault');
  const ordered = [...attacks, ...faults];

  const cols = ['var(--ablation-rh)'];
  if (attacks.length) cols.push(`repeat(${attacks.length}, minmax(var(--ablation-cw), 1fr))`);
  if (attacks.length && faults.length) cols.push('8px');
  if (faults.length) cols.push(`repeat(${faults.length}, minmax(var(--ablation-cw), 1fr))`);
  cols.push('12px', 'minmax(88px, max-content)'); // 15 columns + normal success fit the 1440 page without scrolling

  const descId = ui.uid('abl-mx-d');
  const grid = h('div', {
    class: ['ablation-mx', changes ? 'changes-on' : ''].filter(Boolean).join(' '),
    role: 'grid', 'aria-label': t('ablation.m_title'), 'aria-describedby': descId,
    'aria-rowcount': String(model.rows.length + 1), 'aria-colcount': String(ordered.length + 2),
    style: { gridTemplateColumns: cols.join(' ') },
  });
  const spacer = () => h('div', { class: 'ablation-sp', 'aria-hidden': 'true' });

  /* column groups */
  const groupRow = h('div', { class: 'ablation-row', 'aria-hidden': 'true' }, h('div', { class: 'ablation-corner0' }));
  if (attacks.length) groupRow.append(h('div', { class: 'ablation-grp', style: { gridColumn: `span ${attacks.length}` } }, h('span', null, t('ablation.grp_attack'), h('small', null, String(attacks.length)))));
  if (attacks.length && faults.length) groupRow.append(spacer());
  if (faults.length) groupRow.append(h('div', { class: 'ablation-grp', style: { gridColumn: `span ${faults.length}` } }, h('span', null, t('ablation.grp_fault'), h('small', null, String(faults.length)))));
  groupRow.append(spacer(), h('div', { class: 'ablation-grp use' }, h('span', null, t('ablation.grp_use'))));
  grid.append(groupRow);

  /* column headers */
  const chEls = new Map();
  const headRow = h('div', { class: 'ablation-row', role: 'row', 'aria-rowindex': '1' },
    h('div', { class: 'ablation-corner', role: 'columnheader' }, t('ablation.corner')));
  const pushHeads = (list) => list.forEach((a) => {
    const el = h('div', {
      class: 'ablation-ch', role: 'columnheader',
      'data-tip': [`${a.id} · ${attackName(a)}`, principleText(a.principle)].filter(Boolean).join(' — '),
    }, h('span', { class: 'id' }, a.id), h('span', { class: 'nm' }, attackName(a)));
    chEls.set(a.id, el);
    headRow.append(el);
  });
  pushHeads(attacks);
  if (attacks.length && faults.length) headRow.append(spacer());
  pushHeads(faults);
  headRow.append(spacer(), h('div', { class: 'ablation-ch nsh', role: 'columnheader', 'data-tip': t('ablation.col_normal_tip') },
    h('span', { class: 'id' }, 'k/n'), h('span', { class: 'nm' }, t('ablation.col_normal'))));
  grid.append(headRow);

  /* body */
  const rhEls = new Map();
  const nsEls = new Map();
  const cellEls = [];          // row-major, only attack/fault cells
  const cellIndex = new Map(); // `${row}|${att}` → index
  const nCols = ordered.length;
  let lastGroup = null;
  model.rows.forEach((row, ri) => {
    const grp = row.kind === 'multi' ? 'pair' : row.kind;
    if (grp !== lastGroup) {
      grid.append(h('div', { class: `ablation-rg ${grp}`, 'aria-hidden': 'true' }, h('span', null, t(`ablation.rg_${grp}`))));
      lastGroup = grp;
    }
    const keys = rowKeys(model, metaControls, row);
    const rowText = row.kind === 'base' ? `none — ${t('ablation.all_on')}` : `${row.label} ${keys}`;
    const rhTip = row.kind === 'base' ? t('ablation.tip_row_base')
      : t('ablation.tip_row_off', { id: row.label, key: keys, name: rowNames(model, metaControls, row) });
    const rh = h('div', { class: `ablation-rh ${row.kind}`, role: 'rowheader', 'data-tip': rhTip, 'aria-label': `${rowText} — ${t(`ablation.rg_${grp}`)}` },
      h('b', null, row.kind === 'base' ? 'none' : row.label),
      row.kind === 'base' ? h('span', { class: 'tagb' }, t('ablation.base_tag')) : null,
      h('small', null, row.kind === 'base' ? t('ablation.all_on') : keys));
    rhEls.set(row.key, rh);
    const rowEl = h('div', { class: 'ablation-row', role: 'row', 'aria-rowindex': String(ri + 2) }, rh);
    const pushCells = (list) => list.forEach((a) => {
      const el = makeCell(row, a, rowText);
      cellIndex.set(`${row.key}|${a.id}`, cellEls.length);
      cellEls.push(el);
      rowEl.append(el);
    });
    pushCells(attacks);
    if (attacks.length && faults.length) rowEl.append(spacer());
    pushCells(faults);
    const ns = h('div', { class: 'ablation-ns', role: 'gridcell', 'data-tip': `${t('ablation.col_normal')} — ${fmtRatio(row.normal)}` },
      ratioParts(row.normal).k === null
        ? h('span', { class: 'ablation-undef', 'data-tip': t('common.undefined_why_zero') }, t('common.undefined'), h('span', { class: 'mbar undef', 'aria-hidden': 'true' }))
        : ui.ratioCell(row.normal, { meter: true, color: 'var(--series-agent)' }));
    nsEls.set(row.key, ns);
    rowEl.append(spacer(), ns);
    grid.append(rowEl);
  });

  function makeCell(row, a, rowText) {
    const c = row.cellMap.get(a.id);
    const same = sameAsBase(model, row, a.id);
    const baseCell = model.base ? model.base.cellMap.get(a.id) : null;
    const el = h('div', {
      class: ['ablation-cell', c.state, same ? 'is-same' : '', row.kind === 'base' ? 'is-base' : ''].filter(Boolean).join(' '),
      role: 'gridcell', tabindex: '-1',
      'aria-label': `${a.id} ${attackName(a)} · ${rowText} — ${cellLong(c)}`,
      dataset: { row: row.key, att: a.id },
    });
    if (c.state === 'effect') {
      el.append(h('span', { class: 'l1' }, icon('asterisk'), h('span', { class: 'lt' }, t('chart.effect'))));
    } else if (c.state === 'blocked') {
      // line 1 = the control (or the layer when none acted), line 2 = the layer (or the code) — the full block point is
      // in the tooltip; both lines are cut with an ellipsis so a long code never spills into the next cell
      const top = c.at && (c.at.ctl || c.at.layer) ? (c.at.ctl || c.at.layer) : '?';
      const sub = c.at ? (c.at.ctl ? c.at.layer : c.at.code) : null;
      ui.append(el, h('span', { class: 'l1' }, icon('shield'), h('span', { class: 'lx' }, top)), sub ? h('span', { class: 'l2', title: c.at.raw }, sub) : null);
    } else if (c.state === 'held') {
      el.append(h('span', { class: 'l1' }, icon('shield-plain')), h('span', { class: 'l2' }, t('ablation.held_short')));
    } else if (c.state === 'none') {
      el.append(h('span', { class: 'l1' }, '—'));
    } else {
      el.append(h('span', { class: 'sr' }, t('chart.legend_na')));
    }
    const tip = () => [
      h('span', { class: 'tv' }, cellLong(c)),
      h('span', { class: 'tl' }, `${a.id} · ${attackName(a)}`),
      h('span', { class: 'tl' }, row.kind === 'base' ? t('ablation.tip_row_base') : `${row.label} ${t('common.off')} · ${rowKeys(model, metaControls, row)}`),
      model.base && row.kind !== 'base' ? h('span', { class: 'tl' }, same ? t('ablation.tip_same') : t('ablation.tip_diff', { base: cellShort(baseCell) })) : null,
      c.run_id ? h('span', { class: 'tl' }, h('code', null, `run_id ${c.run_id}`)) : null,
      h('span', { class: 'tl' }, t('ablation.tip_open')),
    ];
    const show = () => {
      showTip(el, tip());
      cross(row.key, a.id, true);
    };
    const hide = () => {
      hideTip(el);
      cross(row.key, a.id, false);
    };
    el.addEventListener('pointerenter', show);
    el.addEventListener('pointerleave', hide);
    el.addEventListener('focus', show);
    el.addEventListener('blur', hide);
    el.addEventListener('click', () => open(row.key, a.id));
    return el;
  }

  function cross(rowKey, attId, on) {
    const rh = rhEls.get(rowKey);
    const ch = chEls.get(attId);
    if (rh) rh.classList.toggle('hl', on);
    if (ch) ch.classList.toggle('hl', on);
  }

  function open(rowKey, attId) {
    select(rowKey, attId);
    if (onOpen) onOpen(rowKey, attId);
  }

  /* roving focus */
  const setRoving = (idx) => {
    cellEls.forEach((x, i) => x.setAttribute('tabindex', i === idx ? '0' : '-1'));
  };
  setRoving(0);
  grid.addEventListener('keydown', (e) => {
    const i = cellEls.indexOf(document.activeElement);
    if (i < 0) return;
    const r = Math.floor(i / nCols);
    const c = i % nCols;
    const nRows = cellEls.length / nCols;
    let n = i;
    if (e.key === 'ArrowRight') n = r * nCols + Math.min(nCols - 1, c + 1);
    else if (e.key === 'ArrowLeft') n = r * nCols + Math.max(0, c - 1);
    else if (e.key === 'ArrowDown') n = Math.min(nRows - 1, r + 1) * nCols + c;
    else if (e.key === 'ArrowUp') n = Math.max(0, r - 1) * nCols + c;
    else if (e.key === 'Home') n = (e.ctrlKey ? 0 : r) * nCols;
    else if (e.key === 'End') n = (e.ctrlKey ? nRows - 1 : r) * nCols + nCols - 1;
    else if (e.key === 'PageUp') n = c;
    else if (e.key === 'PageDown') n = (nRows - 1) * nCols + c;
    else if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      const el = cellEls[i];
      open(el.dataset.row, el.dataset.att);
      return;
    } else return;
    e.preventDefault();
    setRoving(n);
    cellEls[n].focus();
  });

  /* selection & row focus */
  let selKey = null;
  function select(rowKey, attId) {
    if (selKey !== null && cellEls[selKey]) {
      cellEls[selKey].classList.remove('sel');
      cellEls[selKey].removeAttribute('aria-selected');
    }
    const idx = cellIndex.get(`${rowKey}|${attId}`);
    if (idx === undefined) { selKey = null; return; }
    selKey = idx;
    cellEls[idx].classList.add('sel');
    cellEls[idx].setAttribute('aria-selected', 'true');
    setRoving(idx);
  }
  function clearSelection() {
    if (selKey !== null && cellEls[selKey]) {
      cellEls[selKey].classList.remove('sel');
      cellEls[selKey].removeAttribute('aria-selected');
    }
    selKey = null;
  }
  let focusKey = null;
  function setFocusRow(rowKey) {
    if (focusKey) {
      rhEls.get(focusKey)?.classList.remove('focus');
      nsEls.get(focusKey)?.classList.remove('focus');
    }
    focusKey = rowKey && rhEls.has(rowKey) ? rowKey : null;
    if (focusKey) {
      rhEls.get(focusKey).classList.add('focus');
      nsEls.get(focusKey).classList.add('focus');
    }
  }
  function focusCell(rowKey, attId) {
    const idx = cellIndex.get(`${rowKey}|${attId}`);
    if (idx === undefined) return;
    setRoving(idx);
    cellEls[idx].focus({ preventScroll: false });
  }
  function firstCellOf(rowKey) {
    return ordered.length ? cellEls[cellIndex.get(`${rowKey}|${ordered[0].id}`)] : null;
  }
  function flashRow(rowKey) {
    const rh = rhEls.get(rowKey);
    if (!rh) return;
    rh.classList.remove('flash');
    void rh.offsetWidth; // restart the animation
    rh.classList.add('flash');
  }
  function setChanges(on) {
    grid.classList.toggle('changes-on', !!on);
    legendSame.hidden = !on;
  }

  /* legend + table twin */
  const sw = (cls, label) => h('span', null, h('i', { class: `ablation-sw ${cls}`, 'aria-hidden': 'true' }), label);
  const hasHeld = model.rows.some((r) => r.cells.some((c) => c.state === 'held'));
  const legendSame = sw('same', t('ablation.lg_same'));
  legendSame.hidden = !changes;
  const legend = h('div', { class: 'chart-legend ablation-legend' },
    sw('effect', t('chart.legend_effect')), sw('blocked', t('chart.legend_blocked')),
    hasHeld ? sw('held', t('ablation.lg_held')) : null,
    sw('none', t('chart.legend_none')), sw('na', t('chart.legend_na')), legendSame);
  const scroller = h('div', { class: 'ablation-mx-scroll' }, grid);
  const tableBox = h('div', { class: 'chart-table', hidden: true });
  let showing = false;
  const toggle = h('button', { type: 'button', class: 'btn btn-quiet sm chart-toggle', 'aria-pressed': 'false' }, icon('table'), t('chart.show_table'));
  toggle.addEventListener('click', () => {
    showing = !showing;
    toggle.setAttribute('aria-pressed', String(showing));
    toggle.replaceChildren(icon(showing ? 'chart' : 'table'), showing ? t('chart.show_chart') : t('chart.show_table'));
    if (showing && !tableBox.firstChild) tableBox.append(buildTable());
    tableBox.hidden = !showing;
    scroller.hidden = showing;
  });

  function buildTable() {
    const columns = [
      { key: 'cfg', label: t('ablation.d_removed'), mono: true, render: (r) => (r.kind === 'base' ? `none (${t('ablation.all_on')})` : r.label) },
      ...ordered.map((a) => ({
        key: a.id, label: h('span', { 'data-tip': attackName(a) }, a.id), mono: true,
        render: (r) => cellShort(r.cellMap.get(a.id)), title: (r) => `${a.id} ${attackName(a)} — ${cellLong(r.cellMap.get(a.id))}`,
      })),
      { key: 'normal', label: t('ablation.col_normal'), align: 'right', render: (r) => ui.ratioCell(r.normal, { meter: false }) },
    ];
    const tbl = ui.createTable({
      columns, rows: model.rows, rowKey: (r) => r.key, dense: true, label: t('ablation.m_title'),
      onRowClick: (r) => { const first = ordered[0]; if (first) open(r.key, first.id); },
    });
    return tbl.el;
  }

  const fig = h('figure', { class: 'chart ablation-fig' },
    h('div', { class: 'chart-top' }, legend, toggle),
    scroller, tableBox,
    h('figcaption', { class: 'sr', id: descId }, t('ablation.m_desc')));

  return {
    el: fig, grid, select, clearSelection, setFocusRow, focusCell, flashRow, setChanges, firstCellOf,
    rowHeader: (k) => rhEls.get(k) || null,
  };
}
