/**
 * Evaluation-view chart pieces, built on the shared chart language (DESIGN_SYSTEM §6.17, dataviz skill):
 *
 *   hbars({ title, desc, rows:[{key,label,sub?,dot?}], series:[{key:'agent'|'workflow',label}], get(row, se) → {k,n}|null, onSelect })
 *     Horizontal grouped bars on one 0–100 % axis. Every bar carries "k/n · %" at its tip, because the
 *     denominators differ per row (the shared barChart can only print the bare value). null or n = 0 →
 *     hatched 24px ghost + "정의되지 않음", never a zero bar. Legend for 2 series, "표로 보기" twin,
 *     hover + keyboard tooltips (one Tab stop, arrows move, Enter selects), re-layout on resize.
 *     Colours: the validated emphasis pair --series-agent / --series-workflow (grey fails the chroma floor
 *     by design; CVD ΔE 14.3 dark / 11.9 light, normal-vision ΔE ≥ 16 — validate_palette.js).
 *   segBar(parts, { label })   thin part-to-whole bar (C₃ / A₃−C₃ / never), 2px surface gaps, no text on it.
 *   trialDot(grade, { label, onClick })   one repeat trial: pass ✓ · fail ✕ · ungradable ? · not run (dashed).
 */
import { h, s, uid } from '../../ui/dom.js';
import { icon } from '../../ui/icons.js';
import { showTip, hideTip } from '../../ui/tooltip.js';
import { SERIES_COLORS } from '../../ui/charts.js';
import { t, ratioParts, fmtRatio } from '../../i18n.js';

let c2d = null;
function tw(text, font) {
  if (!c2d) c2d = document.createElement('canvas').getContext('2d');
  c2d.font = font;
  return c2d.measureText(String(text)).width;
}
const F_LABEL = '650 13px "Pretendard Variable", sans-serif';
const F_SUB = '520 11.5px "Pretendard Variable", sans-serif';
const F_VAL = '650 11.5px "JetBrains Mono Variable", monospace';

/** Break `text` into ≤ maxLines lines of ≤ width px (spaces first, Hangul-safe), ellipsis on the last. */
function wrapText(text, width, font, maxLines) {
  const words = String(text).split(/\s+/).filter(Boolean);
  const lines = [];
  let cur = '';
  for (const w of words) {
    const next = cur ? `${cur} ${w}` : w;
    if (!cur || tw(next, font) <= width) cur = next;
    else { lines.push(cur); cur = w; }
  }
  if (cur) lines.push(cur);
  const fit = (ln) => {
    let x = ln;
    if (tw(x, font) <= width) return x;
    while (x.length > 1 && tw(`${x}…`, font) > width) x = x.slice(0, -1);
    return `${x}…`;
  };
  if (lines.length > maxLines) {
    const kept = lines.slice(0, maxLines);
    kept[maxLines - 1] = fit(`${kept[maxLines - 1]} ${lines.slice(maxLines).join(' ')}`);
    return kept.map(fit);
  }
  return lines.map(fit);
}

/** Bar path: square at the baseline, 4px rounded data end (right). */
function barPath(x, y, w, hh, r = 4) {
  const rr = Math.max(0, Math.min(r, w / 2, hh / 2));
  return `M${x},${y}H${x + w - rr}Q${x + w},${y} ${x + w},${y + rr}V${y + hh - rr}Q${x + w},${y + hh} ${x + w - rr},${y + hh}H${x}Z`;
}

function hatchDefs(id) {
  return s('defs', null, s('pattern', { id, width: 6, height: 6, patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(45)' },
    s('rect', { width: 6, height: 6, style: { fill: 'var(--bg-raised)' } }),
    s('line', { x1: 0, y1: 0, x2: 0, y2: 6, style: { stroke: 'var(--line-3)', strokeWidth: 2 } })));
}

/** One Tab stop per chart; arrows / Home / End move between marks, Enter or Space selects. */
function roving(root) {
  const marks = () => [...root.querySelectorAll('[data-dp]')];
  const first = marks()[0];
  if (first) first.setAttribute('tabindex', '0');
  root.addEventListener('keydown', (e) => {
    const list = marks();
    const i = list.indexOf(document.activeElement);
    if (i < 0) return;
    let n = i;
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') n = Math.min(list.length - 1, i + 1);
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') n = Math.max(0, i - 1);
    else if (e.key === 'Home') n = 0;
    else if (e.key === 'End') n = list.length - 1;
    else if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      list[i].dispatchEvent(new CustomEvent('dp-select'));
      return;
    } else return;
    e.preventDefault();
    list.forEach((m) => m.setAttribute('tabindex', '-1'));
    list[n].setAttribute('tabindex', '0');
    list[n].focus();
  });
}

