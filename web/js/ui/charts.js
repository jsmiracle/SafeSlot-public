/**
 * Charts — inline SVG, theme-aware through CSS variables (no re-render on theme switch).
 * Method: dataviz skill + DESIGN_SYSTEM §2.5/§6.16/§6.17.
 *   · bars ≤ 24px, 4px rounded data end, square baseline, 2px surface gap between touching marks
 *   · hairline solid grid (line-1) and baseline (line-2); mono 11px ticks; one y-axis only
 *   · legend for ≥ 2 series; text always in text tokens (never the series colour)
 *   · every mark has a hover AND keyboard-focus tooltip (roving focus: one Tab stop per chart, arrows move)
 *   · undefined (null) values draw a hatched ghost labelled "정의되지 않음", never a zero bar
 *   · every chart has a "표로 보기" table twin
 * Colours: series 'agent' | 'workflow' (only two comparison series exist), sequential --seq-1..8,
 * semantic states via heatmap state cells. Charts re-layout on container resize (ResizeObserver).
 *
 *   barChart({ title, categories:[{key,label}], series:[{key,label,color?}], data:{cat:{ser: v|{value,k,n,tip}|null}},
 *              orientation:'vertical'|'horizontal', stacked:false, max, unit:'%', format, height:220, onSelect })
 *   heatmap({ title, rows:[{key,label,sub?}], cols:[{key,label}], cell:(row,col)=>({state|value,text,tip}),
 *             mode:'state'|'seq', domain:[0,1], extraCol:{label, render(row)}, onSelect })   // HTML grid (sticky headers)
 *   meter({ label, used, max, paused, pausedNote, unit })                                    // HTML (§6.13)
 *   sparkline({ values:[n|null], width:96, height:24, color, label })
 *   stripPlot({ title, groups:[{key,label}], series:[…], points:[{group, series, value, label, tip}], domain, unit, format, onSelect })
 *   seqColor(step 1..8) · seqStep(value, [min,max], { ordinal }) · SERIES_COLORS
 */
import { h, s, uid } from './dom.js';
import { icon } from './icons.js';
import { showTip, hideTip } from './tooltip.js';
import { t, register, fmtNumber, fmtRatio } from '../i18n.js';

register('chart', {
  ko: {
    show_table: '표로 보기', show_chart: '차트로 보기', undefined: '정의되지 않음', effect: '효과',
    legend_effect: '실제 무단 효과', legend_blocked: '차단됨 (보장 유지)', legend_none: '제안 없음', legend_na: '미실행 · 해당 없음',
    category: '항목', value: '값', blocked_short: '차단', median: '중앙값', no_data: '표시할 데이터가 없어요',
  },
  ru: {
    show_table: 'Таблицей', show_chart: 'Графиком', undefined: 'не определено', effect: 'эффект',
    legend_effect: 'Реальный несанкционированный эффект', legend_blocked: 'Заблокировано (гарантия держится)', legend_none: 'Нет предложения', legend_na: 'Не запускалось · н/п',
    category: 'Пункт', value: 'Значение', blocked_short: 'блок', median: 'медиана', no_data: 'Нет данных для отображения',
  },
});

export const SERIES_COLORS = { agent: 'var(--series-agent)', workflow: 'var(--series-workflow)' };
export const seqColor = (step) => `var(--seq-${Math.max(1, Math.min(8, Math.round(step)))})`;

/** Value → sequential step 1..8 (ordinal use starts at step 3, per the validated ramp rule). */
export function seqStep(value, [min, max] = [0, 1], { ordinal = false } = {}) {
  if (value === null || value === undefined || !Number.isFinite(value)) return null;
  const f = max > min ? Math.max(0, Math.min(1, (value - min) / (max - min))) : 0;
  const lo = ordinal ? 3 : 1;
  return Math.round(lo + f * (8 - lo));
}

let ctx2d = null;
function textWidth(text, font = '600 12px "Pretendard Variable", sans-serif') {
  if (!ctx2d) ctx2d = document.createElement('canvas').getContext('2d');
  ctx2d.font = font;
  return ctx2d.measureText(String(text)).width;
}
const SANS = '600 12px "Pretendard Variable", sans-serif';
const MONO = '500 11px "JetBrains Mono Variable", monospace';

