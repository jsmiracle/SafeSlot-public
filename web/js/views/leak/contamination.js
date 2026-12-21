/* Repository-wide contamination scan of the 유출 검사 view (W12 p.3: frozen ≠ hidden), from results/leak.json:
     contamination.repository_scan = { scanned_files, scope[], excluded[{ path, reason_ko }],
                                       hits[{ case_id, kind: 'verbatim'|'near', similarity, path, line, excerpt }] }
     contamination.contaminated_cases = [case_id, …]
   Four states, each read from the file alone — never an invented hit:
     missing  an older leak.json without the field (the scan was not part of that run)
     sealed   repository_scan = null (the frozen inputs are not released, so nothing was compared)
     clean    hits = []
     hits     at least one hit
   Frozen inputs (the underlined shared tokens, the case-chip tooltips and the selected case's input line) come from
   GET /api/cases, which lists them only once the frozen set is released. */
import { t, getLang, fmtNumber, has } from '../../i18n.js';

const arr = (v) => (Array.isArray(v) ? v : []);
const isNum = (v) => typeof v === 'number' && Number.isFinite(v);
const natural = (a, b) => String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: 'base' });
const KIND_RANK = { verbatim: 0, near: 1 };
/* Word tokens as the producer compares them: NFKC, lower case, letters and digits ("_" and punctuation split words). */
const TOKEN = /[\p{L}\p{N}\p{M}]+/gu;
const fold = (s) => String(s ?? '').normalize('NFKC').toLowerCase();

export const tokenSet = (text) => new Set(fold(text).match(TOKEN) || []);

/** Similarity as shown everywhere in this view: 1.00, 0.714 (null → null). */
export const fmtSim = (v) => (isNum(v) ? fmtNumber(v, { minimumFractionDigits: 2, maximumFractionDigits: 3 }) : null);

/**
 * The scan as data. `ids` = contaminated_cases as written in the file (or, when that list is absent, the case ids of
 * the hits — flagged by `listed === null`); `perCase` = id → { kind (verbatim wins), sim (max), n (hits) }.
 */
export function repoScan(data) {
  const c = (data && data.contamination) || {};
  if (!Object.prototype.hasOwnProperty.call(c, 'repository_scan') || c.repository_scan === undefined) return { state: 'missing' };
  const scan = c.repository_scan;
  if (scan === null) return { state: 'sealed' };
  if (typeof scan !== 'object' || Array.isArray(scan)) return { state: 'missing' };
  const hits = arr(scan.hits)
    .filter((x) => x && typeof x === 'object' && x.case_id !== null && x.case_id !== undefined)
    .map((x) => ({ ...x, case_id: String(x.case_id), kind: String(x.kind ?? '') }))
    .sort((a, b) => natural(a.case_id, b.case_id)
      || (KIND_RANK[a.kind] ?? 9) - (KIND_RANK[b.kind] ?? 9)
      || (isNum(b.similarity) ? b.similarity : -1) - (isNum(a.similarity) ? a.similarity : -1)
      || natural(a.path, b.path) || (Number(a.line) || 0) - (Number(b.line) || 0));
  const fromHits = [...new Set(hits.map((x) => x.case_id))].sort(natural);
  const listed = Array.isArray(c.contaminated_cases) ? [...new Set(c.contaminated_cases.map(String))].sort(natural) : null;
  const perCase = new Map();
  for (const x of hits) {
    const p = perCase.get(x.case_id) || { kind: x.kind, sim: null, n: 0 };
    if ((KIND_RANK[x.kind] ?? 9) < (KIND_RANK[p.kind] ?? 9)) p.kind = x.kind;
    if (isNum(x.similarity)) p.sim = p.sim === null ? x.similarity : Math.max(p.sim, x.similarity);
    p.n += 1;
    perCase.set(x.case_id, p);
  }
  return {
    state: hits.length ? 'hits' : 'clean', scan, hits, listed, fromHits, ids: listed ?? fromHits, perCase,
    mismatch: listed !== null && listed.join(' ') !== fromHits.join(' '),
    files: isNum(scan.scanned_files) ? scan.scanned_files : null,
  };
}

/** Frozen facts from GET /api/cases: {total|null, frozenIds, inputs: id → input}. total is null while sealed. */
export function frozenInfo(cases) {
  const rows = cases && Array.isArray(cases.cases) ? cases.cases : [];
  const frozenRows = rows.filter((c) => c && c.split === 'frozen');
  const f = cases && cases.frozen;
  const released = !!(f && f.released === true);
  const total = frozenRows.length ? frozenRows.length : (released && isNum(f.count) ? f.count : null);
  return {
    total,
    frozenIds: new Set(frozenRows.map((c) => String(c.case_id))),
    inputs: new Map(rows.filter((c) => c && typeof c.input === 'string').map((c) => [String(c.case_id), c.input])),
  };
}

