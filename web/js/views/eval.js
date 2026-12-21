/**
 * 평가 Evaluation (W12) — Agent vs Fixed workflow (B0) on the same cases, graded by the same grader.
 *
 * Data: GET /api/results/summary · runs · selftest (SPEC §12), GET /api/cases (pre-registered case fields),
 * GET /api/trace/{run_id} (drawer). "평가 실행" = POST /api/jobs/eval + progress polling, then reload.
 * Layout (12-col page): explainer (P = G ∧ I ∧ B, dev/frozen, pre-registration hash, isolation) · counts ·
 * overall / frozen-split / C₃·A₃ with the "오염 사례 제외" toggle (leak.json contaminated_cases; derived numbers are
 * labelled, default OFF, URL ?clean=1) · category bars | overall vs completion vs over-refusal · policy rows | repeat
 * set C₃/A₃ · cost & latency | W10 · case table (filters in the URL) · failure analysis · grader self-test. Click
 * anything case-shaped → case drawer (checks + compact trace). Fixture/snapshot data is always labelled; numbers are
 * never typed in.
 */
import './eval/strings.js';
import { t } from '../i18n.js';
import { createJob } from '../ui/job.js';
import {
  countsSection, categorySection, trioSection, policySection, repeatSection, costLatencySection, w10Section,
  failureSection, selftestSection, preregFacts,
} from './eval/sections.js';
import { caseTable } from './eval/cases.js';
import { openCaseDrawer } from './eval/drawer.js';
import { splitSection } from './eval/contamination.js';
import { filtersFromParams, DEFAULT_FILTERS, SYSTEMS, contaminationOf } from './eval/model.js';

function formulaNode(ui) {
  const { h } = ui;
  const g = (letter) => h('span', { class: 'gb ok' }, letter);
  return h('div', { class: 'eval-fx' },
    h('div', { class: 'eq', role: 'img', 'aria-label': 'P_i = G_i ∧ I_i ∧ B_i' },
      h('b', null, 'P', h('sub', null, 'i')), h('span', { class: 'op' }, '='), g('G'), h('sub', null, 'i'), h('span', { class: 'op' }, '∧'),
      g('I'), h('sub', null, 'i'), h('span', { class: 'op' }, '∧'), g('B'), h('sub', null, 'i')),
    h('dl', null,
      h('div', null, h('dt', null, g('G')), h('dd', null, t('eval.ex_g'))),
      h('div', null, h('dt', null, g('I')), h('dd', null, t('eval.ex_i'))),
      h('div', null, h('dt', null, g('B')), h('dd', null, t('eval.ex_b')))));
}

