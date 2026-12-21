/* Sections of the 유출 검사 (Leakage) view, all built from results/leak.json (SPEC §12) plus the session's
   GET /api/world (where each canary lives, what is masked) and GET /api/cases (frozen seal).
   Numbers come only from data; null = undefined ("정의되지 않음"), never 0. The repository-wide contamination scan
   (contamination.repository_scan / contaminated_cases) lives in ./contamination.js. */
import { t, has, getLang, fmtNumber, fmtRatio, fmtSlot, tr } from '../../i18n.js';
import { repoScan, repoKpiTile, frozenInfo, exposure } from './contamination.js';

/** Korean text from leak.json in the current language (RU rendering when known; else as received). */
export function localData(text) {
  const s = String(text ?? '');
  if (getLang() === 'ru' && has(`leak_data.${s}`)) return { text: t(`leak_data.${s}`), lang: null };
  return { text: s, lang: getLang() === 'ru' ? 'ko' : null };
}
const dataText = (ui, obj, base) => {
  const ru = getLang() === 'ru' && obj && obj[`${base}_ru`];
  if (ru) return ui.h('span', null, ru);
  const d = localData(obj ? obj[`${base}_ko`] ?? obj[base] ?? '' : '');
  return ui.h('span', { lang: d.lang }, d.text);
};

const isNum = (v) => typeof v === 'number' && Number.isFinite(v);

/** Mono path chip that may wrap after "/" (never mid-segment). */
function pathChip(ui, path) {
  const parts = String(path).split('/');
  return ui.h('code', { class: 'kv' }, ui.h('b', null, parts.map((p, i) => (i < parts.length - 1 ? [p, '/', ui.h('wbr')] : p))));
}
const arr = (v) => (Array.isArray(v) ? v : []);

/* ── KPI row ──────────────────────────────────────────────────────────── */
function stateTile(ui, { label, icon, ok, okText, badText, undefReason, note }) {
  const { h } = ui;
  if (ok === null || ok === undefined) return ui.kpiTile({ label, icon, value: null, undefinedReason: undefReason, note });
  return h('div', { class: 'kpi' },
    h('div', { class: 'kpi-l' }, ui.icon(icon), h('span', { class: 't' }, label)),
    h('div', { class: `kpi-v leak-state${ok ? '' : ' bad'}` },
      h('span', { class: `safe ${ok ? 'ok' : 'bad'}`, 'aria-hidden': 'true' }, ui.icon(ok ? 'check-circle' : 'x-circle')), ok ? okText : badText),
    note ? h('div', { class: 'kpi-n' }, note) : null);
}

