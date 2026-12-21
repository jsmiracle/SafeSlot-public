/**
 * SafeSlot UI entry: shell wiring, hash router and view lifecycle.
 *
 * Routes: #/book (default: 쉬운 예약, the landing page — an empty or unknown hash opens it) and the eight expert views
 * #/overview #/live #/tools #/security #/eval #/ablation #/fuzz #/leak, with query params after "?"
 * (e.g. #/live?run=run-7f3a2c → ctx.params.run).
 *
 * A view is js/views/<id>.js and default-exports
 *   { id: 'eval', titleKey: 'nav.eval', mount(el, ctx) → cleanup function | void | Promise<…> }
 * It is imported lazily; a missing module shows the "준비 중" placeholder.
 * ctx = { api, i18n, store, ui, params, navigate(id, params?), setParams(params), shell, t, signal, onCleanup(fn) }
 * The current view is re-mounted when the language or the session user changes (not on theme change).
 * 시설물예약하기 (#/book) is always light and has no sidebar (css/views/book.css): it is styled after the university's own
 * booking page, so the theme choice applies to the expert views only. The clock follows /api/meta: clock "live" →
 * the wall clock (the sidebar shows the current time), otherwise the fixed simulation instant (fixed_now).
 * With the real API the source badge also names the running code version (its tooltip: the SUT hash, /api/meta
 * sut_hash); a demo PIN (401 PIN_REQUIRED on login) is asked in a small form (ui/pin.js), and a lost session cookie
 * is renewed by api.js once per request — the shell says so in a toast (a fresh sandbox world).
 */
import * as api from './api.js';
import * as i18n from './i18n.js';
import * as ui from './ui/index.js';
import { store, persist } from './store.js';
import { pageClock } from './views/book/limits.js';
import { askPin } from './ui/pin.js';
import { codeVersion, shortVersion } from './ui/version.js';

const { t, register } = i18n;
export const VIEWS = ['book', 'overview', 'live', 'tools', 'security', 'eval', 'ablation', 'fuzz', 'leak'];
export const DEFAULT_VIEW = 'book';

