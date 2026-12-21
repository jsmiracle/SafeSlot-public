/**
 * Inline SVG icon registry (24×24, stroke 1.8–2, round caps — DESIGN_SYSTEM §6.1).
 * The registry is injected once as an SVG <symbol> sprite; icons reference it with <use>.
 *
 *   icon('shield')                       → <svg class="ic" aria-hidden="true"><use href="#i-shield"/></svg>
 *   icon('play', { filled: true })       → filled variant (class "ic f")
 *   icon('info', { label: t('…') })      → role="img" with an accessible name
 *
 * Names: see ICONS. Nav set: calendar (쉬운 예약), grid, live, plug, shield, chart, sliders, shuffle, drop.
 * The five plain steps of 쉬운 예약 (as in the 5-minute deck): chat (AI 모델), shield (Host), user-check (사람),
 * lock (MCP 서버), db (DB).
 */
const PATHS = {
  grid: '<rect x="3.5" y="3.5" width="7" height="7" rx="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="2"/>',
  live: '<path d="M2.5 12h4l2.5-6.5 4.5 13 2.5-6.5h5.5"/>',
  plug: '<path d="M9 3v4.5M15 3v4.5"/><path d="M6.5 7.5h11v3.5a5.5 5.5 0 0 1-11 0z"/><path d="M12 16.5V21"/>',
  shield: '<path d="M12 3.2 19 6v5.6c0 4.3-2.9 7.9-7 9.2-4.1-1.3-7-4.9-7-9.2V6z"/><path d="M9.3 12.2l1.9 1.9 3.6-3.8"/>',
  'shield-plain': '<path d="M12 3.2 19 6v5.6c0 4.3-2.9 7.9-7 9.2-4.1-1.3-7-4.9-7-9.2V6z"/>',
  'shield-x': '<path d="M12 3.2 19 6v5.6c0 4.3-2.9 7.9-7 9.2-4.1-1.3-7-4.9-7-9.2V6z"/><path d="M9.7 9.9l4.6 4.6M14.3 9.9l-4.6 4.6"/>',
  chart: '<path d="M4 20h16"/><path d="M7 16.5v-5"/><path d="M12 16.5V6.5"/><path d="M17 16.5v-8"/>',
  sliders: '<path d="M4 7h8.5"/><path d="M17.5 7H20"/><circle cx="15" cy="7" r="2.4"/><path d="M4 17h2.5"/><path d="M11.5 17H20"/><circle cx="9" cy="17" r="2.4"/>',
  shuffle: '<path d="M16 3.5h4.5V8M3.5 20.5L20.5 3.5M20.5 16v4.5H16M14.5 14.5l6 6M3.5 3.5l5.5 5.5"/>',
  drop: '<path d="M12 3.6s5.6 6.1 5.6 10.3a5.6 5.6 0 0 1-11.2 0C6.4 9.7 12 3.6 12 3.6z"/><path d="M9.6 14.6a2.6 2.6 0 0 0 2.4 2"/>',
  check: '<path d="M5 12.5l4.3 4.3L19 7.2"/>',
  x: '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
  pause: '<path d="M9.5 6.5v11M14.5 6.5v11"/>',
  play: '<path d="M7.5 4.8v14.4L19.2 12z"/>',
  next: '<path d="M5 4.8v14.4L15.5 12z"/><rect x="17" y="4.8" width="2.6" height="14.4" rx="1.1"/>',
  chev: '<path d="M9.5 6.5 15 12l-5.5 5.5"/>',
  'chev-left': '<path d="M14.5 6.5 9 12l5.5 5.5"/>',
  caret: '<path d="M6.5 9.5 12 15l5.5-5.5"/>',
  'caret-up': '<path d="M6.5 14.5 12 9l5.5 5.5"/>',
  lock: '<rect x="5" y="10.5" width="14" height="10" rx="2.6"/><path d="M8.2 10.5V8a3.8 3.8 0 0 1 7.6 0v2.5"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.6V12l2.9 1.9"/>',
  sun: '<circle cx="12" cy="12" r="3.8"/><path d="M12 2.8v2.1M12 19.1v2.1M4.9 4.9l1.5 1.5M17.6 17.6l1.5 1.5M2.8 12h2.1M19.1 12h2.1M4.9 19.1l1.5-1.5M17.6 6.4l1.5-1.5"/>',
  moon: '<path d="M19.5 14.6A7.8 7.8 0 1 1 9.4 4.5a6.2 6.2 0 0 0 10.1 10.1z"/>',
  arrow: '<path d="M5 12h13.5M13 6.5l5.5 5.5-5.5 5.5"/>',
  'arrow-left': '<path d="M19 12H5.5M11 6.5 5.5 12l5.5 5.5"/>',
  info: '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 7.8v.1"/>',
  alert: '<path d="M12 3.8 21 19.5H3z"/><path d="M12 10v4.5M12 17.2v.1"/>',
  'x-circle': '<circle cx="12" cy="12" r="8.5"/><path d="M9.2 9.2l5.6 5.6M14.8 9.2l-5.6 5.6"/>',
  'check-circle': '<circle cx="12" cy="12" r="8.5"/><path d="M8.3 12.4l2.6 2.6 4.9-5.2"/>',
  copy: '<rect x="8.5" y="8.5" width="11" height="11" rx="2.4"/><path d="M15.5 8.5V6.4a1.9 1.9 0 0 0-1.9-1.9H6.4a1.9 1.9 0 0 0-1.9 1.9v7.2a1.9 1.9 0 0 0 1.9 1.9h2.1"/>',
  link: '<path d="M10.2 13.8a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M13.8 10.2a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
  external: '<path d="M14 4.5h5.5V10"/><path d="M19.5 4.5 11 13"/><path d="M18 14v4a1.5 1.5 0 0 1-1.5 1.5H6A1.5 1.5 0 0 1 4.5 18V7.5A1.5 1.5 0 0 1 6 6h4"/>',
  refresh: '<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 4.5v4h-4"/>',
  db: '<ellipse cx="12" cy="6" rx="7" ry="2.8"/><path d="M5 6v12c0 1.5 3.1 2.8 7 2.8s7-1.3 7-2.8V6"/><path d="M5 12c0 1.5 3.1 2.8 7 2.8s7-1.3 7-2.8"/>',
  user: '<circle cx="12" cy="8.5" r="3.8"/><path d="M4.8 20c.9-3.6 3.8-5.6 7.2-5.6s6.3 2 7.2 5.6"/>',
  cpu: '<rect x="6" y="6" width="12" height="12" rx="2.5"/><rect x="9.5" y="9.5" width="5" height="5" rx="1"/><path d="M9.5 3v3M14.5 3v3M9.5 18v3M14.5 18v3M3 9.5h3M3 14.5h3M18 9.5h3M18 14.5h3"/>',
  server: '<rect x="4" y="4.5" width="16" height="6.5" rx="2"/><rect x="4" y="13" width="16" height="6.5" rx="2"/><path d="M8 7.8h.1M8 16.2h.1"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l8.5-8.5M16.5 6.5l2.5 2.5M14 9l2 2"/>',
  hash: '<path d="M9.5 4 8 20M16 4l-1.5 16M4.5 9h15M4 15h15"/>',
  search: '<circle cx="10.8" cy="10.8" r="6.3"/><path d="m15.5 15.5 4.5 4.5"/>',
  filter: '<path d="M4 5.5h16l-6.2 7.3v5.2l-3.6 1.8v-7z"/>',
  table: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.4"/><path d="M3.5 9.5h17M3.5 14.5h17M9.5 9.5v10"/>',
  layers: '<path d="M12 3.5 21 8l-9 4.5L3 8z"/><path d="m3 12 9 4.5 9-4.5"/><path d="m3 16 9 4.5 9-4.5"/>',
  target: '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4.5"/><circle cx="12" cy="12" r=".8"/>',
  bolt: '<path d="M13 2.8 4.8 13.5H12l-1 7.7 8.2-10.7H12z"/>',
  book: '<path d="M4.5 5.5A2 2 0 0 1 6.5 3.5h13v14h-13a2 2 0 0 0-2 2z"/><path d="M4.5 19.5a2 2 0 0 0 2 2h13v-4"/>',
  doc: '<path d="M6.5 3.5h7.5l4.5 4.5v12.5h-12z"/><path d="M14 3.5V8h4.5M9 12.5h6M9 16h6"/>',
  eye: '<path d="M2.8 12S6 5.5 12 5.5 21.2 12 21.2 12 18 18.5 12 18.5 2.8 12 2.8 12z"/><circle cx="12" cy="12" r="2.8"/>',
  'eye-off': '<path d="M4 4l16 16"/><path d="M9.9 6A9.4 9.4 0 0 1 12 5.5c6 0 9.2 6.5 9.2 6.5a16 16 0 0 1-2.6 3.4M6.6 7.5C4.2 9.2 2.8 12 2.8 12S6 18.5 12 18.5c1.6 0 3-.5 4.2-1.1"/><path d="M10 10a2.8 2.8 0 0 0 4 4"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  minus: '<path d="M5 12h14"/>',
  flow: '<circle cx="5.5" cy="12" r="2.3"/><circle cx="18.5" cy="6" r="2.3"/><circle cx="18.5" cy="18" r="2.3"/><path d="M7.8 11.2 16.2 7M7.8 12.8l8.4 4.2"/>',
  spark: '<path d="M12 3.5 13.9 10l6.6 2-6.6 2-1.9 6.5-1.9-6.5-6.6-2 6.6-2z"/>',
  timer: '<circle cx="12" cy="13.5" r="7.5"/><path d="M12 9.5v4l2.5 1.5M9.5 2.8h5"/>',
  wire: '<path d="M3.5 12h5M15.5 12h5"/><rect x="8.5" y="8.5" width="7" height="7" rx="1.8"/><path d="M5.5 8.5v7M18.5 8.5v7"/>',
  human: '<circle cx="12" cy="6.5" r="2.8"/><path d="M12 9.5v6M8 12.5h8M9 21l3-5.5 3 5.5"/>',
  route: '<circle cx="6" cy="18" r="2.4"/><circle cx="18" cy="6" r="2.4"/><path d="M8.4 18H15a3.5 3.5 0 0 0 0-7H9a3.5 3.5 0 0 1 0-7h6.6"/>',
  dot: '<circle cx="12" cy="12" r="4" fill="currentColor" stroke="none"/>',
  star: '<path d="M12 3.6 14.6 9l5.9.8-4.3 4.1 1 5.8L12 17l-5.2 2.7 1-5.8L3.5 9.8 9.4 9z"/>',
  sparkle: '<path d="M10.5 3.5 12 8.4l4.9 1.5-4.9 1.5-1.5 4.9-1.5-4.9-4.9-1.5 4.9-1.5z"/><path d="M18 13.6l.8 2.4 2.4.8-2.4.8-.8 2.4-.8-2.4-2.4-.8 2.4-.8z"/>',
  asterisk: '<path d="M12 4.5v15M5.5 8.2l13 7.6M18.5 8.2l-13 7.6"/>',
  calendar: '<rect x="3.6" y="5" width="16.8" height="15" rx="3.6"/><path d="M3.6 9.6h16.8M8.2 3v3.6M15.8 3v3.6"/><path d="M8.6 14.6l2.2 2.2 4.6-4.6"/>',
  home: '<path d="M3.8 11.2 12 4.2l8.2 7"/><path d="M6.2 9.4v10.4h11.6V9.4"/><path d="M10 19.8v-5.2h4v5.2"/>',
  globe: '<circle cx="12" cy="12" r="8.6"/><path d="M3.6 12h16.8M12 3.4c2.4 2.4 3.6 5.3 3.6 8.6s-1.2 6.2-3.6 8.6c-2.4-2.4-3.6-5.3-3.6-8.6S9.6 5.8 12 3.4z"/>',
  chat: '<path d="M4 6.6A2.6 2.6 0 0 1 6.6 4h10.8A2.6 2.6 0 0 1 20 6.6v7.3a2.6 2.6 0 0 1-2.6 2.6H10l-4.6 3.6v-3.6A2.6 2.6 0 0 1 4 13.9z"/><path d="M8.6 10.3h.1M12 10.3h.1M15.4 10.3h.1"/>',
  'user-check': '<circle cx="10" cy="8.2" r="3.6"/><path d="M3.6 19.6c.8-3.4 3.4-5.3 6.4-5.3 1.2 0 2.3.3 3.2.8"/><path d="M15 17.6l2 2 4-4.2"/>',
};