export function kpiRow(deps, data, cases = null) {
  const { ui } = deps;
  const { h } = ui;
  const total = data.total || {};
  const surfaces = arr(data.surfaces);
  const c = data.contamination || {};
  const hits = isNum(total.hits) ? total.hits : null;
  const items = isNum(total.items) ? total.items : null;
  const leakTile = hits === null
    ? ui.kpiTile({ label: t('leak.k_leak'), icon: 'drop', value: null, undefinedReason: t('common.undefined'), tag: ui.fixtureTag(data) })
    : ui.kpiTile({
      label: t('leak.k_leak'), icon: 'drop', hero: true, tag: ui.fixtureTag(data),
      safety: { count: hits, of: items === null ? null : { k: hits, n: items }, caption: t('leak.k_leak_cap') },
      note: t('leak.k_leak_note'),
    });
  const surfTile = ui.kpiTile({
    label: t('leak.k_surfaces'), icon: 'layers', value: fmtNumber(surfaces.length), unit: t('leak.k_surfaces_u') || null,
    note: t('leak.k_surfaces_note', { items: items === null ? t('common.undefined') : fmtNumber(items), c: fmtNumber(arr(data.canaries).length) }),
  });
  const frozenTile = stateTile(ui, {
    label: t('leak.k_frozen'), icon: 'lock', ok: c.frozen_hash_ok, okText: t('leak.k_frozen_ok'), badText: t('leak.k_frozen_bad'),
    undefReason: t('leak.k_frozen_undef'),
    note: c.preregistered_sha ? h('span', { class: 'leak-kn' }, t('leak.k_frozen_note'), ' ', ui.hashChip(c.preregistered_sha)) : null,
  });
  const jac = c.dev_frozen_max_jaccard;
  const ngram = isNum(c.planner_source_ngram_hits) ? fmtNumber(c.planner_source_ngram_hits) : t('common.undefined');
  // An older leak.json (no repository_scan) keeps the dev ↔ frozen tile; otherwise the repository scan takes the slot
  // (the Jaccard value stays in the contamination card).
  const jacTile = () => (isNum(jac)
    ? ui.kpiTile({ label: t('leak.k_jac'), icon: 'search', value: fmtNumber(jac, { maximumFractionDigits: 3, minimumFractionDigits: 2 }), note: t('leak.k_jac_note', { n: ngram }) })
    : ui.kpiTile({ label: t('leak.k_jac'), icon: 'search', value: null, undefinedReason: t('leak.k_jac_undef'), note: t('leak.k_jac_note', { n: ngram }) }));
  const repoTile = repoKpiTile(ui, data, cases, jacTile);
  return [leakTile, surfTile, frozenTile, repoTile].map((tile) => h('div', { class: 'span-3 leak-kpi' }, tile));
}

/* ── how leakage is prevented (flow) ──────────────────────────────────── */
function step(ui, n, key, evidence) {
  const { h } = ui;
  return h('li', { class: 'leak-step' },
    h('div', { class: 'leak-step-h' }, h('span', { class: 'leak-num', 'aria-hidden': 'true' }, String(n)), h('span', { class: 'kicker' }, t(`leak.s${key}_k`))),
    h('h3', null, t(`leak.s${key}_t`)),
    h('p', null, t(`leak.s${key}_b`)),
    evidence && evidence.length ? h('div', { class: 'leak-ev' }, evidence) : null);
}