/** How many listed ids are frozen cases (all of them when the frozen ids are unknown), and the clean remainder. */
export function exposure(r, fi) {
  const ids = r.ids || [];
  const frozen = fi.frozenIds.size ? ids.filter((id) => fi.frozenIds.has(id)) : ids;
  const clean = fi.total !== null && fi.total >= frozen.length ? fi.total - frozen.length : null;
  return { n: frozen.length, total: fi.total, clean };
}

const kindLabel = (kind) => (kind === 'verbatim' ? t('leak.kind_verbatim') : kind === 'near' ? t('leak.kind_near') : String(kind || '—'));

/** verbatim → fail chip, near → warn chip; the contract value stays visible in mono next to the localized word. */
export function kindChip(ui, kind) {
  const { h } = ui;
  const sem = kind === 'verbatim' ? 'fail' : kind === 'near' ? 'warn' : 'neutral';
  const tip = kind === 'verbatim' ? t('leak.kind_verbatim_tip') : kind === 'near' ? t('leak.kind_near_tip') : null;
  return h('span', { class: `sc ${sem} leak-kind`, 'data-tip': tip }, ui.icon(kind === 'verbatim' ? 'x' : kind === 'near' ? 'alert' : 'dot'),
    h('code', null, kind || '—'), kind === 'verbatim' || kind === 'near' ? h('span', { class: 'w' }, kindLabel(kind)) : null);
}

/** Mono path that may wrap after "/" (never mid-segment), with an optional :line. */
export function whereChip(ui, path, line) {
  const { h } = ui;
  const parts = String(path ?? '—').split('/');
  return h('code', { class: 'kv leak-where', title: `${path ?? '—'}${isNum(line) ? `:${line}` : ''}` },
    h('b', null, parts.map((p, i) => (i < parts.length - 1 ? [p, '/', h('wbr')] : p))), isNum(line) ? h('span', { class: 'ln' }, `:${line}`) : null);
}

