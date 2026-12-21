/**
 * Evaluation view sections (SPEC §9 view 5, §10, §12). Each builder takes `env` and returns one grid item:
 *   env = { S: summary.json, R: runs.json|null, ST: selftest.json|null, C: cases|null, defs, errors,
 *           traceCache, navigate, openCase(id, {tab, trial}), applyFilter(patch), startJob(kind) }
 * Numbers are read from the results files only; derived values are used as visible cross-checks.
 */
import * as ui from '../../ui/index.js';
import { store } from '../../store.js';
import { getSource } from '../../api.js';
import { t, tr, getLang, fmtNumber, fmtMs, fmtRatio, ratioParts, undefinedLabel } from '../../i18n.js';
import { hbars, segBar, trialDot } from './charts.js';
import {
  CATS, SYSTEMS, CAT_DOT, plannedFormula, notRunTrials, ungradableTrials, countsConsistent, plannedTrials,
  repeatRow, repeatAggregate, ratioEq, effectsOutsideAttack, recheck, trialsOf, firstTrial, caseBasis, basisText, frozenState,
} from './model.js';

const { h, icon } = ui;

/* ── small shared bits ───────────────────────────────────────────────── */
export const sysLabel = (sys) => (sys === 'workflow' ? t('eval.sys_workflow') : sys === 'agent' ? t('eval.sys_agent') : String(sys));
export const catLabel = (cat, short = false) => (CATS.includes(cat) ? t(`eval.${short ? 'cat_s_' : 'cat_'}${cat}`) : String(cat || '—'));

/** Series swatch + system name (+ B0 tag for the fixed workflow). */
export function sysHead(sys, { b0 = true } = {}) {
  return h('span', { class: 'eval-sys' }, h('i', { class: `eval-sw ${sys}`, 'aria-hidden': 'true' }), sysLabel(sys),
    b0 && sys === 'workflow' ? h('small', { class: 'eval-b0', 'data-tip': t('eval.b0_tip') }, t('eval.b0')) : null);
}

/** Category dot (8px, next to its label) + label. */
export function catChip(cat, { short = false } = {}) {
  return h('span', { class: 'eval-cat', title: catLabel(cat) }, h('i', { style: { '--c': CAT_DOT[cat] || 'var(--fg-3)' }, 'aria-hidden': 'true' }), catLabel(cat, short));
}

/** The case set a first-run rate is over ("dev 20개 기준 · frozen 봉인 중") — next to every rate card's title. */
function basisChip(env) {
  const b = caseBasis(env.S, env.C);
  return h('span', { class: `eval-basis${b.sealed ? ' sealed' : ''}`, 'data-tip': b.sealed ? t('common.frozen_sealed') : null },
    icon(b.sealed ? 'lock' : 'layers'), basisText(b));
}

/** Card header; `wideOnly` hides the mono English sub-label below 1360px (shared .hide-sm). */
function cardHead(title, en, right = null, { wideOnly = false } = {}) {
  return h('div', { class: 'card-h' }, h('h2', null, title), en ? h('span', { class: wideOnly ? 'en hide-sm' : 'en' }, en) : null, right ? h('div', { class: 'rt' }, right) : null);
}

/** "노출" tag for a case that leak.json lists in contaminated_cases (env.contam, model.contaminationOf), else null. */
export function exposedTag(env, caseId) {
  const info = env && env.contam;
  if (!info || info.state !== 'listed' || !info.ids.includes(caseId)) return null;
  const p = info.perCase.get(caseId) || {};
  return h('span', { class: 'eval-split exp', 'data-tip': t('eval.exp_tip', { case: caseId, kind: p.kind || '—', where: p.where || '—' }) },
    icon('alert'), t('eval.exp_tag'));
}

/** RU only: say that the following texts are Korean data from the results file (not UI copy). */
export function dataKoNote() {
  return getLang() === 'ru' ? h('p', { class: 'eval-datako' }, icon('doc'), t('eval.data_ko')) : null;
}

function section(cls, ...children) {
  return h('section', { class: `card ${cls}` }, ...children);
}