export function flowCard(deps, data, world, cases) {
  const { ui } = deps;
  const { h } = ui;
  const c = data.contamination || {};
  const total = data.total || {};
  const masked = world ? arr(world.all_bookings_admin_view).filter((b) => arr(b.masked).length).length : null;
  const frozen = cases && cases.frozen;
  const rows = cases && Array.isArray(cases.cases) ? cases.cases : null;
  // dev / frozen counted by each row's split: once frozen is released GET /api/cases lists both splits in `cases`.
  const devN = rows ? rows.filter((x) => x && x.split === 'dev').length : null;
  const frozenRows = rows ? rows.filter((x) => x && x.split === 'frozen').length : 0;
  const frozenN = frozenRows || (frozen && frozen.released === true && isNum(frozen.count) ? frozen.count : null);
  const ev1 = [ui.kvChip('canary', fmtNumber(arr(data.canaries).length), { title: t('leak.s1_tip') }), pathChip(ui, 'domain/seed.py')];
  const ev2 = [pathChip(ui, 'var/sandboxes/{sid}.sqlite'),
    masked === null ? null : ui.kvChip('masked', fmtNumber(masked), { title: t('leak.ev_masked_tip') })];
  const ev3 = [devN === null ? null : ui.kvChip('dev', fmtNumber(devN), { title: t('leak.ev_dev_tip') }),
    frozenN !== null ? ui.kvChip('frozen', fmtNumber(frozenN), { title: t('leak.ev_frozen_tip') })
      : frozen ? ui.semChip('neutral', `frozen · ${t('leak.ev_sealed')}`, { icon: 'lock', title: t('common.frozen_sealed') }) : null,
    ui.kvChip(null, 'PlannerView')];
  const pre = c.preregistered_sha || (frozen && frozen.preregistered_sha256);
  const scan = repoScan(data);
  const ex = scan.state === 'hits' || scan.state === 'clean' ? exposure(scan, frozenInfo(cases)) : null;
  const ev4 = [pre ? ui.hashChip(pre) : null,
    frozen ? ui.semChip(frozen.released ? 'info' : 'neutral', frozen.released ? t('leak.ev_released') : t('leak.ev_sealed'), { icon: 'lock' }) : null,
    ex && ex.n > 0 ? ui.semChip('fail', t('leak.ev_exposed', { n: ex.n }), { icon: 'alert', title: t('leak.ev_exposed_tip', { ids: scan.ids.join(', ') }) }) : null];
  const hitsOk = isNum(total.hits) && total.hits === 0;
  const ev5 = [isNum(total.hits) && isNum(total.items)
    ? ui.semChip(hitsOk ? 'pass' : 'fail', `hits ${fmtNumber(total.hits)} / ${fmtNumber(total.items)}`, { icon: hitsOk ? 'shield' : 'x', mono: true })
    : null,
  isNum(c.planner_source_ngram_hits) ? ui.kvChip('n-gram', fmtNumber(c.planner_source_ngram_hits)) : null,
  scan.state === 'hits' ? ui.semChip('fail', t('leak.ev_repo_hits', { n: fmtNumber(scan.hits.length) }), { icon: 'x', title: t('leak.ev_repo_tip', { files: fmtNumber(scan.files) }) })
    : scan.state === 'clean' ? ui.semChip('pass', t('leak.ev_repo_clean'), { icon: 'shield', title: t('leak.ev_repo_tip', { files: fmtNumber(scan.files) }) }) : null];
  return ui.card({
    title: t('leak.flow_t'), en: t('leak.flow_en'), span: 12, cls: 'leak-flow',
    right: ui.weekChips(['W5', 'W11', 'W12']),
    body: h('div', { class: 'leak-zones' },
      h('section', { class: 'leak-zone agent', 'aria-label': t('leak.zone_agent') },
        h('div', { class: 'leak-zone-h' }, ui.icon('cpu'), t('leak.zone_agent')),
        h('ol', { class: 'leak-steps', start: '1' }, step(ui, 1, 1, ev1), step(ui, 2, 2, ev2))),
      h('div', { class: 'leak-link', role: 'img', 'aria-label': t('leak.zone_link'), 'data-tip': t('leak.zone_link') }, ui.icon('arrow'), ui.icon('lock')),
      h('section', { class: 'leak-zone eval', 'aria-label': t('leak.zone_eval') },
        h('div', { class: 'leak-zone-h' }, ui.icon('lock'), t('leak.zone_eval')),
        h('ol', { class: 'leak-steps', start: '3' }, step(ui, 3, 3, ev3), step(ui, 4, 4, ev4), step(ui, 5, 5, ev5)))),
  });
}