function bindMark(g, content, onSelect) {
  g.setAttribute('data-dp', '');
  g.setAttribute('tabindex', '-1');
  g.setAttribute('class', 'dp');
  const show = () => showTip(g, content());
  const hide = () => hideTip(g);
  g.addEventListener('pointerenter', show);
  g.addEventListener('pointerleave', hide);
  g.addEventListener('focus', show);
  g.addEventListener('blur', hide);
  if (onSelect) {
    g.style.cursor = 'pointer';
    g.addEventListener('click', onSelect);
    g.addEventListener('dp-select', onSelect);
  }
}

function twinTable(headers, rows) {
  return h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl dense' },
    h('thead', null, h('tr', null, headers.map((x, i) => h('th', { scope: 'col', class: i ? 'num' : '' }, x)))),
    h('tbody', null, rows.map((r) => h('tr', null, r.map((c, i) => (i ? h('td', { class: 'num mono' }, c) : h('th', { scope: 'row' }, c))))))));
}

export function hbars({ title = '', desc = '', rows = [], series = [], get = () => null, onSelect = null } = {}) {
  const ser = series.map((se) => ({ ...se, color: se.color || SERIES_COLORS[se.key] || 'var(--series-agent)' }));
  const datum = (row, se) => {
    const r = get(row, se);
    return { r, ...ratioParts(r) };
  };
  const valText = (d) => fmtRatio(d.r);
  const anyUndef = rows.some((row) => ser.some((se) => !datum(row, se).defined));
  const hatchId = uid('evh');

  const draw = (W) => {
    const dotPad = rows.some((r) => r.dot) ? 16 : 0;
    const maxLabel = Math.max(40, ...rows.map((r) => tw(r.label, F_LABEL)));
    // Sub-labels (definitions) get about two lines: half their width, so long RU text is not cut.
    const maxSubHalf = Math.max(0, ...rows.map((r) => (r.sub ? tw(r.sub, F_SUB) / 2 : 0)));
    const labelW = Math.round(Math.min(Math.max(maxLabel + dotPad + 18, maxSubHalf + dotPad + 26, 104), Math.max(132, W * 0.36)));
    const textW = labelW - dotPad - 14;
    const labelLines = rows.map((r) => wrapText(r.label, textW, F_LABEL, 2));
    const subLines = rows.map((r) => (r.sub ? wrapText(r.sub, textW, F_SUB, 2) : []));
    const valW = Math.ceil(Math.max(48, ...rows.flatMap((row) => ser.map((se) => tw(valText(datum(row, se)), F_VAL))))) + 12;
    const plotW = Math.max(60, W - labelW - valW - 2);
    const nS = Math.max(1, ser.length);
    const barH = 14;
    const gap = 2;
    const groupH = nS * barH + (nS - 1) * gap;
    const rowHs = rows.map((r, i) => Math.max(groupH + 20, labelLines[i].length * 16 + subLines[i].length * 15 + 16));
    const plotH = rowHs.reduce((a, b) => a + b, 0);
    const H = plotH + 22;
    const svg = s('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: 'group', class: 'eval-hb-svg' });
    svg.append(hatchDefs(hatchId));
    const x0 = labelW;
    const xs = (pct) => (pct / 100) * plotW;
    for (const tk of [0, 25, 50, 75, 100]) {
      const x = Math.round(x0 + xs(tk)) + 0.5;
      svg.append(s('line', { class: tk === 0 ? 'base' : 'grid', x1: x, x2: x, y1: 0, y2: plotH }),
        s('text', { x, y: plotH + 16, 'text-anchor': 'middle' }, `${tk}%`));
    }
    let y = 0;
    rows.forEach((row, ri) => {
      const rh = rowHs[ri];
      if (ri) svg.append(s('line', { class: 'eval-sep', x1: 0, x2: labelW - 8, y1: Math.round(y) + 0.5, y2: Math.round(y) + 0.5 }));
      const lines = labelLines[ri];
      const subs = subLines[ri];
      const blockH = lines.length * 16 + subs.length * 15;
      let ly = y + (rh - blockH) / 2 + 12;
      if (row.dot) svg.append(s('circle', { cx: 5, cy: ly - 4.5, r: 4, style: { fill: row.dot } }));
      lines.forEach((ln, i) => svg.append(s('text', { class: 'eval-rl', x: dotPad, y: ly + i * 16 }, ln, i === 0 ? s('title', null, row.label) : null)));
      ly += lines.length * 16 - 1;
      subs.forEach((ln, i) => svg.append(s('text', { class: 'eval-rs', x: dotPad, y: ly + i * 15 }, ln, i === 0 ? s('title', null, row.sub) : null)));
      const top = y + (rh - groupH) / 2;
      ser.forEach((se, si) => {
        const d = datum(row, se);
        const by = top + si * (barH + gap);
        const g = s('g', { role: 'img', 'aria-label': `${se.label} · ${row.label}: ${valText(d)}` });
        g.append(s('rect', { class: 'hit', x: x0 - 2, y: y + (rh / nS) * si, width: plotW + valW, height: rh / nS }));
        if (!d.defined) {
          g.append(s('rect', { class: 'mark', x: x0, y: by, width: 24, height: barH, rx: 2, fill: `url(#${hatchId})` }),
            s('text', { class: 'eval-val undef', x: x0 + 30, y: by + barH / 2 + 4 }, valText(d)));
        } else {
          const w = xs(d.pct);
          if (w > 0.5) g.append(s('path', { class: 'mark', d: barPath(x0, by, Math.max(w, 2), barH), style: { fill: se.color } }));
          g.append(s('text', { class: 'eval-val', x: x0 + w + 6, y: by + barH / 2 + 4 }, valText(d)));
        }
        bindMark(g, () => [h('span', { class: 'tv' }, valText(d)), h('span', { class: 'tl' }, `${se.label} · ${row.label}`),
          row.tip ? h('span', { class: 'tl' }, typeof row.tip === 'function' ? row.tip(se, d) : row.tip) : null],
        onSelect ? () => onSelect(row, se, d) : null);
        svg.append(g);
      });
      y += rh;
    });
    roving(svg);
    return svg;
  };

  const fig = h('figure', { class: 'chart eval-hb' });
  const plot = h('div', { class: 'chart-plot' });
  const tableBox = h('div', { class: 'chart-table', hidden: true });
  const legend = h('div', { class: 'chart-legend' },
    ser.length >= 2 ? ser.map((se) => h('span', null, h('i', { class: 'sw-rect', style: { '--c': se.color } }), se.label)) : null,
    anyUndef ? h('span', null, h('i', { class: 'sw-hatch' }), t('chart.undefined')) : null);
  let showing = false;
  const toggle = h('button', { type: 'button', class: 'btn btn-quiet sm chart-toggle', 'aria-pressed': 'false' }, icon('table'), t('chart.show_table'));
  toggle.addEventListener('click', () => {
    showing = !showing;
    toggle.setAttribute('aria-pressed', String(showing));
    toggle.replaceChildren(icon(showing ? 'chart' : 'table'), showing ? t('chart.show_chart') : t('chart.show_table'));
    if (showing && !tableBox.firstChild) {
      tableBox.append(twinTable([t('chart.category'), ...ser.map((se) => se.label)],
        rows.map((row) => [row.sub ? `${row.label} — ${row.sub}` : row.label, ...ser.map((se) => valText(datum(row, se)))])));
    }
    tableBox.hidden = !showing;
    plot.hidden = showing;
  });
  fig.append(h('div', { class: 'chart-top' }, legend, toggle), plot, tableBox,
    h('figcaption', { class: 'sr' }, [title, desc].filter(Boolean).join(' — ')));

  let lastW = 0;
  let raf = 0;
  const render = (force = false) => {
    const w = Math.floor(plot.clientWidth);
    if (!w || (w === lastW && !force)) return;
    lastW = w;
    const svg = draw(w);
    const tid = uid('evt');
    svg.prepend(s('title', { id: tid }, title || desc));
    svg.setAttribute('aria-labelledby', tid);
    plot.replaceChildren(svg);
  };
  const ro = new ResizeObserver(() => {
    if (!fig.isConnected) { ro.disconnect(); return; }
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(() => render());
  });
  ro.observe(plot);
  // Label widths are measured with canvas: measure again once the vendored fonts are ready.
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => { if (fig.isConnected) render(true); });
  return fig;
}

/** Thin part-to-whole bar: parts [{kind:'always'|'sometimes'|'never', value, label}]; text lives beside it. */
export function segBar(parts, { label = '' } = {}) {
  const total = parts.reduce((a, p) => a + (p.value > 0 ? p.value : 0), 0);
  const el = h('div', { class: `eval-seg${total ? '' : ' empty'}`, role: 'img', 'aria-label': label });
  for (const p of parts) {
    if (p.value > 0) el.append(h('i', { class: `eval-seg-${p.kind}`, style: { flexGrow: String(p.value) }, title: `${p.label} ${p.value}` }));
  }
  return el;
}

const DOT_CONTENT = {
  pass: () => icon('check'),
  fail: () => icon('x'),
  na: () => h('span', { class: 'q', 'aria-hidden': 'true' }, '?'),
  notrun: () => null,
};

/** One repeat trial as a 20px button (opens the case drawer at that trial). */
export function trialDot(grade, { label = '', onClick = null } = {}) {
  const b = h('button', { type: 'button', class: `eval-dot ${grade}`, 'aria-label': label, 'data-tip': label }, (DOT_CONTENT[grade] || DOT_CONTENT.notrun)());
  if (onClick) b.addEventListener('click', onClick);
  return b;
}