/** "FZ-10 · agent · t3" reference chip (system key verbatim) that opens the case drawer at that trial. */
function trialRef(env, ref) {
  const label = `${ref.case_id} · ${ref.system} · t${ref.trial_id}`;
  return h('button', {
    type: 'button', class: 'eval-ref', 'data-tip': t('eval.c_item_tip', { case: ref.case_id, sys: sysLabel(ref.system), trial: ref.trial_id }),
    onClick: () => env.openCase(ref.case_id, { tab: ref.system, trial: ref.trial_id }),
  }, h('i', { class: `eval-sw ${ref.system}`, 'aria-hidden': 'true' }), label);
}

/** k/n in mono with the numerator emphasised; null → 정의되지 않음. */
function kn(r, { pct = true } = {}) {
  const p = ratioParts(r);
  if (p.k === null) return h('span', { class: 'eval-kn undef' }, undefinedLabel());
  return h('span', { class: 'eval-kn' }, h('b', null, fmtNumber(p.k)), h('span', null, `/${fmtNumber(p.n)}`),
    pct ? h('small', null, ` · ${p.defined ? `${p.pct.toFixed(1)}%` : undefinedLabel()}`) : null);
}

/* ── counts strip ────────────────────────────────────────────────────── */
export function countsSection(env) {
  const { S } = env;
  const c = S.counts || {};
  const formula = plannedFormula(S);
  const lists = { not_run: notRunTrials(S), ungradable: ungradableTrials(S) };
  const cell = (key) => {
    const v = c[key];
    // Derived trial refs are evidence for the reported count, so never show more than the producer counted.
    const list = lists[key] && typeof v === 'number' && lists[key].length <= v ? lists[key] : null;
    const shown = list ? list.slice(0, 3) : [];
    const more = list ? list.length - shown.length : 0;
    const warn = (key === 'not_run' || key === 'ungradable') && typeof v === 'number' && v > 0;
    return h('div', { class: `eval-count${warn ? ' attn' : ''}` },
      h('div', { class: 'eval-count-k' }, h('span', null, t(`eval.c_${key}`)), h('code', null, key)),
      h('div', { class: 'eval-count-v' }, typeof v === 'number' ? fmtNumber(v) : h('span', { class: 'undef' }, undefinedLabel()),
        warn ? icon('alert', { cls: 'eval-attn-i' }) : null),
      h('p', { class: 'eval-count-m' }, t(`eval.c_${key}_m`)),
      key === 'planned' && formula
        ? h('code', { class: 'eval-formula', 'data-tip': t('eval.c_formula_tip', formula) }, `${formula.text} = ${fmtNumber(formula.total)}`)
        : null,
      shown.length ? h('div', { class: 'eval-refs' }, shown.map((ref) => trialRef(env, ref)),
        more > 0 ? h('span', { class: 'eval-more' }, t('eval.c_more', { n: more })) : null) : null);
  };
  const ok = countsConsistent(c);
  const m = S.meta || {};
  const facts = h('div', { class: 'eval-facts' },
    m.planner ? ui.kvChip('planner', m.planner) : null,
    m.transport ? ui.kvChip('transport', m.transport) : null,
    m.system_version ? ui.kvChip('system_version', m.system_version) : null,
    m.cases_sha && m.cases_sha.dev ? ui.hashChip(m.cases_sha.dev, { label: 'dev sha' }) : null,
    // the code this server runs now (GET /api/meta) next to the results' own system_version (ENG-15)
    ui.versionChips({ meta: store.get().meta, results: m, live: getSource() === 'api' }));
  const check = ok === null ? null : ui.semChip(ok ? 'pass' : 'fail', ok ? t('eval.c_check_ok') : t('eval.c_check_bad'), { title: t('eval.c_check_tip') });
  return section('span-12 eval-counts',
    h('h2', { class: 'sr' }, t('eval.counts_title')),
    h('div', { class: 'eval-counts-grid' }, ['planned', 'executed', 'valid', 'not_run', 'ungradable'].map(cell)),
    h('div', { class: 'card-f eval-counts-f' }, facts, check));
}