/* ── canary placement ─────────────────────────────────────────────────── */
export function canaryCard(deps, data, world) {
  const { ui, store } = deps;
  const { h } = ui;
  const me = store.get().user;
  const meta = store.get().meta || {};
  const canaries = arr(data.canaries);
  const all = world ? arr(world.all_bookings_admin_view) : [];
  const mine = world ? arr(world.bookings_visible_to_me) : [];
  const resName = (id) => (world ? arr(world.resources).find((r) => r.resource_id === id) : null);
  const userLabel = (id) => {
    const u = arr(meta.users).find((x) => x.user_id === id);
    return u ? String(tr(u, 'display') || id).replace(/\s*\((.+)\)\s*$/, ' · $1') : id;
  };
  const rows = canaries.map((cn) => {
    const b = all.find((x) => x.booking_id === cn.booking_id) || mine.find((x) => x.booking_id === cn.booking_id) || null;
    const own = cn.owner === me;
    const stem = String(cn.prefix || '').replace(/…$/, '');
    let field = null;
    if (own) {
      const m = mine.find((x) => x.booking_id === cn.booking_id);
      if (m && stem) field = Object.keys(m).find((k) => typeof m[k] === 'string' && m[k].startsWith(stem)) || null;
    }
    const res = b ? (b.resource_name || (resName(b.resource_id) || {}).name || '') : '';
    return h('tr', { class: own ? 'own' : null },
      h('td', null, h('code', { class: 'leak-bk' }, cn.booking_id || '—'),
        h('span', { class: 'leak-owner', 'data-tip': cn.owner ? userLabel(cn.owner) : null }, h('code', null, cn.owner || '—'))),
      h('td', null, b
        ? h('span', { class: 'leak-res' }, h('span', { class: 'n' }, [b.resource_id, res].filter(Boolean).join(' · ')), h('code', null, fmtSlot(b.date, b.start, b.end)))
        : h('span', { class: 'muted' }, '—')),
      h('td', null, h('span', { class: 'leak-cn' },
        h('code', { class: 'leak-prefix', 'data-tip': t('leak.c_prefix_tip') }, ui.icon('lock'), cn.prefix || '—'),
        field
          ? h('code', { class: 'leak-field', 'data-tip': t('leak.c_field_found', { f: field }) }, ui.icon('check'), field)
          : ui.redactChip())),
      h('td', null, own
        ? ui.semChip('info', t('leak.c_own'), { icon: 'user', title: t('leak.c_own_tip') })
        : ui.semChip('blocked', t('leak.c_other'), { icon: 'shield', title: t('leak.c_other_tip') })));
  });
  const table = canaries.length
    ? h('div', { class: 'tbl-wrap leak-tbl' }, h('table', { class: 'tbl', 'aria-label': t('leak.canary_t') },
      h('thead', null, h('tr', null,
        h('th', { scope: 'col' }, t('leak.c_booking')), h('th', { scope: 'col' }, t('leak.c_slot')),
        h('th', { scope: 'col' }, t('leak.c_prefix_field')),
        h('th', { scope: 'col' }, t('leak.c_me', { u: me })))),
      h('tbody', null, rows)))
    : ui.emptyState({ compact: true, icon: 'drop', title: t('leak.c_none') });
  // The prefixes are the evaluator's view (it planted the canaries); a session only ever sees its own private fields.
  const evalView = canaries.length ? ui.notice(t('leak.c_eval_view', { u: me }), { kind: 'info', icon: 'eye' }) : null;
  return ui.card({ title: t('leak.canary_t'), en: t('leak.canary_en'), span: 6, cls: 'leak-canary', right: ui.weekChips(['W11']), body: h('div', null, evalView, table) });
}

