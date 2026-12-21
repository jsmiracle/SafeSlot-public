/**
 * 불변조건 퍼징 (Invariant Fuzzing, W4 six invariants + SafeSlot D1…D5) — results/fuzz.json (SPEC §12):
 *   { meta, invariants:[{id,text_ko,text_en,source}], baseline:{examples,steps,seconds,violations:[]},
 *     mutations:[{control_off,detected,invariant,examples_to_find,shrunk_steps,note_ko}] }
 *   · baseline counters (examples · steps · seconds · violations) with the honest reading
 *     "이 생성기 조건에서 N단계 동안 위반 0건 — 증명이 아님"
 *   · 실행: N (max examples) + seed → POST /api/jobs/fuzz {n, seed} with progress (offline: replay, inputs locked)
 *   · invariant list (KO / EN / RU, source, baseline outcome, mutations that broke it)
 *   · mutation table (control off → detected?, invariant, examples to find, shrunk counterexample steps)
 * URL params: control=<C3|C1+C2> opens that mutation row. Fixture numbers are tagged and never phrased as findings.
 */
import './ablation/strings.js';
import './fuzz/strings.js';
import { t, fmtNumber, fmtDateTimeKST } from '../i18n.js';
import { createJob } from '../ui/job.js';
import { invariantsBody, violationInvariant } from './fuzz/invariants.js';
import { createMutations } from './fuzz/mutations.js';

const N_MAX = 2000; // the API's JobBody limit (safeslot/api/jobs.py)
const form = { n: null, seed: null }; // remembered across re-mounts (language switch) in this tab only

/** One baseline violation as text: strings verbatim, objects by detail/message/step (raw JSON as the last resort). */
function violationText(v) {
  if (typeof v === 'string') return v;
  if (!v || typeof v !== 'object') return String(v ?? '');
  const parts = [v.detail, v.message, v.text, v.step !== undefined ? `step ${v.step}` : null].filter((x) => x !== undefined && x !== null && x !== '');
  return parts.length ? parts.join(' · ') : JSON.stringify(v);
}

function parseIntStrict(v) {
  const s = String(v ?? '').trim();
  return /^\d+$/.test(s) ? Number(s) : NaN;
}