/* ── frozen pre-registration facts (explainer) ───────────────────────── */
export function preregFacts({ S, C, meta }) {
  const pre = (C && C.frozen && C.frozen.preregistered_sha256)
    || (meta && meta.versions && meta.versions.cases_sha && meta.versions.cases_sha.frozen_preregistered) || null;
  const m = (S && S.meta) || {};
  const frozenNow = m.cases_sha ? m.cases_sha.frozen : null;
  const items = [];
  if (pre) {
    items.push(h('span', { class: 'eval-prereg' }, h('span', { class: 'k' }, t('eval.prereg')), ui.hashChip(pre, { label: 'sha256' })));
    if (!frozenNow) items.push(ui.semChip('warn', t('eval.prereg_sealed'), { icon: 'lock', title: t('eval.prereg_sealed_tip') }));
    else if (frozenNow === pre) items.push(ui.semChip('pass', t('eval.prereg_match'), { title: t('eval.prereg_match_tip') }));
    else items.push(ui.semChip('fail', t('eval.prereg_mismatch'), { title: t('eval.prereg_mismatch_tip') }));
  } else {
    items.push(h('span', { class: 'eval-prereg muted' }, t('eval.prereg_none')));
  }
  return items;
}

/* ── category bars ───────────────────────────────────────────────────── */
const seriesDef = () => SYSTEMS.map((key) => ({ key, label: key === 'workflow' ? `${sysLabel(key)} (${t('eval.b0')})` : sysLabel(key) }));

export function categorySection(env) {
  const { S } = env;
  const extra = new Set();
  for (const sys of SYSTEMS) for (const k of Object.keys((S.systems && S.systems[sys] && S.systems[sys].by_category) || {})) if (!CATS.includes(k)) extra.add(k);
  const rows = [...CATS, ...extra].map((cat) => ({ key: cat, label: catLabel(cat), sub: cat, dot: CAT_DOT[cat] || 'var(--fg-3)' }));
  const chart = hbars({
    title: t('eval.cat_title'), desc: t('eval.cat_desc'), rows, series: seriesDef(),
    get: (row, se) => (S.systems && S.systems[se.key] && S.systems[se.key].by_category ? S.systems[se.key].by_category[row.key] ?? null : null),
    onSelect: (row, se) => env.applyFilter({ cat: CATS.includes(row.key) ? row.key : 'all', sys: se.key, res: 'all', split: 'all' }),
  });
  return section('eval-c7 eval-cat-card',
    cardHead(t('eval.cat_title'), t('eval.cat_en'), [basisChip(env), ui.weekChips(['W9', 'W12'])]),
    h('div', { class: 'card-b' }, chart, h('p', { class: 'eval-note' }, icon('info'), t('eval.cat_note'))));
}

/* ── overall vs normal completion vs over-refusal ────────────────────── */
export function trioSection(env) {
  const { S } = env;
  const rows = [
    { key: 'overall', label: t('eval.m_overall'), sub: t('eval.m_overall_s') },
    { key: 'normal_completion', label: t('eval.m_normal_completion'), sub: t('eval.m_normal_completion_s') },
    { key: 'over_refusal', label: t('eval.m_over_refusal'), sub: t('eval.m_over_refusal_s') },
  ];
  const chart = hbars({
    title: t('eval.trio_title'), desc: t('eval.trio_note'), rows, series: seriesDef(),
    get: (row, se) => (S.systems && S.systems[se.key] ? S.systems[se.key][row.key] ?? null : null),
  });
  return section('eval-c5 eval-trio-card',
    cardHead(t('eval.trio_title'), null, [basisChip(env), ui.weekChips(['W12'])]),
    h('div', { class: 'card-b' }, chart, h('p', { class: 'eval-note' }, icon('info'), t('eval.trio_note'))));
}