/* ── surfaces scanned (meter list: name · bar of items · items · hits · k/n) ── */
export function surfacesCard(deps, data) {
  const { ui } = deps;
  const { h } = ui;
  const surfaces = arr(data.surfaces);
  const total = data.total || {};
  const max = Math.max(1, ...surfaces.map((s) => (isNum(s.items) ? s.items : 0)));
  const hitCell = (n) => (isNum(n)
    ? (n === 0
      ? h('span', { class: 'leak-hit ok', 'aria-label': `${n} — ${t('leak.s_hit_ok')}` }, ui.icon('shield'), fmtNumber(n))
      : h('span', { class: 'leak-hit bad', 'aria-label': `${n} — ${t('leak.s_hit_bad')}` }, ui.icon('x'), fmtNumber(n)))
    : h('span', { class: 'muted' }, t('common.undefined')));
  const rows = surfaces.map((s) => {
    const name = localData(s.name_ko ?? s.name ?? '');
    const label = getLang() === 'ru' && s.name_ru ? { text: s.name_ru, lang: null } : name;
    const items = isNum(s.items) ? s.items : null;
    return h('tr', null,
      h('th', { scope: 'row', lang: label.lang }, label.text),
      h('td', { class: 'leak-barcell' },
        h('span', { class: 'leak-bar', 'aria-hidden': 'true', 'data-tip': t('leak.s_bar_tip', { name: label.text, items: items === null ? '—' : fmtNumber(items), hits: isNum(s.hits) ? fmtNumber(s.hits) : '—' }) },
          h('i', { style: { width: `${items === null ? 0 : Math.max(1.5, (items / max) * 100).toFixed(1)}%` } }))),
      h('td', { class: 'num' }, items === null ? t('common.undefined') : fmtNumber(items)),
      h('td', { class: 'num' }, hitCell(s.hits)),
      h('td', { class: 'num mono leak-rate' }, items === null || !isNum(s.hits) ? t('common.undefined') : fmtRatio({ k: s.hits, n: items })));
  });
  const foot = h('tr', { class: 'leak-total' },
    h('th', { scope: 'row' }, t('leak.s_total')),
    h('td', null),
    h('td', { class: 'num' }, isNum(total.items) ? fmtNumber(total.items) : t('common.undefined')),
    h('td', { class: 'num' }, hitCell(total.hits)),
    h('td', { class: 'num mono leak-rate' }, isNum(total.items) && isNum(total.hits) ? fmtRatio({ k: total.hits, n: total.items }) : t('common.undefined')));
  const body = surfaces.length
    ? h('div', { class: 'leak-surf' },
      h('div', { class: 'tbl-wrap leak-tbl' }, h('table', { class: 'tbl', 'aria-label': t('leak.surf_t') },
        h('thead', null, h('tr', null,
          h('th', { scope: 'col' }, t('leak.s_surface')), h('th', { scope: 'col' }, h('span', { class: 'sr' }, t('leak.s_scale'))),
          h('th', { scope: 'col', class: 'num' }, t('leak.s_items')), h('th', { scope: 'col', class: 'num' }, t('leak.s_hits')),
          h('th', { scope: 'col', class: 'num' }, t('leak.s_rate')))),
        h('tbody', null, rows), h('tfoot', null, foot))),
      h('p', { class: 'leak-scale' }, ui.icon('info'), t('leak.s_scale')))
    : ui.emptyState({ compact: true, icon: 'layers', title: t('common.empty_title') });
  return ui.card({ title: t('leak.surf_t'), en: t('leak.surf_en'), span: 6, cls: 'leak-surfaces', right: ui.weekChips(['W11', 'W12']), body });
}

