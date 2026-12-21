/**
 * JSON viewer with syntax colours (DESIGN_SYSTEM §2.4, §6.10). Tokens are built with textContent
 * (data is untrusted). Long lines wrap at <wbr> after commas — JSON is never clipped or ellipsized.
 *
 *   jsonView(value)                                    pretty, collapsible (depth ≥ 2 starts collapsed), copy button
 *   jsonView(value, { mode: 'compact' })               one wrapped block (trace style)
 *   jsonView(value, { mode: 'inline' })                inline chip (.cd.one) for line 2 of a step
 *   jsonView(value, { comment: '// 모델의 제안 — 아직 검증 전', highlight: ['_meta'] })
 *   wireView({ request, response, transport: 'stdio' })   MCP wire block: → mcp_request / ← structuredContent
 *
 * Classes: .jk key · .js string · .jn number · .jt true · .jf false · .jnl null · .jc comment
 *          .jr redacted token (hatched; strings ending in "…" under token keys) · .jh hash · .jmeta _meta span
 */
import { h } from './dom.js';
import { icon } from './icons.js';
import { copyText } from './dom.js';
import { toast } from './toast.js';
import { t, register } from '../i18n.js';

register('json', {
  ko: {
    collapse: '접기', expand: '펼치기', copy: 'JSON 복사', keys: '{n}개 키', items: '{n}개 항목',
    request: '→ mcp_request', response: '← structuredContent', raw: '원본 응답 (wire JSON)',
    injected: '_meta ← Host 주입 (모델은 못 봄)', error: '← isError', timeout: '← 응답 없음 — 시간 초과 (결과 불명)',
  },
  ru: {
    collapse: 'Свернуть', expand: 'Развернуть', copy: 'Копировать JSON', keys: { one: '{n} ключ', few: '{n} ключа', many: '{n} ключей', other: '{n} ключа' },
    items: { one: '{n} элемент', few: '{n} элемента', many: '{n} элементов', other: '{n} элемента' },
    request: '→ mcp_request', response: '← structuredContent', raw: 'Исходный ответ (wire JSON)',
    injected: '_meta ← добавляет Host (модель не видит)', error: '← isError', timeout: '← ответа нет — таймаут (исход неизвестен)',
  },
});

const TOKEN_KEY = /(^|\/)(session|approval|token)$/i;
const HASH_KEY = /(hash|digest)$/i;
const HEX = /^[0-9a-f]{12,64}…?$/i;

function strClass(key, v) {
  if (typeof key === 'string' && TOKEN_KEY.test(key) && v.endsWith('…')) return 'jr';
  if (typeof key === 'string' && HASH_KEY.test(key) && HEX.test(v)) return 'js jh';
  return 'js';
}

function scalar(v, key) {
  if (v === null) return h('span', { class: 'jnl' }, 'null');
  if (typeof v === 'boolean') return h('span', { class: v ? 'jt' : 'jf' }, String(v));
  if (typeof v === 'number') return h('span', { class: 'jn' }, String(v));
  return h('span', { class: strClass(key, String(v)) }, JSON.stringify(String(v)));
}

const P = (s) => document.createTextNode(s);

/* compact / inline: one flowing line with <wbr> after commas */
function flat(v, key, highlight) {
  if (v === null || typeof v !== 'object') return [scalar(v, key)];
  const isArr = Array.isArray(v);
  const out = [P(isArr ? '[' : '{')];
  const entries = isArr ? v.map((x, i) => [i, x]) : Object.entries(v);
  entries.forEach(([k, x], i) => {
    const part = [];
    if (!isArr) part.push(h('span', { class: 'jk' }, JSON.stringify(k)), P(':'));
    part.push(...flat(x, k, highlight));
    if (!isArr && highlight.includes(k)) out.push(h('span', { class: 'jmeta' }, part));
    else out.push(...part);
    if (i < entries.length - 1) out.push(P(','), document.createElement('wbr'));
  });
  out.push(P(isArr ? ']' : '}'));
  return out;
}

