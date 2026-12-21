/**
 * DOM helpers. All text goes in via textContent (tool outputs and trace data are untrusted).
 *
 *   h('button', { class: 'btn', onClick: go, 'aria-label': t('x') }, icon('arrow'), t('run'))
 *   s('rect', { x: 0, y: 0, width: 10, height: 4 })        // SVG element
 *
 * attrs: class (string|array), style (string|object, '--var' keys allowed), dataset (object),
 * text (textContent), on<Event> (function → addEventListener), booleans (true → '' / false → omitted).
 * children: strings/numbers (text nodes), Nodes, arrays (flattened), null/false/undefined (skipped).
 */
const SVG_NS = 'http://www.w3.org/2000/svg';

function applyAttrs(el, attrs) {
  if (!attrs) return;
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class' || k === 'className') {
      const cls = Array.isArray(v) ? v.filter(Boolean).join(' ') : String(v);
      if (cls) el.setAttribute('class', cls);
    } else if (k === 'style' && typeof v === 'object') {
      for (const [p, val] of Object.entries(v)) {
        if (val === null || val === undefined || val === false) continue;
        if (p.startsWith('--')) el.style.setProperty(p, String(val));
        else el.style[p] = String(val);
      }
    } else if (k === 'dataset') {
      for (const [dk, dv] of Object.entries(v)) if (dv !== null && dv !== undefined) el.dataset[dk] = String(dv);
    } else if (k === 'text') {
      el.textContent = String(v);
    } else if (k.startsWith('on') && typeof v === 'function') {
      el.addEventListener(k.slice(2).toLowerCase(), v);
    } else if (v === true) {
      el.setAttribute(k, '');
    } else {
      el.setAttribute(k, String(v));
    }
  }
}

/** Append children (flattened; strings become text nodes). */
export function append(el, ...children) {
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false || c === true) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

/** Create an HTML element. */
export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  applyAttrs(el, attrs);
  return append(el, children);
}

/** Create an SVG element (namespace-correct). */
export function s(tag, attrs, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  applyAttrs(el, attrs);
  return append(el, children);
}

/** Document fragment from children. */
export function frag(...children) {
  return append(document.createDocumentFragment(), children);
}

/** Remove all children. */
export function clear(el) {
  el.replaceChildren();
  return el;
}

export const qs = (sel, root = document) => root.querySelector(sel);
export const qsa = (sel, root = document) => [...root.querySelectorAll(sel)];

/** addEventListener that returns its own remover. */
export function on(target, type, fn, opts) {
  target.addEventListener(type, fn, opts);
  return () => target.removeEventListener(type, fn, opts);
}

/** Unique id for aria wiring: uid('tip') → 'tip-7'. */
let seq = 0;
export function uid(prefix = 'ss') {
  seq += 1;
  return `${prefix}-${seq}`;
}

/** True when the user prefers reduced motion. */
export const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/** Copy text to the clipboard; resolves true/false. */
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const ta = h('textarea', { style: { position: 'fixed', opacity: '0', left: '-9999px' } });
    ta.value = text;
    document.body.append(ta);
    ta.select();
    let ok = false;
    try {
      ok = document.execCommand('copy');
    } catch {
      ok = false;
    }
    ta.remove();
    return ok;
  }
}