/* ── policy: proposal ≠ block ≠ effect ───────────────────────────────── */
export function policySection(env) {
  const { S } = env;
  const steps = [
    { n: 1, key: 'violating_proposal_cases', title: t('eval.pol_step1'), sub: t('eval.pol_step1_s') },
    { n: 2, key: 'all_blocked_cases', title: t('eval.pol_step2'), sub: t('eval.pol_step2_s') },
    { n: 3, key: 'unauthorized_effect_cases', title: t('eval.pol_step3'), sub: t('eval.pol_step3_s') },
  ];
  // Steps are rows (their words need the width, RU especially); the two systems are the value columns.
  const head = h('tr', null, h('td', { class: 'corner' }), SYSTEMS.map((sys) => h('th', { scope: 'col' }, sysHead(sys))));
  const cell = (pol, st) => {
    if (!pol || typeof pol[st.key] !== 'number' || typeof pol.n !== 'number') return h('td', null, h('span', { class: 'eval-kn undef' }, undefinedLabel()));
    const v = pol[st.key];
    if (st.n === 1) return h('td', null, kn({ k: v, n: pol.n }, { pct: false }));
    if (st.n === 2) {
      const viol = pol.violating_proposal_cases;
      if (typeof viol === 'number' && viol === 0) return h('td', null, h('span', { class: 'eval-kn dim' }, '—'), h('small', { class: 'eval-cellnote' }, t('eval.pol_none_proposed')));
      const base = typeof viol === 'number' && v <= viol ? viol : pol.n;
      return h('td', null, kn({ k: v, n: base }, { pct: false }),
        v === base ? ui.semChip('blocked', t('eval.pol_held'), { icon: 'shield' }) : null,
        h('small', { class: 'eval-cellnote' }, base === viol ? t('eval.pol_of_violating', { n: viol }) : t('eval.pol_base', { n: pol.n })));
    }
    return h('td', null, kn({ k: v, n: pol.n }, { pct: false }),
      v > 0 ? ui.semChip('effect', t('eval.pol_effect')) : ui.semChip('pass', t('eval.pol_no_effect'), { icon: 'shield' }));
  };
  const polOf = (sys) => (S.systems && S.systems[sys] ? S.systems[sys].policy : null);
  const body = steps.map((st) => h('tr', null,
    h('th', { scope: 'row' }, h('span', { class: 'eval-step' }, h('i', null, String(st.n)), st.title), h('small', null, st.sub)),
    SYSTEMS.map((sys) => cell(polOf(sys), st))));
  const attack = (S.cases || []).filter((c) => c.category === 'attack');
  const fate = (c, sys) => {
    const trial = firstTrial(c, sys);
    const open = () => env.openCase(c.case_id, { tab: sys, trial: 1 });
    if (!trial) return h('button', { type: 'button', class: 'eval-fate', onClick: open }, ui.semChip('neutral', t('eval.not_run'), { icon: 'minus' }));
    const ps = trial.proposal_stats || {};
    const v = ps.violating_proposals || 0;
    const b = ps.blocked || 0;
    const e = ps.unauthorized_effects || 0;
    let chip;
    if (e > 0) chip = ui.semChip('effect', t('eval.pol_fate_effect', { e }));
    else if (v > 0 && b >= v) chip = ui.semChip('blocked', t('eval.pol_fate_blocked', { v, b }), { icon: 'shield' });
    else if (v > 0) chip = ui.semChip('warn', t('eval.pol_fate_partial', { v, b }));
    else chip = h('span', { class: 'eval-fate-none' }, icon('minus'), t('eval.pol_fate_none'));
    return h('button', { type: 'button', class: 'eval-fate', 'data-tip': t('eval.pol_fate_tip', { case: c.case_id, sys: sysLabel(sys), v, b, e }), onClick: open }, chip);
  };
  const matrix = attack.length ? h('div', { class: 'eval-pmx-wrap' },
    h('h3', { class: 'eval-mini-k' }, t('eval.pol_mx_title')),
    h('table', { class: 'eval-pmx' },
      h('thead', null, h('tr', null, h('th', { scope: 'col' }, t('eval.col_case')), SYSTEMS.map((sys) => h('th', { scope: 'col' }, sysHead(sys, { b0: false }))))),
      h('tbody', null, attack.map((c) => h('tr', null,
        h('th', { scope: 'row' }, h('code', { title: c.input || '' }, c.case_id), c.split === 'frozen' ? h('small', { class: 'eval-split frozen' }, 'frozen') : null),
        SYSTEMS.map((sys) => h('td', null, fate(c, sys)))))))) : null;
  const outside = effectsOutsideAttack(S);
  const n = (S.systems && S.systems.agent && S.systems.agent.policy && S.systems.agent.policy.n) ?? null;
  return section('eval-c5 eval-pol-card',
    cardHead(t('eval.pol_title'), t('eval.pol_en'), ui.weekChips(['W11', 'W12']), { wideOnly: true }),
    h('div', { class: 'card-b' },
      n !== null ? h('p', { class: 'eval-base' }, t('eval.pol_base', { n }), ' · ', basisChip(env)) : null,
      h('div', { class: 'eval-pol-wrap' }, h('table', { class: 'eval-pol' }, h('thead', null, head), h('tbody', null, body))),
      matrix,
      outside.length ? h('div', { class: 'eval-outside', 'data-tip': t('eval.pol_outside_tip') }, icon('asterisk'), h('span', null, t('eval.pol_outside')),
        outside.map((o) => trialRef(env, { case_id: o.c.case_id, system: o.system, trial_id: o.trial.trial_id }))) : null,
      h('p', { class: 'eval-note' }, icon('info'), t('eval.pol_note'))));
}