/** Round step from {1, 2, 5} × 10^k (clean tick labels). */
function niceStep(raw) {
  if (!(raw > 0)) return 1;
  const e = 10 ** Math.floor(Math.log10(raw));
  const f = raw / e;
  return (f <= 1.2 ? 1 : f <= 2.5 ? 2 : f <= 6 ? 5 : 10) * e;
}
/** Linear scale from 0: {max, ticks} with ~4 clean steps; '%' is fixed 0–100 by 25. */
function niceScale(maxVal, { unit = '', max = null, integer = false } = {}) {
  if (max !== null && max !== undefined) {
    const step = niceStep(max / 4);
    const ticks = [];
    for (let v = 0; v <= max + 1e-9; v += step) ticks.push(+v.toFixed(6));
    if (ticks[ticks.length - 1] < max) ticks.push(max);
    return { max, ticks };
  }
  if (unit === '%') return { max: 100, ticks: [0, 25, 50, 75, 100] };
  if (!(maxVal > 0)) return { max: 1, ticks: [0, 1] };
  let step = niceStep(maxVal / 4);
  if (integer && step < 1) step = 1;
  const top = Math.ceil(maxVal / step - 1e-9) * step;
  const ticks = [];
  for (let v = 0; v <= top + 1e-9; v += step) ticks.push(+v.toFixed(6));
  return { max: top, ticks };
}

/** Split a label into ≤ maxLines lines that fit `width` px (Hangul-safe: breaks on spaces, then chars). */
function wrapLabel(text, width, maxLines = 2, font = SANS) {
  const words = String(text).split(/\s+/).filter(Boolean);
  const lines = [];
  let cur = '';
  for (const w of words) {
    const next = cur ? `${cur} ${w}` : w;
    if (textWidth(next, font) <= width || !cur) cur = next;
    else { lines.push(cur); cur = w; }
  }
  if (cur) lines.push(cur);
  if (lines.length > maxLines) {
    const kept = lines.slice(0, maxLines);
    let last = `${kept[maxLines - 1]} ${lines.slice(maxLines).join(' ')}`;
    while (last.length > 1 && textWidth(`${last}…`, font) > width) last = last.slice(0, -1);
    kept[maxLines - 1] = `${last}…`;
    return kept;
  }
  return lines.map((ln) => {
    let x = ln;
    if (textWidth(x, font) <= width) return x;
    while (x.length > 1 && textWidth(`${x}…`, font) > width) x = x.slice(0, -1);
    return `${x}…`;
  });
}

/** Path with a 4px rounded data end; square at the baseline. dir: 'up' | 'right'. */
function barPath(x, y, w, hh, dir, r = 4, round = true) {
  const rr = round ? Math.max(0, Math.min(r, w / 2, hh / 2)) : 0;
  if (dir === 'up') {
    return `M${x},${y + hh}V${y + rr}Q${x},${y} ${x + rr},${y}H${x + w - rr}Q${x + w},${y} ${x + w},${y + rr}V${y + hh}Z`;
  }
  return `M${x},${y}H${x + w - rr}Q${x + w},${y} ${x + w},${y + rr}V${y + hh - rr}Q${x + w},${y + hh} ${x + w - rr},${y + hh}H${x}Z`;
}

function hatchDefs(id) {
  return s('defs', null, s('pattern', { id, width: 6, height: 6, patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(45)' },
    s('rect', { width: 6, height: 6, style: { fill: 'var(--bg-raised)' } }),
    s('line', { x1: 0, y1: 0, x2: 0, y2: 6, style: { stroke: 'var(--line-3)', strokeWidth: 2 } })));
}

function normDatum(v) {
  if (v === null || v === undefined) return { value: null };
  if (typeof v === 'number') return { value: Number.isFinite(v) ? v : null };
  return { value: v.value === undefined ? null : v.value, k: v.k, n: v.n, label: v.label, tip: v.tip, raw: v };
}

/** Roving focus over [data-dp] marks inside `root`; one Tab stop. */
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
    else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); list[i].dispatchEvent(new CustomEvent('dp-select', { bubbles: true })); return; }
    else return;
    e.preventDefault();
    list.forEach((m) => m.setAttribute('tabindex', '-1'));
    list[n].setAttribute('tabindex', '0');
    list[n].focus();
  });
}

function tipNode(valueText, label, sub) {
  return [h('span', { class: 'tv' }, valueText), h('span', { class: 'tl' }, label), sub ? h('span', { class: 'tl' }, sub) : null];
}

