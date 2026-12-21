/**
 * Mutation check (teeth test) — results/fuzz.json → mutations[]:
 *   { control_off, detected, invariant|null, examples_to_find|null, shrunk_steps:[str], note_ko }
 * One <details> row per mutation (keyboard: Enter/Space on the summary). Expanded: the shrunk
 * counterexample as a numbered step list (ids and tool names highlighted, the failing check marked),
 * the broken invariant in KO / EN / RU, the note (Korean original), the pair follow-up and a link to
 * the same row in 통제 기여도.
 */
import { t, getLang, tr } from '../../i18n.js';
import { invText } from './invariants.js';

const TOKEN = /(\b(?:BK|DR|AP|OP|OBS|RUN)-[0-9A-F]+\b|\bR-\d{2,3}\b|\buser_[A-C]\b|\bINV-\d+\b|\bD[1-9]\b|\bC-\d+(?:\/[a-z0-9]+)?\b|\b[a-z_]+\.[a-z_]+\b|→)/g;
const idsOf = (off) => String(off || '').split(/\s*\+\s*|\s+/).filter(Boolean);
const keyOf = (off) => idsOf(off).map((x) => x.toUpperCase()).join('+');

/** Step text → nodes with highlighted tokens (textContent only). */
function stepNodes(h, text) {
  const out = [];
  let last = 0;
  const s = String(text ?? '');
  for (const m of s.matchAll(TOKEN)) {
    if (m.index > last) out.push(s.slice(last, m.index));
    const tok = m[0];
    let cls = 'fuzz-tk-id';
    if (tok === '→') cls = 'fuzz-tk-arr';
    else if (/^(INV-|D\d)/.test(tok)) cls = 'fuzz-tk-inv';
    else if (/^[a-z_]+\.[a-z_]+$/.test(tok)) cls = 'fuzz-tk-tool';
    else if (/^user_/.test(tok)) cls = 'fuzz-tk-user';
    out.push(h('span', { class: cls }, tok));
    last = m.index + tok.length;
  }
  if (last < s.length) out.push(s.slice(last));
  return out;
}
/**
 * The shrunk counterexample = steps + the invariant check that failed after them ("check → INV-5 위반 …", always last
 * in fuzz.py; its note counts len(shrunk_steps) − 1 steps). Check lines are not steps: they are counted apart and
 * marked instead of numbered. Without a "check" prefix, a final line that reports a violation is the check.
 */
function stepKinds(steps) {
  const checks = new Set();
  steps.forEach((st, i) => { if (/^\s*check\b/i.test(String(st))) checks.add(i); });
  const last = steps.length - 1;
  if (!checks.size && last >= 0 && /위반|violat/i.test(String(steps[last]))) checks.add(last);
  return { checks, real: steps.length - checks.size };
}