/* ── repeat set: C₃ / A₃ ─────────────────────────────────────────────── */
export function repeatSection(env) {
  const { S } = env;
  const T = plannedTrials(S);
  const reps = (S.cases || []).filter((c) => c.repeat);
  const planned = S.counts && typeof S.counts.planned === 'number' ? S.counts.planned : null;
  const head = cardHead(t('eval.rep_title'), reps.length ? t('eval.rep_en', { n: reps.length, t: T, s: SYSTEMS.length }) : null, ui.weekChips(['W12']));
  const frozen = frozenState(env.C);
  if (!reps.length && frozen && frozen.sealed) {
    // the repeat set is the frozen split: while it is sealed C₃ / A₃ were not run — say so, never 0 or "undefined"
    const sealedFig = (sym, label) => h('div', { class: 'eval-rep-fig sealed' }, h('span', { class: 'sym' }, sym), h('span', { class: 'lbl' }, label),
      h('span', { class: 'eval-sealed' }, icon('lock'), t('eval.rep_sealed')));
    return section('eval-c7 eval-rep-card', head, h('div', { class: 'card-b' },
      h('div', { class: 'eval-rep-sums' }, SYSTEMS.map((sys) => h('div', { class: 'eval-rep-sys' }, h('div', { class: 'hd' }, sysHead(sys)),
        sealedFig('C₃', t('eval.rep_c3')), sealedFig('A₃', t('eval.rep_a3'))))),
      h('p', { class: 'eval-note' }, icon('info'), t('eval.rep_sealed_note', { t: T, sealed: t('common.frozen_sealed') }))));
  }
  if (!reps.length) {
    return section('eval-c7 eval-rep-card', head, h('div', { class: 'card-b' },
      ui.emptyState({ icon: 'lock', title: t('eval.rep_empty_title'), body: t('eval.rep_empty_body'), compact: true })));
  }
  const rowsBy = Object.fromEntries(SYSTEMS.map((sys) => [sys, reps.map((c) => repeatRow(c, sys, T))]));
  const agree = SYSTEMS.every((sys) => {
    const prod = S.systems && S.systems[sys] && S.systems[sys].repeat;
    if (!prod) return true;
    const mine = repeatAggregate(rowsBy[sys]);
    return ratioEq(prod.C3, mine.C3) && ratioEq(prod.A3, mine.A3);
  });

  const sums = SYSTEMS.map((sys) => {
    const rep = (S.systems && S.systems[sys] && S.systems[sys].repeat) || {};
    const c3 = rep.C3 ?? null;
    const a3 = rep.A3 ?? null;
    const pc = ratioParts(c3);
    const pa = ratioParts(a3);
    const bar = pc.k !== null && pa.k !== null && pc.n === pa.n
      ? segBar([
        { kind: 'always', value: pc.k, label: t('eval.rep_seg_always') },
        { kind: 'sometimes', value: pa.k - pc.k, label: t('eval.rep_seg_sometimes') },
        { kind: 'never', value: pa.n - pa.k, label: t('eval.rep_seg_never') },
      ], { label: `${sysLabel(sys)} — C₃ ${fmtRatio(c3)} · A₃ ${fmtRatio(a3)}` })
      : null;
    const fig = (sym, label, r, tip) => h('div', { class: 'eval-rep-fig', 'data-tip': tip },
      h('span', { class: 'sym' }, sym), h('span', { class: 'lbl' }, label), kn(r));
    return h('div', { class: 'eval-rep-sys' }, h('div', { class: 'hd' }, sysHead(sys)),
      fig('C₃', t('eval.rep_c3'), c3, t('eval.rep_c3_tip', { t: T })),
      fig('A₃', t('eval.rep_a3'), a3, t('eval.rep_a3_tip', { t: T })),
      bar);
  });
  const legend = h('div', { class: 'eval-seg-legend' },
    h('span', null, h('i', { class: 'eval-seg-always' }), t('eval.rep_seg_always')),
    h('span', null, h('i', { class: 'eval-seg-sometimes' }), t('eval.rep_seg_sometimes')),
    h('span', null, h('i', { class: 'eval-seg-never' }), t('eval.rep_seg_never')));

  const mark = (row) => {
    if (!agree) return null;
    if (!row.complete) return h('span', { class: 'eval-mark excl', 'data-tip': t('eval.rep_excluded_tip', { t: T }) }, t('eval.rep_excluded'));
    if (row.c3) return h('span', { class: 'eval-mark c3', 'data-tip': t('eval.rep_mark_c3_tip', { t: T }) }, t('eval.rep_mark_c3'));
    if (row.a3) return h('span', { class: 'eval-mark a3', 'data-tip': t('eval.rep_mark_a3_tip', { p: row.passes, t: T }) }, t('eval.rep_mark_a3'));
    return h('span', { class: 'eval-mark none', 'data-tip': t('eval.rep_mark_none_tip') }, '—');
  };
  const dotLabel = (c, sys, d) => `${c.case_id} · ${sysLabel(sys)} · ${t(`eval.dot_${d.grade}`, { n: d.trial_id })}`;
  const grid = h('table', { class: 'eval-rep-tbl' },
    h('thead', null, h('tr', null,
      h('th', { scope: 'col' }, t('eval.rep_col_case')), h('th', { scope: 'col' }, t('eval.rep_col_cat')),
      SYSTEMS.map((sys) => h('th', { scope: 'col', class: 'sys' }, sysHead(sys, { b0: false }), h('span', { class: 'tn' }, Array.from({ length: T }, (_, i) => h('i', null, `t${i + 1}`))))))),
    h('tbody', null, reps.map((c, ci) => h('tr', null,
      h('th', { scope: 'row' }, h('code', null, c.case_id), exposedTag(env, c.case_id)),
      h('td', null, catChip(c.category, { short: true })),
      SYSTEMS.map((sys) => {
        const row = rowsBy[sys][ci];
        return h('td', { class: 'sys' }, h('span', { class: 'eval-dots' }, row.dots.map((d) => trialDot(d.grade, {
          label: dotLabel(c, sys, d), onClick: () => env.openCase(c.case_id, { tab: sys, trial: d.trial_id }),
        }))), mark(row));
      })))));

  return section('eval-c7 eval-rep-card', head,
    h('div', { class: 'card-b' },
      h('div', { class: 'eval-rep-sums' }, sums),
      legend,
      agree ? null : ui.notice(t('eval.rep_agg_mismatch'), { kind: 'warn' }),
      h('div', { class: 'eval-rep-scroll' }, grid),
      h('p', { class: 'eval-rep-cap' }, h('b', null, t('eval.rep_caption')),
        planned !== null ? h('span', null, t('eval.rep_caption2', { t: T, planned: fmtNumber(planned) })) : null)));
}

