/**
 * Anchored popover for the Live Run control bar (controls C1–C11, fault catalog).
 * role="dialog", focus moves inside on open, Esc / outside click closes and focus returns to the anchor.
 * One popover at a time; positioned with fixed coordinates and clamped to the viewport.
 */
import { h, on } from '../../ui/dom.js';
import { icon } from '../../ui/icons.js';
import { hideTip } from '../../ui/tooltip.js';
import { t } from '../../i18n.js';

let current = null;

export function closePopover() {
  if (current) current.close();
}

export function openPopover(anchor, { title, body, footer = null, width = 380, onClose = null } = {}) {
  if (current) {
    const same = current.anchor === anchor;
    current.close({ restore: false });
    if (same) return null;
  }
  hideTip();
  const titleId = `live-pop-${Date.now()}`;
  const panel = h('div', { class: 'live-pop', role: 'dialog', 'aria-modal': 'false', 'aria-labelledby': titleId, style: { width: `${width}px` } },
    h('div', { class: 'live-pop-h' }, h('h2', { id: titleId }, title),
      h('button', { type: 'button', class: 'icon-btn sm', 'aria-label': t('common.close'), 'data-tip': t('common.close'), onClick: () => api.close() }, icon('x'))),
    h('div', { class: 'live-pop-b thin-scroll' }, body),
    footer ? h('div', { class: 'live-pop-f' }, footer) : null);
  document.body.append(panel);
  anchor.setAttribute('aria-expanded', 'true');

  function place() {
    const r = anchor.getBoundingClientRect();
    const m = 8;
    const pw = panel.offsetWidth;
    const ph = panel.offsetHeight;
    let left = Math.min(r.left, window.innerWidth - pw - m);
    left = Math.max(m, left);
    let top = r.bottom + 6;
    if (top + ph > window.innerHeight - m) top = Math.max(m, r.top - ph - 6);
    panel.style.left = `${Math.round(left)}px`;
    panel.style.top = `${Math.round(top)}px`;
  }
  place();

  const offs = [
    on(document, 'pointerdown', (e) => {
      if (!(e.target instanceof Node)) return;
      if (panel.contains(e.target) || anchor.contains(e.target)) return;
      api.close({ restore: false });
    }, true),
    on(document, 'keydown', (e) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        api.close();
      }
    }, true),
    on(window, 'resize', place),
  ];

  const api = {
    anchor,
    el: panel,
    reposition: place,
    close({ restore = true } = {}) {
      if (!panel.isConnected) return;
      for (const off of offs) off();
      panel.remove();
      anchor.setAttribute('aria-expanded', 'false');
      if (current === api) current = null;
      if (restore && anchor.isConnected) anchor.focus();
      if (onClose) onClose();
    },
  };
  current = api;
  requestAnimationFrame(() => {
    const first = panel.querySelector('.live-pop-b button, .live-pop-b [tabindex="0"], .live-pop-b a[href]');
    if (first) first.focus({ preventScroll: true });
  });
  return api;
}