export function createMutations(ctx, data, { onAblation = null } = {}) {
  const { ui, store } = ctx;
  const { h, icon } = ui;
  const metaControls = (store.get().meta || {}).controls || [];
  const invById = new Map((data.invariants || []).map((i) => [i.id, i]));
  const muts = Array.isArray(data.mutations) ? data.mutations : [];
  const maxEx = Math.max(1, ...muts.map((m) => (Number.isFinite(m.examples_to_find) ? m.examples_to_find : 0)));
  const ru = getLang() === 'ru';
  const rows = new Map();

  const ctlKeys = (off) => idsOf(off).map((id) => (metaControls.find((c) => c.id === id) || {}).key || '').filter(Boolean).join('+');
  const ctlNames = (off) => idsOf(off).map((id) => { const c = metaControls.find((x) => x.id === id); return c ? tr(c) : id; }).join(' + ');
  const koTag = () => (ru ? h('span', { class: 'fuzz-ko', 'data-tip': t('fuzz.data_ko_tip') }, 'KO') : null);

  function invChip(id) {
    if (!id) return h('span', { class: 'fuzz-dash', 'aria-label': t('common.none') }, '—');
    const inv = invById.get(id);
    return h('code', { class: 'kv fuzz-invchip', 'data-tip': inv ? `${id} — ${invText(inv)}` : id }, h('b', null, id));
  }

  function pairFollow(m) {
    if (m.detected || idsOf(m.control_off).length !== 1) return [];
    const id = idsOf(m.control_off)[0];
    return muts.filter((x) => idsOf(x.control_off).length > 1 && idsOf(x.control_off).includes(id));
  }

  function row(m) {
    const off = String(m.control_off);
    const ids = idsOf(off);
    const steps = Array.isArray(m.shrunk_steps) ? m.shrunk_steps : [];
    const kinds = stepKinds(steps);
    const ex = Number.isFinite(m.examples_to_find) ? m.examples_to_find : null;
    const follow = pairFollow(m);
    const det = m.detected === true;

    const summary = h('summary', { class: 'fuzz-mut-s' },
      h('span', { class: 'c-ctl' }, ids.map((id) => ui.controlBadge(id, { state: 'off' })), h('code', { class: 'keys' }, ctlKeys(off))),
      h('span', { class: 'c-res' }, det
        ? ui.semChip('pass', t('fuzz.detected'), { icon: 'check', title: t('fuzz.detected_tip') })
        : ui.semChip('warn', t('fuzz.not_detected'), { icon: 'alert', title: t('fuzz.not_detected_tip') })),
      h('span', { class: 'c-inv' }, invChip(m.invariant)),
      h('span', { class: 'c-ex' }, ex === null
        ? h('span', { class: 'undef', 'data-tip': t('fuzz.not_detected_tip') }, t('common.undefined'))
        : [h('b', null, String(ex)), h('span', { class: 'bar', 'aria-hidden': 'true' }, h('i', { style: { width: `${Math.max(4, (ex / maxEx) * 100)}%` } }))]),
      h('span', { class: 'c-steps' }, steps.length ? t('fuzz.steps_n', { n: kinds.real }) : h('span', { class: 'muted' }, t('fuzz.steps_none'))),
      h('span', { class: 'c-note', title: m.note_ko || '' }, koTag(), h('span', { class: 'tx' }, m.note_ko || '—')),
      h('span', { class: 'c-chev', 'aria-hidden': 'true' }, icon('chev')));

    const inv = m.invariant ? invById.get(m.invariant) : null;
    let stepNo = 0;
    const left = h('div', { class: 'fuzz-cx' },
      h('h4', null, icon('route'), t('fuzz.cx_title'), steps.length
        ? h('small', null, t('fuzz.steps_n', { n: kinds.real }),
          kinds.checks.size ? ` + ${kinds.checks.size === 1 ? t('fuzz.cx_check') : t('fuzz.cx_check_n', { n: kinds.checks.size })}` : null)
        : null),
      steps.length
        ? [h('p', { class: 'hint' }, t('fuzz.cx_hint')),
          h('ol', { class: 'fuzz-steps' }, steps.map((st, i) => {
            const check = kinds.checks.has(i);
            if (!check) stepNo += 1;
            return h('li', { class: check ? 'check' : null },
              check
                ? h('span', { class: 'n', 'data-tip': t('fuzz.cx_check_tip') }, icon('x'), h('span', { class: 'sr' }, t('fuzz.cx_check')))
                : h('span', { class: 'n' }, String(stepNo)),
              h('span', { class: 'tx' }, stepNodes(h, st)),
              check ? h('span', { class: 'vio' }, icon('x'), t('fuzz.cx_violation')) : null);
          }))]
        : h('p', { class: 'none' }, icon('info'), t('fuzz.cx_none')));

    const right = h('div', { class: 'fuzz-why' },
      inv ? h('section', null,
        h('h4', null, t('fuzz.cx_inv'), h('code', { class: 'kv' }, h('b', null, inv.id)), inv.source ? h('span', { class: /^W\d+/.test(inv.source) ? 'wkc' : 'fuzz-src' }, inv.source) : null),
        h('p', { class: 'p' }, invText(inv)),
        h('dl', { class: 'fuzz-inv-l' },
          ru ? [h('dt', null, 'KO', h('small', null, t('fuzz.inv_orig'))), h('dd', { lang: 'ko' }, inv.text_ko || '')] : null,
          h('dt', null, 'EN'), h('dd', { lang: 'en' }, inv.text_en || ''))) : null,
      m.note_ko ? h('section', null, h('h4', null, t('fuzz.cx_note'), koTag()), h('p', { class: 'p', lang: 'ko' }, m.note_ko)) : null,
      follow.length ? h('section', null, h('h4', null, t('fuzz.pair_follow')),
        h('div', { class: 'fuzz-follow' }, follow.map((p) => h('button', {
          type: 'button', class: 'fuzz-chip', onClick: () => open(p.control_off, { focus: true }),
          'data-tip': `${p.control_off} — ${p.detected ? t('fuzz.pair_detected') : t('fuzz.pair_not_detected')}${p.invariant ? ` · ${p.invariant}` : ''}`,
        }, icon(p.detected ? 'check' : 'alert'), String(p.control_off), h('small', null, p.detected ? `${t('fuzz.pair_detected')}${p.invariant ? ` · ${p.invariant}` : ''}` : t('fuzz.pair_not_detected')))))) : null,
      h('div', { class: 'fuzz-acts' }, h('a', { class: 'btn btn-quiet sm', href: `#/ablation?control=${encodeURIComponent(keyOf(off))}`, onClick: () => onAblation && onAblation(off) },
        icon('sliders'), t('fuzz.see_ablation'))));

    const el = h('details', { class: `fuzz-mut${det ? ' det' : ' miss'}`, id: `fuzz-mut-${keyOf(off)}`, dataset: { off: keyOf(off) } },
      summary, h('div', { class: 'fuzz-mut-b' }, left, right));
    el.setAttribute('aria-label', `${off} ${ctlNames(off)} — ${det ? t('fuzz.detected') : t('fuzz.not_detected')}${m.invariant ? ` · ${m.invariant}` : ''}`);
    rows.set(keyOf(off), el);
    return el;
  }

  const head = h('div', { class: 'fuzz-mut-head', 'aria-hidden': 'true' },
    h('span', null, t('fuzz.col_control')), h('span', null, t('fuzz.col_result')), h('span', null, t('fuzz.col_inv')),
    h('span', { 'data-tip': t('fuzz.col_examples_tip') }, t('fuzz.col_examples')), h('span', null, t('fuzz.col_steps')), h('span', null, t('fuzz.col_note')), h('span'));
  const list = h('div', { class: 'fuzz-muts' }, head, muts.map(row));

  function open(off, { focus = false, scroll = true } = {}) {
    const el = rows.get(keyOf(off));
    if (!el) return false;
    el.open = true;
    if (scroll) el.scrollIntoView({ block: 'start', behavior: ui.reducedMotion() ? 'auto' : 'smooth' });
    if (focus) el.querySelector('summary').focus({ preventScroll: true });
    el.classList.remove('flash');
    void el.offsetWidth;
    el.classList.add('flash');
    return true;
  }
  function setAll(on) {
    rows.forEach((el) => { el.open = on; });
  }
  const stats = {
    total: muts.length,
    detected: muts.filter((m) => m.detected === true).length,
    singles: muts.filter((m) => idsOf(m.control_off).length === 1),
    pairs: muts.filter((m) => idsOf(m.control_off).length > 1),
  };
  return { el: list, open, setAll, stats };
}
