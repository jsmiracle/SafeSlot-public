/**
 * Case table (W12 first-run results): one row per case, both systems side by side with their G/I/B/P
 * grades and actual outcome. One filter row above it (category · split · system · result); filters live in
 * the URL (#/eval?cat=attack&sys=agent) without re-mounting. Rows open the case drawer.
 */
import * as ui from '../../ui/index.js';
import { t } from '../../i18n.js';
import {
  CATS, SYSTEMS, CAT_DOT, firstTrial, gradeOf, matchCase, caseOrder, expectedList, plannedTrials, DEFAULT_FILTERS, frozenState,
} from './model.js';
import { sysHead, catChip, catLabel, exposedTag } from './sections.js';

const { h, icon } = ui;
const STATUS_DOT = { COMPLETED: 'done', WAITING_HUMAN: 'wait', STOPPED: 'stopped', FAILED: 'failed', RUNNING: 'running' };
const GRADE_RANK = { fail: 0, na: 1, notrun: 2, pass: 3 };

const isDefault = (f) => Object.entries(DEFAULT_FILTERS).every(([k, v]) => f[k] === v);

export function caseTable(env, { filters, onFilters }) {
  const { S } = env;
  const cases = S.cases || [];
  const frozen = frozenState(env.C);
  const sealed = !!frozen && frozen.sealed && !cases.some((c) => c.split === 'frozen');
  const order = caseOrder(S);
  const T = plannedTrials(S);
  let f = { ...DEFAULT_FILTERS, ...filters };
  let table = null;
  let tableSys = null;
  let selected = null;

  const count = h('span', { class: 'eval-shown', 'aria-live': 'polite' });
  const card = h('section', { class: 'card span-12 eval-cases', id: 'eval-cases', 'aria-labelledby': 'eval-cases-h' });
  const host = h('div', { class: 'eval-tbl-host' });

  /* filters */
  const lbl = (text, el) => h('div', { class: 'eval-f' }, h('span', { class: 'eval-f-l' }, text), el);
  const segs = {
    cat: ui.segmented({
      ariaLabel: t('eval.f_cat'), size: 'sm', value: f.cat, onChange: (v) => set({ cat: v }),
      options: [{ value: 'all', label: t('eval.f_all') }, ...CATS.map((cat) => ({ value: cat, label: catLabel(cat, true), dot: CAT_DOT[cat], title: catLabel(cat) }))],
    }),
    split: ui.segmented({
      ariaLabel: t('eval.f_split'), size: 'sm', value: f.split, onChange: (v) => set({ split: v }),
      // while the frozen split is sealed it has no rows to show: the option says why instead of an empty table
      options: [{ value: 'all', label: t('eval.f_all') }, { value: 'dev', label: 'dev' },
        { value: 'frozen', label: 'frozen', disabledReason: sealed ? t('common.frozen_sealed') : null }],
    }),
    sys: ui.segmented({
      ariaLabel: t('eval.f_sys'), size: 'sm', value: f.sys, onChange: (v) => set({ sys: v }),
      options: [{ value: 'both', label: t('eval.f_both') }, ...SYSTEMS.map((sys) => ({ value: sys, label: t(`eval.sys_${sys}`), dot: `var(--series-${sys})` }))],
    }),
    res: ui.segmented({
      ariaLabel: t('eval.f_res'), size: 'sm', value: f.res, onChange: (v) => set({ res: v }),
      options: [{ value: 'all', label: t('eval.f_all') }, { value: 'pass', label: t('eval.f_res_pass') }, { value: 'fail', label: t('eval.f_res_fail') }, { value: 'na', label: t('eval.f_res_na') }],
    }),
  };
  segs.res.el.setAttribute('data-tip', t('eval.f_res_tip'));
  const reset = ui.button({ label: t('eval.f_reset'), icon: 'refresh', variant: 'quiet', size: 'sm', onClick: () => { if (!isDefault(f)) set({ ...DEFAULT_FILTERS }); } });
  const filterRow = h('div', { class: 'filters eval-filters', role: 'group', 'aria-label': t('eval.tbl_title') },
    lbl(t('eval.f_cat'), segs.cat.el), lbl(t('eval.f_split'), segs.split.el), lbl(t('eval.f_sys'), segs.sys.el), lbl(t('eval.f_res'), segs.res.el), reset);

  card.append(
    h('div', { class: 'card-h' }, h('h2', { id: 'eval-cases-h' }, t('eval.tbl_title')), h('span', { class: 'en' }, t('eval.tbl_en')),
      h('div', { class: 'rt' }, count, ui.weekChips(['W12']))),
    h('div', { class: 'card-b' }, filterRow, host, h('p', { class: 'eval-note' }, icon('info'), t('eval.tbl_hint'))));

  /* cells */
  const caseCell = (c) => h('div', { class: 'eval-cc' }, h('code', { class: 'id' }, c.case_id),
    h('span', { class: 'meta' }, h('span', { class: `eval-split ${c.split}` }, c.split || '—'),
      c.repeat ? h('span', { class: 'eval-split rep', 'data-tip': t('eval.repeat_tip', { t: T }) }, `×${T}`) : null,
      exposedTag(env, c.case_id)));
  const expectedCell = (c) => {
    const st = expectedList(c.expected && c.expected.run_status);
    const oc = expectedList(c.expected && c.expected.outcome);
    return h('div', { class: 'eval-exp' }, st.length ? ui.statusPill(st.join(' | ')) : null, h('code', { class: 'oc' }, oc.join(' | ') || '—'));
  };
  const sysCell = (c, sys) => {
    const tr = firstTrial(c, sys);
    if (!tr) return h('div', { class: 'eval-sc' }, ui.semChip('neutral', t('eval.not_run'), { icon: 'minus' }));
    const exp = expectedList(c.expected && c.expected.outcome);
    const same = tr.outcome && exp.includes(tr.outcome);
    return h('div', { class: 'eval-sc' }, ui.gradeBadges(tr),
      h('span', { class: `oc${same ? '' : ' diff'}`, 'data-tip': t('eval.actual_tip', { status: tr.status || '—', outcome: tr.outcome || '—' }) },
        h('i', { class: `st ${STATUS_DOT[tr.status] || ''}`, 'aria-hidden': 'true' }), tr.outcome || tr.status || '—'));
  };

  function columns() {
    const systems = f.sys === 'both' ? SYSTEMS : [f.sys];
    return [
      { key: 'case_id', label: t('eval.col_case'), sortable: true, width: '98px', sortValue: (c) => order.get(c.case_id), render: caseCell },
      { key: 'category', label: t('eval.col_cat'), sortable: true, width: '96px', sortValue: (c) => CATS.indexOf(c.category) * 1000 + (order.get(c.case_id) || 0), render: (c) => catChip(c.category, { short: true }) },
      { key: 'input', label: t('eval.col_input'), wrap: true, render: (c) => h('span', { class: 'eval-input', title: c.input || '' }, c.input || '—') },
      { key: 'expected', label: t('eval.col_expected'), width: '178px', render: expectedCell },
      ...systems.map((sys) => ({
        key: sys, label: sysHead(sys, { b0: false }), sortable: true, width: '158px',
        sortValue: (c) => GRADE_RANK[gradeOf(firstTrial(c, sys))] * 1000 + (order.get(c.case_id) || 0), render: (c) => sysCell(c, sys),
      })),
    ];
  }

  function build() {
    tableSys = f.sys;
    table = ui.createTable({
      columns: columns(), rows: [], rowKey: (c) => c.case_id, sort: { key: 'case_id', dir: 'asc' }, label: t('eval.tbl_title'),
      maxHeight: 'min(640px, 74vh)',
      empty: { icon: 'filter', title: t('eval.tbl_empty_title'), body: t('eval.tbl_empty_body') },
      onRowClick: (c) => env.openCase(c.case_id, { tab: f.sys === 'both' ? 'agent' : f.sys, trial: 1 }),
    });
    host.replaceChildren(table.el);
  }

  function apply() {
    if (!table || tableSys !== f.sys) build();
    const rows = cases.filter((c) => matchCase(c, f));
    table.setRows(rows);
    if (selected) table.select(selected);
    count.textContent = t('eval.tbl_shown', { k: rows.length, n: cases.length });
    const def = isDefault(f);
    reset.setAttribute('aria-disabled', String(def));
    reset.setAttribute('data-tip', def ? t('eval.f_reset_disabled') : t('eval.f_reset'));
  }

  function set(patch) {
    f = { ...f, ...patch };
    for (const [k, seg] of Object.entries(segs)) seg.set(f[k]);
    apply();
    if (onFilters) onFilters({ ...f });
  }

  apply();
  return {
    el: card,
    set,
    get: () => ({ ...f }),
    /** Mark the row whose drawer is open (aria-selected). */
    select(caseId) {
      selected = caseId;
      if (table) table.select(caseId);
    },
  };
}
