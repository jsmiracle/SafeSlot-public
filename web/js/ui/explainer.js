/**
 * "이 화면이 보여 주는 것 / Что показывает экран" explainer (DESIGN_SYSTEM §6.20, SPEC §9).
 * A chip (ⓘ + week chips) toggles a collapsible callout; open on the first visit, then the viewer's
 * choice is remembered (localStorage, try/catch).
 *
 *   const ex = createExplainer({
 *     id: 'overview', weeks: ['W2', 'W4', 'W11'],
 *     body: t('overview.ex_body'),                                  // string or Node
 *     items: [{ text: t('overview.ex_1'), weeks: ['W4'] }, …],      // "what to look at" list
 *   });
 *   header.append(ex.chip);  page.append(ex.panel);               // panel spans the full page grid row
 */
import { h } from './dom.js';
import { icon } from './icons.js';
import { persist } from '../store.js';
import { t, register } from '../i18n.js';

register('explain', {
  ko: { title: '이 화면이 보여 주는 것', hide: '설명 닫기', look: '볼 곳' },
  ru: { title: 'Что показывает экран', hide: 'Скрыть пояснение', look: 'Куда смотреть' },
});

export function createExplainer({ id, title = null, body = '', items = [], weeks = [], defaultOpen = true } = {}) {
  const panelId = `explain-${id}`;
  const key = `explain.${id}`;
  let open = persist.get(key, defaultOpen);
  const heading = title || t('explain.title');
  const chip = h('button', {
    type: 'button', class: 'explain-chip', 'aria-expanded': String(open), 'aria-controls': panelId,
    'data-tip': `${heading} — ${t('common.week_chips')}`,
  }, icon('info'), h('span', { class: 'sr' }, heading), h('span', { class: 'wk' }, weeks.map((w) => h('span', null, w))));
  const panel = h('section', { class: 'explainer', id: panelId, 'aria-label': heading, hidden: !open },
    h('h2', null, heading),
    typeof body === 'string' ? h('p', null, body) : body,
    items.length ? h('ul', null, items.map((it) => h('li', null, h('span', { class: 'wk' }, (it.weeks || []).map((w) => h('span', null, w))), h('span', null, it.text)))) : null,
    h('button', { type: 'button', class: 'icon-btn sm x', 'aria-label': t('explain.hide'), 'data-tip': t('explain.hide'), onClick: () => setOpen(false) }, icon('x')));
  function setOpen(v) {
    open = !!v;
    chip.setAttribute('aria-expanded', String(open));
    panel.hidden = !open;
    persist.set(key, open);
  }
  chip.addEventListener('click', () => setOpen(!open));
  return { chip, panel, setOpen, isOpen: () => open };
}
