/**
 * One global tooltip (role="tooltip"), positioned with fixed coordinates and clamped to the viewport.
 *
 *   installTooltips()                         // once (main.js): any [data-tip] gets a tooltip on hover AND focus
 *   <button data-tip="이유" data-tip-title="제목">…</button>
 *   const off = attachTip(el, () => node, { variant: 'card' });   // rich content, returns a remover
 *   showTip(anchorElOrRect, content, { variant, placement }) / hideTip()
 *
 * Content: string | Node | () => string|Node (built lazily). Strings are inserted as text.
 * Variant 'card' = larger card (title + dl), used by the Overview architecture diagram.
 * Esc hides the tooltip. Disabled controls should use aria-disabled (still hoverable/focusable).
 */
import { h, append } from './dom.js';

let tipEl = null;
let anchorEl = null;

function ensure() {
  if (!tipEl) {
    tipEl = h('div', { class: 'tip', role: 'tooltip', id: 'ss-tip' });
    document.body.append(tipEl);
  }
  return tipEl;
}

function rectOf(anchor) {
  if (anchor && typeof anchor.getBoundingClientRect === 'function') return anchor.getBoundingClientRect();
  if (anchor && 'x' in anchor && 'y' in anchor) {
    const w = anchor.width || 0;
    const hh = anchor.height || 0;
    return { left: anchor.x, top: anchor.y, right: anchor.x + w, bottom: anchor.y + hh, width: w, height: hh };
  }
  return { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 };
}

function place(el, anchor, placement) {
  const r = rectOf(anchor);
  const m = 8;
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  el.style.left = '0px';
  el.style.top = '0px';
  const tw = el.offsetWidth;
  const th = el.offsetHeight;
  let top;
  let left;
  if (placement === 'right') {
    left = r.right + m;
    top = r.top + r.height / 2 - th / 2;
    if (left + tw > vw - m) left = r.left - tw - m;
  } else {
    left = r.left + r.width / 2 - tw / 2;
    top = placement === 'bottom' ? r.bottom + m : r.top - th - m;
    if (placement !== 'bottom' && top < m) top = r.bottom + m;
    if (placement === 'bottom' && top + th > vh - m) top = r.top - th - m;
  }
  left = Math.max(m, Math.min(left, vw - tw - m));
  top = Math.max(m, Math.min(top, vh - th - m));
  el.style.left = `${Math.round(left)}px`;
  el.style.top = `${Math.round(top)}px`;
}

/** A re-render can remove the anchor while its tip shows (no pointerout follows): hide the orphaned tip then. */
let detachWatch = null;
function watchDetach() {
  if (detachWatch || typeof MutationObserver === 'undefined') return;
  detachWatch = new MutationObserver(() => { if (anchorEl && !anchorEl.isConnected) hideTip(); });
  detachWatch.observe(document.body, { childList: true, subtree: true });
}

/** Show the tooltip next to an element, DOMRect or {x, y, width?, height?}. */
export function showTip(anchor, content, { variant = '', placement = 'top' } = {}) {
  const el = ensure();
  el.className = `tip${variant ? ` ${variant}` : ''}`;
  el.replaceChildren();
  const c = typeof content === 'function' ? content() : content;
  append(el, c);
  if (anchorEl && anchorEl !== anchor && anchorEl.removeAttribute) anchorEl.removeAttribute('aria-describedby');
  anchorEl = anchor instanceof Element ? anchor : null;
  if (anchorEl) {
    anchorEl.setAttribute('aria-describedby', 'ss-tip');
    watchDetach();
  }
  place(el, anchor, placement);
  el.classList.add('on');
}

/** Hide (only if `anchor` is the current anchor, when given). */
export function hideTip(anchor) {
  if (anchor && anchorEl && anchor !== anchorEl) return;
  if (tipEl) tipEl.classList.remove('on');
  if (anchorEl) anchorEl.removeAttribute('aria-describedby');
  anchorEl = null;
}

/** Attach a hover+focus tooltip to one element. Returns a function that detaches it. */
export function attachTip(el, content, opts = {}) {
  const show = () => showTip(el, content, opts);
  const hide = () => hideTip(el);
  el.addEventListener('pointerenter', show);
  el.addEventListener('pointerleave', hide);
  el.addEventListener('focus', show);
  el.addEventListener('blur', hide);
  return () => {
    el.removeEventListener('pointerenter', show);
    el.removeEventListener('pointerleave', hide);
    el.removeEventListener('focus', show);
    el.removeEventListener('blur', hide);
    hide();
  };
}

function tipContent(el) {
  const title = el.getAttribute('data-tip-title');
  const text = el.getAttribute('data-tip');
  return title ? [h('span', { class: 'tv' }, title), h('span', { class: 'tl' }, text)] : text;
}

let installed = false;
/** Delegated tooltips for every element with [data-tip] (hover and keyboard focus). */
export function installTooltips(root = document) {
  if (installed) return;
  installed = true;
  const find = (e) => (e.target instanceof Element ? e.target.closest('[data-tip]') : null);
  root.addEventListener('pointerover', (e) => {
    const el = find(e);
    if (el && el !== anchorEl) showTip(el, tipContent(el), { placement: el.getAttribute('data-tip-placement') || 'top' });
  });
  root.addEventListener('pointerout', (e) => {
    const el = find(e);
    if (el && !(e.relatedTarget instanceof Node && el.contains(e.relatedTarget))) hideTip(el);
  });
  root.addEventListener('focusin', (e) => {
    const el = find(e);
    if (el) showTip(el, tipContent(el), { placement: el.getAttribute('data-tip-placement') || 'top' });
  });
  root.addEventListener('focusout', (e) => {
    const el = find(e);
    if (el) hideTip(el);
  });
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') hideTip();
  });
  window.addEventListener('scroll', () => hideTip(), true);
}
