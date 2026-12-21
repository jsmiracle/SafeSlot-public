/**
 * "전체 · frozen 통과와 반복 세트" card (W12 p.3 — frozen ≠ hidden). Official numbers first: overall first-run pass and
 * C₃ / A₃ as the producer reports them, plus the frozen-split first-run pass recounted from summary.cases (the
 * producer has no separate field for it). The toggle "오염 사례 제외 (N건)" appears only when leak.json lists
 * contaminated_cases that exist in this summary; it recomputes the same four figures client-side without those cases
 * and labels every recomputed number as derived ("파생 · leak.json contaminated_cases 제외"), next to the official value.
 * A derived figure is shown only when the same recount reproduces the official overall / C₃ / A₃ exactly.
 */
import * as ui from '../../ui/index.js';
import { t, fmtNumber, ratioParts, undefinedLabel } from '../../i18n.js';
import { SYSTEMS, splitFigures, splitAgrees, caseBasis, basisText } from './model.js';
import { sysHead } from './sections.js';

const { h, icon } = ui;

/** k/n · % in mono (numerator emphasised); null → 정의되지 않음. */
function kn(r) {
  const p = ratioParts(r);
  if (p.k === null) return h('span', { class: 'eval-kn undef' }, undefinedLabel());
  return h('span', { class: 'eval-kn' }, h('b', null, fmtNumber(p.k)), h('span', null, `/${fmtNumber(p.n)}`),
    h('small', null, ` · ${p.defined ? `${p.pct.toFixed(1)}%` : undefinedLabel()}`));
}

const knText = (r) => {
  const p = ratioParts(r);
  return p.k === null ? undefinedLabel() : `${fmtNumber(p.k)}/${fmtNumber(p.n)}`;
};