/* pretty: indented, each object/array collapsible with a toggle button */
function pretty(v, key, depth, opts) {
  if (v === null || typeof v !== 'object') return [scalar(v, key)];
  const isArr = Array.isArray(v);
  const entries = isArr ? v.map((x, i) => [i, x]) : Object.entries(v);
  const [o, c] = isArr ? ['[', ']'] : ['{', '}'];
  if (!entries.length) return [P(o + c)];
  const pad = '  '.repeat(depth);
  const body = h('span', { class: 'jbody' });
  entries.forEach(([k, x], i) => {
    const line = [P(`\n${pad}  `)];
    if (!isArr) line.push(h('span', { class: 'jk' }, JSON.stringify(k)), P(': '));
    line.push(...pretty(x, k, depth + 1, opts));
    if (i < entries.length - 1) line.push(P(','));
    if (!isArr && opts.highlight.includes(k)) body.append(h('span', { class: 'jmeta' }, line));
    else body.append(...line);
  });
  body.append(P(`\n${pad}`));
  const count = isArr ? t('json.items', { n: entries.length }) : t('json.keys', { n: entries.length });
  const preview = h('span', { class: 'jcount', hidden: true }, ` … ${count} `);
  const startOpen = depth < opts.open;
  const btn = h('button', {
    type: 'button', class: 'jtog', 'aria-expanded': String(startOpen), 'aria-label': startOpen ? t('json.collapse') : t('json.expand'),
  }, icon('chev'));
  const set = (open) => {
    btn.setAttribute('aria-expanded', String(open));
    btn.setAttribute('aria-label', open ? t('json.collapse') : t('json.expand'));
    btn.firstChild.style.transform = open ? 'rotate(90deg)' : 'none';
    body.hidden = !open;
    preview.hidden = open;
  };
  btn.addEventListener('click', () => set(btn.getAttribute('aria-expanded') !== 'true'));
  set(startOpen);
  return [btn, P(o), body, preview, P(c)];
}

/**
 * Render JSON.
 * opts: mode 'pretty'|'compact'|'inline' (default 'pretty'); open = depth shown expanded (pretty, default 2);
 * comment (string appended as .jc); highlight = keys whose key+value get the .jmeta tint (default ['_meta']);
 * copy (default true except inline); label (aria-label for the block).
 */
export function jsonView(value, { mode = 'pretty', open = 2, comment = null, highlight = ['_meta'], copy = mode !== 'inline', label = null } = {}) {
  const opts = { open, highlight };
  if (mode === 'inline') {
    return h('span', { class: 'cd one', 'aria-label': label }, flat(value, null, highlight), comment ? [P('  '), h('span', { class: 'jc' }, comment)] : null);
  }
  const pre = h('pre', { class: `cd${mode === 'pretty' ? ' pretty' : ''}`, 'aria-label': label },
    mode === 'pretty' ? pretty(value, null, 0, opts) : flat(value, null, highlight),
    comment ? [P('   '), h('span', { class: 'jc' }, comment)] : null);
  const wrap = h('div', { class: 'jv' }, pre);
  if (copy) {
    wrap.append(h('button', {
      type: 'button', class: 'icon-btn sm jv-copy', 'aria-label': t('json.copy'), 'data-tip': t('json.copy'),
      onClick: async () => {
        const ok = await copyText(JSON.stringify(value, null, 2));
        toast({ kind: ok ? 'pass' : 'fail', title: ok ? t('common.copied') : t('common.copy_failed'), timeout: 2000 });
      },
    }, icon('copy')));
  }
  return wrap;
}

function errorText(response) {
  const c = response && Array.isArray(response.content) ? response.content.find((x) => x && x.type === 'text') : null;
  return c ? String(c.text) : '';
}

/**
 * MCP wire block (DESIGN_SYSTEM §6.10).
 * request: {method, params:{name, arguments, _meta}} ; response: wire result JSON | null (lost/timeout).
 * opts: transport ('stdio' | 'inprocess' | 'direct'), resultSlot (Node to show instead of the compact
 * structuredContent), showRaw (default true), responseState ('ok' | 'timeout').
 */
export function wireView({ request, response = undefined, transport = 'stdio', resultSlot = null, showRaw = true, responseState = null } = {}) {
  const head = h('div', { class: 'wire-h' }, h('b', null, t('json.request')), `${transport} · JSON-RPC`,
    h('span', { class: 'r inj' }, t('json.injected')));
  const box = h('div', { class: 'wire' }, head, jsonView(request, { mode: 'compact', copy: false }));
  if (response === undefined && responseState !== 'timeout') return box;
  if (response === null || responseState === 'timeout') {
    box.append(h('div', { class: 'err', style: { color: 'var(--warn)' } }, icon('clock'), t('json.timeout')));
    return box;
  }
  if (response.isError) {
    const text = errorText(response);
    const code = (text.match(/^([A-Z_]{3,}):/) || [])[1];
    box.append(h('div', { class: 'err' }, h('span', null, t('json.error')), code ? h('b', null, code) : null,
      h('span', { style: { color: 'var(--fg-2)', fontWeight: '500', whiteSpace: 'normal' } }, code ? text.slice(code.length + 1).trim() : text)));
  } else {
    box.append(h('div', { class: 'res' }, h('span', { class: 'lbl' }, t('json.response')),
      resultSlot || jsonView(response.structuredContent ?? null, { mode: 'inline' })));
  }
  if (showRaw) {
    const raw = h('details', { class: 'raw' }, h('summary', null, t('json.raw')));
    let built = false;
    raw.addEventListener('toggle', () => {
      if (raw.open && !built) {
        built = true;
        raw.append(jsonView(response, { mode: 'pretty', open: 1 }));
      }
    });
    box.append(raw);
  }
  return box;
}