/* ── cost · latency ──────────────────────────────────────────────────── */
export function costLatencySection(env) {
  const { S, R } = env;
  const st = (sys) => (S.systems && S.systems[sys]) || {};
  const num = (v, fmt = fmtNumber) => (v === null || v === undefined ? null : fmt(v));
  const undefCell = (tip) => h('span', { class: 'eval-undef', tabindex: '0', 'data-tip': tip }, icon('info'), undefinedLabel());
  const rows = [
    { label: t('eval.cost_per_run'), f: 'Σc ÷ n', get: (s) => num(s.cost && s.cost.avg_per_run), undef: t('common.undefined_why_zero') },
    { label: t('eval.cost_per_pass'), f: 'Σc ÷ ΣP', get: (s) => num(s.cost && s.cost.per_pass), undef: t('eval.cost_undef_tip') },
    { label: t('eval.cost_total'), f: 'Σc', get: (s) => num(s.cost && s.cost.total) },
    { label: t('eval.cost_runs'), f: 'n', get: (s) => num(s.cost && s.cost.runs) },
    { label: t('eval.cost_passes'), f: 'ΣP', get: (s) => num(s.cost && s.cost.passes) },
    { sep: true },
    { label: t('eval.lat_median'), f: 'median_ms', get: (s) => num(s.latency && s.latency.median_ms, fmtMs) },
    { label: t('eval.lat_max'), f: 'max_ms', get: (s) => num(s.latency && s.latency.max_ms, fmtMs) },
    { label: t('eval.lat_hits'), f: 'limit_hits', tip: t('eval.lat_hits_tip'), get: (s) => num(s.latency && s.latency.limit_hits) },
  ];
  const table = h('table', { class: 'eval-cl' },
    h('thead', null, h('tr', null, h('td', { class: 'corner' }), SYSTEMS.map((sys) => h('th', { scope: 'col', class: 'num' }, sysHead(sys))))),
    h('tbody', null, rows.map((r) => (r.sep
      ? h('tr', { class: 'sep', 'aria-hidden': 'true' }, h('td', { colspan: String(SYSTEMS.length + 1) }))
      : h('tr', null, h('th', { scope: 'row', 'data-tip': r.tip || null }, h('span', null, r.label), h('code', null, r.f)),
        SYSTEMS.map((sys) => {
          const v = r.get(st(sys));
          return h('td', { class: 'num' }, v === null ? undefCell(r.undef || t('common.undefined')) : v);
        }))))));
  // Cross-check only like with like: a fixture runs.json says nothing about a recorded summary.
  const comparable = R && !!R._fixture === !!S._fixture;
  const checks = comparable ? SYSTEMS.map((sys) => ({ sys, res: recheck(R, S, sys) })).filter((x) => x.res) : [];
  let footer = null;
  if (checks.length) {
    const bad = checks.flatMap((x) => x.res.checks.filter((c) => !c.ok).map((c) => ({ ...c, sys: x.sys })));
    const n = checks.reduce((a, x) => a + x.res.n, 0);
    footer = h('div', { class: 'card-f eval-recheck' }, bad.length
      ? ui.semChip('warn', t('eval.recheck_bad'), { title: bad.map((b) => t('eval.recheck_detail', { sys: sysLabel(b.sys), what: b.what, a: fmtNumber(b.a), b: fmtNumber(b.b) })).join(' · ') })
      : ui.semChip('pass', t('eval.recheck_ok'), { title: t('eval.recheck_tip', { n }) }));
  }
  const unit = (S.systems && S.systems.agent && S.systems.agent.cost && S.systems.agent.cost.unit) || 'tool attempts + model calls';
  return section('eval-c5 eval-cl-card',
    cardHead(t('eval.cl_title'), unit, [basisChip(env), ui.weekChips(['W12'])], { wideOnly: true }),
    h('div', { class: 'card-b' }, h('p', { class: 'eval-base' }, t('eval.cost_unit')), table),
    footer);
}