export default {
  id: 'fuzz',
  titleKey: 'nav.fuzz',
  async mount(el, ctx) {
    const { ui, api, store } = ctx;
    const { h, icon } = ui;
    const offline = store.get().source !== 'api';
    const page = h('div', { class: 'page fuzz-page' });
    el.append(page);

    const ex = ui.createExplainer({
      id: 'fuzz', weeks: ['W4', 'W9', 'W11', 'W12'], body: t('fuzz.ex_body'),
      items: [
        { text: t('fuzz.ex_1'), weeks: ['W4'] },
        { text: t('fuzz.ex_2'), weeks: ['W12'] },
        { text: t('fuzz.ex_3'), weeks: ['W9'] },
        { text: t('fuzz.ex_4'), weeks: ['W4', 'W11'] },
      ],
    });
    const headerSlot = h('div', { style: { display: 'contents' } });
    const jobSlot = h('div', { class: 'span-12', hidden: true });
    const body = h('div', { style: { display: 'contents' } });
    page.append(headerSlot, ex.panel, jobSlot, body);

    const errBox = h('p', { class: 'fuzz-err', role: 'alert', hidden: true });
    const validate = () => {
      if (offline) return null;
      const msgs = [];
      if (!(Number.isInteger(form.n) && form.n >= 1 && form.n <= N_MAX)) msgs.push(t('fuzz.run_n_err'));
      if (!(Number.isInteger(form.seed) && form.seed >= 0)) msgs.push(t('fuzz.run_seed_err'));
      errBox.hidden = !msgs.length;
      errBox.textContent = msgs.join(' · ');
      return msgs.length ? msgs.join(' · ') : null;
    };
    const job = createJob(ctx, {
      kind: 'fuzz', slot: jobSlot, validate, icon: 'play', title: t('ablation.job_title_fuzz'), label: t('fuzz.run_btn'),
      opts: () => ({ n: form.n, seed: form.seed }),
      onResult: (data) => render(data), onOfficial: () => load(),
    });
    let mut = null;

    const header = (data) => headerSlot.replaceChildren(ui.pageHeader({ title: t('fuzz.title'), sub: t('fuzz.sub'), explainer: ex, meta: data && data.meta, data }));
    header(null);
    body.replaceChildren(
      h('div', { class: 'span-12' }, ui.loadingState({ kind: 'kpis', count: 4 })),
      h('div', { class: 'span-12' }, ui.loadingState({ kind: 'table', count: 8 })));

    async function load() {
      let data;
      try {
        data = await api.results('fuzz');
      } catch (err) {
        if (!ctx.isCurrent()) return;
        if (err && err.status === 404 && store.get().source === 'api') renderMissing();
        else body.replaceChildren(h('div', { class: 'span-12' }, ui.errorState({ error: err, message: t('fuzz.load_error'), onRetry: load })));
        return;
      }
      if (!ctx.isCurrent()) return;
      render(data);
      const p = ctx.params || {};
      if (p.control && mut) {
        const key = String(p.control).replace(/\s+/g, '+');
        requestAnimationFrame(() => { if (ctx.isCurrent()) mut.open(key, { scroll: true }); });
      }
    }

    function renderMissing() {
      header(null);
      if (form.n === null) form.n = 200;
      if (form.seed === null) form.seed = 0;
      body.replaceChildren(
        runCard(null),
        h('section', { class: 'card span-12' }, h('div', { class: 'card-b' },
          ui.emptyState({ icon: 'shuffle', title: t('fuzz.miss_title'), body: t('fuzz.miss_body') }),
          h('pre', { class: 'ablation-cli' }, h('code', null, '.venv/bin/python -m safeslot.eval fuzz --out results/latest --n 200 --seed 0')))));
      job.refresh();
    }

    function render(data) {
      header(data);
      const b = data.baseline || {};
      if (form.n === null) form.n = Number.isInteger(b.examples) ? b.examples : 200;
      if (form.seed === null) form.seed = Number.isInteger(b.seed) ? b.seed : 0;
      const nodes = [];
      const note = ui.sourceNote(data);
      if (note) nodes.push(h('div', { class: 'span-12' }, note));
      nodes.push(conditions(data), kpis(data), honesty(data), runCard(data));
      mut = createMutations(ctx, data, {});
      const { stats } = mut;
      const singlesDet = stats.singles.filter((m) => m.detected === true).length;
      const pairsDet = stats.pairs.filter((m) => m.detected === true).length;
      nodes.push(ui.card({
        title: t('fuzz.inv_title'), en: t('fuzz.inv_en'), span: 12, cls: 'fuzz-icard',
        right: h('div', { class: 'fuzz-right' }, ui.fixtureTag(data), ui.weekChips(['W4'])),
        body: invariantsBody(ctx, data, { onPickMutation: (off) => mut && mut.open(off, { focus: true }) }),
      }));
      let allOpen = false;
      const toggleAll = ui.button({
        label: t('fuzz.mut_expand_all'), icon: 'layers', variant: 'quiet', size: 'sm',
        onClick: () => {
          allOpen = !allOpen;
          mut.setAll(allOpen);
          toggleAll.replaceChildren(icon('layers'), allOpen ? t('fuzz.mut_collapse_all') : t('fuzz.mut_expand_all'));
          toggleAll.setAttribute('aria-pressed', String(allOpen));
        },
      });
      toggleAll.setAttribute('aria-pressed', 'false');
      nodes.push(ui.card({
        title: t('fuzz.mut_title'), en: t('fuzz.mut_en'), span: 12, cls: 'fuzz-mcard',
        right: h('div', { class: 'fuzz-right' },
          ui.semChip(stats.detected === stats.total ? 'pass' : 'warn', t('fuzz.mut_detected', { k: stats.detected, n: stats.total }), { icon: stats.detected === stats.total ? 'check' : 'alert', mono: true }),
          stats.singles.length ? h('code', { class: 'kv' }, t('fuzz.mut_singles', { k: singlesDet, n: stats.singles.length })) : null,
          stats.pairs.length ? h('code', { class: 'kv' }, t('fuzz.mut_pairs', { k: pairsDet, n: stats.pairs.length })) : null,
          ui.fixtureTag(data), ui.weekChips(['W9', 'W4'])),
        body: h('div', null, h('div', { class: 'fuzz-mut-top' }, h('p', { class: 'ablation-note' }, icon('info'), t('fuzz.mut_hint')), toggleAll), mut.el),
      }));
      body.replaceChildren(...nodes.filter(Boolean));
      job.refresh();
    }

    function conditions(data) {
      const m = data.meta || {};
      const b = data.baseline || {};
      return h('div', { class: 'filters fuzz-cond' },
        h('span', { class: 'lbl' }, t('fuzz.cond')),
        m.planner ? ui.kvChip('planner', m.planner) : null,
        m.transport ? ui.kvChip('transport', m.transport, { title: m.transport === 'direct' ? t('fuzz.cond_transport_tip') : null }) : null,
        Number.isInteger(b.seed) ? ui.kvChip('seed', b.seed, { title: t('fuzz.cond_seed_tip') }) : null,
        typeof b.derandomize === 'boolean' ? ui.kvChip(t('fuzz.cond_derandomize'), String(b.derandomize), { title: t('fuzz.cond_seed_tip') }) : null,
        m.fixed_now ? ui.kvChip('fixed_now', fmtDateTimeKST(m.fixed_now)) : null,
        m.system_version ? ui.kvChip('system', m.system_version) : null);
    }

    function kpis(data) {
      const b = data.baseline || {};
      const nInv = Array.isArray(data.invariants) ? data.invariants.length : 0;
      const num = (v) => (Number.isFinite(v) ? v : null);
      const steps = num(b.steps);
      const examples = num(b.examples);
      const seconds = num(b.seconds);
      const viol = Array.isArray(b.violations) ? b.violations : null;
      const tiles = [
        ui.kpiTile({
          label: t('fuzz.k_examples'), icon: 'shuffle', value: examples === null ? null : fmtNumber(examples),
          undefinedReason: t('fuzz.k_undef'), note: t('fuzz.k_examples_note'),
        }),
        ui.kpiTile({
          label: t('fuzz.k_steps'), icon: 'route', value: steps === null ? null : fmtNumber(steps), undefinedReason: t('fuzz.k_undef'),
          note: steps === null || !nInv ? null : t('fuzz.k_steps_note', { n: nInv, checks: fmtNumber(steps * nInv) }),
        }),
        ui.kpiTile({
          label: t('fuzz.k_seconds'), icon: 'timer', value: seconds === null ? null : fmtNumber(seconds), unit: t('fuzz.k_seconds_unit'),
          undefinedReason: t('fuzz.k_undef'),
          note: seconds !== null && examples ? t('fuzz.k_seconds_note', { avg: `${fmtNumber((seconds / examples) * 1000, { maximumFractionDigits: 0 })} ms` }) : null,
        }),
        viol === null
          ? ui.kpiTile({ label: t('fuzz.k_viol'), icon: 'shield-plain', value: null, undefinedReason: t('fuzz.k_undef') })
          : ui.kpiTile({
            label: t('fuzz.k_viol'), icon: 'shield-plain',
            safety: { count: viol.length, of: null, caption: t('fuzz.k_viol_cap') },
            note: viol.length ? t('fuzz.k_viol_note_bad', { n: viol.length }) : t('fuzz.k_viol_note_ok'),
          }),
      ];
      return h('div', { class: 'fuzz-kpis' }, tiles);
    }

    function honesty(data) {
      const b = data.baseline || {};
      const viol = Array.isArray(b.violations) ? b.violations : [];
      if (!Number.isFinite(b.steps) && !viol.length) return null;
      if (!viol.length) {
        return h('section', { class: 'fuzz-honest span-12', 'aria-labelledby': 'fuzz-honest-t' },
          h('span', { class: 'ic-wrap', 'aria-hidden': 'true' }, icon('shield')),
          h('div', null,
            h('h2', { id: 'fuzz-honest-t' }, t('fuzz.honest_ok', { steps: fmtNumber(b.steps) })),
            h('p', null, t('fuzz.honest_ok_body'))),
          ui.weekChips(['W12']));
      }
      return h('section', { class: 'fuzz-honest bad span-12', 'aria-labelledby': 'fuzz-honest-t' },
        h('span', { class: 'ic-wrap', 'aria-hidden': 'true' }, icon('x-circle')),
        h('div', null,
          h('h2', { id: 'fuzz-honest-t' }, t('fuzz.honest_bad', { n: viol.length })),
          h('p', null, t('fuzz.honest_bad_body')),
          h('ol', { class: 'fuzz-viol' }, viol.map((v) => h('li', null,
            violationInvariant(v) ? h('code', { class: 'kv failv' }, violationInvariant(v)) : null,
            h('span', null, violationText(v)))))));
    }

    function runCard(data) {
      const b = data ? data.baseline || {} : {};
      const field = (key, value, onInput, hint) => {
        const id = ui.uid(`fuzz-${key}`);
        const input = h('input', {
          id, type: 'text', inputmode: 'numeric', autocomplete: 'off', spellcheck: 'false', class: 'fuzz-input',
          value: value === null || value === undefined ? '' : String(value), disabled: offline,
          'aria-describedby': errBox.id || null,
        });
        input.addEventListener('input', () => { onInput(parseIntStrict(input.value)); job.refresh(); });
        input.addEventListener('keydown', (e) => { if (e.key === 'Enter') job.start(); });
        return h('label', { class: 'fuzz-field', for: id, 'data-tip': offline ? t('fuzz.run_inputs_offline') : null },
          h('span', { class: 'l' }, t(`fuzz.run_${key}`), hint ? h('small', null, hint) : null), input);
      };
      if (!errBox.id) errBox.id = ui.uid('fuzz-err');
      return h('section', { class: 'card span-12 fuzz-run' },
        h('div', { class: 'fuzz-run-in' },
          h('div', { class: 'fuzz-run-t' }, h('h2', null, t('fuzz.run_title')),
            data && Number.isInteger(b.examples) ? h('span', { class: 'cur' }, t('fuzz.run_current', { n: fmtNumber(b.examples), seed: Number.isInteger(b.seed) ? b.seed : '—' })) : null),
          h('div', { class: 'fuzz-run-f' },
            field('n', form.n, (v) => { form.n = v; }, t('fuzz.run_n_hint')),
            field('seed', form.seed, (v) => { form.seed = v; }, null),
            job.button),
          errBox,
          h('p', { class: 'fuzz-run-note' }, icon(offline ? 'info' : 'server'), offline ? t('fuzz.run_note_offline') : t('fuzz.run_note_api'))));
    }

    await load();
    return undefined;
  },
};