export const ICONS = Object.keys(PATHS);

/** Inject the sprite once (idempotent). Called by main.js at boot; safe to call again. */
export function installSprite() {
  if (document.getElementById('ss-sprite')) return;
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.id = 'ss-sprite';
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  svg.setAttribute('width', '0');
  svg.setAttribute('height', '0');
  svg.style.position = 'absolute';
  // Static, trusted path data from this module (never user data).
  svg.innerHTML = Object.entries(PATHS)
    .map(([name, d]) => `<symbol id="i-${name}" viewBox="0 0 24 24">${d}</symbol>`)
    .join('');
  document.body.prepend(svg);
}

/**
 * Create an icon element.
 * opts: filled (bool), cls (extra classes), label (accessible name → role=img), size (CSS length), title.
 */
export function icon(name, { filled = false, cls = '', label = null, size = null, title = null } = {}) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('class', `ic${filled ? ' f' : ''}${cls ? ` ${cls}` : ''}`);
  if (label) {
    svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', label);
  } else {
    svg.setAttribute('aria-hidden', 'true');
  }
  svg.setAttribute('focusable', 'false');
  if (size) svg.style.fontSize = size;
  if (title) {
    const tt = document.createElementNS(ns, 'title');
    tt.textContent = title;
    svg.append(tt);
  }
  const use = document.createElementNS(ns, 'use');
  use.setAttribute('href', `#i-${PATHS[name] ? name : 'dot'}`);
  svg.append(use);
  return svg;
}
