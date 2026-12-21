/**
 * Hash rendering (DESIGN_SYSTEM §6.10): always the first 12 hex chars; the same hash gets the
 * same 12-cell colour fingerprint everywhere (hue = hex digit × 22.5°, theme-aware lightness).
 *
 *   fingerprint('9f2c4e1a7b3d…', { size: 'sm' })     → <span class="fp sm" aria-hidden>12 cells</span>
 *   hashChip(hash, { label: 'content_hash' })          → chip: label + 12 chars + fingerprint (full hash in title)
 *   hashSeal(hash)                                     → '9f2c 4e1a 7b3d' (3 spans; copying gives the unspaced text)
 *   shortHash(hash) → first 12 chars
 */
import { h } from './dom.js';

export const shortHash = (hex, n = 12) => String(hex || '').replace(/[^0-9a-fA-F]/g, '').slice(0, n).toLowerCase();

/** Hue degrees for the first 12 hex digits. */
export function hues(hex) {
  return [...shortHash(hex)].map((d) => parseInt(d, 16) * 22.5);
}

/** size: 'sm' (3×10) | 'md' (4×12) | 'lg' (6×16). Decorative: always next to the hex text or a tooltip. */
export function fingerprint(hex, { size = 'md' } = {}) {
  const el = h('span', { class: `fp${size === 'md' ? '' : ` ${size}`}`, 'aria-hidden': 'true' });
  for (const deg of hues(hex)) el.append(h('i', { style: { '--h': String(deg) } }));
  return el;
}

/** Hash chip: [label] 9f2c4e1a7b3d ▮▮▮… ; opts: label (mono key, optional), showText (default true), size, title. */
export function hashChip(hex, { label = null, showText = true, size = 'sm', title = null } = {}) {
  const full = String(hex || '');
  return h('span', { class: 'hc', title: title || full, 'aria-label': `${label ? `${label} ` : ''}${shortHash(full)}` },
    label ? h('span', { class: 'k0' }, label) : null,
    showText ? h('span', { class: 'ht' }, shortHash(full)) : null,
    fingerprint(full, { size }));
}

/** Focal seal text: three 4-char groups; aria-label carries the 12 chars. */
export function hashSeal(hex) {
  const sh = shortHash(hex);
  return h('div', { class: 'seal-h', 'aria-label': sh, title: String(hex || '') },
    h('span', null, sh.slice(0, 4)), h('span', null, sh.slice(4, 8)), h('span', null, sh.slice(8, 12)));
}
