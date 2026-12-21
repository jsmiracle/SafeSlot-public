/**
 * Invariant list (results/fuzz.json → invariants[]): INV-1…6 (W4, verbatim Korean) and D1…D5 (SafeSlot domain).
 * Each card shows the text in the UI language first, then the English lecture text (RU mode adds the Korean original),
 * the source, the baseline outcome (violations with every control ON) and the mutations that broke it.
 */
import { t, getLang, has } from '../../i18n.js';

/** Invariant id mentioned by one baseline violation (string or object). */
export function violationInvariant(v) {
  if (v && typeof v === 'object') return String(v.invariant || v.id || v.inv || '');
  const m = /\b(INV-\d+|D\d+)\b/.exec(String(v ?? ''));
  return m ? m[1] : '';
}

/** RU text of an invariant (our translation keyed by id), or null. */
export function invRu(id) {
  const key = `fuzz.inv_ru_${id}`;
  return has(key) ? t(key) : null;
}

/** Text of an invariant in the current UI language (RU falls back to the Korean original). */
export function invText(inv) {
  if (!inv) return '';
  return getLang() === 'ru' ? (invRu(inv.id) || inv.text_en || inv.text_ko || '') : (inv.text_ko || inv.text_en || '');
}

export function invariantsBody(ctx, data, { onPickMutation = null } = {}) {
  const { ui } = ctx;
  const { h, icon } = ui;
  const invs = Array.isArray(data.invariants) ? data.invariants : [];
  const violations = Array.isArray(data.baseline && data.baseline.violations) ? data.baseline.violations : [];
  const mutations = Array.isArray(data.mutations) ? data.mutations : [];
  const ru = getLang() === 'ru';

  function card(inv) {
    const nViol = violations.filter((v) => violationInvariant(v) === inv.id).length;
    const caught = mutations.filter((m) => m.detected && m.invariant === inv.id);
    // KO mode: the Korean text (above) + the English lecture text. RU mode: our Russian text (above) + EN,
    // and the Korean original marked as such — never all three languages at once for a Korean reader.
    const lines = ru
      ? [['KO', inv.text_ko, t('fuzz.inv_orig')], ['EN', inv.text_en, null]]
      : [['EN', inv.text_en, null]];
    const src = String(inv.source || '');
    return h('li', { class: 'fuzz-inv', id: `fuzz-inv-${inv.id}` },
      h('div', { class: 'fuzz-inv-h' },
        h('code', { class: 'fuzz-inv-id' }, inv.id),
        src ? h('span', { class: /^W\d+/.test(src) ? 'wkc' : 'fuzz-src' }, src) : null,
        h('span', { class: 'grow' }),
        nViol ? ui.semChip('fail', t('fuzz.inv_base_bad', { n: nViol }), { icon: 'x' }) : ui.semChip('pass', t('fuzz.inv_base_ok'), { icon: 'check' })),
      h('p', { class: 'fuzz-inv-p' }, invText(inv)),
      h('dl', { class: 'fuzz-inv-l' }, lines.map(([code, text, note]) => [
        h('dt', null, code, note ? h('small', null, note) : null),
        h('dd', { lang: code.toLowerCase() }, text || t('fuzz.inv_no_ru')),
      ])),
      h('div', { class: 'fuzz-inv-m' },
        h('span', { class: 'k', 'data-tip': caught.length ? t('fuzz.inv_caught_tip') : t('fuzz.inv_never_tip') }, caught.length ? t('fuzz.inv_caught') : t('fuzz.inv_never')),
        caught.map((m) => h('button', {
          type: 'button', class: 'fuzz-chip', onClick: () => onPickMutation && onPickMutation(m.control_off),
          'data-tip': t('fuzz.caught_one', { off: m.control_off, inv: inv.id, ex: m.examples_to_find ?? t('common.undefined') }),
        }, icon('shuffle'), String(m.control_off), m.examples_to_find !== null && m.examples_to_find !== undefined ? h('small', null, t('fuzz.ex_n', { n: m.examples_to_find })) : null))));
  }

  const w4 = invs.filter((i) => /^INV-/i.test(i.id));
  const dom = invs.filter((i) => !/^INV-/i.test(i.id));
  const group = (title, list, weeks) => (list.length
    ? h('section', { class: 'fuzz-invgrp' },
      h('h3', null, title, h('small', null, String(list.length)), weeks ? ui.weekChips(weeks) : null),
      h('ol', { class: 'fuzz-invs' }, list.map(card)))
    : null);
  if (!invs.length) return ui.emptyState({ compact: true, icon: 'shield', title: t('common.empty_title') });
  return h('div', { class: 'fuzz-invwrap' }, group(t('fuzz.inv_w4'), w4, ['W4']), group(t('fuzz.inv_dom'), dom, null));
}