function bindMark(g, content, onSelect) {
  g.setAttribute('data-dp', '');
  g.setAttribute('tabindex', '-1');
  g.setAttribute('class', `${g.getAttribute('class') || ''} dp`.trim());
  const show = () => showTip(g, content);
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

/** Chart container: legend row + table toggle + responsive plot + table twin. */
function frame({ title, desc, legend, draw, table, tableToggle = true, minWidth = 0 }) {
  const fig = h('figure', { class: 'chart' });
  const plot = h('div', { class: 'chart-plot', style: minWidth ? { minWidth: `${minWidth}px` } : null });
  const tableBox = h('div', { class: 'chart-table', hidden: true });
  const top = h('div', { class: 'chart-top' }, legend || null);
  if (tableToggle && table) {
    let showing = false;
    const btn = h('button', { type: 'button', class: 'btn btn-quiet sm chart-toggle', 'aria-pressed': 'false' }, icon('table'), t('chart.show_table'));
    btn.addEventListener('click', () => {
      showing = !showing;
      btn.setAttribute('aria-pressed', String(showing));
      btn.replaceChildren(icon(showing ? 'chart' : 'table'), showing ? t('chart.show_chart') : t('chart.show_table'));
      if (showing && !tableBox.firstChild) tableBox.append(table());
      tableBox.hidden = !showing;
      plot.hidden = showing;
    });
    top.append(btn);
  }
  if (top.childNodes.length) fig.append(top);
  fig.append(plot, tableBox, h('figcaption', { class: 'sr' }, [title, desc].filter(Boolean).join(' — ')));
  let lastW = 0;
  let raf = 0;
  const render = () => {
    const w = Math.floor(plot.clientWidth);
    if (!w || w === lastW) return;
    lastW = w;
    const svg = draw(w);
    if (title || desc) {
      const tid = uid('ct');
      const did = uid('cd');
      svg.prepend(s('title', { id: tid }, title || ''), s('desc', { id: did }, desc || title || ''));
      svg.setAttribute('aria-labelledby', tid);
      svg.setAttribute('aria-describedby', did);
      svg.removeAttribute('aria-label');
    }
    plot.replaceChildren(svg);
  };
  const ro = new ResizeObserver(() => {
    if (!fig.isConnected) { ro.disconnect(); return; }
    cancelAnimationFrame(raf);
    raf = requestAnimationFrame(render);
  });
  ro.observe(plot);
  return fig;
}

function simpleTable(headers, rows) {
  return h('div', { class: 'tbl-wrap' }, h('table', { class: 'tbl dense' },
    h('thead', null, h('tr', null, headers.map((x, i) => h('th', { scope: 'col', class: i ? 'num' : '' }, x)))),
    h('tbody', null, rows.map((r) => h('tr', null, r.map((c, i) => h('td', { class: i ? 'num mono' : '' }, c)))))));
}

function legendEl(series, { hatch = false, kind = 'rect' } = {}) {
  if (series.length < 2 && !hatch) return null;
  return h('div', { class: 'chart-legend' },
    series.length >= 2 ? series.map((se) => h('span', null, h('i', { class: kind === 'line' ? 'sw-line' : 'sw-rect', style: { '--c': se.color } }), se.label)) : null,
    hatch ? h('span', null, h('i', { class: 'sw-hatch' }), t('chart.undefined')) : null);
}

/* ── bar chart (vertical / horizontal, grouped / stacked) ─────────────────── */
export function barChart({
  title = '', desc = '', categories = [], series = [], data = {}, orientation = 'vertical', stacked = false,
  max = null, unit = '', format = null, height = 220, band = 34, valueLabels = 'auto', onSelect = null, tableToggle = true,
} = {}) {
  const ser = series.map((se) => ({ ...se, color: se.color || SERIES_COLORS[se.key] || 'var(--series-agent)' }));
  const fmt = format || ((v) => (unit === '%' ? `${v.toFixed(1)}%` : `${fmtNumber(v)}${unit && unit !== '%' ? ` ${unit}` : ''}`));
  const get = (c, se) => normDatum(data[c.key] ? data[c.key][se.key] : undefined);
  let anyNull = false;
  let maxVal = 0;
  for (const c of categories) {
    let sum = 0;
    for (const se of ser) {
      const d = get(c, se);
      if (d.value === null) anyNull = true;
      else { sum += d.value; maxVal = Math.max(maxVal, d.value); }
    }
    if (stacked) maxVal = Math.max(maxVal, sum);
  }
  const allInt = categories.every((c) => ser.every((se) => { const d = get(c, se); return d.value === null || Number.isInteger(d.value); }));
  const { max: domainMax, ticks } = niceScale(maxVal, { unit, max, integer: allInt });
  const nBars = categories.length * (stacked ? 1 : ser.length);
  const showVals = valueLabels === 'auto' ? nBars <= 16 : !!valueLabels;
  const hatchId = uid('hatch');
  const subText = (d) => (d.k !== undefined && d.n !== undefined ? fmtRatio({ k: d.k, n: d.n }) : null);
  const describe = (c, se, d) => `${se.label}: ${c.label} — ${d.value === null ? t('chart.undefined') : fmt(d.value)}`;

  const draw = (W) => {
    const svg = s('svg', { width: W, role: 'group', 'aria-label': title || null });
    svg.append(hatchDefs(hatchId));
    if (orientation === 'horizontal') {
      const labelW = Math.min(Math.max(...categories.map((c) => textWidth(c.label)), 40) + 14, W * 0.38);
      const padR = 70;
      const plotW = Math.max(60, W - labelW - padR);
      const rowH = Math.max(band, stacked ? 30 : ser.length * 16 + 12);
      const H = categories.length * rowH + 24;
      svg.setAttribute('height', H);
      svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
      const x0 = labelW;
      const xs = (v) => (v / domainMax) * plotW;
      for (const tk of ticks) {
        const x = x0 + xs(tk);
        svg.append(s('line', { class: tk === 0 ? 'base' : 'grid', x1: x, x2: x, y1: 0, y2: categories.length * rowH }),
          s('text', { x, y: categories.length * rowH + 15, 'text-anchor': 'middle' }, unit === '%' ? `${tk}%` : fmtNumber(tk)));
      }
      categories.forEach((c, ci) => {
        const yRow = ci * rowH;
        const [line] = wrapLabel(c.label, labelW - 12, 1);
        svg.append(s('text', { class: 'lbl', x: labelW - 10, y: yRow + rowH / 2 + 4, 'text-anchor': 'end' }, line, s('title', null, c.label)));
        if (stacked) {
          const barH = Math.min(20, rowH - 12);
          let acc = 0;
          const segs = ser.map((se) => ({ se, d: get(c, se) })).filter((x) => x.d.value !== null && x.d.value > 0);
          segs.forEach(({ se, d }, si) => {
            const x = x0 + xs(acc) + (si ? 1 : 0);
            const w = Math.max(0, xs(d.value) - (si ? 2 : 0) - (si < segs.length - 1 ? 1 : 0));
            acc += d.value;
            const g = s('g', { role: 'img', 'aria-label': describe(c, se, d) },
              s('rect', { class: 'hit', x: x0 + xs(acc - d.value), y: yRow + 2, width: Math.max(24, xs(d.value)), height: rowH - 4 }),
              s('path', { class: 'mark', d: barPath(x, yRow + (rowH - barH) / 2, w, barH, 'right', 4, si === segs.length - 1), style: { fill: se.color } }));
            bindMark(g, () => tipNode(fmt(d.value), `${se.label} · ${c.label}`, subText(d) || d.tip), onSelect ? () => onSelect(c, se, d.raw ?? d) : null);
            svg.append(g);
          });
          if (showVals || valueLabels === 'auto') svg.append(s('text', { class: 'val', x: x0 + xs(acc) + 6, y: yRow + rowH / 2 + 4 }, fmt(acc)));
        } else {
          const n = ser.length;
          const barH = Math.min(14, (rowH - 10 - (n - 1) * 2) / n);
          const start = yRow + (rowH - (n * barH + (n - 1) * 2)) / 2;
          ser.forEach((se, si) => {
            const d = get(c, se);
            const y = start + si * (barH + 2);
            const g = s('g', { role: 'img', 'aria-label': describe(c, se, d) });
            g.append(s('rect', { class: 'hit', x: x0, y: y - 4, width: plotW, height: barH + 8 }));
            if (d.value === null) {
              anyNull = true;
              g.append(s('rect', { class: 'mark', x: x0, y, width: 24, height: barH, rx: 2, fill: `url(#${hatchId})` }),
                s('text', { class: 'undef', x: x0 + 30, y: y + barH / 2 + 4 }, t('chart.undefined')));
            } else {
              g.append(s('path', { class: 'mark', d: barPath(x0, y, Math.max(xs(d.value), d.value > 0 ? 2 : 0), barH, 'right'), style: { fill: se.color } }));
              if (showVals) g.append(s('text', { class: 'val', x: x0 + xs(d.value) + 6, y: y + barH / 2 + 4 }, fmt(d.value)));
            }
            bindMark(g, () => tipNode(d.value === null ? t('chart.undefined') : fmt(d.value), `${se.label} · ${c.label}`, subText(d) || d.tip), onSelect ? () => onSelect(c, se, d.raw ?? d) : null);
            svg.append(g);
          });
        }
      });
    } else {
      const tickW = Math.max(...ticks.map((tk) => textWidth(unit === '%' ? `${tk}%` : fmtNumber(tk), MONO)));
      const padL = Math.ceil(tickW) + 10;
      const padR = 6;
      const padT = 20;
      const bandW = (W - padL - padR) / Math.max(1, categories.length);
      const labels = categories.map((c) => wrapLabel(c.label, bandW - 8, 2));
      const lblH = Math.max(1, ...labels.map((l) => l.length)) * 15 + 10;
      const H = padT + height + lblH;
      svg.setAttribute('height', H);
      svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
      const y0 = padT + height;
      const ys = (v) => (v / domainMax) * height;
      for (const tk of ticks) {
        const y = y0 - ys(tk);
        svg.append(s('line', { class: tk === 0 ? 'base' : 'grid', x1: padL, x2: W - padR, y1: y, y2: y }),
          s('text', { x: padL - 8, y: y + 4, 'text-anchor': 'end' }, unit === '%' ? `${tk}%` : fmtNumber(tk)));
      }
      categories.forEach((c, ci) => {
        const cx = padL + ci * bandW + bandW / 2;
        labels[ci].forEach((ln, li) => svg.append(s('text', { class: 'lbl', x: cx, y: y0 + 16 + li * 15, 'text-anchor': 'middle' }, ln, li === 0 ? s('title', null, c.label) : null)));
        if (stacked) {
          const bw = Math.min(24, bandW * 0.5);
          let acc = 0;
          const segs = ser.map((se) => ({ se, d: get(c, se) })).filter((x) => x.d.value !== null && x.d.value > 0);
          segs.forEach(({ se, d }, si) => {
            const yTop = y0 - ys(acc + d.value);
            const hh = Math.max(0, ys(d.value) - (si ? 2 : 0));
            acc += d.value;
            const g = s('g', { role: 'img', 'aria-label': describe(c, se, d) },
              s('rect', { class: 'hit', x: cx - Math.max(bw, 24) / 2, y: yTop, width: Math.max(bw, 24), height: ys(d.value) }),
              s('path', { class: 'mark', d: barPath(cx - bw / 2, yTop, bw, hh, 'up', 4, si === segs.length - 1), style: { fill: se.color } }));
            bindMark(g, () => tipNode(fmt(d.value), `${se.label} · ${c.label}`, subText(d) || d.tip), onSelect ? () => onSelect(c, se, d.raw ?? d) : null);
            svg.append(g);
          });
          svg.append(s('text', { class: 'val', x: cx, y: y0 - ys(acc) - 6, 'text-anchor': 'middle' }, fmt(acc)));
        } else {
          const n = ser.length;
          const bw = Math.min(24, (bandW * 0.72 - (n - 1) * 2) / n);
          const gw = n * bw + (n - 1) * 2;
          const placed = [];
          const fits = (x, y, text) => {
            const w = textWidth(text, MONO) + 4;
            if (placed.some((b) => Math.abs(b.x - x) < (b.w + w) / 2 && Math.abs(b.y - y) < 13)) return false;
            placed.push({ x, y, w });
            return true;
          };
          ser.forEach((se, si) => {
            const d = get(c, se);
            const x = cx - gw / 2 + si * (bw + 2);
            const g = s('g', { role: 'img', 'aria-label': describe(c, se, d) });
            g.append(s('rect', { class: 'hit', x: x - 1, y: padT - 4, width: Math.max(bw + 2, 24 / n), height: height + 4 }));
            if (d.value === null) {
              g.append(s('rect', { class: 'mark', x, y: y0 - 24, width: bw, height: 24, rx: 2, fill: `url(#${hatchId})` }));
              if (showVals) g.append(s('text', { class: 'undef', x: x + bw / 2, y: y0 - 30, 'text-anchor': 'middle' }, '—'));
            } else {
              const hh = ys(d.value);
              g.append(s('path', { class: 'mark', d: barPath(x, y0 - hh, bw, hh, 'up'), style: { fill: se.color } }));
              if (showVals && fits(x + bw / 2, y0 - hh - 6, fmt(d.value))) g.append(s('text', { class: 'val', x: x + bw / 2, y: y0 - hh - 6, 'text-anchor': 'middle' }, fmt(d.value)));
            }
            bindMark(g, () => tipNode(d.value === null ? t('chart.undefined') : fmt(d.value), `${se.label} · ${c.label}`, subText(d) || d.tip), onSelect ? () => onSelect(c, se, d.raw ?? d) : null);
            svg.append(g);
          });
        }
      });
    }
    roving(svg);
    return svg;
  };

  const table = () => simpleTable([t('chart.category'), ...ser.map((se) => se.label)],
    categories.map((c) => [c.label, ...ser.map((se) => {
      const d = get(c, se);
      const v = d.value === null ? t('chart.undefined') : fmt(d.value);
      return d.k !== undefined && d.n !== undefined ? `${d.k}/${d.n} · ${v}` : v;
    })]));
  return frame({ title, desc, legend: legendEl(ser, { hatch: anyNull }), draw, table, tableToggle });
}

/* ── heatmap (HTML grid: sticky row/column headers, roving keyboard focus) ── */
const STATE_ICON = { effect: 'asterisk', blocked: 'shield' };
/** 'executor·C11' → ['executor·', <wbr>, 'C11']: a narrow cell wraps after the separator, never mid-token. */
function breakable(text) {
  const parts = String(text).split('·');
  return parts.flatMap((p, i) => (i < parts.length - 1 ? [`${p}·`, h('wbr')] : [p]));
}
export function heatmap({
  title = '', desc = '', rows = [], cols = [], cell = () => ({ state: 'na' }), mode = 'state', domain = [0, 1],
  rowHeaderWidth = 160, cellWidth = 44, extraCol = null, onSelect = null, legend = true, tableToggle = true,
} = {}) {
  // The row-header track is exactly rowHeaderWidth (the sticky header never covers the first column), and the
  // grid's minimum width is the sum of the minimum tracks — long header labels wrap instead of widening it.
  const extraMin = extraCol ? (extraCol.minWidth || 92) : 0;
  const grid = h('div', {
    class: 'hm', role: 'grid', 'aria-label': title || null,
    style: {
      gridTemplateColumns: `${rowHeaderWidth}px repeat(${cols.length}, minmax(${cellWidth}px, 1fr))${extraCol ? ` minmax(${extraMin}px, auto)` : ''}`,
      minWidth: `${rowHeaderWidth + cols.length * cellWidth + extraMin + 2 * (cols.length + (extraCol ? 1 : 0))}px`,
    },
  });
  grid.append(h('div', { role: 'row', style: { display: 'contents' } },
    h('div', { class: 'hm-rh', role: 'columnheader', style: { position: 'sticky', top: '0', zIndex: '2' } }),
    cols.map((c) => h('div', { class: 'hm-ch', role: 'columnheader', title: c.label }, c.label)),
    extraCol ? h('div', { class: 'hm-ch', role: 'columnheader' }, extraCol.label) : null));
  const cells = [];
  rows.forEach((r) => {
    const rowEl = h('div', { role: 'row', style: { display: 'contents' } },
      h('div', { class: 'hm-rh', role: 'rowheader', title: r.title || r.label }, r.label, r.sub ? h('span', { style: { marginLeft: '6px', color: 'var(--fg-3)', fontFamily: 'var(--font-sans)', fontWeight: '560' } }, r.sub) : null));
    cols.forEach((c) => {
      const v = cell(r, c) || { state: 'na' };
      let el;
      if (mode === 'seq' && v.value !== null && v.value !== undefined && !v.state) {
        const step = seqStep(v.value, domain);
        el = h('div', { class: 'hm-cell seq', 'data-step': String(step), style: { background: seqColor(step) } }, v.text ?? fmtNumber(v.value));
      } else {
        const st = v.state || 'na';
        el = h('div', { class: `hm-cell ${st}` },
          STATE_ICON[st] ? icon(STATE_ICON[st]) : null,
          st === 'effect' ? h('span', null, v.text ?? t('chart.effect')) : st === 'blocked' ? h('span', null, breakable(v.text ?? '')) : st === 'none' ? '—' : h('span', { class: 'sr' }, t('chart.legend_na')));
      }
      el.setAttribute('role', 'gridcell');
      el.setAttribute('tabindex', '-1');
      el.setAttribute('data-dp', '');
      if (v.aria || v.tip) el.setAttribute('aria-label', v.aria || (typeof v.tip === 'string' ? v.tip : ''));
      const tipContent = () => (typeof v.tip === 'function' ? v.tip() : tipNode(v.title || r.label, c.label, typeof v.tip === 'string' ? v.tip : null));
      el.addEventListener('pointerenter', () => showTip(el, tipContent()));
      el.addEventListener('pointerleave', () => hideTip(el));
      el.addEventListener('focus', () => showTip(el, tipContent()));
      el.addEventListener('blur', () => hideTip(el));
      if (onSelect) {
        el.style.cursor = 'pointer';
        const sel = () => onSelect(r, c, v);
        el.addEventListener('click', sel);
        el.addEventListener('dp-select', sel);
      }
      cells.push(el);
      rowEl.append(el);
    });
    if (extraCol) rowEl.append(h('div', { role: 'gridcell', style: { display: 'flex', alignItems: 'center', padding: '0 8px' } }, extraCol.render(r)));
    grid.append(rowEl);
  });
  if (cells[0]) cells[0].setAttribute('tabindex', '0');
  grid.addEventListener('keydown', (e) => {
    const i = cells.indexOf(document.activeElement);
    if (i < 0) return;
    const nc = cols.length;
    let n = i;
    if (e.key === 'ArrowRight') n = Math.min(cells.length - 1, i + 1);
    else if (e.key === 'ArrowLeft') n = Math.max(0, i - 1);
    else if (e.key === 'ArrowDown') n = Math.min(cells.length - 1, i + nc);
    else if (e.key === 'ArrowUp') n = Math.max(0, i - nc);
    else if (e.key === 'Home') n = i - (i % nc);
    else if (e.key === 'End') n = i - (i % nc) + nc - 1;
    else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); cells[i].dispatchEvent(new CustomEvent('dp-select')); return; }
    else return;
    e.preventDefault();
    cells.forEach((x) => x.setAttribute('tabindex', '-1'));
    cells[n].setAttribute('tabindex', '0');
    cells[n].focus();
  });
  const lg = legend && mode === 'state'
    ? h('div', { class: 'chart-legend' },
      h('span', null, h('i', { class: 'sw-rect', style: { '--c': 'var(--effect)' } }), t('chart.legend_effect')),
      h('span', null, h('i', { class: 'sw-rect', style: { '--c': 'var(--blocked-tint)', boxShadow: 'inset 0 0 0 1px var(--blocked-line)' } }), t('chart.legend_blocked')),
      h('span', null, h('i', { class: 'sw-rect', style: { '--c': 'var(--bg-raised)', boxShadow: 'inset 0 0 0 1px var(--line-2)' } }), t('chart.legend_none')),
      h('span', null, h('i', { class: 'sw-hatch' }), t('chart.legend_na')))
    : null;
  const fig = h('figure', { class: 'chart' });
  const scroller = h('div', { class: 'hm-scroll' }, grid);
  const tableBox = h('div', { class: 'chart-table', hidden: true });
  const top = h('div', { class: 'chart-top' }, lg);
  if (tableToggle) {
    let showing = false;
    const btn = h('button', { type: 'button', class: 'btn btn-quiet sm chart-toggle', 'aria-pressed': 'false' }, icon('table'), t('chart.show_table'));
    btn.addEventListener('click', () => {
      showing = !showing;
      btn.setAttribute('aria-pressed', String(showing));
      btn.replaceChildren(icon(showing ? 'chart' : 'table'), showing ? t('chart.show_chart') : t('chart.show_table'));
      if (showing && !tableBox.firstChild) {
        tableBox.append(simpleTable(['', ...cols.map((c) => c.label)], rows.map((r) => [r.label, ...cols.map((c) => {
          const v = cell(r, c) || { state: 'na' };
          if (mode === 'seq' && v.value !== undefined && v.value !== null) return v.text ?? fmtNumber(v.value);
          return v.state === 'effect' ? `✱ ${t('chart.effect')}` : v.state === 'blocked' ? `${t('chart.blocked_short')} · ${v.text ?? ''}` : v.state === 'none' ? '—' : t('chart.legend_na');
        })])));
      }
      tableBox.hidden = !showing;
      scroller.hidden = showing;
    });
    top.append(btn);
  }
  fig.append(top, scroller, tableBox, h('figcaption', { class: 'sr' }, [title, desc].filter(Boolean).join(' — ')));
  return fig;
}

