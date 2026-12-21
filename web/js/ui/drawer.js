/**
 * Right-side drawer (DESIGN_SYSTEM §6.19): scrim (the only blur), focus trap, Esc closes,
 * focus returns to the opener. One drawer at a time (opening another closes the first).
 *
 *   const d = openDrawer({
 *     title: t('eval.trace_title'), id: 'run-7f3a2c',          // id renders as a mono chip
 *     body: node | () => node,  footer: node,                   // body may be replaced later: d.setBody(node)
 *     link: '#/live?run=run-7f3a2c',                            // copy-link button (omit to hide)
 *     onClose: () => {…},
 *   });
 *   d.close();
 */
import { h } from './dom.js';
import { icon } from './icons.js';
import { copyText } from './dom.js';
import { toast } from './toast.js';
import { t } from '../i18n.js';
import { hideTip } from './tooltip.js';

let current = null;
const FOCUSABLE = 'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"]),details > summary';

export function openDrawer({ title = '', id = null, body = null, footer = null, link = null, onClose = null, width = null } = {}) {
  if (current) current.close({ restoreFocus: false });
  const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const titleId = `drawer-t-${Date.now()}`;
  const titleEl = h('h2', { id: titleId }, title);
  const bodyEl = h('div', { class: 'drawer-b' });
  const scrim = h('div', { class: 'scrim', 'aria-hidden': 'true' });
  const panel = h('aside', { class: 'drawer', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId, style: width ? { width } : null },
    h('div', { class: 'drawer-h' }, titleEl, id ? h('code', { class: 'idchip' }, id) : null,
      h('div', { class: 'tools' },
        link ? h('button', {
          type: 'button', class: 'icon-btn', 'aria-label': t('common.copy_link'), 'data-tip': t('common.copy_link'),
          onClick: async () => {
            const url = new URL(link, window.location.href).href;
            const ok = await copyText(url);
            toast({ kind: ok ? 'pass' : 'fail', title: ok ? t('common.copied') : t('common.copy_failed'), timeout: 2000 });
          },
        }, icon('link')) : null,
        h('button', { type: 'button', class: 'icon-btn', 'aria-label': t('common.close'), 'data-tip': t('common.close'), onClick: () => api.close() }, icon('x')))),
    bodyEl,
    footer ? h('div', { class: 'drawer-f' }, footer) : null);

  function setBody(node) {
    bodyEl.replaceChildren();
    const n = typeof node === 'function' ? node() : node;
    if (n) bodyEl.append(n);
  }
  function onKey(e) {
    if (e.key === 'Escape') {
      e.stopPropagation();
      api.close();
      return;
    }
    if (e.key !== 'Tab') return;
    const items = [...panel.querySelectorAll(FOCUSABLE)].filter((el) => el.offsetParent !== null || el === document.activeElement);
    if (!items.length) return;
    const first = items[0];
    const last = items[items.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }

  const api = {
    el: panel,
    setBody,
    setTitle: (text) => { titleEl.textContent = text; },
    close({ restoreFocus = true } = {}) {
      if (!panel.isConnected) return;
      hideTip();
      panel.removeEventListener('keydown', onKey);
      panel.classList.add('closing');
      scrim.classList.add('closing');
      const done = () => { panel.remove(); scrim.remove(); };
      if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) done();
      else setTimeout(done, 160);
      if (current === api) current = null;
      if (restoreFocus && opener && opener.isConnected) opener.focus();
      if (onClose) onClose();
    },
  };
  scrim.addEventListener('click', () => api.close());
  panel.addEventListener('keydown', onKey);
  setBody(body);
  document.body.append(scrim, panel);
  current = api;
  requestAnimationFrame(() => {
    const target = panel.querySelector('.drawer-h .tools button:last-child');
    if (target) target.focus({ preventScroll: true });
  });
  return api;
}

/** Close the open drawer, if any. */
export function closeDrawer() {
  if (current) current.close();
}
