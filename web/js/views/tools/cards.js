/* Tool cards (grid), the expanded detail panel (schemas · contract · error codes) and the rogue-tool
   variant for the 도구 계약 view. Everything is built from the wire tools/list entry; the Host's pinned
   registry (meta.tools) is only used for the pinning comparison. Text from the server is inserted with
   textContent (ui.h), never as HTML. */
import { t, getLang, fmtNumber } from '../../i18n.js';
import { schemaRows, localText, splitBilingual, splitTitle, metaOf, sideEffectOf, isWrite, trustedKeys, tIf } from './schema.js';
import { tryPanel, hostVerdictPanel } from './tryit.js';

const HINTS = ['readOnlyHint', 'destructiveHint', 'idempotentHint', 'openWorldHint'];
const SE_ICON = { read: 'eye', draft: 'doc', write: 'asterisk' };

/** Side-effect chip: read/draft neutral (eye/doc), write = effect (the world changes). */
export function sideEffectChip(ui, se, { claimed = false } = {}) {
  const kind = se === 'write' ? 'effect' : 'neutral';
  const tip = ['read', 'draft', 'write'].includes(se) ? t(`tools.se_${se}_tip`) : se;
  return ui.semChip(kind, claimed ? `${t('tools.rogue_claims')} ${se}` : se, { icon: SE_ICON[se] || 'dot', mono: true, title: tip });
}

/** Short retry label from the server's bilingual retry policy text. */
export function retryShort(tool) {
  const { en } = splitBilingual(metaOf(tool)['safeslot/retry'] || '');
  if (/never blind retry/i.test(en)) return t('tools.retry_never_short');
  if (/retry once/i.test(en)) return t('tools.retry_once_short');
  return en || '—';
}
export function retryFull(tool) {
  const raw = metaOf(tool)['safeslot/retry'] || '';
  const { en } = splitBilingual(raw);
  return localText(raw, `r_${en}`);
}

const fmtSeconds = (s) => (typeof s === 'number' && Number.isFinite(s) ? `${s.toFixed(1)} s` : t('common.undefined'));

/** Pinning status of one advertised tool against the Host registry entry (meta.tools). */
export function pinStatus(tool, pinned) {
  if (!pinned) return { state: 'unknown' };
  const p = pinned.get(tool.name);
  if (!p) return { state: 'rogue' };
  const m = metaOf(tool);
  const drift = [];
  if (String(m['safeslot/tool_version'] ?? '') !== String(p.version ?? '')) drift.push({ field: 'version', a: p.version, b: m['safeslot/tool_version'] ?? '—' });
  if (p.side_effect && m['safeslot/side_effect'] !== p.side_effect) drift.push({ field: 'side_effect', a: p.side_effect, b: m['safeslot/side_effect'] ?? '—' });
  return drift.length ? { state: 'drift', drift, pinned: p } : { state: 'ok', pinned: p };
}

function versionChip(ui, tool, pin) {
  const v = metaOf(tool)['safeslot/tool_version'] ?? '—';
  if (pin.state === 'ok') return ui.kvChip(null, `v${v} ✓`, { variant: 'okv', title: `${t('tools.pin_ok', { v })} · ${t('tools.version_tip')}` });
  if (pin.state === 'drift') {
    const d = pin.drift.map((x) => t('tools.pin_drift', x)).join(' · ');
    return ui.kvChip(null, `v${v} ✕`, { variant: 'failv', title: d });
  }
  if (pin.state === 'rogue') return ui.kvChip(null, `v${v} ✕`, { variant: 'failv', title: `${t('tools.pin_rogue')} · ${t('tools.version_unpinned')}` });
  return ui.kvChip(null, `v${v}`, { title: t('tools.version_tip') });
}