export function splitSection(env) {
  const { S } = env;
  const info = env.contam || { state: 'none', ids: [], orphans: [], perCase: new Map() };
  const official = splitFigures(S);
  const agrees = splitAgrees(S, official);
  const listed = info.state === 'listed';
  const derived = listed ? splitFigures(S, info.ids) : null;
  let on = listed && agrees && !!env.clean;
  const T = official.T;

  const prod = (sys, key) => {
    const st = (S.systems && S.systems[sys]) || {};
    if (key === 'overall') return st.overall ?? null;
    const rep = st.repeat || {};
    return rep[key] ?? null;
  };
  const metrics = [
    { key: 'overall', sym: 'P', code: 'overall', label: t('eval.sp_overall'), official: (sys) => prod(sys, 'overall') },
    { key: 'frozen', sym: 'P', code: 'split = frozen', label: t('eval.sp_frozen'), official: (sys) => official.bySys[sys].frozen, recount: true },
    { key: 'C3', sym: 'C₃', code: 'repeat.C3', label: t('eval.rep_c3'), official: (sys) => prod(sys, 'C3') },
    { key: 'A3', sym: 'A₃', code: 'repeat.A3', label: t('eval.rep_a3'), official: (sys) => prod(sys, 'A3') },
  ];
  const sealedFrozen = official.frozen === 0;
  const sealedRep = official.repeat === 0;

  const subOf = (m, fig) => {
    if (m.key === 'overall') return on ? t('eval.sp_derived_basis', { n: fig.cases, ids: info.ids.join('·') }) : basisText(caseBasis(S, env.C));
    if (m.key === 'frozen') return t('eval.sp_frozen_s', { n: fig.frozen });
    return t('eval.sp_rep_s', { n: fig.repeat, t: T });
  };

  const toggle = listed ? ui.switchToggle({
    label: t('eval.sp_toggle', { n: info.ids.length }), checked: on, kind: 'plain',
    title: agrees ? t('eval.sp_toggle_tip') : null, disabledReason: agrees ? null : t('eval.sp_mismatch'),
    onChange: (v) => {
      on = v;
      if (env.setClean) env.setClean(v);
      paint();
    },
  }) : null;
  if (toggle) toggle.el.classList.add('eval-sp-tg');

  const body = h('div', { class: 'card-b eval-sp-b' });
  const card = h('section', { class: 'card span-12 eval-sp', id: 'eval-sp', 'aria-labelledby': 'eval-sp-h' },
    h('div', { class: 'card-h' }, h('h2', { id: 'eval-sp-h' }, t('eval.sp_title')), h('span', { class: 'en hide-sm' }, t('eval.sp_en')),
      h('div', { class: 'rt' }, toggle ? toggle.el : null, ui.weekChips(['W12']))),
    body);

  function value(m, sys) {
    const off = m.official(sys);
    if (!on) {
      return h('span', { class: 'eval-sp-v', 'data-tip': m.recount ? t('eval.sp_recount_tip') : null }, kn(off));
    }
    const d = derived.bySys[sys][m.key];
    return h('span', { class: 'eval-sp-v der' }, kn(d),
      h('span', { class: 'eval-sp-ref' },
        h('span', { class: 'eval-sp-dtag', 'data-tip': t('eval.sp_derived_tip') }, t('eval.sp_derived')),
        h('small', { class: 'eval-sp-off' }, t('eval.sp_official', { v: knText(off) }))));
  }

  function column(m) {
    const fig = on ? derived : official;
    const sealed = (m.key === 'frozen' && sealedFrozen) || ((m.key === 'C3' || m.key === 'A3') && sealedRep);
    return h('div', { class: `eval-sp-m${on ? ' der' : ''}` },
      h('div', { class: 'eval-sp-k' }, h('span', { class: 'sym' }, m.sym), h('span', { class: 'lbl' }, m.label), h('code', null, m.code)),
      h('p', { class: 'eval-sp-s' }, sealed ? t('common.frozen_sealed') : subOf(m, fig)),
      h('div', { class: 'eval-sp-rows' }, SYSTEMS.map((sys) => h('div', { class: 'eval-sp-row' }, sysHead(sys, { b0: false }),
        sealed ? h('span', { class: 'eval-sealed' }, icon('lock'), t('eval.sp_sealed')) : value(m, sys)))));
  }

  function banner() {
    if (!on) return null;
    const ids = info.ids.map((id) => {
      const p = info.perCase.get(id);
      return h('span', { class: 'eval-sp-id' }, h('code', null, id), p && p.kind ? h('small', null, p.kind) : null);
    });
    return h('div', { class: 'eval-sp-banner', role: 'note' },
      h('span', { class: 'eval-sp-dtag big' }, t('eval.sp_derived')),
      h('div', { class: 'tx' },
        h('p', { class: 'l' }, h('b', null, t('eval.sp_derived_label')), ' — ', ids,
          h('span', { class: 'n' }, `→ ${t('eval.sp_banner_n', { n: derived.cases, f: derived.frozen })}`)),
        h('p', { class: 's' }, t('eval.sp_banner_b'))));
  }

  function foot() {
    const parts = [];
    if (listed) {
      const frozenIds = info.ids.filter((id) => (S.cases || []).some((c) => c.case_id === id && c.split === 'frozen'));
      const total = official.frozen;
      parts.push(h('div', { class: 'eval-sp-disc' }, icon('alert'),
        h('p', null, h('b', { lang: 'en' }, 'frozen ≠ hidden'), ' (W12 p.3) — ',
          t('eval.sp_disclose', { n: frozenIds.length || info.ids.length, ids: info.ids.join(' · ') }), ' ',
          total ? t('eval.sp_report', { total: fmtNumber(total), clean: fmtNumber(total - frozenIds.length) }) : null,
          on ? null : ` ${t('eval.sp_report_hint')}`),
        env.navigate ? ui.button({ label: t('eval.sp_to_leak'), icon: 'arrow', variant: 'link', size: 'sm', onClick: () => env.navigate('leak') }) : null));
      if (!agrees) parts.push(ui.notice(t('eval.sp_mismatch'), { kind: 'warn' }));
    } else if (info.state === 'clean') {
      parts.push(h('div', { class: 'eval-sp-st' }, ui.semChip('pass', t('eval.sp_clean'), { icon: 'shield' })));
    } else if (info.state === 'missing' || info.state === 'none' || info.state === 'mixed') {
      parts.push(h('p', { class: 'eval-note' }, icon('info'), t(`eval.sp_${info.state}`)));
    }
    if (info.orphans && info.orphans.length) parts.push(ui.notice(t('eval.sp_orphans', { ids: info.orphans.join(', ') }), { kind: 'warn' }));
    return parts.length ? h('div', { class: 'eval-sp-f' }, parts) : null;
  }

  function paint() {
    card.classList.toggle('derived', on);
    body.replaceChildren(...[banner(), h('div', { class: 'eval-sp-grid' }, metrics.map(column)), foot()].filter(Boolean));
  }
  paint();
  return card;
}