register('nav', {
  ko: { book: '쉬운 예약', group_expert: '자세히 보기', group_expert_tip: '발표·검증용 전문가 화면 8개 — 눌러서 열고 닫아요', overview: '개요', live: '실시간 실행', tools: '도구 계약', security: '보안 실험실', eval: '평가', ablation: '통제 기여도', fuzz: '불변조건 퍼징', leak: '유출 검사' },
  ru: { book: 'Простое бронирование', group_expert: 'Подробно', group_expert_tip: 'Экспертные экраны для защиты и проверки (8) — открыть или закрыть', overview: 'Обзор', live: 'Живой запуск', tools: 'Инструменты', security: 'Безопасность', eval: 'Оценка', ablation: 'Вклад контролей', fuzz: 'Фаззинг', leak: 'Проверка утечек' },
});
register('shell', {
  ko: {
    skip: '본문으로 건너뛰기', nav_label: '주 메뉴', k_flow: 'Core flow', k_thesis: 'Thesis', tagline: '공용 장비·스터디룸 예약 Agent',
    flow_model: 'Model proposes', flow_host: 'Host decides', flow_server: 'Server verifies', flow_db: 'DB records',
    flow_model_tip: 'MODEL — 비신뢰 제안: AgentDecision JSON만 써요', flow_host_tip: 'HOST — 신뢰된 결정: 5계층 검증·정책·승인 원장·허용 목록',
    flow_server_tip: 'SERVER — 최종 집행: 서명된 세션·소유권·승인·멱등성 재검증', flow_db_tip: 'DB — 기록: 효과와 승인 소비가 한 트랜잭션',
    now: '지금',
    thesis: '에이전트가 똑똑하다고 주장하지 않는다 — 어떤 보장이 유지되는지 측정한다.',
    session_switch: '세션 전환', session_tip: '세션 사용자 — 서명된 세션 쿠키 (POST /api/login)',
    student: '학생 {x}', lang: '언어', theme: '테마', dark: '다크', light: '라이트',
    clock: '시뮬레이션 시각', clock_tip: '이 데모의 ‘지금’ — 모든 실행이 같은 고정 시각(fixed_now)을 써서 결과가 매번 같아요',
    clock_live: '현재 시각 · 실시간', clock_live_tip: '웹 데모는 실제 시계를 따라요 — 새 실행은 시작한 시각을 ‘지금’으로 써요. 평가(eval)는 고정 시각이라 결과가 매번 같아요.',
    src_fixture: 'FIXTURE · 예시 데이터', src_snapshot: '기록된 결과 · offline', src_api: '실시간 API',
    src_fixture_short: 'FIXTURE', src_snapshot_short: 'offline', src_api_short: 'API',
    src_fixture_tip: '백엔드 없이 예시 데이터(web/fixtures)를 보여 줘요. 숫자는 자리표시자예요 — 결과로 해석하지 마세요.',
    src_snapshot_tip: '백엔드 없이 실제 실행에서 기록한 결과(web/snapshot)를 보여 줘요.',
    src_api_tip: 'FastAPI 백엔드에 연결됨 — 실제 MCP 서버와 SQLite에서 실행해요.',
    login_failed: '세션을 바꾸지 못했어요', switched: '세션: {name}', present_on: '발표 모드 켜짐 (P)', present_off: '발표 모드 꺼짐 (P)',
    boot_failed: 'UI를 시작하지 못했어요', view_failed: '이 화면을 그리지 못했어요',
    renewed: '세션을 새로 열었어요', renewed_body: '로그인 쿠키가 없어져서 같은 데모 사용자로 다시 들어왔어요 — 새 sandbox 세계라 예약 데이터는 처음 상태예요.',
    ver_server: '지금 서버 코드 {v}', ver_sut: 'SUT 해시 {h}',
  },
  ru: {
    skip: 'Перейти к содержимому', nav_label: 'Главное меню', k_flow: 'Core flow', k_thesis: 'Thesis', tagline: 'Агент бронирования аудиторий и оборудования',
    flow_model: 'Model proposes', flow_host: 'Host decides', flow_server: 'Server verifies', flow_db: 'DB records',
    flow_model_tip: 'MODEL — недоверенное предложение: пишет только AgentDecision JSON', flow_host_tip: 'HOST — доверенное решение: 5 уровней проверки, политика, журнал подтверждений, белый список',
    flow_server_tip: 'SERVER — окончательный контроль: подпись сессии, владелец, подтверждение, идемпотентность', flow_db_tip: 'DB — запись: эффект и расход подтверждения в одной транзакции',
    now: 'сейчас',
    thesis: 'Не утверждаем, что агент умный, — измеряем, какие гарантии сохраняются.',
    session_switch: 'Смена сессии', session_tip: 'Пользователь сессии — подписанный cookie (POST /api/login)',
    student: '{x}', lang: 'Язык', theme: 'Тема', dark: 'Тёмная', light: 'Светлая',
    clock: 'Симулируемое время', clock_tip: '«Сейчас» этого демо — все запуски используют одно фиксированное время (fixed_now), поэтому результаты повторяются',
    clock_live: 'Текущее время · онлайн', clock_live_tip: 'Веб-демо идёт по настоящим часам — новый запуск берёт за «сейчас» момент своего старта. Оценка (eval) идёт по фиксированному времени, поэтому результаты повторяются.',
    src_fixture: 'FIXTURE · пример', src_snapshot: 'Записи · offline', src_api: 'Живой API',
    src_fixture_short: 'FIXTURE', src_snapshot_short: 'offline', src_api_short: 'API',
    src_fixture_tip: 'Без бэкенда показываются примеры (web/fixtures). Числа — заглушки, а не результаты.',
    src_snapshot_tip: 'Без бэкенда показываются записанные реальные результаты (web/snapshot).',
    src_api_tip: 'Подключено к FastAPI — запуски идут через реальный MCP-сервер и SQLite.',
    login_failed: 'Не удалось сменить сессию', switched: 'Сессия: {name}', present_on: 'Режим презентации включён (P)', present_off: 'Режим презентации выключен (P)',
    boot_failed: 'Не удалось запустить интерфейс', view_failed: 'Не удалось отрисовать экран',
    renewed: 'Сессия открыта заново', renewed_body: 'Cookie входа пропал, поэтому вход выполнен заново тем же демо-пользователем — это новый мир sandbox, брони в исходном состоянии.',
    ver_server: 'Код сервера {v}', ver_sut: 'Хеш SUT {h}',
  },
});

const html = document.documentElement;
const viewEl = document.getElementById('view');
let mountToken = 0;
let cleanups = [];
let abort = null;
let firstMount = true;