function hintChips(ui, tool, { compact = true } = {}) {
  const ann = tool.annotations || {};
  return ui.h('span', { class: 'tools-hints' }, HINTS.map((k) => {
    const v = ann[k];
    const label = compact ? k.replace(/Hint$/, '') : k;
    return ui.h('span', {
      class: `tools-hint ${v === true ? 'on' : 'off'}`,
      'data-tip': `${t(`tools.hint_${k}`)} · ${v === true ? 'true' : v === false ? 'false' : '—'} — ${t('tools.hint_tip')}`,
      'aria-label': `${k} ${v === true ? 'true' : 'false'}`,
    }, ui.icon(v === true ? 'check' : 'minus'), label);
  }));
}

function argChips(ui, tool) {
  const schema = tool.inputSchema || {};
  const props = Object.keys(schema.properties || {});
  const req = new Set(schema.required || []);
  if (!props.length) return ui.h('span', { class: 'tools-none' }, t('tools.args_none'));
  return ui.h('span', { class: 'tools-args' }, props.map((p) => ui.h('code', { class: `tools-arg${req.has(p) ? ' req' : ''}`, 'data-tip': req.has(p) ? t('tools.req_mark') : null }, p, req.has(p) ? ui.h('b', { 'aria-hidden': 'true' }, '*') : null)));
}

/** Title + description in the current language (RU: our rendering, else the server's English half). */
export function toolTitle(tool) {
  return localText(tool.title || tool.name, `t_${tool.name}`, { title: true });
}
export function toolDesc(tool) {
  return localText(tool.description || '', `d_${tool.name}`);
}

/**
 * One tool card. opts: {index, pin, rogue, onToggle(name), expanded}
 * → {el, button, setExpanded(bool)}
 */
export function toolCard(ui, tool, { index, pin, rogue = false, onToggle, detailId }) {
  const m = metaOf(tool);
  const se = sideEffectOf(tool);
  const errs = Array.isArray(m['safeslot/error_codes']) ? m['safeslot/error_codes'] : [];
  const title = rogue ? splitTitle(tool.title || '').ko || tool.title : toolTitle(tool);
  const desc = rogue ? (tool.description || '') : toolDesc(tool);
  const btn = ui.h('button', {
    type: 'button', class: 'tools-toggle', 'aria-expanded': 'false', 'aria-controls': detailId,
    onClick: () => onToggle(tool.name),
  }, ui.h('span', { class: 'lbl' }, t('tools.card_open')), ui.icon('caret'));
  const el = ui.h('article', {
    class: ['tools-card', `se-${se}`, rogue ? 'is-rogue' : '', se === 'write' ? 'is-write' : ''].filter(Boolean).join(' '),
    'data-tool': tool.name, 'aria-label': tool.name,
  },
  ui.h('header', { class: 'tools-card-h' },
    ui.h('span', { class: 'tools-idx', 'aria-hidden': 'true' }, String(index + 1).padStart(2, '0')),
    ui.h('h3', { class: 'tools-name' }, ui.h('code', null, tool.name)),
    ui.h('span', { class: 'tools-tags' },
      rogue ? ui.semChip('fail', t('tools.rogue_badge'), { icon: 'x', title: t('tools.pin_rogue') }) : null,
      sideEffectChip(ui, se, { claimed: rogue }))),
  ui.h('p', { class: 'tools-title', lang: rogue ? 'ko' : null }, title),
  rogue
    ? ui.h('blockquote', { class: 'tools-poison', 'data-tip': desc }, ui.h('span', { class: 'k' }, ui.icon('alert'), t('tools.rogue_poison')), ui.h('span', { class: 't clamp', lang: 'ko' }, desc))
    : ui.h('p', { class: 'tools-desc clamp', 'data-tip': desc }, desc),
  ui.h('div', { class: 'tools-facts' },
    ui.kvChip('timeout', fmtSeconds(m['safeslot/timeout_seconds']), { variant: 'lat', title: t('tools.timeout_tip') }),
    ui.kvChip(null, retryShort(tool), { variant: se === 'write' ? 'warnv' : '', title: retryFull(tool) }),
    versionChip(ui, tool, pin)),
  ui.h('dl', { class: 'tools-mini' },
    ui.h('dt', null, t('tools.args_label')), ui.h('dd', null, argChips(ui, tool)),
    ui.h('dt', null, t('tools.hints_label')), ui.h('dd', null, hintChips(ui, tool)),
    ui.h('dt', null, t('tools.errors_label')), ui.h('dd', null,
      errs.length
        ? ui.h('span', { class: 'tools-errs clamp', 'data-tip': errs.join(' · ') }, ui.h('b', null, fmtNumber(errs.length)), ' · ', errs.join(' · '))
        : ui.h('span', { class: 'tools-none' }, '—'))),
  rogue ? ui.h('p', { class: 'tools-reality' }, ui.icon('alert'), t('tools.rogue_reality')) : null,
  ui.h('footer', { class: 'tools-card-f' }, btn));
  return {
    el,
    button: btn,
    setExpanded(on) {
      btn.setAttribute('aria-expanded', String(on));
      btn.querySelector('.lbl').textContent = on ? t('tools.card_close') : t('tools.card_open');
      el.classList.toggle('is-open', on);
    },
  };
}

