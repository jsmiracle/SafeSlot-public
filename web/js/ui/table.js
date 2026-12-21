/**
 * Data table (DESIGN_SYSTEM §6.15): sticky header, right-aligned tabular numbers, sortable headers
 * (aria-sort), keyboard rows (↑/↓/Home/End move, Enter/Space open), click → onRowClick.
 *
 *   const tbl = createTable({
 *     columns: [
 *       { key: 'case_id', label: t('eval.col_case'), mono: true, sortable: true },
 *       { key: 'pass', label: 'k/n', align: 'right', sortValue: (r) => r.k / r.n, render: (r) => ratioCell(r.ratio) },
 *     ],
 *     rows, rowKey: (r) => r.case_id, onRowClick: (row, tr) => openDrawer(…),
 *     sort: { key: 'case_id', dir: 'asc' }, dense: false, empty: { title, body }, caption: t('…'),
 *   });
 *   host.append(tbl.el);  tbl.setRows(next);  tbl.select(key);
 *
 * Column: { key, label (string|Node), align 'left'|'right'|'center', mono, wrap, width, sortable,
 *           sortValue(row), render(row) → Node|string, title(row) → string, headerTip }.
 */
import { h } from './dom.js';
import { icon } from './icons.js';
import { emptyState } from './states.js';
import { t } from '../i18n.js';
import { ratioParts, fmtRatio } from '../i18n.js';

function cmp(a, b) {
  const na = a === null || a === undefined || Number.isNaN(a);
  const nb = b === null || b === undefined || Number.isNaN(b);
  if (na || nb) return na === nb ? 0 : na ? 1 : -1;
  if (typeof a === 'number' && typeof b === 'number') return a - b;
  return String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: 'base' });
}

export function createTable({ columns, rows = [], rowKey = (r, i) => i, onRowClick = null, sort = null, dense = false, empty = null, caption = null, label = null, maxHeight = null } = {}) {
  let data = rows.slice();
  let sortState = sort ? { ...sort } : null;
  let selected = null;
  const table = h('table', { class: `tbl${dense ? ' dense' : ''}`, 'aria-label': label });
  const wrap = h('div', { class: 'tbl-wrap', style: maxHeight ? { maxHeight: typeof maxHeight === 'number' ? `${maxHeight}px` : maxHeight } : null }, table);
  if (caption) table.append(h('caption', null, caption));
  const thead = h('thead');
  const tbody = h('tbody');
  table.append(thead, tbody);

  const alignClass = (c) => (c.align === 'right' ? 'num' : c.align === 'center' ? 'center' : '');

  function renderHead() {
    const tr = h('tr');
    for (const c of columns) {
      const th = h('th', { scope: 'col', class: alignClass(c), style: c.width ? { width: c.width } : null, 'data-tip': c.headerTip || null });
      if (c.sortable) {
        const active = sortState && sortState.key === c.key;
        th.setAttribute('aria-sort', active ? (sortState.dir === 'desc' ? 'descending' : 'ascending') : 'none');
        th.append(h('button', { type: 'button', class: 'sort', onClick: () => setSort(c.key, active && sortState.dir === 'asc' ? 'desc' : 'asc') }, c.label, icon('caret-up')));
      } else {
        th.append(c.label ?? '');
      }
      tr.append(th);
    }
    thead.replaceChildren(tr);
  }

  function sorted() {
    if (!sortState) return data;
    const col = columns.find((c) => c.key === sortState.key);
    if (!col) return data;
    const val = col.sortValue || ((r) => r[col.key]);
    const out = data.map((r, i) => [r, i]).sort((a, b) => cmp(val(a[0]), val(b[0])) || a[1] - b[1]).map((x) => x[0]);
    return sortState.dir === 'desc' ? out.reverse() : out;
  }

  function focusRow(tr) {
    if (!tr) return;
    for (const r of tbody.querySelectorAll('tr[tabindex]')) r.tabIndex = -1;
    tr.tabIndex = 0;
    tr.focus();
  }

  function renderBody() {
    const list = sorted();
    tbody.replaceChildren();
    if (!list.length) {
      tbody.append(h('tr', { class: 'empty-row' }, h('td', { colspan: columns.length },
        emptyState({ compact: true, icon: (empty && empty.icon) || 'table', title: (empty && empty.title) || t('common.empty_title'), body: empty && empty.body }))));
      return;
    }
    list.forEach((row, i) => {
      const key = rowKey(row, i);
      const tr = h('tr', { 'data-key': String(key), class: onRowClick ? 'clickable' : null, tabindex: onRowClick ? '-1' : null, 'aria-selected': onRowClick ? String(selected === key) : null });
      for (const c of columns) {
        const content = c.render ? c.render(row) : row[c.key];
        tr.append(h('td', { class: [alignClass(c), c.mono ? 'mono' : '', c.wrap ? 'wrap' : ''].filter(Boolean).join(' ') || null, title: c.title ? c.title(row) : null },
          content === null || content === undefined ? '' : content));
      }
      if (onRowClick) {
        tr.addEventListener('click', () => {
          select(key);
          onRowClick(row, tr);
        });
      }
      tbody.append(tr);
    });
    if (onRowClick) {
      const first = tbody.querySelector(`tr[data-key="${CSS.escape(String(selected ?? ''))}"]`) || tbody.querySelector('tr[tabindex]');
      if (first) first.tabIndex = 0;
    }
  }

  tbody.addEventListener('keydown', (e) => {
    const tr = e.target instanceof Element ? e.target.closest('tr[tabindex]') : null;
    if (!tr) return;
    const rowsEls = [...tbody.querySelectorAll('tr[tabindex]')];
    const i = rowsEls.indexOf(tr);
    if (e.key === 'ArrowDown') { e.preventDefault(); focusRow(rowsEls[Math.min(rowsEls.length - 1, i + 1)]); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); focusRow(rowsEls[Math.max(0, i - 1)]); }
    else if (e.key === 'Home') { e.preventDefault(); focusRow(rowsEls[0]); }
    else if (e.key === 'End') { e.preventDefault(); focusRow(rowsEls[rowsEls.length - 1]); }
    else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); tr.click(); }
  });

  function setRows(next) {
    data = (next || []).slice();
    renderBody();
  }
  function setSort(key, dir = 'asc') {
    sortState = key ? { key, dir } : null;
    renderHead();
    renderBody();
  }
  function select(key) {
    selected = key;
    for (const tr of tbody.querySelectorAll('tr[data-key]')) tr.setAttribute('aria-selected', String(tr.dataset.key === String(key)));
  }

  renderHead();
  renderBody();
  return { el: wrap, table, setRows, setSort, select, rows: () => sorted() };
}

/** Ratio cell: 'k / n' mono + optional 40px meter (series colour). null/n=0 → 정의되지 않음. */
export function ratioCell(r, { meter = true, color = 'var(--series-agent)' } = {}) {
  const p = ratioParts(r);
  return h('span', { class: 'ratio-cell', 'data-tip': fmtRatio(r) },
    p.k === null ? t('common.undefined') : `${p.k} / ${p.n}`,
    meter ? h('span', { class: `mbar${p.defined ? '' : ' undef'}`, 'aria-hidden': 'true' }, p.defined ? h('i', { style: { width: `${p.pct}%`, '--c': color } }) : null) : null);
}