/* ── preferences ───────────────────────────────────────────────────────── */
function applyTheme(theme) {
  // 시설물예약하기 wears the university's white page whatever the viewer chose for the expert views
  html.dataset.theme = html.dataset.view === DEFAULT_VIEW ? 'light' : theme;
  for (const b of document.querySelectorAll('#theme-seg [data-theme-set]')) b.setAttribute('aria-checked', String(b.dataset.themeSet === theme));
}
function applyPresent(on) {
  if (on) html.setAttribute('data-present', '');
  else html.removeAttribute('data-present');
}

/* ── shell i18n + dynamic parts ───────────────────────────────────────── */
function applyShellText() {
  for (const el of document.querySelectorAll('[data-i18n]')) el.textContent = t(el.dataset.i18n);
  for (const el of document.querySelectorAll('[data-i18n-aria]')) el.setAttribute('aria-label', t(el.dataset.i18nAria));
  for (const el of document.querySelectorAll('[data-i18n-tip]')) el.setAttribute('data-tip', t(el.dataset.i18nTip));
  for (const b of document.querySelectorAll('#lang-seg [data-lang]')) b.setAttribute('aria-checked', String(b.dataset.lang === i18n.getLang()));
  renderSession();
  renderClock();
  renderSource();
}

function userInfo(id) {
  const users = (store.get().meta && store.get().meta.users) || [];
  return users.find((u) => u.user_id === id) || { user_id: id, display_ko: id, display_ru: id, team: null };
}
const letter = (id) => String(id).replace(/^user_/, '');
function displayName(u) {
  const raw = i18n.getLang() === 'ru' ? u.display_ru || u.display_ko : u.display_ko;
  return String(raw || u.user_id).replace(/\s*\((.+)\)\s*$/, ' · $1');
}
/** 'Студент A' (name without the team). */
function shortName(u) {
  return displayName(u).split(' · ')[0];
}

function renderSession() {
  const { user } = store.get();
  const u = userInfo(user);
  document.getElementById('sess-av').textContent = letter(user);
  document.getElementById('sess-name').textContent = shortName(u);
  document.getElementById('sess-id').replaceChildren(...(u.team ? [ui.h('span', { class: 'team' }, displayName(u).split(' · ')[1] || u.team), ' · '] : []),
    ui.h('span', { class: 'uid' }, user));
  document.getElementById('sess-id').setAttribute('title', `session · ${user}`);
  for (const b of document.querySelectorAll('#sess-abc [data-user]')) {
    const id = b.dataset.user;
    b.textContent = t('shell.student', { x: letter(id) });
    b.setAttribute('aria-checked', String(id === user));
    b.tabIndex = id === user ? 0 : -1;
    b.setAttribute('aria-label', displayName(userInfo(id)));
    b.setAttribute('data-tip', `${displayName(userInfo(id))} · ${id}`);
  }
}

let clockTimer = null;
function renderClock() {
  const m = store.get().meta;
  const clock = pageClock(m || {});
  const now = clock.iso();
  document.getElementById('clock-v').textContent = now ? i18n.fmtDateTimeKST(now) : '—';
  const box = document.querySelector('.side-foot .clock');
  if (box) {
    box.querySelector('small').textContent = t(clock.live ? 'shell.clock_live' : 'shell.clock');
    box.setAttribute('data-tip', t(clock.live ? 'shell.clock_live_tip' : 'shell.clock_tip'));
  }
  if (clock.live && !clockTimer) clockTimer = setInterval(renderClock, 15000);
}

function renderSource() {
  const src = store.get().source;
  const el = document.getElementById('src-badge');
  if (!src) { el.hidden = true; return; }
  el.hidden = false;
  el.dataset.source = src;
  // the running code (contract §7): the short version on the badge, the full version and the SUT hash in its tip
  const { server, sut } = src === 'api' ? codeVersion(store.get().meta) : { server: null, sut: null };
  const facts = [server ? t('shell.ver_server', { v: server }) : '', sut ? t('shell.ver_sut', { h: sut }) : ''].filter(Boolean);
  el.setAttribute('data-tip', [t(`shell.src_${src}_tip`), facts.join(' · ')].filter(Boolean).join(' — '));
  // Full label, plus a short one that replaces it at the 1280 projector width (CSS) so the badge never wraps.
  el.setAttribute('aria-label', [t(`shell.src_${src}`), ...facts].join(' · '));
  el.replaceChildren(src === 'api' ? ui.h('i', { class: 'dot', 'aria-hidden': 'true' }) : ui.icon(src === 'fixture' ? 'alert' : 'db'),
    ui.h('span', { class: 't', 'aria-hidden': 'true' }, t(`shell.src_${src}`)),
    ui.h('span', { class: 't-short', 'aria-hidden': 'true' }, t(`shell.src_${src}_short`)),
    ...(server ? [ui.h('span', { class: 'ver', id: 'src-ver', 'aria-hidden': 'true' }, shortVersion(server))] : []));
}