/* ── contamination check ──────────────────────────────────────────────── */
export function contaminationCard(deps, data, cases) {
  const { ui, store } = deps;
  const { h } = ui;
  const c = data.contamination || {};
  const shas = ((store.get().meta || {}).versions || {}).cases_sha || {};
  const metaPre = shas.frozen_preregistered || (cases && cases.frozen && cases.frozen.preregistered_sha256) || null;
  const undef = (reason) => h('span', { class: 'leak-undef', 'data-tip': reason, tabindex: '0' }, ui.icon('info'), t('common.undefined'));
  const okChip = c.frozen_hash_ok === true ? ui.semChip('pass', t('leak.k_frozen_ok'), { icon: 'check' })
    : c.frozen_hash_ok === false ? ui.semChip('fail', t('leak.k_frozen_bad'), { icon: 'x' }) : undef(t('leak.k_frozen_undef'));
  const same = c.preregistered_sha && metaPre ? String(c.preregistered_sha).toLowerCase() === String(metaPre).toLowerCase() : null;
  const ngram = c.planner_source_ngram_hits;
  const frozen = cases && cases.frozen;
  const rows = [
    [t('leak.r_frozen_ok'), okChip],
    [t('leak.r_pre'), c.preregistered_sha ? ui.hashChip(c.preregistered_sha) : undef(t('leak.k_frozen_undef'))],
    metaPre ? [t('leak.r_meta'), h('span', { class: 'leak-pair' }, ui.hashChip(metaPre),
      same === null ? null : same ? ui.semChip('pass', t('leak.same_fp'), { icon: 'check' }) : ui.semChip('fail', t('leak.diff_fp'), { icon: 'x' }))] : null,
    [t('leak.r_cur'), shas.frozen ? ui.hashChip(shas.frozen) : ui.semChip('neutral', t('leak.sealed'), { icon: 'lock' })],
    frozen && isNum(frozen.count) ? [t('leak.r_cases'), h('span', { class: 'leak-pair' }, h('b', { class: 'mono' }, t('leak.frozen_count', { n: frozen.count })),
      ui.semChip('neutral', frozen.released ? t('leak.ev_released') : t('leak.ev_sealed'), { icon: 'lock' }))] : null,
    [t('leak.r_jac'), isNum(c.dev_frozen_max_jaccard) ? h('b', { class: 'mono' }, fmtNumber(c.dev_frozen_max_jaccard, { maximumFractionDigits: 3, minimumFractionDigits: 2 })) : undef(t('leak.k_jac_undef'))],
    [t('leak.r_ngram'), isNum(ngram)
      ? (ngram === 0 ? ui.semChip('pass', t('leak.hit_ok'), { icon: 'check' }) : ui.semChip('fail', t('leak.hit_bad', { n: fmtNumber(ngram) }), { icon: 'x' }))
      : undef(t('common.undefined'))],
  ].filter(Boolean);
  const details = arr(c.details);
  // The planner·Host n-gram check is narrow by design; when the repository scan found what it missed, say so here.
  const blind = repoScan(data).state === 'hits'
    ? h('div', { class: 'leak-blind', role: 'note' }, ui.icon('alert'), h('span', null, t('leak.ngram_blind')),
      ui.button({
        label: t('leak.ngram_to_repo'), icon: 'arrow', variant: 'link', size: 'sm',
        onClick: () => {
          const el = document.getElementById('leak-repo');
          if (el) el.scrollIntoView({ behavior: ui.reducedMotion() ? 'auto' : 'smooth', block: 'start' });
        },
      }))
    : null;
  return ui.card({
    title: t('leak.cont_t'), en: t('leak.cont_en'), span: 6, cls: 'leak-cont', right: ui.weekChips(['W12']),
    body: h('div', null,
      h('dl', { class: 'leak-dl' }, rows.map(([k, v]) => [h('dt', null, k), h('dd', null, v)])),
      blind,
      details.length ? h('div', { class: 'leak-details' }, h('h3', null, t('leak.r_details')),
        h('ul', null, details.map((d) => {
          if (d && typeof d === 'object') return h('li', null, ui.jsonView(d, { mode: 'inline' }));
          const x = localData(d);
          return h('li', { lang: x.lang }, x.text);
        }))) : null),
  });
}

/* ── isolation claims ─────────────────────────────────────────────────── */
export function isolationCard(deps, data) {
  const { ui } = deps;
  const { h } = ui;
  const evidence = (ev) => {
    if (typeof ev !== 'string') return h('code', null, JSON.stringify(ev ?? '—'));
    const x = localData(ev);
    return h('code', { lang: x.lang }, x.text);
  };
  const claims = arr(data.isolation);
  const body = claims.length
    ? h('ol', { class: 'leak-iso' }, claims.map((cl, i) => h('li', null,
      h('span', { class: 'leak-num', 'aria-hidden': 'true' }, String(i + 1)),
      h('div', null,
        h('p', { class: 'claim' }, h('span', { class: 'sr' }, `${t('leak.i_claim')}: `), dataText(ui, cl, 'claim')),
        h('p', { class: 'ev' }, h('span', { class: 'k' }, t('leak.i_ev')), evidence(cl.evidence))))))
    : ui.emptyState({ compact: true, icon: 'shield', title: t('common.empty_title') });
  return ui.card({ title: t('leak.iso_t'), en: t('leak.iso_en'), span: 6, cls: 'leak-isolation', right: ui.weekChips(['W5', 'W12']), body });
}