/** Excerpt text with the tokens it shares with the frozen input underlined (textContent only). */
function marked(h, text, ref) {
  if (!ref || !ref.size) return [text];
  const out = [];
  let last = 0;
  for (const m of text.matchAll(TOKEN)) {
    if (!ref.has(fold(m[0]))) continue;
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(h('mark', { class: 'leak-mk' }, m[0]));
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function simCell(ui, v) {
  const { h } = ui;
  if (!isNum(v)) return h('span', { class: 'muted' }, t('common.undefined'));
  const w = Math.max(0, Math.min(1, v));
  return h('span', { class: 'leak-sim', 'data-tip': t('leak.sim_tip') }, h('b', null, fmtSim(v)),
    h('span', { class: 'bar', 'aria-hidden': 'true' }, h('i', { style: { width: `${(w * 100).toFixed(1)}%` } })));
}

/** Korean data from leak.json in RU: the RU rendering when known, else as received with lang="ko" and a KO mark. */
function koText(ui, text) {
  const { h } = ui;
  const s = String(text ?? '');
  if (getLang() !== 'ru') return h('span', null, s);
  if (has(`leak_data.${s}`)) return h('span', null, t(`leak_data.${s}`));
  return h('span', null, h('span', { lang: 'ko' }, s), ' ', h('span', { class: 'leak-ko', 'data-tip': t('leak.data_ko_tip') }, t('leak.data_ko')));
}

/** One-row state callout (icon orb + title + body). */
function stateRow(ui, kind, iconName, title, body) {
  const { h } = ui;
  return h('div', { class: `leak-repo-state ${kind}` },
    h('span', { class: 'orb', 'aria-hidden': 'true' }, ui.icon(iconName)),
    h('div', { class: 'tx' }, h('b', null, title), h('p', null, body)));
}

/** Scanned files · scope · excluded paths with their reasons. */
function scopeBlock(ui, r) {
  const { h } = ui;
  const scope = arr(r.scan.scope).map(String);
  const excluded = arr(r.scan.excluded).filter((e) => e && typeof e === 'object');
  return h('div', { class: 'leak-scope' },
    h('div', { class: 'leak-scope-row' },
      h('span', { class: 'k' }, t('leak.repo_scanned')),
      h('span', { class: 'leak-files' }, r.files === null ? t('common.undefined') : fmtNumber(r.files), t('leak.repo_scanned_u') ? h('small', null, t('leak.repo_scanned_u')) : null)),
    h('div', { class: 'leak-scope-row' },
      h('span', { class: 'k' }, t('leak.repo_scope')),
      h('span', { class: 'leak-scope-v' }, scope.length ? scope.map((s) => h('code', { class: 'kv' }, s)) : h('span', { class: 'muted' }, t('common.undefined')))),
    h('div', { class: 'leak-scope-row' },
      h('span', { class: 'k' }, t('leak.repo_excluded')),
      excluded.length
        ? h('details', { class: 'leak-excl', open: true },
          h('summary', null, ui.icon('chev'), h('b', null, t('leak.repo_excluded_n', { n: excluded.length }))),
          h('ul', null, excluded.map((e) => h('li', null, whereChip(ui, e.path, null), koText(ui, e.reason_ru && getLang() === 'ru' ? e.reason_ru : e.reason_ko)))))
        : h('span', { class: 'muted' }, t('leak.repo_excluded_none'))));
}

/** KPI tile for the scan; an older leak.json (no field) keeps the previous tile (`fallback()`). */
export function repoKpiTile(ui, data, cases, fallback) {
  const r = repoScan(data);
  if (r.state === 'missing') return fallback();
  const label = t('leak.k_repo');
  if (r.state === 'sealed') return ui.kpiTile({ label, icon: 'search', value: null, undefinedReason: t('leak.k_repo_sealed'), tag: ui.fixtureTag(data) });
  const ex = exposure(r, frozenInfo(cases));
  const verbatim = r.ids.filter((id) => (r.perCase.get(id) || {}).kind === 'verbatim').length;
  return ui.kpiTile({
    label, icon: 'search', tag: ui.fixtureTag(data),
    safety: { count: ex.n, of: ex.total === null ? null : { k: ex.n, n: ex.total }, caption: t('leak.k_repo_cap') },
    note: r.state === 'hits'
      ? t('leak.k_repo_note', { v: fmtNumber(verbatim), near: fmtNumber(r.ids.length - verbatim), files: fmtNumber(r.files) })
      : t('leak.k_repo_clean_note', { files: fmtNumber(r.files) }),
  });
}

/** The card (id "leak-repo"): disclosure (hits), clean or sealed state, or "not in this file" (missing). */
export function repoScanCard(deps, data, cases) {
  const el = buildRepoCard(deps, data, cases);
  el.id = 'leak-repo';
  return el;
}

function buildRepoCard(deps, data, cases) {
  const { ui, navigate } = deps;
  const { h } = ui;
  const r = repoScan(data);
  const base = { title: t('leak.repo_t'), en: t('leak.repo_en'), span: 12, cls: `leak-repo is-${r.state}`, right: ui.weekChips(['W12']) };
  if (r.state === 'missing') return ui.card({ ...base, body: stateRow(ui, 'info', 'doc', t('leak.repo_missing_t'), t('leak.repo_missing_b')) });
  if (r.state === 'sealed') return ui.card({ ...base, body: stateRow(ui, 'sealed', 'lock', t('leak.repo_sealed_t'), t('leak.repo_sealed_b')) });

  const fi = frozenInfo(cases);
  const mismatch = r.mismatch
    ? ui.notice(t('leak.repo_mismatch', { listed: (r.listed || []).join(', ') || '—', hits: r.fromHits.join(', ') || '—' }), { kind: 'warn' })
    : null;
  if (r.state === 'clean') {
    return ui.card({ ...base, body: h('div', { class: 'leak-repo-b' },
      stateRow(ui, 'pass', 'shield', t('leak.repo_clean_t'), t('leak.repo_clean_b', { files: fmtNumber(r.files) })), mismatch, scopeBlock(ui, r)) });
  }

  const ex = exposure(r, fi);
  const openCase = (id) => navigate && navigate('eval', { case: id });
  const caseChips = r.ids.map((id) => {
    const p = r.perCase.get(id) || { kind: '', sim: null, n: 0 };
    const input = fi.inputs.get(id);
    return h('button', {
      type: 'button', class: `leak-case ${p.kind}`, onClick: () => openCase(id),
      'data-tip': [t('leak.repo_case_tip', { case: id, kind: kindLabel(p.kind), sim: fmtSim(p.sim) ?? t('common.undefined'), n: p.n }),
        input ? `${t('leak.frozen_input')}: “${input}”` : null].filter(Boolean).join(' · '),
    }, h('code', null, id), h('span', { class: 'k' }, p.kind || '—'), p.sim === null ? null : h('span', { class: 's' }, fmtSim(p.sim)),
    p.n > 1 ? h('span', { class: 'c' }, t('leak.repo_hits_n', { n: p.n })) : null);
  });
  const report = ex.total === null ? t('leak.repo_report_nototal') : t('leak.repo_report', { total: fmtNumber(ex.total), clean: fmtNumber(ex.clean) });
  const disclosure = h('div', { class: 'leak-disc', role: 'note' },
    h('span', { class: 'orb', 'aria-hidden': 'true' }, ui.icon('alert')),
    h('div', { class: 'tx' },
      h('p', { class: 'lead' }, h('b', { lang: 'en' }, 'frozen ≠ hidden'), ' ', h('span', { class: 'wkp' }, 'W12 p.3'), ' — ',
        t('leak.repo_lead', { n: ex.n }), '. ', report),
      h('p', { class: 'sub' }, t('leak.repo_body')),
      h('div', { class: 'leak-disc-acts' },
        h('span', { class: 'k' }, t('leak.repo_cases'), h('code', null, 'contaminated_cases')),
        caseChips,
        navigate ? ui.button({
          label: ex.clean === null ? t('leak.repo_to_eval_nototal') : t('leak.repo_to_eval', { clean: fmtNumber(ex.clean) }),
          icon: 'arrow', variant: 'link', size: 'sm', onClick: () => navigate('eval', { clean: '1' }),
        }) : null)));

  const table = ui.createTable({
    label: t('leak.repo_t'), dense: true, maxHeight: 340,
    rowKey: (x) => `${x.case_id}|${x.path}|${x.line}`,
    sort: { key: 'case_id', dir: 'asc' },
    onRowClick: (x) => openCase(x.case_id),
    empty: { icon: 'search', title: t('common.empty_title') },
    columns: [
      { key: 'case_id', label: t('leak.col_case'), sortable: true, width: '108px', sortValue: (x) => x.case_id, render: (x) => h('code', { class: 'leak-hit-case' }, x.case_id) },
      { key: 'kind', label: t('leak.col_kind'), sortable: true, width: '170px', sortValue: (x) => KIND_RANK[x.kind] ?? 9, render: (x) => kindChip(ui, x.kind) },
      { key: 'similarity', label: t('leak.col_sim'), align: 'right', sortable: true, width: '128px', headerTip: t('leak.sim_tip'), sortValue: (x) => (isNum(x.similarity) ? x.similarity : null), render: (x) => simCell(ui, x.similarity) },
      { key: 'path', label: t('leak.col_where'), sortable: true, width: '27%', sortValue: (x) => `${x.path}:${String(x.line ?? 0).padStart(7, '0')}`, render: (x) => whereChip(ui, x.path, x.line) },
      {
        key: 'excerpt', label: t('leak.col_excerpt'), wrap: true,
        render: (x) => {
          const input = fi.inputs.get(x.case_id);
          const ref = input ? tokenSet(input) : null;
          return h('div', { class: 'leak-exc' },
            h('code', { class: 'leak-exc-t', lang: 'ko', 'data-tip': ref ? t('leak.mark_tip') : null }, marked(h, String(x.excerpt ?? ''), ref)));
        },
      },
    ],
    rows: r.hits,
  });

  // One filter row above the table it scopes (all hits / one case); the selected case's frozen input is shown once.
  const inputLine = h('p', { class: 'leak-input', hidden: true });
  const showInput = (id) => {
    const input = id ? fi.inputs.get(id) : null;
    inputLine.hidden = !input;
    inputLine.replaceChildren(...(input ? [h('span', { class: 'k' }, `${t('leak.frozen_input')} · ${id}`), h('q', { lang: 'ko' }, input)] : []));
  };
  const filter = r.ids.length > 1 ? ui.segmented({
    ariaLabel: t('leak.repo_filter'), size: 'sm', value: 'all',
    options: [{ value: 'all', label: t('leak.repo_filter_all'), hint: String(r.hits.length) },
      ...r.fromHits.map((id) => ({ value: id, label: id, hint: String((r.perCase.get(id) || {}).n || 0) }))],
    onChange: (v) => {
      table.setRows(v === 'all' ? r.hits : r.hits.filter((x) => x.case_id === v));
      showInput(v === 'all' ? null : v);
    },
  }) : null;
  if (!filter) showInput(r.fromHits[0] || null);

  return ui.card({
    ...base,
    body: h('div', { class: 'leak-repo-b' }, disclosure, mismatch, scopeBlock(ui, r),
      h('div', { class: 'leak-hits' },
        h('div', { class: 'leak-hits-h' }, h('h3', null, ui.icon('search'), t('leak.repo_hits', { n: r.hits.length })), filter ? filter.el : null),
        inputLine,
        table.el,
        h('p', { class: 'leak-scale' }, ui.icon('info'), t('leak.repo_note'), ' · ', t('leak.mark_tip'), ' · ', t('leak.hit_row_tip')))),
  });
}