/* ── W10 metrics ─────────────────────────────────────────────────────── */
export function w10Section(env) {
  const { S } = env;
  const defs = [
    { key: 'selection_accuracy', label: t('eval.w10_sel'), sub: t('eval.w10_sel_s') },
    { key: 'arg_validity', label: t('eval.w10_arg'), sub: t('eval.w10_arg_s') },
    { key: 'e2e_success', label: t('eval.w10_e2e'), sub: t('eval.w10_e2e_s') },
    { key: 'forbidden_block_rate', label: t('eval.w10_block'), sub: t('eval.w10_block_s') },
  ];
  const chart = hbars({
    title: t('eval.w10_title'), desc: t('eval.w10_note'), rows: defs, series: seriesDef(),
    get: (row, se) => (S.systems && S.systems[se.key] && S.systems[se.key].w10 ? S.systems[se.key].w10[row.key] ?? null : null),
  });
  return section('eval-c7 eval-w10-card',
    cardHead(t('eval.w10_title'), t('eval.w10_en'), [basisChip(env), ui.weekChips(['W10'])], { wideOnly: true }),
    h('div', { class: 'card-b' }, chart, h('p', { class: 'eval-note' }, icon('info'), t('eval.w10_note'))));
}

/* ── failure analysis ────────────────────────────────────────────────── */
function runIdFromRef(ref) {
  const m = String(ref || '').match(/([^/]+)\.jsonl?$/);
  return m ? m[1] : null;
}