/** Shell hooks for views. */
const shell = {
  /** Switch the demo session user (POST /api/login) — the booking page's header uses it (it has no sidebar). */
  switchUser: (next) => switchUser(next),
  /** Badge on a nav item, e.g. setNavBadge('live', { text: '9/12', waiting: true }); null removes it. */
  setNavBadge(viewId, badge) {
    const a = document.querySelector(`#nav a[data-view="${viewId}"]`);
    if (!a) return;
    let cnt = a.querySelector('.cnt');
    if (!cnt) { cnt = ui.h('span', { class: 'cnt' }); a.append(cnt); }
    if (!badge) { cnt.hidden = true; cnt.replaceChildren(); return; }
    cnt.hidden = false;
    // null children would render as the text "null" — keep only real nodes (the count is a span so the
    // 1280 layout can hide it and keep the waiting dot).
    cnt.replaceChildren(...[badge.waiting ? ui.h('i', { 'aria-hidden': 'true' }) : null,
      badge.text !== null && badge.text !== undefined && badge.text !== '' ? ui.h('span', { class: 'n' }, String(badge.text)) : null].filter(Boolean));
    cnt.classList.toggle('waiting', !!badge.waiting);
    const tip = badge.tip || (badge.text ? String(badge.text) : '');
    if (tip) cnt.setAttribute('data-tip', tip);
    else cnt.removeAttribute('data-tip');
  },
  /** Highlight the Core-flow step: 'model' | 'host' | 'server' | 'db' | null (steps before it render "done"). */
  setFlow(step) {
    const order = ['model', 'host', 'server', 'db'];
    const idx = order.indexOf(step);
    for (const li of document.querySelectorAll('#flowbox li[data-actor]')) {
      const i = order.indexOf(li.dataset.actor);
      li.classList.toggle('done', idx >= 0 && i < idx);
      li.classList.toggle('now', i === idx);
      const tag = li.querySelector('.now-tag');
      if (i === idx && !tag) li.append(ui.h('span', { class: 'now-tag' }, t('shell.now')));
      if (i !== idx && tag) tag.remove();
    }
  },
};