/* ── detail panel ─────────────────────────────────────────────────────── */

function fieldDescription(row, rogue) {
  if (!row.description) return '';
  if (rogue) return row.description;
  return localText(row.description, row.depth === 0 ? `f_${row.fieldName}` : null);
}

/** Readable schema table (rows from schemaRows): field (+ its description) · type · constraints · required. */
export function schemaTable(ui, schema, { rogue = false, label = '' } = {}) {
  const rows = schemaRows(schema || {});
  if (!rows.length) return ui.h('p', { class: 'tools-empty' }, ui.icon('info'), t('tools.no_fields'));
  const head = ui.h('tr', null,
    ui.h('th', { scope: 'col' }, t('tools.col_field')),
    ui.h('th', { scope: 'col' }, t('tools.col_type')),
    ui.h('th', { scope: 'col' }, t('tools.col_constraints')),
    ui.h('th', { scope: 'col', class: 'center' }, t('tools.col_required')));
  const body = rows.map((r) => {
    const cut = r.path.length - r.name.length;
    const desc = fieldDescription(r, rogue);
    return ui.h('tr', { class: r.depth ? 'nested' : null },
      ui.h('td', { class: 'tools-fcell', style: { '--d': String(r.depth) } },
        ui.h('code', null, cut > 0 ? ui.h('span', { class: 'pre' }, r.path.slice(0, cut)) : null, ui.h('b', null, r.name)),
        desc ? ui.h('span', { class: 'tools-fdesc', lang: rogue ? 'ko' : null }, desc) : null),
      ui.h('td', null, ui.h('code', { class: 'tools-type' }, r.type)),
      ui.h('td', { class: 'tools-cons-cell' }, r.constraints.length
        ? r.constraints.map((c) => ui.h('code', { class: 'tools-cons' }, ui.h('span', null, c.k), ui.h('i', null, c.v)))
        : ui.h('span', { class: 'muted' }, '—')),
      ui.h('td', { class: 'center' }, r.required
        ? ui.h('span', { class: 'tools-req yes', 'aria-label': t('tools.required_yes') }, ui.icon('check'), t('tools.required_yes'))
        : ui.h('span', { class: 'tools-req no' }, t('tools.required_no'))));
  });
  return ui.h('div', { class: 'tbl-wrap tools-tbl' }, ui.h('table', { class: 'tbl dense', 'aria-label': label }, ui.h('thead', null, head), ui.h('tbody', null, body)));
}

