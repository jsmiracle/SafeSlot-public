/**
 * 유출 검사 Leakage (SPEC §9.8 · §12 leak.json · lecture W5 / W11 / W12).
 *
 * Canary placement (which booking's private field carries which canary prefix — joined with this session's
 * GET /api/world), surfaces scanned with items / hits and the total x/M, the contamination check (frozen hash,
 * pre-registered sha, dev↔frozen max Jaccard, planner-source n-gram hits, details), the repository-wide
 * contamination scan (contamination.repository_scan + contaminated_cases: frozen ≠ hidden, W12 p.3), isolation
 * claims with evidence, and a "how leakage is prevented" flow. "검사 실행" (offline "기록 재생") → POST /api/jobs/leak with
 * live progress, then the results file is fetched again. With the real API a results file that does not exist yet is
 * a 404: an empty state with the run button, never placeholder numbers.
 */
import './leak/strings.js';
import { t, fmtDateTimeKST } from '../i18n.js';
import { createJob } from '../ui/job.js';
import { kpiRow, flowCard, canaryCard, surfacesCard, contaminationCard, isolationCard } from './leak/sections.js';
import { repoScanCard } from './leak/contamination.js';

export default {
  id: 'leak',
  titleKey: 'nav.leak',
  async mount(el, ctx) {
    const { ui, api, store } = ctx;
    const { h } = ui;
    const deps = { ui, api, store, navigate: ctx.navigate };
    const page = h('div', { class: 'page leak-page' });
    el.append(page);

    const ex = ui.createExplainer({
      id: 'leak', weeks: ['W5', 'W11', 'W12'], body: t('leak.ex_body'),
      items: [
        { text: t('leak.ex_1'), weeks: ['W11'] },
        { text: t('leak.ex_2'), weeks: ['W11', 'W12'] },
        { text: t('leak.ex_3'), weeks: ['W12'] },
        { text: t('leak.ex_4'), weeks: ['W5', 'W12'] },
      ],
    });
    const jobHost = h('div', { class: 'span-12', hidden: true });
    // shared job panel (ui/job.js): POST /api/jobs/leak, live progress, then the results file is fetched again
    const job = createJob(ctx, {
      kind: 'leak', resultName: 'leak', slot: jobHost, title: t('leak.job_t'), label: t('leak.run'), icon: 'play',
      onResult: (_, info) => load({ keep: true, job: info && info.job }), onOfficial: () => load({ keep: true }),
    });
    const runBtn = job.button;
    const run = () => job.start();
    const header = ui.pageHeader({ title: t('leak.title'), sub: t('leak.sub'), explainer: ex, right: runBtn });
    const content = h('div', { class: 'leak-grid' });
    page.append(header, ex.panel, jobHost, content);

    function stamp(meta) {
      if (!meta || !meta.generated_at) return null;
      return h('span', { class: 'stamp', 'data-tip': [meta.label_ko, meta.system_version].filter(Boolean).join(' · ') || null },
        ui.icon('clock'), t('common.generated_at', { when: fmtDateTimeKST(meta.generated_at, { weekday: false }) }));
    }

    function setHeaderRight(data) {
      const right = header.querySelector('.right');
      if (right) right.replaceChildren(...[ui.fixtureTag(data), stamp(data && data.meta), runBtn].filter(Boolean));
    }

    /** `job`: a re-run's own leak.json (shown under the job banner) instead of results/latest. */
    async function load({ keep = false, job: jobId = null } = {}) {
      if (keep) content.classList.add('refetching');
      else content.replaceChildren(h('div', { class: 'span-12' }, ui.loadingState({ kind: 'kpis', count: 4 })), h('div', { class: 'span-12' }, ui.loadingState({ kind: 'block' })));
      let data = null;
      let error = null;
      try {
        data = await api.results('leak', jobId ? { job: jobId } : {});
      } catch (e) {
        error = e;
      }
      const [world, cases] = await Promise.all([api.world().catch(() => null), api.cases().catch(() => null)]);
      if (!ctx.isCurrent()) return;
      content.classList.remove('refetching');
      if (error) {
        setHeaderRight(null);
        const missing = !api.isOffline() && (error.status === 404 || error.code === 'NOT_FOUND' || error.code === 'HTTP_404');
        content.replaceChildren(h('div', { class: 'span-12' }, missing
          ? h('div', { class: 'card' }, h('div', { class: 'card-b' }, ui.emptyState({
            icon: 'drop', title: t('leak.empty_t'), body: t('leak.empty_b'),
            action: { label: t('leak.run'), icon: 'play', onClick: () => run() },
          })))
          : ui.errorState({ error, message: t('leak.load_error'), onRetry: () => load() })));
        return;
      }
      setHeaderRight(data);
      const note = ui.sourceNote(data);
      content.replaceChildren(...[
        note ? h('div', { class: 'span-12' }, note) : null,
        ...kpiRow(deps, data, cases),
        repoScanCard(deps, data, cases),
        flowCard(deps, data, world, cases),
        canaryCard(deps, data, world),
        surfacesCard(deps, data),
        contaminationCard(deps, data, cases),
        isolationCard(deps, data)].filter(Boolean));
    }

    await load();
  },
};