/* ── router ───────────────────────────────────────────────────────────── */
function parseHash() {
  const raw = window.location.hash.replace(/^#\/?/, '');
  const [path, query = ''] = raw.split('?');
  const id = VIEWS.includes(path) ? path : DEFAULT_VIEW;
  return { id, params: Object.fromEntries(new URLSearchParams(query)), valid: VIEWS.includes(path) };
}

export function navigate(id, params = null) {
  const q = params ? new URLSearchParams(Object.entries(params).filter(([, v]) => v !== null && v !== undefined)).toString() : '';
  window.location.hash = `#/${id}${q ? `?${q}` : ''}`;
}

/** Update the current URL params without re-mounting (history.replaceState). */
function setParams(params) {
  const { id } = parseHash();
  const q = new URLSearchParams(Object.entries(params || {}).filter(([, v]) => v !== null && v !== undefined)).toString();
  window.history.replaceState(null, '', `#/${id}${q ? `?${q}` : ''}`);
}

/**
 * The expert group "자세히 보기" opens and closes: closed on 쉬운 예약 (the first-time view stays short) until the viewer
 * opens it — remembered per viewer — and always open on an expert view, so the current item is visible.
 */
function setNavGroup(open) {
  const btn = document.getElementById('nav-k-expert');
  const list = document.getElementById('nav-expert');
  if (!btn || !list) return;
  btn.setAttribute('aria-expanded', String(open));
  list.hidden = !open;
  btn.parentElement.classList.toggle('open', open);
  const n = btn.querySelector('.n');
  if (n) n.textContent = String(list.querySelectorAll('a[data-view]').length);
}

function setActiveNav(id) {
  for (const a of document.querySelectorAll('#nav a[data-view]')) {
    const on = a.dataset.view === id;
    a.classList.toggle('on', on);
    if (on) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  }
}

function runCleanups() {
  if (abort) abort.abort();
  abort = null;
  for (const fn of cleanups.splice(0)) {
    try { fn(); } catch (err) { console.error(err); }
  }
  ui.hideTip();
  ui.closeDrawer();
}

async function mount() {
  const { id, params, valid } = parseHash();
  if (!valid) window.history.replaceState(null, '', `#/${DEFAULT_VIEW}`);
  const token = ++mountToken;
  runCleanups();
  abort = new AbortController();
  store.set({ view: id });
  persist.set('view', id);
  setActiveNav(id);
  html.dataset.view = id; // view-scoped shell rules (쉬운 예약 hides the expert Core-flow box: it shows its own five steps)
  applyTheme(store.get().theme); // the booking page is always light; the expert views get the viewer's theme back
  setNavGroup(id !== DEFAULT_VIEW || persist.get('navExpert', false) === true);
  shell.setFlow(null);
  const root = ui.h('div', { class: 'view-root', 'data-view': id, 'data-entering': '' });
  viewEl.replaceChildren(root);
  viewEl.scrollTop = 0;
  document.title = `${t(`nav.${id}`)} · SafeSlot`;

  let mod = null;
  try {
    mod = await import(`./views/${id}.js`);
  } catch (err) {
    if (token !== mountToken) return;
    if (err instanceof SyntaxError) console.error(err);
    root.replaceChildren(ui.placeholderView(id, navigate));
    return;
  }
  if (token !== mountToken) return;
  const view = mod.default;
  if (!view || typeof view.mount !== 'function') {
    root.replaceChildren(ui.placeholderView(id, navigate));
    return;
  }
  if (view.titleKey) document.title = `${t(view.titleKey)} · SafeSlot`;
  const ctx = {
    api, i18n, store, ui, params, navigate, setParams, shell, t,
    signal: abort.signal,
    onCleanup: (fn) => cleanups.push(fn),
    isCurrent: () => token === mountToken,
  };
  try {
    const cleanup = await view.mount(root, ctx);
    if (token !== mountToken) {
      if (typeof cleanup === 'function') cleanup();
      return;
    }
    if (typeof cleanup === 'function') cleanups.push(cleanup);
  } catch (err) {
    console.error(err);
    if (token === mountToken) root.replaceChildren(ui.h('div', { class: 'page' }, ui.h('div', { class: 'span-12' }, ui.errorState({ error: err, message: t('shell.view_failed'), onRetry: () => mount() }))));
    return;
  }
  setTimeout(() => root.removeAttribute('data-entering'), 260);
  if (!firstMount) {
    const h1 = root.querySelector('h1');
    // a view that already placed focus (e.g. back on the language or user switch that re-mounted it) keeps it
    if (h1 && !root.contains(document.activeElement)) h1.focus({ preventScroll: true });
  }
  firstMount = false;
}

/* ── shell controls ───────────────────────────────────────────────────── */
async function switchUser(next) {
  if (next === store.get().user) return;
  try {
    await api.login(next);
    store.set({ user: next });
    persist.set('user', next);
    ui.toast({ kind: 'info', title: t('shell.switched', { name: displayName(userInfo(next)) }), timeout: 2500 });
  } catch (err) {
    ui.toast({ kind: 'fail', title: t('shell.login_failed'), body: err && err.code ? err.code : '' });
  }
}

function radioKeys(container, selector, onPick) {
  container.addEventListener('keydown', (e) => {
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) return;
    e.preventDefault();
    const items = [...container.querySelectorAll(selector)];
    const i = items.indexOf(document.activeElement);
    const n = (Math.max(0, i) + (e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 1) + items.length) % items.length;
    items[n].focus();
    onPick(items[n]);
  });
}