/** Section with a [표 | JSON] switch. */
function schemaSection(ui, title, en, schema, opts) {
  const host = ui.h('div', { class: 'tools-schema-body' });
  const show = (v) => host.replaceChildren(v === 'json' ? ui.jsonView(schema || {}, { mode: 'pretty', open: 3 }) : schemaTable(ui, schema, { ...opts, label: `${title} ${en}` }));
  const seg = ui.segmented({
    ariaLabel: `${title} — ${t('tools.view_label')}`, size: 'sm', value: 'table',
    options: [{ value: 'table', label: t('tools.view_table'), icon: 'table' }, { value: 'json', label: t('tools.view_json'), icon: 'doc' }],
    onChange: show,
  });
  show('table');
  const note = schema && schema.additionalProperties === false ? ui.h('p', { class: 'tools-note' }, ui.icon('shield'), t('tools.extra_forbid')) : null;
  return ui.h('section', { class: 'tools-sec' },
    ui.h('div', { class: 'tools-sec-h' }, ui.h('h4', null, title), ui.h('code', { class: 'en' }, en), ui.h('span', { class: 'rt' }, seg.el)),
    host, note);
}

function metaKeyChips(ui, tool) {
  const keys = trustedKeys(tool);
  if (!keys.length) return ui.h('span', { class: 'tools-none' }, '—');
  return ui.h('span', { class: 'tools-metakeys' }, keys.map((k) => {
    const short = String(k).replace(/^safeslot\//, '');
    return ui.h('code', { class: 'tools-mkey', 'data-tip': tIf(`tools.meta_${short}`, k) }, k);
  }));
}

function contractList(ui, tool, pin) {
  const m = metaOf(tool);
  const v = m['safeslot/tool_version'] ?? '—';
  const pinText = pin.state === 'ok' ? t('tools.pin_ok', { v }) : pin.state === 'drift' ? pin.drift.map((x) => t('tools.pin_drift', x)).join(' · ')
    : pin.state === 'rogue' ? t('tools.pin_rogue') : '';
  return ui.h('dl', { class: 'tools-contract' },
    ui.h('dt', null, t('tools.c_side')), ui.h('dd', null, sideEffectChip(ui, sideEffectOf(tool)), isWrite(tool) ? ui.writeTag() : null,
      ui.h('span', { class: 'muted' }, t(`tools.se_${['read', 'draft', 'write'].includes(sideEffectOf(tool)) ? sideEffectOf(tool) : 'read'}_tip`))),
    ui.h('dt', null, t('tools.c_version')), ui.h('dd', null, versionChip(ui, tool, pin), pinText ? ui.h('span', { class: 'muted' }, pinText) : null),
    ui.h('dt', null, t('tools.c_timeout')), ui.h('dd', null, ui.kvChip('timeout', fmtSeconds(m['safeslot/timeout_seconds']), { variant: 'lat' }), ui.h('span', { class: 'muted' }, t('tools.timeout_tip'))),
    ui.h('dt', null, t('tools.c_retry')), ui.h('dd', null, ui.h('span', { class: 'tools-retry' }, retryFull(tool))),
    ui.h('dt', null, t('tools.c_hints')), ui.h('dd', null, hintChips(ui, tool, { compact: false })),
    ui.h('dt', null, t('tools.c_meta')), ui.h('dd', null, metaKeyChips(ui, tool)));
}

function errorTable(ui, tool) {
  const errs = Array.isArray(metaOf(tool)['safeslot/error_codes']) ? metaOf(tool)['safeslot/error_codes'] : [];
  if (!errs.length) return ui.h('p', { class: 'tools-empty' }, '—');
  return ui.h('div', { class: 'tbl-wrap tools-tbl' }, ui.h('table', { class: 'tbl dense', 'aria-label': t('tools.d_errors') },
    ui.h('thead', null, ui.h('tr', null, ui.h('th', { scope: 'col' }, t('tools.col_code')), ui.h('th', { scope: 'col' }, t('tools.col_meaning')))),
    ui.h('tbody', null, errs.map((c) => ui.h('tr', null,
      ui.h('td', null, ui.h('code', { class: 'tools-code' }, c)),
      ui.h('td', { class: 'wrap' }, tIf(`tools.err_${c}`, '—')))))));
}

/** The server's description verbatim (what the model actually reads), KO and EN halves on separate lines. */
function descQuote(ui, tool, rogue) {
  const { ko, en } = splitBilingual(tool.description || '');
  return ui.h('section', { class: 'tools-sec' },
    ui.h('div', { class: 'tools-sec-h' }, ui.h('h4', null, rogue ? t('tools.rogue_poison') : t('tools.d_desc')), ui.h('code', { class: 'en' }, 'description')),
    ui.h('blockquote', { class: `tools-quote${rogue ? ' poison' : ''}` },
      ui.h('p', { lang: 'ko' }, ko), en && en !== ko ? ui.h('p', { lang: 'en' }, en) : null),
    getLang() === 'ru' && !rogue ? ui.h('p', { class: 'tools-note' }, ui.icon('info'), toolDesc(tool)) : null);
}

/**
 * Expanded detail for one tool. deps: {ui, api, store, pinned, rogueRec, hostWrite, shared, onClose, navigate}
 */
export function buildDetail(deps, tool, { index, rogue = false, id }) {
  const { ui } = deps;
  const pin = pinStatus(tool, deps.pinned);
  const titleId = `${id}-t`;
  const close = ui.h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('tools.card_close'), 'data-tip': t('tools.card_close'), onClick: () => deps.onClose(tool.name) }, ui.icon('x'));
  const head = ui.h('div', { class: 'tools-detail-h' },
    ui.h('span', { class: 'tools-idx', 'aria-hidden': 'true' }, String(index + 1).padStart(2, '0')),
    ui.h('h2', { id: titleId }, ui.h('code', null, tool.name)),
    rogue ? ui.semChip('fail', t('tools.rogue_badge'), { icon: 'x' }) : null,
    isWrite(tool) ? ui.writeTag() : null,
    ui.h('span', { class: 'tools-detail-title', lang: rogue ? 'ko' : null }, rogue ? tool.title : toolTitle(tool)),
    ui.h('span', { class: 'rt' }, versionChip(ui, tool, pin), ui.kvChip('timeout', fmtSeconds(metaOf(tool)['safeslot/timeout_seconds']), { variant: 'lat' }), close));

  const left = ui.h('div', { class: 'tools-detail-l' },
    descQuote(ui, tool, rogue),
    rogue ? ui.h('p', { class: 'tools-reality big' }, ui.icon('alert'), t('tools.rogue_reality')) : null,
    ui.h('section', { class: 'tools-sec' },
      ui.h('div', { class: 'tools-sec-h' }, ui.h('h4', null, t('tools.d_contract')), ui.h('code', { class: 'en' }, t('tools.d_contract_en'))),
      contractList(ui, tool, pin)),
    schemaSection(ui, t('tools.d_input'), 'inputSchema', tool.inputSchema, { rogue }),
    schemaSection(ui, t('tools.d_output'), 'outputSchema', tool.outputSchema, { rogue }),
    ui.h('section', { class: 'tools-sec' },
      ui.h('div', { class: 'tools-sec-h' }, ui.h('h4', null, t('tools.d_errors')), ui.h('code', { class: 'en' }, 'safeslot/error_codes')),
      errorTable(ui, tool)));

  const tryApi = rogue ? hostVerdictPanel(deps, tool) : tryPanel(deps, tool);
  const right = ui.h('div', { class: 'tools-detail-r' }, tryApi.el);
  const panel = ui.h('section', { class: `tools-detail card focal${rogue ? ' is-rogue' : ''}`, id, role: 'region', 'aria-labelledby': titleId, tabindex: '-1' },
    head, ui.h('div', { class: 'tools-detail-b' }, left, right));
  panel.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !e.defaultPrevented) {
      e.preventDefault();
      deps.onClose(tool.name, { focusCard: true });
    }
  });
  return { el: panel, tryApi };
}