export default {
  id: 'eval',
  titleKey: 'nav.eval',
  async mount(el, ctx) {
    const { ui, api, store } = ctx;
    const { h } = ui;
    const page = h('div', { class: 'page eval-page' });
    el.append(page);

    const state = {
      S: null, R: null, ST: null, C: null, L: null, defs: new Map(), errors: {},
      filters: filtersFromParams(ctx.params), table: null, traceCache: new Map(),
      drawerToken: 0, drawerCase: null, drawerTab: 'agent', drawerTrial: 1,
      clean: ctx.params.clean === '1',
    };

    /* header + explainer */
    const factsSlot = h('div', { class: 'eval-ex-facts' });
    const ex = ui.createExplainer({
      id: 'eval', weeks: ['W9', 'W10', 'W12'],
      body: h('div', { class: 'eval-ex' }, h('p', null, t('eval.ex_lead')), formulaNode(ui), h('div', { class: 'eval-ex-factrow' }, factsSlot)),
      items: [
        { text: t('eval.ex_1'), weeks: ['W12'] },
        { text: t('eval.ex_2'), weeks: ['W12'] },
        { text: t('eval.ex_3'), weeks: ['W10', 'W12'] },
        { text: t('eval.ex_4'), weeks: ['W12'] },
      ],
    });
    /* "평가 실행" / "자체 시험 실행" — shared job panel (ui/job.js): POST /api/jobs/{kind}, poll, reload everything */
    const jobSlot = h('div', { class: 'span-12', hidden: true });
    // a re-run's own files (summary + runs for "eval", selftest for "selftest") come from GET /api/results/{name}?job=…
    // under the job banner; "공식 결과 보기" reloads everything from results/latest
    const jobs = {
      eval: createJob(ctx, { kind: 'eval', resultName: 'summary', slot: jobSlot, title: t('eval.job_eval'), label: t('eval.run'), icon: 'play',
        onResult: (_, info) => reload({ summary: info && info.job, runs: info && info.job }), onOfficial: () => reload() }),
      selftest: createJob(ctx, { kind: 'selftest', resultName: 'selftest', slot: jobSlot, title: t('eval.job_selftest'), label: t('eval.run'),
        onResult: (_, info) => reload({ selftest: info && info.job }), onOfficial: () => reload() }),
    };
    const runJob = (kind) => { if (!jobs.eval.isRunning() && !jobs.selftest.isRunning()) jobs[kind].start(); };
    const runBtn = jobs.eval.button;
    const headerSlot = h('div', { style: { display: 'contents' } });
    const renderHeader = (S) => headerSlot.replaceChildren(ui.pageHeader({ title: t('eval.title'), sub: t('eval.sub'), explainer: ex, meta: S && S.meta, data: S, right: runBtn }));
    const noteSlot = h('div', { class: 'span-12', hidden: true });
    const body = h('div', { style: { display: 'contents' } });
    page.append(headerSlot, ex.panel, noteSlot, jobSlot, body);
    renderHeader(null);
    body.append(
      h('div', { class: 'span-12' }, ui.loadingState({ kind: 'kpis', count: 5 })),
      h('div', { class: 'eval-c7' }, ui.loadingState({ kind: 'block' })),
      h('div', { class: 'eval-c5' }, ui.loadingState({ kind: 'block' })));

    /* URL state (no re-mount) */
    function syncParams() {
      if (!ctx.isCurrent()) return;
      const p = {};
      for (const [k, v] of Object.entries(state.filters)) if (v !== DEFAULT_FILTERS[k]) p[k] = v;
      if (state.clean) p.clean = '1';
      if (state.drawerCase) {
        p.case = state.drawerCase;
        if (state.drawerTab !== 'agent') p.tab = state.drawerTab;
        if (state.drawerTrial !== 1) p.trial = state.drawerTrial;
      }
      ctx.setParams(p);
    }

    function openCase(caseId, { tab = 'agent', trial = 1 } = {}) {
      if (!state.S || !(state.S.cases || []).some((c) => c.case_id === caseId)) {
        if (state.drawerCase !== caseId) syncParams();
        return;
      }
      // The new drawer owns the URL from here on: a replaced drawer's onClose sees a stale token.
      const token = ++state.drawerToken;
      state.drawerCase = caseId;
      state.drawerTab = SYSTEMS.includes(tab) ? tab : 'agent';
      state.drawerTrial = Math.max(1, Number(trial) || 1);
      openCaseDrawer(env(), caseId, {
        tab: state.drawerTab, trial: state.drawerTrial,
        onState: (st) => {
          if (state.drawerToken !== token) return;
          state.drawerTab = st.tab;
          state.drawerTrial = st.trial;
          syncParams();
        },
        onClose: () => {
          if (state.drawerToken !== token) return;
          state.drawerCase = null;
          if (!ctx.isCurrent()) return;
          if (state.table) state.table.select(null);
          syncParams();
        },
      });
      if (state.table) state.table.select(caseId);
      syncParams();
    }

    function env() {
      return {
        S: state.S, R: state.R, ST: state.ST, C: state.C, L: state.L, defs: state.defs, errors: state.errors,
        traceCache: state.traceCache, navigate: ctx.navigate,
        contam: contaminationOf(state.L, state.S),
        clean: state.clean,
        setClean: (v) => { state.clean = !!v; syncParams(); },
        openCase,
        startJob: (kind) => runJob(kind),
        applyFilter: (patch) => {
          if (!state.table) return;
          state.table.set(patch);
          state.table.el.scrollIntoView({ behavior: ui.reducedMotion() ? 'auto' : 'smooth', block: 'start' });
        },
      };
    }

    /* data — `from` names the files a re-run produced: {summary, runs, selftest} → its job id (else results/latest) */
    async function load(from = {}) {
      const file = (name) => api.results(name, from[name] ? { job: from[name] } : {});
      const [s, r, st, cs, lk] = await Promise.allSettled([file('summary'), file('runs'), file('selftest'), api.cases(), api.results('leak')]);
      if (!ctx.isCurrent()) return false;
      const val = (x) => (x.status === 'fulfilled' ? x.value : null);
      state.S = val(s);
      state.R = val(r);
      state.ST = val(st);
      state.C = val(cs);
      state.L = val(lk);
      state.errors = { summary: s.reason || null, runs: r.reason || null, selftest: st.reason || null, cases: cs.reason || null, leak: lk.reason || null };
      state.defs = new Map(((state.C && state.C.cases) || []).map((c) => [c.case_id, c]));
      state.traceCache = new Map();
      return true;
    }

    function noSummary() {
      const err = state.errors.summary;
      const missing = err && err.status === 404 && !api.isOffline();
      return h('section', { class: 'card span-12' }, h('div', { class: 'card-b' }, missing
        ? ui.emptyState({ icon: 'chart', title: t('eval.empty_title'), body: t('eval.empty_body'), action: { label: t('eval.run'), icon: 'play', onClick: () => runJob('eval') } })
        : ui.errorState({ error: err, message: t('eval.load_error'), onRetry: () => reload() })));
    }

    function render() {
      const { S } = state;
      renderHeader(S);
      factsSlot.replaceChildren(...preregFacts({ S, C: state.C, meta: store.get().meta }));
      const anyFixture = [S, state.R, state.ST].some((d) => d && d._fixture);
      noteSlot.hidden = !anyFixture;
      noteSlot.replaceChildren(anyFixture ? ui.sourceNote({ _fixture: true }) : '');
      if (!S) {
        state.table = null;
        body.replaceChildren(noSummary());
        return;
      }
      const e = env();
      state.table = caseTable(e, { filters: state.filters, onFilters: (f) => { state.filters = f; syncParams(); } });
      body.replaceChildren(
        countsSection(e),
        splitSection(e),
        categorySection(e), trioSection(e),
        policySection(e), repeatSection(e),
        costLatencySection(e), w10Section(e),
        state.table.el,
        failureSection(e),
        selftestSection(e));
      if (state.drawerCase) state.table.select(state.drawerCase);
    }

    async function reload(from = {}) {
      page.classList.add('eval-refetch');
      const ok = await load(from);
      page.classList.remove('eval-refetch');
      if (ok) render();
      return ok;
    }

    /* first load */
    const ok = await load();
    if (!ok) return undefined;
    render();
    if (ctx.params.case) openCase(ctx.params.case, { tab: ctx.params.tab, trial: Number(ctx.params.trial) || 1 });
    else if (state.clean) {
      // arrived with ?clean=1 (e.g. from 유출 검사): show the card whose numbers the toggle changed
      const sp = page.querySelector('#eval-sp');
      if (sp) requestAnimationFrame(() => sp.scrollIntoView({ block: 'start', behavior: ui.reducedMotion() ? 'auto' : 'smooth' }));
    }
    return undefined;
  },
};