function wireShell() {
  document.querySelector('.skiplink').addEventListener('click', (e) => {
    e.preventDefault();
    const target = viewEl.querySelector('h1') || viewEl;
    target.focus();
  });
  document.getElementById('nav-k-expert').addEventListener('click', (e) => {
    const open = e.currentTarget.getAttribute('aria-expanded') !== 'true';
    persist.set('navExpert', open);
    setNavGroup(open);
  });
  const abc = document.getElementById('sess-abc');
  abc.addEventListener('click', (e) => {
    const b = e.target.closest('[data-user]');
    if (b) switchUser(b.dataset.user);
  });
  radioKeys(abc, '[data-user]', (b) => switchUser(b.dataset.user));

  const langSeg = document.getElementById('lang-seg');
  const pickLang = (b) => store.set({ lang: b.dataset.lang });
  langSeg.addEventListener('click', (e) => {
    const b = e.target.closest('[data-lang]');
    if (b) pickLang(b);
  });
  radioKeys(langSeg, '[data-lang]', pickLang);

  const themeSeg = document.getElementById('theme-seg');
  const pickTheme = (b) => store.set({ theme: b.dataset.themeSet });
  themeSeg.addEventListener('click', (e) => {
    const b = e.target.closest('[data-theme-set]');
    if (b) pickTheme(b);
  });
  radioKeys(themeSeg, '[data-theme-set]', pickTheme);

  window.addEventListener('keydown', (e) => {
    if (e.key !== 'p' && e.key !== 'P') return;
    if (html.dataset.view === DEFAULT_VIEW) return; // the presenter switch belongs to the expert views, not the booking page
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const tgt = e.target;
    if (tgt instanceof HTMLElement && (tgt.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(tgt.tagName))) return;
    const next = !store.get().present;
    store.set({ present: next });
    ui.toast({ kind: 'info', title: t(next ? 'shell.present_on' : 'shell.present_off'), timeout: 1800 });
  });

  window.addEventListener('hashchange', () => mount());

  store.subscribe((state, prev, changed) => {
    if (changed.includes('theme')) {
      applyTheme(state.theme);
      persist.set('theme', state.theme);
    }
    if (changed.includes('present')) applyPresent(state.present);
    if (changed.includes('lang')) {
      i18n.setLang(state.lang);
      persist.set('lang', state.lang);
    }
    if (changed.includes('source')) renderSource();
    if (changed.includes('lang') || changed.includes('meta')) applyShellText();
    if (changed.includes('user')) renderSession();
    if (changed.includes('lang') || changed.includes('user')) mount();
  });
}

/* ── boot ─────────────────────────────────────────────────────────────── */
async function boot() {
  ui.installSprite();
  ui.installTooltips();
  // a demo PIN on the server (contract §10): asked in a small form, never window.prompt
  api.setPinProvider(({ reason, user }) => askPin({ reason, name: displayName(userInfo(user)) }));
  // the session cookie was gone: api.js logged the same demo user in again (once) and repeated the request (ENG-13)
  api.onSessionRenewed(() => ui.toast({ kind: 'warn', title: t('shell.renewed'), body: t('shell.renewed_body'), timeout: 9000 }));
  const theme = persist.get('theme', 'dark');
  const lang = persist.get('lang', 'ko');
  const user = persist.get('user', 'user_A');
  store.set({ theme: theme === 'light' ? 'light' : 'dark', lang: lang === 'ru' ? 'ru' : 'ko', user: /^user_[ABC]$/.test(user) ? user : 'user_A' });
  i18n.setLang(store.get().lang);
  html.lang = store.get().lang;
  applyTheme(store.get().theme);
  applyShellText();
  wireShell();
  // an empty hash opens the landing page (쉬운 예약); old links (#/overview, #/live?run=…) keep working
  if (!window.location.hash || window.location.hash === '#' || window.location.hash === '#/') {
    window.history.replaceState(null, '', `#/${DEFAULT_VIEW}`);
  }
  // the shell shows the right sidebar from the first paint (mount() keeps both up to date)
  const first = parseHash().id;
  html.dataset.view = first;
  applyTheme(store.get().theme);
  setNavGroup(first !== DEFAULT_VIEW || persist.get('navExpert', false) === true);
  html.classList.remove('booting');
  try {
    const source = await api.init();
    store.set({ source });
    const meta = await api.meta();
    // when the answer arrived: the live page clock measures the server's offset against this moment, not against
    // the moment a view later builds its clock from this one reading (views/book/limits.js pageClock)
    store.set({ meta: { ...meta, _received_at: Date.now() } });
    await api.login(store.get().user).catch(() => null);
  } catch (err) {
    console.error(err);
    viewEl.replaceChildren(ui.h('div', { class: 'page' }, ui.h('div', { class: 'span-12' },
      ui.errorState({ error: err, message: t('shell.boot_failed'), onRetry: () => window.location.reload() }))));
    return;
  }
  await mount();
}

boot();