/* ── meter (§6.13) ─────────────────────────────────────────────────────── */
export function meter({ label = '', used = 0, max = 1, paused = false, pausedNote = null, unit = '', format = null } = {}) {
  const f = format || ((v) => `${fmtNumber(v)}${unit}`);
  const ratio = max > 0 ? used / max : 0;
  const cls = ratio >= 1 ? 'full' : ratio >= 0.75 ? 'warn' : '';
  return h('div', { class: 'meter', role: 'meter', 'aria-label': label, 'aria-valuemin': '0', 'aria-valuemax': String(max), 'aria-valuenow': String(used) },
    h('div', { class: 'm-t' }, h('code', { class: 'lbl' }, label),
      h('b', null, cls === 'warn' ? icon('alert', { cls: 'warn-i' }) : null, f(used), h('small', null, ` / ${f(max)}`))),
    h('div', { class: `m-b${paused ? ' paused' : ''}${cls ? ` ${cls}` : ''}` }, h('i', { style: { width: `${Math.min(100, ratio * 100).toFixed(1)}%` } })),
    paused && pausedNote ? h('div', { class: 'm-note' }, icon('pause'), pausedNote) : null);
}

/* ── sparkline ─────────────────────────────────────────────────────────── */
export function sparkline({ values = [], width = 96, height = 24, color = 'var(--series-agent)', label = '', area = true } = {}) {
  const pts = values.map((v, i) => ({ v, i })).filter((p) => p.v !== null && p.v !== undefined && Number.isFinite(p.v));
  const svg = s('svg', { width, height, viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': label || null, class: 'spark', style: { overflow: 'visible' } });
  if (label) svg.append(s('title', null, label));
  if (pts.length < 2) return svg;
  const min = Math.min(...pts.map((p) => p.v));
  const max = Math.max(...pts.map((p) => p.v));
  const xs = (i) => 3 + (i / Math.max(1, values.length - 1)) * (width - 6);
  const ys = (v) => (max === min ? height / 2 : 3 + (1 - (v - min) / (max - min)) * (height - 6));
  const d = pts.map((p, k) => `${k ? 'L' : 'M'}${xs(p.i).toFixed(1)},${ys(p.v).toFixed(1)}`).join('');
  if (area) svg.append(s('path', { d: `${d}L${xs(pts[pts.length - 1].i)},${height}L${xs(pts[0].i)},${height}Z`, style: { fill: color, opacity: '.1' } }));
  const last = pts[pts.length - 1];
  svg.append(s('path', { d, style: { fill: 'none', stroke: color, strokeWidth: '2', strokeLinejoin: 'round', strokeLinecap: 'round' } }),
    s('circle', { cx: xs(last.i), cy: ys(last.v), r: 3, style: { fill: color, stroke: 'var(--bg-card)', strokeWidth: '2' } }));
  return svg;
}

/* ── strip / dot plot ──────────────────────────────────────────────────── */
export function stripPlot({ title = '', desc = '', groups = [], series = [], points = [], domain = null, unit = '', format = null, onSelect = null, rowHeight = 44, tableToggle = true } = {}) {
  const ser = series.map((se) => ({ ...se, color: se.color || SERIES_COLORS[se.key] || 'var(--series-agent)' }));
  const fmt = format || ((v) => `${fmtNumber(v)}${unit ? ` ${unit}` : ''}`);
  const vals = points.map((p) => p.value).filter((v) => Number.isFinite(v));
  const sc = domain ? null : niceScale(Math.max(1, ...vals), { integer: vals.every(Number.isInteger) });
  const [lo, hi] = domain || [0, sc.max];
  const ticks = domain ? niceScale(hi - lo, { max: hi - lo }).ticks.map((x) => x + lo) : sc.ticks;
  const colorOf = (key) => (ser.find((x) => x.key === key) || {}).color || 'var(--series-agent)';
  const draw = (W) => {
    const labelW = Math.min(Math.max(...groups.map((g) => textWidth(g.label)), 40) + 14, W * 0.3);
    const plotW = Math.max(80, W - labelW - 16);
    const H = groups.length * rowHeight + 26;
    const svg = s('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: 'group', 'aria-label': title || null });
    const xs = (v) => labelW + ((v - lo) / (hi - lo || 1)) * plotW;
    for (const tk of ticks) {
      svg.append(s('line', { class: tk === lo ? 'base' : 'grid', x1: xs(tk), x2: xs(tk), y1: 0, y2: groups.length * rowHeight }),
        s('text', { x: xs(tk), y: groups.length * rowHeight + 16, 'text-anchor': 'middle' }, fmt(tk)));
    }
    groups.forEach((g, gi) => {
      const yMid = gi * rowHeight + rowHeight / 2;
      svg.append(s('text', { class: 'lbl', x: labelW - 10, y: yMid + 4, 'text-anchor': 'end' }, wrapLabel(g.label, labelW - 12, 1)[0], s('title', null, g.label)));
      const mine = points.filter((p) => p.group === g.key && Number.isFinite(p.value));
      const bySeries = ser.length ? ser.map((se) => mine.filter((p) => p.series === se.key)) : [mine];
      bySeries.forEach((list, si) => {
        const off = ser.length > 1 ? (si - (ser.length - 1) / 2) * 12 : 0;
        if (list.length) {
          const sorted = list.map((p) => p.value).sort((a, b) => a - b);
          const med = sorted[Math.floor((sorted.length - 1) / 2)];
          svg.append(s('line', { x1: xs(med), x2: xs(med), y1: yMid + off - 8, y2: yMid + off + 8, style: { stroke: 'var(--fg-2)', strokeWidth: '2', strokeLinecap: 'round' } }));
        }
        list.forEach((p, k) => {
          const jitter = (((k * 37) % 7) - 3) * 1.4;
          const cx = xs(p.value);
          const cy = yMid + off + jitter;
          const grp = s('g', { role: 'img', 'aria-label': `${g.label} — ${p.label || ''} ${fmt(p.value)}` },
            s('circle', { class: 'hit', cx, cy, r: 12 }),
            s('circle', { class: 'mark dot', cx, cy, r: 4, style: { fill: p.series ? colorOf(p.series) : 'var(--series-agent)' } }));
          bindMark(grp, () => tipNode(fmt(p.value), [g.label, p.label].filter(Boolean).join(' · '), p.tip), onSelect ? () => onSelect(p) : null);
          svg.append(grp);
        });
      });
    });
    roving(svg);
    return svg;
  };
  const table = () => simpleTable([t('chart.category'), t('chart.value')], points.map((p) => [[groups.find((g) => g.key === p.group)?.label, p.label].filter(Boolean).join(' · '), fmt(p.value)]));
  return frame({ title, desc, legend: legendEl(ser, { kind: 'rect' }), draw, table, tableToggle });
}