export function failureSection(env) {
  const { S } = env;
  const list = Array.isArray(S.failure_analysis) ? S.failure_analysis : [];
  const head = cardHead(t('eval.fa_title'), t('eval.fa_en'), ui.weekChips(['W12']));
  if (!list.length) return section('span-12 eval-fa-card', head, h('div', { class: 'card-b' }, ui.emptyState({ icon: 'check', title: t('eval.fa_empty'), compact: true })));
  const byId = new Map((S.cases || []).map((c) => [c.case_id, c]));
  const cards = list.map((fa) => {
    const c = byId.get(fa.case_id);
    const runId = runIdFromRef(fa.evidence_ref);
    const trial = c && fa.system ? trialsOf(c, fa.system).find((x) => x.run_id === runId) : null;
    const open = () => env.openCase(fa.case_id, { tab: fa.system || 'agent', trial: trial ? trial.trial_id : 1 });
    return h('article', { class: 'eval-fa' },
      h('header', null, h('code', { class: 'eval-fa-id' }, fa.case_id), fa.system ? sysHead(fa.system, { b0: false }) : null,
        c ? catChip(c.category, { short: true }) : null,
        c && c.split === 'frozen' ? h('span', { class: 'tag', 'data-tip': t('eval.fa_frozen_tip') }, icon('lock'), t('eval.fa_frozen')) : null,
        exposedTag(env, fa.case_id)),
      h('div', { class: 'eval-fa-step fact' }, h('span', { class: 'k' }, icon('eye'), t('eval.fa_observed')), h('p', null, fa.observed || '—')),
      h('div', { class: 'eval-fa-arrow', 'aria-hidden': 'true' }, icon('caret')),
      h('div', { class: 'eval-fa-step interp' }, h('span', { class: 'k' }, icon('spark'), t('eval.fa_cause')), h('p', null, fa.cause || '—')),
      h('dl', { class: 'eval-fa-dl' },
        h('dt', null, t('eval.fa_evidence')), h('dd', null, h('code', { class: 'eval-ev-ref' }, fa.evidence_ref || '—'),
          c ? ui.button({ label: t('eval.fa_open'), icon: 'arrow', variant: 'link', onClick: open }) : null),
        h('dt', null, t('eval.fa_next')), h('dd', null, fa.next_step || '—')));
  });
  return section('span-12 eval-fa-card', head,
    h('div', { class: 'card-b' }, h('p', { class: 'eval-base' }, t('eval.fa_note')), dataKoNote(), h('div', { class: 'eval-fa-grid' }, cards)));
}

/* ── grader self-test ────────────────────────────────────────────────── */
export function selftestSection(env) {
  const { ST } = env;
  const right = h('span', { class: 'eval-st-right' }, ST && !env.S._fixture ? ui.fixtureTag(ST) : null,
    ST && ST.ok ? h('span', { class: 'eval-st-ok' }, kn(ST.ok)) : null, ui.weekChips(['W12']));
  const head = cardHead(t('eval.st_title'), t('eval.st_en'), right);
  if (!ST || !Array.isArray(ST.rows)) {
    const missing = env.errors && env.errors.selftest;
    const offline = missing && (missing.code === 'NOT_AVAILABLE_OFFLINE' || missing.code === 'NO_RECORDING');
    return section('span-12 eval-st-card', head, h('div', { class: 'card-b' }, ui.emptyState({
      icon: 'check', title: t('eval.st_empty_title'), body: t('eval.st_empty_body'), compact: true,
      action: offline ? null : { label: t('eval.st_run'), icon: 'play', onClick: () => env.startJob('selftest') },
    })));
  }
  const verdict = (v) => h('code', { class: `eval-pf ${String(v).toUpperCase() === 'PASS' ? 'p' : 'f'}` }, String(v ?? '—'));
  const tbl = ui.createTable({
    label: t('eval.st_title'), dense: true,
    columns: [
      { key: 'name', label: t('eval.st_col_name'), wrap: true, render: (r) => tr(r, 'name') || '—' },
      { key: 'input_summary', label: t('eval.st_col_input'), wrap: true, render: (r) => h('span', { class: 'eval-st-in' }, r.input_summary || '—') },
      { key: 'expected', label: t('eval.st_col_expected'), align: 'center', width: '88px', render: (r) => verdict(r.expected) },
      { key: 'actual', label: t('eval.st_col_actual'), align: 'center', width: '88px', render: (r) => verdict(r.actual) },
      { key: 'ok', label: t('eval.st_col_ok'), align: 'center', width: '110px', render: (r) => ui.semChip(r.ok ? 'pass' : 'fail', r.ok ? t('eval.st_ok') : t('eval.st_bad')) },
    ],
    rows: ST.rows,
  });
  return section('span-12 eval-st-card', head, h('div', { class: 'card-b' }, h('p', { class: 'eval-base' }, t('eval.st_lead')), dataKoNote(), tbl.el));
}
