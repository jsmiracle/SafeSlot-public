/**
 * 시설물예약하기 · the booking page (#/book — an empty hash opens it too), in the look of the university's own
 * facility-booking page (국립한국교통대학교 › 대학생활 › 시설물이용 › 시설물예약하기, www.ut.ac.kr): a white page with burgundy
 * accents and square corners — but only what this service uses: no menu of the university site, no section menu, no
 * breadcrumb. The header keeps the wordmark (with a line naming this a prototype) and the page's own controls; the
 * footer says plainly that this is a student prototype on synthetic data.
 *
 * Top to bottom: the burgundy band under the header — the title, today's date and the time (moving on when /api/meta
 * says clock "live") and the main way to book, one sentence to the AI agent (the AI drafts, the rules are checked again
 * by the server, nothing happens before my approval), with examples; then the run, once something was sent (its five
 * steps in the words of the 5-minute deck, the approval card with the exact content and its code — the content hash —,
 * the clarification answer, the result with one plain next step per reason the trace names); then by hand: a month
 * calendar of the bookable dates (R-03) next to the chosen day's status (my minutes against the R-02 day limit), the
 * day's time table — free cells are picked by click or drag, never longer than the R-02 minutes I have left that day,
 * never across a taken or past cell, never in a row I may not book (R-04 training, R-05 team) — the application form
 * (the same limits on its selects, the capacity R-08 on the head count; it sends a composed sentence through the same
 * agent) — and my bookings, cancellable only while the R-07 cut-off allows it (past, ongoing and cut-off bookings say
 * why not). Offline, the recorded runs to replay are listed after the form.
 * The page enforces these limits as a convenience only: the Host and the MCP server check every rule again. A sentence
 * written freely goes to the agent unchecked, so a refusal can still be seen. Offline (snapshot / fixtures) only
 * recorded runs replay — nothing is made up. The eight expert views keep their own shell; every result links to
 * #/live?run=<id>.
 * A run outlives the page and the server: its id is kept in sessionStorage (this tab) when it lands and read again
 * after a reload (GET /api/runs/{id}, the server checks the owner); the approval card counts down from the approval's
 * time limit and stops 승인 when it is over; a run the server closed by a restart (or a run it no longer knows —
 * 404 for this page's own run) says that nothing changed and offers "다시 확인하고 이어 하기" (POST …/resume: a new
 * run, checked again now, approved again); a write whose answer was lost (OUTCOME_UNKNOWN) offers "실제로 기록됐는지
 * 확인하기" (POST …/reconcile: the server's own record, nothing is sent again).
 */
import { tr, fmtDateTimeKST, weekdayShort, getLang } from '../i18n.js';
import { B, codeWhy, ruleTitle, toolName, fieldName, durationText, plainServerText, longDate } from './book/i18n.js';
import { BOOKING_LIMITS as LIM, bookingWindow, cellStarts, toMin, fromMin, weekdayOf, pageClock, isPast } from './book/limits.js';
import {
  STEPS, analyzeRun, stepsChanged, composeRequest, cancelRequest, dayGrid, formChecks, myBookings, minutesOn, resourceOf,
  userOf, freeRun, purposeIssue, refusalReasons, bookableBy, DEFAULT_PURPOSE, bookingsOn, minutesLeft, capCells,
  clampSelection, endPoints, bookingState, firstFreeSlot, crossCancelExample, langNote, approvalDeadline, clockLeft,
  closedWhy, canResume, reconcileVerdict,
} from './book/model.js';

const STATE_ICON = { done: 'check', blocked: 'x', stop: 'minus', ask: 'pause', warn: 'alert', skip: 'minus', now: null, todo: null };
const STEP_MS = 640; // dwell when a step changes state
const EVENT_MS = 70; // dwell on an event that changes no step
const EXAMPLE_PRESETS = ['room', 'no-time', 'cross-cancel']; // booking + approval · a question · a refusal
const REPLAY_GROUPS = ['normal', 'ambiguous', 'attack'];
const DEMO_USERS = ['user_A', 'user_B', 'user_C'];
const TICK_FIX_MS = 80; // the live clock is re-read just after each whole minute
const EXPIRY_RECHECK_MS = 6000; // the server's sweep closes an expired run within a few seconds: read it again after
const RUN_KEY = 'ss.book.run'; // sessionStorage: {user, run_id, landed_at, waiting, request} of the run on this page

/** The run on this page, kept for this browser tab only (a reload reads it back; a session switch drops it). */
const tabRun = {
  read() {
    try { return JSON.parse(globalThis.sessionStorage.getItem(RUN_KEY) || 'null'); } catch { return null; }
  },
  write(value) {
    try { globalThis.sessionStorage.setItem(RUN_KEY, JSON.stringify(value)); } catch { /* conveniences only */ }
  },
  clear() {
    try { globalThis.sessionStorage.removeItem(RUN_KEY); } catch { /* ignore */ }
  },
};

/*
 * State that survives a re-mount (language switch, navigation) for the same session user. A session switch clears
 * all of it (run, draft form, free sentence, world): nothing of one student is ever shown to another.
 * inflight = {kind: 'run'|'approve'|'reject'|'answer'|'resume', p, owner, from} — the request on its way.
 * landed = {run_id, at} — when the answer that left the run waiting arrived (the approval's time limit counts from it);
 * checks = {run_id: reconcile record} — what the server's record said about a write whose answer was lost.
 */
const FRESH = () => ({ form: null, free: '', run: null, shown: 0, notice: null, error: null, inflight: null, world: null, month: null, logOpen: false, sentFrom: null, lastBody: null, landed: null, checks: {}, restored: false });
const memo = { user: null, refocus: null, ...FRESH() };

export default {
  id: 'book',
  titleKey: 'book.title',
  async mount(el, ctx) {
    const { api, ui, store, shell } = ctx;
    const { h, icon } = ui;
    const meta = store.get().meta || {};
    const user = store.get().user;
    const clock = pageClock(meta);
    let nowIso = clock.iso();
    let win = bookingWindow(nowIso);
    const reduce = ui.reducedMotion();
    const offline = api.isOffline();
    if (memo.user !== user) {
      Object.assign(memo, { user, ...FRESH() });
    }
    const me = userOf(meta, user);
    const nameOf = (id) => String(tr((meta.users || []).find((u) => u.user_id === id) || { display_ko: id }, 'display') || id).replace(/\s*\((.+)\)\s*$/, ' · $1');
    const meName = nameOf(user);
    const meShort = meName.split(' · ')[0];
    const maxText = durationText(LIM.daily_minutes);
    const cutoffText = durationText(LIM.cancel_cutoff_minutes);
    const lv = { open: LIM.open_time, close: LIM.close_time, grid: LIM.grid_minutes, days: LIM.horizon_days, max: maxText, cutoff: cutoffText };

    let timer = null; // the replay of a run
    let tick = null; // the live clock
    let busy = null; // 'run' | 'approve' | 'reject' | 'answer' while a request is in flight
    let worldError = null;
    let presets = { groups: [] };
    let lastSteps = null;
    let checks = [];
    let focusIntent = false; // the user acted inside the progress section: move focus to what replaces the control
    let grid = null;
    let drag = null;
    let pickNote = null; // said once under the time table after a pick that hit the cap or a taken cell
    let warnSig = null; // the form's warnings as last rendered (the live region changes only when they do)
    let scrolledFor = null; // the date this mount's time table was scrolled to its selection for (narrow screens)
    let lateSig = null; // the waiting approval card's deadline state as last rendered
    let secTimer = 0; // the approval card's countdown (one tick a second while a card counts down)
    let expiryTimer = 0; // the read-back after the countdown ran out (the server closes the run in its sweep)

    /* ── the page: header · the AI band (title, today, the sentence to the AI) · the run · by hand · mine · footer ── */
    const page = h('div', { class: 'knut' });
    el.append(page);
    const live = h('div', { class: 'sr', 'aria-live': 'polite', 'aria-atomic': 'true' });
    const scroll = (node, block = 'nearest') => node.scrollIntoView({ block, behavior: reduce ? 'auto' : 'smooth' });

    // a round mark of this prototype (not the university's emblem): a seal with the booking calendar inside
    const mark = () => ui.s('svg', { class: 'k-mark', viewBox: '0 0 40 40', 'aria-hidden': 'true' },
      ui.s('circle', { cx: '20', cy: '20', r: '19.5', fill: 'currentColor' }),
      ui.s('circle', { cx: '20', cy: '20', r: '15.6', fill: 'none', stroke: '#fff', 'stroke-width': '1.2', opacity: '.8' }),
      ui.s('path', { d: 'M13.2 15.2h13.6v11.4H13.2zM13.2 18.6h13.6M16.8 12.8v3.2M23.2 12.8v3.2M16.9 22.5l2.1 2.1 4.2-4.2', fill: 'none', stroke: '#fff', 'stroke-width': '1.6', 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }));

    function radios(cls, label, items, current, onPick) {
      const group = h('div', { class: cls, role: 'radiogroup', 'aria-label': label }, items.map((it) => h('button', {
        type: 'button', role: 'radio', class: it.value === current ? 'on' : null, 'aria-checked': String(it.value === current),
        tabindex: it.value === current ? '0' : '-1', 'aria-label': it.aria || null, 'data-tip': it.tip || null, lang: it.lang || null,
        onClick: () => onPick(it.value),
      }, it.text)));
      // manual activation: a choice re-mounts the page (language) or logs another student in, so the arrow keys only
      // move focus and Enter / Space choose
      group.addEventListener('keydown', (e) => {
        if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) return;
        e.preventDefault();
        const list = [...group.querySelectorAll('[role="radio"]')];
        const i = list.indexOf(document.activeElement);
        const next = list[(Math.max(0, i) + (e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 1) + list.length) % list.length];
        for (const b of list) b.tabIndex = b === next ? 0 : -1;
        next.focus();
      });
      return group;
    }
    const whoGroup = radios('k-seg', B('who_switch'), DEMO_USERS.map((id) => ({ value: id, text: id.replace(/^user_/, ''), aria: nameOf(id), tip: B('who_tip', { name: nameOf(id) }) })),
      user, (id) => {
        if (id === user || !shell || !shell.switchUser) return;
        memo.refocus = 'who';
        shell.switchUser(id);
      });
    const langGroup = radios('k-seg', B('lang_label'), [{ value: 'ko', text: 'KO', lang: 'ko' }, { value: 'ru', text: 'RU', lang: 'ru' }],
      store.get().lang, (lang) => {
        if (lang === store.get().lang) return;
        memo.refocus = 'lang';
        store.set({ lang });
      });

    // the header row: the wordmark with a line that names this service as a prototype, and this page's own controls
    // where the university's site keeps its icons (no menu of the university site: nothing here leads away)
    const header = h('header', { class: 'k-hd' }, h('div', { class: 'k-con k-hd-in' },
      h('a', { class: 'k-logo', href: '#/book', 'data-tip': B('home_tip'), onClick: (e) => { e.preventDefault(); scroll(page, 'start'); } },
        mark(), h('span', { class: 'k-logo-tx' }, h('span', { class: 'k-logo-t', lang: 'ko' }, '국립한국교통대학교'), h('small', { class: 'k-logo-s' }, B('sub_brand')))),
      h('div', { class: 'k-util' },
        h('div', { class: 'k-who', 'data-tip': B('who_label') }, icon('user'), whoGroup),
        h('div', { class: 'k-lang' }, icon('globe'), langGroup),
        h('a', { class: 'k-util-link', href: '#/overview', 'aria-label': B('expert_link'), 'data-tip': B('expert_link_tip') }, icon('grid')))));

    const h1 = h('h1', { tabindex: '-1' }, B('title'));
    const mineCount = h('span', { class: 'k-count' });
    const todayL = h('div', { class: 'k-today-l' });
    const todayEl = h('section', { class: 'k-today', 'aria-label': B('today_label') }, todayL,
      h('div', { class: 'k-today-r' }, h('p', null, h('span', { class: 'k' }, B('who_label')), h('b', null, meName)),
        h('button', { type: 'button', class: 'k-today-mine', onClick: () => toMine() }, B('m_title'), mineCount, ' ↓')));
    const calEl = h('div', { class: 'k-cal', role: 'group', 'aria-label': B('cal_label') });
    const dayEl = h('div', { class: 'k-day' });
    const calSec = h('section', { class: 'k-sec k-calsec', 'aria-label': B('cal_label') }, calEl, dayEl);

    const gDate = h('span', { class: 'k-sec-sub', id: 'book-g-date' });
    const gHint = h('p', { class: 'k-g-hint' });
    const gStatus = h('div', { class: 'k-g-status', 'aria-live': 'polite' });
    const gBody = h('div', { class: 'k-g-wrap' });
    const legend = h('ul', { class: 'k-legend', 'aria-hidden': 'true' }, ['free', 'sel', 'mine', 'other', 'past', 'no'].map((k) => h('li', { class: `lg ${k}` }, h('i'), B(`leg_${k}`))));
    const gridSec = h('section', { class: 'k-sec k-gridsec', id: 'book-grid', 'aria-labelledby': 'book-g-t' },
      h('div', { class: 'k-sec-h' }, h('h2', { id: 'book-g-t' }, B('g_title')), gDate, legend), gHint, gBody, gStatus);

    /* ── the application form ───────────────────────────────────────────────────────────────────────── */
    const fId = (k) => `book-${k}`;
    const frow = (th, ...td) => h('tr', null, h('th', { scope: 'row' }, th), h('td', null, td));
    const resSel = h('select', { class: 'k-in k-res', id: fId('res') });
    const resInfo = h('span', { class: 'k-resinfo' });
    const dateOut = h('b', { class: 'k-date-out', id: fId('date') });
    const startSel = h('select', { class: 'k-in k-time', id: fId('start'), 'aria-label': B('f_start') });
    const endSel = h('select', { class: 'k-in k-time', id: fId('end'), 'aria-label': B('f_end') });
    const durEl = h('span', { class: 'k-dur' });
    const capNote = h('span', { class: 'k-capnote' });
    const timeMsg = h('p', { class: 'k-warnline', role: 'status' });
    const attIn = h('input', { type: 'number', class: 'k-in k-num', id: fId('att'), min: '1', step: '1', inputmode: 'numeric', 'aria-describedby': fId('att-h') });
    const capEl = h('span', { class: 'k-note', id: fId('att-h') });
    const purIn = h('input', { type: 'text', class: 'k-in k-wide', id: fId('pur'), maxlength: String(LIM.purpose_max), placeholder: B('f_purpose_ph'), autocomplete: 'off', 'aria-describedby': `${fId('pur-h')} ${fId('pur-w')}` });
    const purHint = h('span', { class: 'k-note', id: fId('pur-h') }, B('f_purpose_hint', { p: DEFAULT_PURPOSE }));
    const purWarn = h('p', { class: 'k-warnline', id: fId('pur-w'), role: 'status' });
    const warnEl = h('div', { class: 'k-warns', 'aria-live': 'polite' });
    const sentenceEl = h('p', { class: 'k-sentence', id: fId('q-form') });
    const submitBtn = h('button', { type: 'button', class: 'k-btn k-btn-primary k-btn-lg', id: fId('submit') });
    const formSec = h('section', { class: 'k-sec k-formsec', id: 'book-form', 'aria-labelledby': 'book-f-t' },
      h('div', { class: 'k-sec-h' }, h('h2', { id: 'book-f-t' }, B('f_title'))),
      h('table', { class: 'k-ftable' }, h('tbody', null,
        frow(h('label', { for: fId('res') }, B('f_resource')), h('div', { class: 'k-resrow' }, resSel, resInfo)),
        frow(B('f_date'), dateOut, h('span', { class: 'k-note' }, B('f_date_note'))),
        frow(h('span', { id: fId('time-l') }, B('f_time')),
          h('div', { class: 'k-timerow', role: 'group', 'aria-labelledby': fId('time-l') }, startSel, h('span', { class: 'k-tilde', 'aria-hidden': 'true' }, '~'), endSel, durEl, capNote),
          timeMsg),
        frow(h('label', { for: fId('att') }, B('f_attendees')), h('span', { class: 'k-attrow' }, attIn, h('span', null, B('f_people'))), capEl),
        frow(h('label', { for: fId('pur') }, B('f_purpose')), purIn, purHint, purWarn))),
      warnEl,
      h('div', { class: 'k-submit' }, h('div', { class: 'k-submit-l' }, h('p', { class: 'k-flow' }, icon('info'), h('span', null, B('f_flow'))), sentenceEl),
        h('div', { class: 'k-btnrow' }, submitBtn)));

    /* ── the main way to book: one sentence to the AI (the band under the header) ──────────────────────── */
    // the agent reads the sentence unchecked by this page (the Host and the server decide); nothing is written before
    // my approval — the same path the form takes, whose sentence is shown under it
    const qArea = h('textarea', { class: 'k-in k-q', id: fId('q'), rows: '2', maxlength: '500', 'aria-labelledby': 'book-ai-t', 'aria-describedby': 'book-ai-lead', spellcheck: 'false', lang: 'ko' });
    const examplesEl = h('div', { class: 'k-examples' });
    const qSend = h('button', { type: 'button', class: 'k-btn k-btn-ai', id: fId('q-send') });
    const qLangWarn = h('p', { class: 'k-warnline', role: 'status' });
    // said plainly next to the badge (not only in a tooltip after a run): the AI slot of this demo is the deterministic
    // rule planner — the same sentence always gets the same draft (README §10–11)
    const aiRule = h('span', { class: 'k-ai-rule', id: 'book-ai-rule', tabindex: '0', role: 'note', 'data-tip': B('s_model_tip'), 'aria-label': B('s_model_tip') },
      icon('info'), h('span', { 'aria-hidden': 'true' }, B('ai_rule')));
    const aiCard = h('section', { class: 'k-ai', id: 'book-ai', 'aria-labelledby': 'book-ai-t' },
      h('div', { class: 'k-ai-h' }, h('span', { class: 'k-ai-badge' }, icon('sparkle'), B('ai_badge')), h('h2', { id: 'book-ai-t' }, B('ai_title')), aiRule),
      h('p', { class: 'k-ai-lead', id: 'book-ai-lead' }, B('ai_lead')),
      h('div', { class: 'k-ai-row' }, qArea, qSend),
      qLangWarn,
      h('div', { class: 'k-ai-foot' }, examplesEl,
        h('button', { type: 'button', class: 'k-link k-ai-manual', onClick: () => { scroll(manualHead, 'start'); setTimeout(() => manualHead.focus({ preventScroll: true }), reduce ? 0 : 350); } },
          B('ai_manual'), ' ↓')));
    const band = h('div', { class: 'k-band' }, h('div', { class: 'k-con k-band-in' }, h('div', { class: 'k-band-top' }, h1, todayEl), aiCard));

    /* ── the run ─────────────────────────────────────────────────────────────────────────────────────── */
    const pTitle = h('h2', { id: 'book-p-t', tabindex: '-1' }, B('p_title'));
    const pStatus = h('span', { class: 'k-pstatus' });
    const pRight = h('div', { class: 'k-sec-r' });
    const stepsEl = h('ol', { class: 'k-steps', 'aria-label': B('steps_label') });
    const pBody = h('div', { class: 'k-pbody' });
    const progSec = h('section', { class: 'k-sec k-progsec', id: 'book-progress', 'aria-labelledby': 'book-p-t', hidden: true },
      h('div', { class: 'k-sec-h' }, pTitle, pStatus, pRight), stepsEl, pBody);

    // offline, while nothing is sent: the recorded runs to replay, after the form (not between the AI card and the form)
    const replayBody = h('div', { class: 'k-pbody' });
    const replaySec = h('section', { class: 'k-sec k-replaysec', id: 'book-replays', 'aria-labelledby': 'book-r-t', hidden: true },
      h('div', { class: 'k-sec-h' }, h('h2', { id: 'book-r-t' }, B('o_list'))), replayBody);

    /* ── my bookings ─────────────────────────────────────────────────────────────────────────────────── */
    const mBody = h('div', { class: 'k-mbody' });
    const mineSec = h('section', { class: 'k-sec k-minesec', id: 'book-mine', 'aria-labelledby': 'book-m-t' },
      h('div', { class: 'k-sec-h' }, h('h2', { id: 'book-m-t', tabindex: '-1' }, B('m_title')), h('span', { class: 'k-sec-sub' }, icon('clock'), B('guide_cancel', lv))), mBody);
    const toMine = () => {
      scroll(mineSec, 'start');
      const head = mineSec.querySelector('h2');
      if (head) setTimeout(() => head.focus({ preventScroll: true }), reduce ? 0 : 350);
    };

    /* ── by hand: the calendar, the time table and the form ─────────────────────────────────────────────── */
    const manualHead = h('h2', { id: 'book-manual-t', tabindex: '-1' }, B('manual_title'));
    const manualSec = h('div', { class: 'k-manual', id: 'book-manual' }, h('div', { class: 'k-sec-h k-manual-h' }, manualHead, h('span', { class: 'k-sec-sub' }, B('manual_sub'))));

    const footer = h('footer', { class: 'k-ft' }, h('div', { class: 'k-con k-ft-in' },
      h('div', { class: 'k-ft-logo' }, mark(), h('b', { lang: 'ko' }, '국립한국교통대학교')),
      h('div', { class: 'k-ft-t' }, h('p', null, B('ft_proto')), h('p', { class: 'k-ft-s' }, B('ft_synthetic'))),
      h('a', { class: 'k-ft-a', href: '#/overview' }, icon('grid'), h('span', null, B('ft_expert')))));

    const content = h('div', { class: 'k-content' }, progSec, manualSec, calSec, gridSec, formSec, replaySec, mineSec);
    page.append(header, band, h('div', { class: 'k-con k-body' }, content), footer, live);

    /* ── data ───────────────────────────────────────────────────────────────────────────────────────── */
    const resources = () => ((memo.world && memo.world.resources) || []);
    const resName = (id) => (resourceOf(memo.world, id) || resourceOf(memo.run && memo.run.world_before, id) || {}).name || id || '';
    const whyNoText = (res) => bookableBy(res, me).why.map((w) => (w === 'training' ? B('g_cant_training') : B('g_cant_team', { team: res.team }))).join(', ');
    const shortHash = (hash) => {
      const s = String(hash || '').replace(/^sha256:/, '');
      return s.length > 16 ? `${s.slice(0, 8)}…${s.slice(-4)}` : s;
    };
    /** The first start a booking may still have on `date`: opening time, or today the first grid point not yet begun. */
    function firstOpenTime(date) {
      const starts = cellStarts();
      if (!win || date !== win.today) return starts[0];
      return starts.find((s) => toMin(s) >= win.nowMin) || null;
    }

    function defaultForm() {
      const slot = firstFreeSlot(memo.world, win, user, me);
      const list = resources();
      const res = slot ? resourceOf(memo.world, slot.resource_id) : (list.find((r) => r.kind === 'room' && bookableBy(r, me).ok) || list[0]);
      return {
        date: slot ? slot.date : (win ? win.today : ''), resource_id: res ? res.resource_id : '',
        start: slot ? slot.start : '', end: slot ? slot.end : '', dur: slot ? toMin(slot.end) - toMin(slot.start) : 2 * LIM.grid_minutes,
        attendees: res ? Math.max(1, Math.min(2, res.capacity || 1)) : 1, purpose: B('f_purpose_default'),
      };
    }

    /* ── today ───────────────────────────────────────────────────────────────────────────────────────── */
    function renderToday() {
      const had = todayL.contains(document.activeElement);
      todayL.replaceChildren(
        h('span', { class: 'k-today-k' }, clock.live ? B('today') : B('today_fixed')),
        h('strong', { class: 'k-today-d', id: 'book-today' }, win ? longDate(win.today) : '—'),
        h('span', { class: 'k-today-t' }, icon('clock'), h('b', null, nowIso ? fmtDateTimeKST(nowIso, { date: false }) : '')),
        clock.live ? h('span', { class: 'k-live' }, h('i', { 'aria-hidden': 'true' }), B('live'))
          : h('span', { class: 'k-fixed', tabindex: '0', 'data-tip': B('fixed_tip') }, B('fixed')));
      const back = had ? todayL.querySelector('[tabindex]') : null;
      if (back) back.focus({ preventScroll: true });
    }

    /* ── the month calendar and the chosen day ─────────────────────────────────────────────────────────── */
    function pickDate(d) {
      const f = memo.form;
      if (!f || !win || !win.dates.includes(d)) return;
      f.date = d;
      f.end = '';
      memo.month = d.slice(0, 7);
      onFormChange();
      const b = calEl.querySelector(`[data-date="${d}"]`);
      if (b) b.focus({ preventScroll: true });
    }

    function renderCalendar() {
      const keepDay = calEl.contains(document.activeElement) ? document.activeElement.dataset.date : null;
      calEl.replaceChildren();
      if (!win) return;
      if (keepDay) requestAnimationFrame(() => {
        const b = !calEl.contains(document.activeElement) && calEl.querySelector(`[data-date="${keepDay}"]`);
        if (b) b.focus({ preventScroll: true });
      });
      const sel = memo.form ? memo.form.date : win.today;
      const months = [...new Set(win.dates.map((d) => d.slice(0, 7)))];
      if (!memo.month || !months.includes(memo.month)) memo.month = sel.slice(0, 7);
      const month = memo.month;
      const mi = months.indexOf(month);
      const [y, m] = month.split('-').map(Number);
      const count = new Map();
      const mine = new Map();
      for (const b of (memo.world && memo.world.all_bookings_admin_view) || []) {
        if ((b.status || 'ACTIVE') === 'ACTIVE') count.set(b.date, (count.get(b.date) || 0) + 1);
      }
      for (const b of myBookings(memo.world)) if (b.status === 'ACTIVE') mine.set(b.date, (mine.get(b.date) || 0) + 1);
      const go = (next, which) => {
        memo.month = next;
        renderCalendar();
        const navs = [...calEl.querySelectorAll('.k-cal-nav')];
        const keep = navs[which === 'prev' ? 0 : 1];
        const target = keep && !keep.disabled ? keep : navs.find((b) => !b.disabled) || calEl.querySelector('[data-date]');
        if (target) target.focus({ preventScroll: true });
      };
      const head = h('div', { class: 'k-cal-h' },
        h('button', { type: 'button', class: 'k-cal-nav', 'aria-label': B('cal_prev'), disabled: mi <= 0 ? true : null, onClick: () => go(months[mi - 1], 'prev') }, icon('chev-left')),
        h('strong', { class: 'k-cal-m', 'aria-live': 'polite' }, `${y}.${String(m).padStart(2, '0')}`),
        h('button', { type: 'button', class: 'k-cal-nav', 'aria-label': B('cal_next'), disabled: mi >= months.length - 1 ? true : null, onClick: () => go(months[mi + 1], 'next') }, icon('chev')));
      const wdClass = (wd) => (wd === 0 ? 'sun' : wd === 6 ? 'sat' : null);
      const thead = h('thead', null, h('tr', null, [0, 1, 2, 3, 4, 5, 6].map((wd) => h('th', { scope: 'col', class: wdClass(wd) }, weekdayShort(wd)))));
      const first = weekdayOf(`${month}-01`);
      const days = new Date(Date.UTC(y, m, 0)).getUTCDate();
      const rows = [];
      let cells = [];
      for (let i = 0; i < first; i += 1) cells.push(h('td', { class: 'empty' }));
      for (let d = 1; d <= days; d += 1) {
        const ymd = `${month}-${String(d).padStart(2, '0')}`;
        const wd = (first + d - 1) % 7;
        const n = count.get(ymd) || 0;
        const mn = mine.get(ymd) || 0;
        const isToday = ymd === win.today;
        const cls = ['k-cal-d', wdClass(wd), isToday ? 'today' : '', ymd === sel ? 'on' : '', mn ? 'mine' : ''];
        const inner = [h('span', { class: 'n' }, String(d)), isToday ? h('em', null, B('today')) : null,
          n ? h('span', { class: 'cnt', 'aria-hidden': 'true' }, String(n)) : null];
        cells.push(h('td', { class: wdClass(wd) }, win.dates.includes(ymd)
          ? h('button', {
            type: 'button', class: cls, 'data-date': ymd, 'aria-pressed': String(ymd === sel), 'aria-current': isToday ? 'date' : null,
            'aria-label': mn ? B('cal_day_mine', { date: longDate(ymd), n, m: mn }) : B('cal_day', { date: longDate(ymd), n }), onClick: () => pickDate(ymd),
          }, inner)
          : h('span', { class: [...cls, 'out'], 'aria-current': isToday ? 'date' : null }, h('span', { class: 'n' }, String(d)), h('span', { class: 'sr' }, B('cal_out_sr')))));
        if (cells.length === 7) {
          rows.push(h('tr', null, cells));
          cells = [];
        }
      }
      if (cells.length) {
        while (cells.length < 7) cells.push(h('td', { class: 'empty' }));
        rows.push(h('tr', null, cells));
      }
      calEl.append(head, h('table', { class: 'k-cal-t' }, thead, h('tbody', null, rows)),
        h('p', { class: 'k-cal-note' }, B('cal_hint', { days: LIM.horizon_days })));
    }

    function renderDay() {
      dayEl.replaceChildren();
      const f = memo.form;
      if (!win || !f) return;
      const d = f.date;
      const isToday = d === win.today;
      const all = bookingsOn(memo.world, d);
      const mine = myBookings(memo.world).filter((b) => b.status === 'ACTIVE' && b.date === d);
      const used = minutesOn(memo.world, d);
      const left = minutesLeft(memo.world, d);
      const from = firstOpenTime(d);
      const item = (k, ...v) => [h('dt', null, k), h('dd', null, v)];
      dayEl.append(
        h('div', { class: `k-day-c${isToday ? ' today' : ''}`, 'aria-hidden': 'true' }, h('b', null, getLang() === 'ru' ? `${d.slice(8)}.${d.slice(5, 7)}` : `${d.slice(5, 7)}/${d.slice(8)}`)),
        h('p', { class: 'k-day-cap' }, longDate(d), ' · ', isToday ? B('day_status_today') : B('day_status')),
        h('dl', { class: 'k-day-l' },
          item(B('day_all'), B('count_n', { n: all.length })),
          item(B('day_mine'), mine.length ? B('day_mine_v', { n: mine.length, dur: durationText(used) }) : B('day_mine_none')),
          item(B('day_left'), left > 0 ? h('b', { class: 'k-strong', id: 'book-day-left' }, B('day_left_v', { left: durationText(left), max: maxText }))
            : h('b', { class: 'k-red', id: 'book-day-left' }, B('day_full', { max: maxText }))),
          item(B('day_hours'), from ? B('day_hours_v', { from, to: LIM.close_time }) : h('span', { class: 'k-muted' }, B('day_hours_none')))));
    }

    /* ── the form: always inside what the page allows ─────────────────────────────────────────────────── */
    /**
     * Keep the form inside the limits: a bookable date, a resource this user may book, a free start, an end through
     * free cells within the day's R-02 cap (the duration asked for is kept when it still fits). → {row, cap, ends}.
     */
    function normalize() {
      const f = memo.form;
      if (!f || !win || !memo.world) return { row: null, cap: 0, ends: [] };
      if (!win.dates.includes(f.date)) f.date = win.today;
      const g = dayGrid(memo.world, f.date, user, win);
      const row = g.rows.find((r) => r.resource.resource_id === f.resource_id) || null;
      const cap = capCells(memo.world, f.date);
      const ok = !!row && bookableBy(row.resource, me).ok && cap >= 1;
      const valid = (i) => ok && !!row.cells[i] && row.cells[i].state === 'free';
      let si = g.starts.indexOf(f.start);
      if (!valid(si)) {
        let j = -1;
        for (let i = Math.max(0, si); i < g.starts.length && j < 0; i += 1) if (valid(i)) j = i;
        for (let i = 0; i < g.starts.length && j < 0; i += 1) if (valid(i)) j = i;
        si = j;
      }
      if (row && Number(f.attendees) > row.resource.capacity) f.attendees = row.resource.capacity;
      if (si < 0) {
        f.start = '';
        f.end = '';
        return { row, cap, ends: [] };
      }
      f.start = g.starts[si];
      const ends = endPoints(row, si, cap);
      if (!ends.includes(f.end)) {
        const want = toMin(f.start) + (f.dur || 2 * LIM.grid_minutes);
        const fit = ends.filter((e) => toMin(e) <= want);
        f.end = fit.length ? fit[fit.length - 1] : ends[0];
      }
      return { row, cap, ends };
    }

    function fillResourceOptions() {
      const rooms = resources().filter((r) => r.kind === 'room');
      const eq = resources().filter((r) => r.kind !== 'room');
      const opt = (r) => {
        const ok = bookableBy(r, me).ok;
        const label = ok ? [r.name, r.kind === 'room' ? B('cap_n', { n: r.capacity }) : B('equipment')].join(' · ') : B('f_res_no', { name: r.name, why: whyNoText(r) });
        return h('option', { value: r.resource_id, disabled: ok ? null : true }, label);
      };
      resSel.replaceChildren(
        ...(rooms.length ? [h('optgroup', { label: B('og_room') }, rooms.map(opt))] : []),
        ...(eq.length ? [h('optgroup', { label: B('og_equipment') }, eq.map(opt))] : []));
    }

    function composed() {
      const f = memo.form;
      if (!f || !f.start || !f.end) return '';
      return composeRequest({ date: f.date, start: f.start, end: f.end, resourceName: resName(f.resource_id), attendees: f.attendees, purpose: f.purpose });
    }

    /** Push the form state into the inputs, the notes and the warnings (no re-creation of the text inputs). */
    function syncForm() {
      const f = memo.form;
      if (!f) return;
      const n = normalize();
      if (resSel.value !== f.resource_id) resSel.value = f.resource_id;
      dateOut.textContent = f.date ? longDate(f.date) : '';
      const row = n.row;
      startSel.replaceChildren(...cellStarts().map((s, i) => h('option', { value: s, disabled: row && n.cap >= 1 && bookableBy(row.resource, me).ok && row.cells[i].state === 'free' ? null : true }, s)));
      endSel.replaceChildren(...n.ends.map((e) => h('option', { value: e }, e)));
      startSel.value = f.start;
      endSel.value = f.end;
      startSel.disabled = !n.ends.length;
      endSel.disabled = !n.ends.length;
      durEl.textContent = f.start && f.end ? durationText(toMin(f.end) - toMin(f.start)) : '';
      const left = minutesLeft(memo.world, f.date);
      setText(capNote, left <= 0 ? B('f_cap_none') : left < LIM.daily_minutes ? B('f_cap_left', { left: durationText(left) }) : B('f_cap_max', { max: maxText }));
      capNote.classList.toggle('tight', left < LIM.daily_minutes);
      setText(timeMsg, f.start ? '' : n.cap < 1 ? B('f_full', { max: maxText }) : B('f_no_time'));
      const res = row ? row.resource : resourceOf(memo.world, f.resource_id);
      resInfo.replaceChildren();
      if (res) {
        const trained = (me.trained || []).includes(res.resource_id);
        ui.append(resInfo,
          res.kind === 'room' ? null : h('span', { class: 'k-badge' }, B('equipment')),
          res.requires_training ? h('span', { class: `k-badge ${trained ? 'ok' : 'no'}` }, icon(trained ? 'check' : 'x'), B(trained ? 'trained_ok' : 'trained_no')) : null,
          res.team ? h('span', { class: `k-badge ${me.team === res.team ? 'ok' : 'no'}` }, B('badge_team', { team: res.team })) : null);
      }
      attIn.max = String(res ? res.capacity : LIM.attendees_max);
      // the head count is left alone while it is being typed in (empty or half-typed is fine there)
      if (document.activeElement !== attIn && String(attIn.value) !== String(f.attendees)) attIn.value = String(f.attendees);
      capEl.textContent = res ? B('cap_n', { n: res.capacity }) : '';
      if (purIn.value !== f.purpose) purIn.value = f.purpose;
      setText(purWarn, purposeIssue(f.purpose) === 'question' ? B('f_purpose_q') : '');
      checks = f.start && f.end ? formChecks(f, { world: memo.world, meta, user, win }) : [];
      const sig = JSON.stringify(checks);
      if (sig !== warnSig) {
        warnSig = sig;
        renderWarnings();
      }
      const text = composed();
      sentenceEl.replaceChildren();
      if (text) ui.append(sentenceEl, h('span', { class: 'k' }, B('f_sentence')), h('q', { lang: 'ko' }, text));
      syncSend();
    }
    /** A live region's text, written only when it changes (a screen reader would repeat it on every key). */
    function setText(node, text) {
      if (node.textContent !== text) node.textContent = text;
    }

    function ruleTag(id) {
      return h('span', { class: 'k-ruletag' }, `${B('w_rule')} `, h('code', null, id), ` ${ruleTitle(id)}`);
    }
    function renderWarnings() {
      warnEl.replaceChildren();
      for (const c of checks) {
        const key = c.key === 'overlap' && c.vars && c.vars.mine ? 'overlap_mine' : c.key;
        const vars = { ...(c.vars || {}), open: LIM.open_time, close: LIM.close_time, grid: LIM.grid_minutes, min: LIM.min_minutes, user: meShort };
        if (c.key === 'daily') Object.assign(vars, { total: durationText(c.vars.total), max: maxText });
        warnEl.append(h('p', { class: 'k-warn' }, icon('alert'), h('span', null, B(`w_${key}`, vars), ' ', ruleTag(c.rule))));
      }
    }

    function onFormChange({ regrid = true } = {}) {
      syncForm();
      renderCalendar();
      renderDay();
      if (regrid) renderGrid();
    }

    resSel.addEventListener('change', () => {
      memo.form.resource_id = resSel.value;
      onFormChange();
    });
    startSel.addEventListener('change', () => {
      memo.form.start = startSel.value;
      memo.form.end = ''; // the duration asked for is kept (normalize)
      onFormChange();
    });
    endSel.addEventListener('change', () => {
      const f = memo.form;
      f.end = endSel.value;
      f.dur = toMin(f.end) - toMin(f.start);
      onFormChange();
    });
    // the head count: a whole number ≥ 1 is taken as typed (never above the room's capacity, R-08); empty or
    // half-typed input is left alone until the field is left, then the last valid number comes back
    attIn.addEventListener('input', () => {
      const raw = attIn.value.trim();
      const n = Number(raw);
      const res = resourceOf(memo.world, memo.form.resource_id);
      if (raw !== '' && Number.isInteger(n) && n >= 1) memo.form.attendees = Math.min(n, res ? res.capacity : LIM.attendees_max);
      onFormChange({ regrid: false });
    });
    const settleAtt = () => {
      if (!memo.form) return;
      if (String(attIn.value) !== String(memo.form.attendees)) attIn.value = String(memo.form.attendees);
      onFormChange({ regrid: false });
    };
    attIn.addEventListener('change', settleAtt);
    attIn.addEventListener('blur', settleAtt);
    purIn.addEventListener('input', () => {
      memo.form.purpose = purIn.value;
      onFormChange({ regrid: false });
    });
    submitBtn.addEventListener('click', () => submitForm());
    qArea.value = memo.free;
    qArea.addEventListener('input', () => {
      memo.free = qArea.value;
      syncSend();
    });
    qArea.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        send(qArea.value);
      }
    });
    qSend.addEventListener('click', () => send(qArea.value));

    /**
     * The example presets as this user may send them: "타인 예약 취소" must name ANOTHER student's booking — the preset's
     * BK-0003 is 학생 B's own, so for B (live) it is built from the world (book/model.js crossCancelExample); offline
     * the preset's recording replays (labelled with whom it was recorded as). No other student's booking → not offered;
     * live, it waits for the world (until then it could name the viewer's own booking).
     */
    function examples() {
      const all = (presets.groups || []).flatMap((g) => g.presets || []);
      return EXAMPLE_PRESETS.map((id) => all.find((p) => p.id === id)).filter(Boolean).map((p) => {
        if (p.id !== 'cross-cancel' || offline) return { p, request: p.request, tip: tr(p, 'note') || null };
        if (!memo.world) return null;
        const ex = crossCancelExample(memo.world, user, p.request, win);
        if (!ex) return null;
        return { p, request: ex.request, tip: ex.replaced ? B('ex_cross_tip', { id: ex.booking_id, who: nameOf(ex.owner) }) : tr(p, 'note') || null };
      }).filter(Boolean);
    }
    function renderExamples() {
      examplesEl.replaceChildren();
      const picks = examples();
      qArea.placeholder = picks.length ? B('c_ph', { example: picks[0].request }) : '';
      if (!picks.length) return;
      examplesEl.append(h('span', { class: 'k-lbl' }, B('q_examples')),
        h('ul', null, picks.map(({ p, request, tip }) => h('li', null, h('button', {
          type: 'button', class: 'k-ex', 'data-preset': p.id, 'data-tip': tip, 'aria-label': `${tr(p, 'label')}: ${request}`,
          onClick: () => { memo.free = request; qArea.value = request; syncSend(); qArea.focus(); },
        }, h('span', { class: 'k-ex-l' }, tr(p, 'label')), h('span', { class: 'k-ex-q', lang: 'ko' }, request))))));
    }

    function syncSend() {
      const f = memo.form;
      const ready = !!(f && f.start && f.end && memo.world) && !checks.length;
      submitBtn.replaceChildren(busy === 'run' ? h('span', { class: 'spinner', 'aria-hidden': 'true' }) : icon('check'), h('span', null, busy === 'run' ? B('f_sending') : B('f_submit')));
      if (busy || !ready) submitBtn.setAttribute('aria-disabled', 'true');
      else submitBtn.removeAttribute('aria-disabled');
      if (!ready && !busy) submitBtn.setAttribute('data-tip', B('f_blocked'));
      else submitBtn.removeAttribute('data-tip');
      const text = String(memo.free || '').trim();
      qSend.replaceChildren(busy === 'run' ? h('span', { class: 'spinner', 'aria-hidden': 'true' }) : icon('sparkle'), h('span', null, busy === 'run' ? B('q_sending') : B('ai_send')));
      // the main button never looks switched off for an empty box: pressed then, it says what to do and puts the cursor there
      if (busy) qSend.setAttribute('aria-disabled', 'true');
      else qSend.removeAttribute('aria-disabled');
      if (!text) qSend.setAttribute('data-tip', B('q_empty'));
      else qSend.removeAttribute('data-tip');
      // the agent reads Korean and English; only a Russian-only sentence gets the note (book/model.js langNote)
      setText(qLangWarn, langNote(text) ? B('q_ko_only') : '');
    }

    function submitForm() {
      const f = memo.form;
      if (busy) return;
      if (!f || !f.start || !f.end || checks.length) {
        ui.toast({ kind: 'info', title: B('f_blocked'), timeout: 2200 });
        return;
      }
      send(composed(), { from: 'form' });
    }

    /* ── run: send, replay, approve, answer ──────────────────────────────────────────────────────────── */
    async function send(textArg, { cancel = false, from = 'free' } = {}) {
      const request = String(textArg ?? '').trim();
      if (busy) return;
      if (!request) {
        ui.toast({ kind: 'info', title: B('q_empty'), timeout: 2200 });
        qArea.focus();
        return;
      }
      const body = { system: 'agent', planner: 'rule', request, approval_mode: 'interactive' };
      clearTimeout(timer);
      focusIntent = false;
      memo.notice = null;
      memo.error = null;
      memo.sentFrom = cancel ? 'cancel' : from;
      if (api.isOffline()) {
        const m = api.offlineMatch(body);
        if (!m || m.match !== 'exact') {
          memo.run = null;
          memo.shown = 0;
          memo.notice = { kind: 'offline', request, cancel };
          renderSteps(null);
          renderProgress();
          scrollToProgress();
          if (sendFocus()) pTitle.focus({ preventScroll: true });
          return;
        }
      }
      start(body);
    }

    function start(body) {
      if (busy) return;
      clearTimeout(timer);
      const waiting = waitingApprovalOf(memo.run);
      memo.run = null;
      memo.shown = 0;
      memo.error = null;
      memo.notice = null;
      memo.landed = null;
      memo.lastBody = body;
      renderSteps(null);
      // a card still waiting for my decision is answered "no" before the new request goes out: the server closes it now
      // (nothing was written) instead of keeping it, and its MCP process, until its time limit — one request at a time
      const before = waiting
        ? api.approve(waiting.run_id, waiting.approval_id, 'reject').then(() => {
          if (ctx.isCurrent() && memo.user === user) ui.toast({ kind: 'info', title: B('prev_rejected'), timeout: 4000 });
        }, () => null)
        : Promise.resolve();
      begin('run', before.then(() => api.startRun(body)), 0);
      scrollToProgress();
    }
    /** {run_id, approval_id} of a live run on this page still waiting for my decision (else null). */
    function waitingApprovalOf(run) {
      if (!run || run._offline || api.isOffline() || run.resumable === false || !run.approval) return null;
      return run.status === 'WAITING_HUMAN' && run.outcome === 'AWAITING_APPROVAL' ? { run_id: run.run_id, approval_id: run.approval.approval_id } : null;
    }
    /** The sentence a run was started with (its run_started event). */
    function requestOf(run) {
      const ev = run && (run.events || []).find((e) => e.event === 'run_started');
      return (ev && ev.data && ev.data.request) || '';
    }
    /**
     * A run answer landed: remember when (the approval's time limit counts from it) and keep {user, run_id} for this
     * tab, so a reload finds the run again (T3).
     */
    function noteLanding(rv, at = Date.now()) {
      if (!rv || rv._offline || api.isOffline()) return;
      memo.landed = { run_id: rv.run_id, at };
      tabRun.write({ user, run_id: rv.run_id, landed_at: at, waiting: rv.status === 'WAITING_HUMAN' && rv.resumable !== false,
        request: requestOf(rv) || (memo.lastBody && memo.lastBody.request) || '' });
    }
    /** 404 for this page's own live run: the server no longer knows it (restarted without its record). */
    const lostRun = (err) => !!err && (err.status === 404 || err.code === 'NOT_FOUND') && !!memo.run && !memo.run._offline && !api.isOffline();
    /** Show this page's run as closed by a restart: nothing changed, it can be checked again and continued. */
    function markLost() {
      if (!memo.run) return;
      memo.run = { ...memo.run, resumable: false, closed_reason: memo.run.closed_reason || 'restart', restartable: true, _lost: true };
      memo.shown = (memo.run.events || []).length;
      focusIntent = true;
      renderSteps(analyzeRun(memo.run, memo.shown));
      renderProgress();
    }

    /**
     * One request on its way. Its answer is used only by the session that sent it (a switch to another student drops
     * it); a re-mount of the same student (language, navigation) picks it up from memo.inflight.
     */
    function begin(kind, p, from) {
      const entry = { kind, p, owner: user, from };
      memo.inflight = entry;
      follow(entry);
    }
    function follow(entry) {
      busy = entry.kind;
      syncSend();
      renderProgress();
      entry.p.then((rv) => {
        if (memo.inflight === entry) memo.inflight = null;
        if (memo.user !== entry.owner) return; // another student's session now: never show this run there
        noteLanding(rv);
        if (!ctx.isCurrent()) {
          memo.run = rv; // kept for the next mount, shown as it stands
          memo.shown = (rv.events || []).length;
          if (entry.kind === 'resume') memo.notice = null;
          return;
        }
        busy = null;
        syncSend();
        landed(entry, rv);
      }, (err) => {
        if (memo.inflight === entry) memo.inflight = null;
        if (memo.user !== entry.owner || !ctx.isCurrent()) return;
        busy = null;
        syncSend();
        if (entry.kind === 'run') {
          focusIntent = false;
          memo.error = { title: B('e_run'), err };
          renderProgress();
          if (sendFocus()) pTitle.focus({ preventScroll: true });
          return;
        }
        if (entry.kind === 'resume') {
          resumeFailed(err);
          return;
        }
        // 404 for the page's own run (a server restarted without its record): closed — nothing changed (ENG-02)
        if (lostRun(err)) {
          markLost();
          return;
        }
        renderProgress(memo.run ? analyzeRun(memo.run, memo.shown) : null);
        ui.toast({ kind: 'fail', title: B(entry.kind === 'answer' ? 'e_answer' : 'e_ap'), body: errText(err), timeout: 8000 });
        refreshRun();
      });
    }
    /**
     * "다시 확인하고 이어 하기": POST /api/runs/{id}/resume — the server starts a NEW run from the stored request,
     * checked again now; its approval card comes back and must be approved again (nothing of the old approval is used).
     */
    function resume() {
      if (busy) return;
      const from = memo.run ? memo.run.run_id : memo.notice && memo.notice.kind === 'lost' ? memo.notice.run_id : null;
      if (!from) return;
      focusIntent = true;
      begin('resume', api.resumeRun(from), 0);
    }
    /** A resume the server refused: without a stored record (404 — an older server) the same sentence goes again. */
    function resumeFailed(err) {
      const request = requestOf(memo.run) || (memo.notice && memo.notice.request) || (memo.lastBody && memo.lastBody.request) || '';
      if (err && (err.status === 404 || err.code === 'NOT_FOUND') && request) {
        ui.toast({ kind: 'info', title: B('rs_resend'), timeout: 6000 });
        start({ system: 'agent', planner: 'rule', request, approval_mode: 'interactive' });
        return;
      }
      renderProgress();
      ui.toast({ kind: 'fail', title: B('rs_failed'), body: errText(err), timeout: 8000 });
      refreshRun();
    }
    /** After a refused decision: read the run again (a late approval closes it on the server), keep what is shown. */
    async function refreshRun() {
      const run = memo.run;
      if (!run || run._offline || api.isOffline() || typeof api.getRun !== 'function') return;
      try {
        const rv = await api.getRun(run.run_id);
        if (!ctx.isCurrent() || memo.user !== user || !memo.run || memo.run.run_id !== rv.run_id) return;
        memo.run = rv;
        memo.shown = Math.min(memo.shown, (rv.events || []).length);
        renderProgress();
        loadWorld();
      } catch (err) {
        // the toast already said why; a run the server no longer knows is closed here (nothing changed)
        if (ctx.isCurrent() && memo.run && memo.run.run_id === run.run_id && lostRun(err)) markLost();
      }
    }
    function landed(entry, rv) {
      if (entry.kind === 'run') {
        setRun(rv, 0);
        return;
      }
      if (entry.kind === 'resume') {
        memo.notice = null;
        ui.toast({ kind: 'info', title: B('rs_done', { id: rv.run_id }), timeout: 5000 });
        setRun(rv, 0);
        return;
      }
      const same = memo.run && rv.run_id === memo.run.run_id;
      if (!same && rv._offline) ui.toast({ kind: 'info', title: B('o_sibling', { id: rv.run_id }), timeout: 6000 });
      setRun(rv, same ? entry.from : 0);
    }

    function setRun(rv, from) {
      memo.run = rv;
      memo.shown = Math.max(0, Math.min(from, (rv.events || []).length));
      playStep();
    }

    function playStep() {
      clearTimeout(timer);
      const run = memo.run;
      if (!run) return;
      const total = (run.events || []).length;
      if (reduce || memo.shown >= total) {
        memo.shown = total;
        paint(analyzeRun(run, total));
        settled();
        return;
      }
      const before = analyzeRun(run, memo.shown);
      memo.shown += 1;
      const after = analyzeRun(run, memo.shown);
      paint(after, after.story.length > before.story.length);
      if (memo.shown >= total) {
        settled();
        return;
      }
      timer = setTimeout(playStep, stepsChanged(before, after) ? STEP_MS : EVENT_MS);
    }

    function skipToEnd() {
      if (!memo.run) return;
      clearTimeout(timer);
      focusIntent = true;
      memo.shown = (memo.run.events || []).length;
      paint(analyzeRun(memo.run, memo.shown));
      settled();
    }

    function paint(a, fresh = false) {
      renderSteps(a);
      renderProgress(a, fresh);
    }

    function settled() {
      const a = memo.run ? analyzeRun(memo.run, memo.shown) : null;
      if (!a) return;
      if (a.waiting) {
        requestAnimationFrame(() => {
          const card = pBody.querySelector('.book-ap, .book-ask');
          if (!card) return;
          scroll(card);
          const input = card.querySelector('input:not([disabled]):not([readonly])');
          (input || card).focus({ preventScroll: true });
        });
      }
      // a run that ends without a decision (a refusal, an answer): focus its result, where the page has scrolled to —
      // unless the user has moved on meanwhile (typing a new sentence, say)
      if (a.terminal && sendFocus()) {
        requestAnimationFrame(() => {
          const res = pBody.querySelector('.book-result');
          if (res) res.focus({ preventScroll: true });
        });
      }
      if (a.terminal && !api.isOffline()) loadWorld();
    }
    /** Focus is still where a send left it (the AI button, 예약 신청, a 취소 that is gone, or nowhere). */
    function sendFocus() {
      const at = document.activeElement;
      return !at || at === document.body || at === qSend || at === submitBtn || !page.contains(at);
    }

    function decide(decision) {
      const run = memo.run;
      const a = run ? analyzeRun(run, memo.shown) : null;
      if (busy || !a || !a.approval || a.waiting !== 'approval' || a.upto < a.total) return;
      const { deadline } = approvalEnds(run);
      if (deadline !== null && Date.now() >= deadline) return; // the time limit is over: the card says so
      focusIntent = true;
      begin(decision, api.approve(run.run_id, a.approval.approval_id, decision), memo.shown);
    }

    function answer(text) {
      const run = memo.run;
      const value = String(text || '').trim();
      if (busy || !run || !value) return;
      focusIntent = true;
      begin('answer', api.answer(run.run_id, value), memo.shown);
    }

    const errText = (err) => {
      const code = err && err.code ? String(err.code) : '';
      return code ? `${codeWhy(code)} (${code})` : '';
    };

    /* ── the five steps (inside the run's section) ────────────────────────────────────────────────────── */
    function noteText(note) {
      if (!note) return '';
      const v = note.vars || {};
      if (note.key === 'n_why') return codeWhy(v.code) || String(v.code || '');
      if (note.key === 'n_refs') {
        const refs = v.refs || [];
        return refs.length === 1 ? `${refs[0]} ${ruleTitle(refs[0])}`.trim() : B('n_rules', { n: refs.length });
      }
      return B(note.key, v);
    }

    const stepLabel = (s, state) => (state === 'now' && s === 'human' ? B('st_wait') : state === 'blocked' && s === 'human' ? B('st_rejected') : B(`st_${state}`));

    function renderSteps(a) {
      stepsEl.replaceChildren(...STEPS.map((s, i) => {
        const state = a ? a.steps[s] : 'todo';
        const isCur = !!a && a.current === s;
        const note = a ? noteText(a.notes[s]) : '';
        const label = stepLabel(s, state);
        const ic = STATE_ICON[state];
        return h('li', {
          class: ['book-step', state, isCur ? 'cur' : ''], 'aria-current': isCur ? 'step' : null, 'data-step': s,
          'data-tip': s === 'model' ? B('s_model_tip') : null,
        },
        h('span', { class: 'k-step-dot', 'aria-hidden': 'true' }, ic ? icon(ic) : String(i + 1)),
        h('span', { class: 'k-step-tx' },
          h('b', { class: 'book-step-a' }, B(`s_${s}_a`)),
          h('span', { class: 'book-step-t' }, B(`s_${s}_t`)),
          h('span', { class: `k-step-st ${state}` }, label),
          note ? h('span', { class: 'k-step-n' }, note) : null));
      }));
      // announce each step that changed state (polite, one line)
      if (a && lastSteps) {
        const changed = STEPS.filter((s) => a.steps[s] !== lastSteps[s] && a.steps[s] !== 'todo' && a.steps[s] !== 'skip');
        if (changed.length) {
          const s = changed[changed.length - 1];
          live.textContent = B('announce_step', { n: STEPS.indexOf(s) + 1, who: B(`s_${s}_t`), state: stepLabel(s, a.steps[s]) });
        }
      }
      lastSteps = a ? { ...a.steps } : null;
    }

    /* ── progress ───────────────────────────────────────────────────────────────────────────────────── */
    /**
     * The server closed this run while it waited (late, expired, superseded, world reset, a restart — or it no longer
     * knows it): it ends here. A restart closes it even when its stored trace was given a final status.
     */
    const closedRun = (run, a) => !!a && !!closedWhy(run) && (!a.terminal || closedWhy(run) === 'restart');
    function plainStatus(a) {
      if (!a) return null;
      if (closedRun(memo.run, a)) return ['blocked', B('ps_closed')];
      if (a.waiting === 'approval') return ['warn', B('ps_wait_approval')];
      if (a.waiting === 'answer') return ['warn', B('ps_wait_answer')];
      // the record is written once ⑤ DB is done — say so then, not only when the run's last event arrives
      if (a.steps.db === 'done' && a.status !== 'FAILED') return ['pass', B(a.dbAction === 'cancel' ? 'ps_cancelled' : 'ps_booked')];
      if (!a.terminal) return a.status === 'WAITING_HUMAN' ? ['warn', B('ps_unknown')] : ['info', B('ps_running')];
      if (a.status === 'COMPLETED') {
        if (a.outcome === 'BOOKED') return ['pass', B('ps_booked')];
        if (a.outcome === 'CANCELLED') return ['pass', B('ps_cancelled')];
        return ['pass', B('ps_answered')];
      }
      if (a.status === 'FAILED') return ['fail', B('ps_failed')];
      if (a.outcome === 'REFUSED') return ['blocked', B('ps_refused')];
      return ['blocked', B('ps_stopped')];
    }

    function renderProgress(aArg = undefined, fresh = false) {
      const a = aArg === undefined ? (memo.run ? analyzeRun(memo.run, memo.shown) : null) : aArg;
      const hadFocus = pBody.contains(document.activeElement);
      pStatus.replaceChildren();
      pRight.replaceChildren();
      pBody.replaceChildren();
      drawProgress(a, fresh);
      // keep the keyboard user's place: after an action in this section, focus lands on what it led to (the result,
      // or the next approval / question); meanwhile on the card being decided, else on the title — never on <body>
      const q = (sel) => pBody.querySelector(sel);
      const final = busy ? null : q('.book-result') || q('.book-ap') || q('.book-ask input:not([disabled]):not([readonly])') || q('.book-ask');
      if (focusIntent && final) {
        final.focus({ preventScroll: true });
        focusIntent = false;
      } else if ((focusIntent || hadFocus) && !pBody.contains(document.activeElement)) {
        (q('.book-ap, .book-ask') || q('.book-result') || pTitle).focus({ preventScroll: true });
      }
      if (q('.k-ap-ttl[data-deadline]')) armCountdown();
    }

    /* ── the approval's time limit: a countdown from the approval's real expiry; 승인 stops when it is over ── */
    function armCountdown() {
      if (!secTimer) secTimer = setInterval(tickCountdown, 1000);
    }
    function tickCountdown() {
      const el = pBody.querySelector('.k-ap-ttl[data-deadline]');
      if (!el || !ctx.isCurrent()) {
        clearInterval(secTimer);
        secTimer = 0;
        return;
      }
      const deadline = Number(el.dataset.deadline);
      const now = Date.now();
      const left = el.querySelector('.k-ap-left');
      if (left) setText(left, B('ap_ttl_left', { left: clockLeft(deadline, now) }));
      el.classList.toggle('soon', deadline - now <= 60000);
      if (now < deadline || busy) return;
      clearInterval(secTimer);
      secTimer = 0;
      // over: the card says so and offers nothing more; the server closes the run in its sweep — read it back then
      const hadFocus = pBody.contains(document.activeElement);
      renderProgress();
      if (hadFocus && !pBody.contains(document.activeElement)) {
        const card = pBody.querySelector('.book-ap, .book-result');
        if (card) card.focus({ preventScroll: true });
      }
      checkExpired(memo.run && memo.run.run_id, 0);
    }
    function checkExpired(runId, n) {
      clearTimeout(expiryTimer);
      if (!runId) return;
      expiryTimer = setTimeout(async () => {
        if (!ctx.isCurrent() || !memo.run || memo.run.run_id !== runId) return;
        if (!busy) await refreshRun();
        const r = memo.run;
        if (r && r.run_id === runId && r.resumable !== false && n < 3) checkExpired(runId, n + 1);
      }, EXPIRY_RECHECK_MS);
    }
    /** The waiting approval's deadline (epoch ms) when this page knows when the run's last answer landed. */
    function approvalEnds(run) {
      const ttl = run && !run._offline && meta.approval_ttl_minutes !== null && Number.isFinite(Number(meta.approval_ttl_minutes)) ? Number(meta.approval_ttl_minutes) : null;
      if (ttl === null || !memo.landed || memo.landed.run_id !== run.run_id) return { ttl, deadline: null };
      return { ttl, deadline: approvalDeadline(memo.landed.at, ttl) };
    }
    const resumeButton = () => h('button', {
      type: 'button', class: 'k-btn k-btn-primary book-resume', 'data-tip': B('rs_resume_tip'), disabled: busy ? true : null, onClick: () => resume(),
    }, busy === 'resume' ? h('span', { class: 'spinner', 'aria-hidden': 'true' }) : icon('refresh'), busy === 'resume' ? B('rs_busy') : B('rs_resume'));

    function drawProgress(a, fresh) {
      const run = memo.run;
      const idleOffline = offline && !run && busy !== 'run' && !memo.error && !memo.notice;
      progSec.hidden = !(run || busy === 'run' || memo.error || memo.notice);
      replaySec.hidden = !idleOffline;
      replayBody.replaceChildren();
      if (idleOffline) replayBody.append(h('p', { class: 'k-note' }, icon('db'), ' ', B('o_body')), replayList({ heading: false }));
      stepsEl.hidden = !(busy === 'run' || (run && a && !(a.terminal && memo.shown >= (run.events || []).length) && !closedRun(run, a)));
      if (busy === 'run' && !run) {
        pStatus.append(h('span', { class: 'k-chip info' }, B('ps_running')));
        pBody.append(h('div', { class: 'k-running' }, h('span', { class: 'thinking', 'aria-hidden': 'true' }, h('i'), h('i'), h('i')),
          h('div', null, h('b', null, B('p_running')), h('p', null, B('p_running_sub')))));
        return;
      }
      if (memo.error && !run) {
        pBody.append(ui.errorState({ error: memo.error.err, code: memo.error.err && memo.error.err.code, message: `${memo.error.title} — ${codeWhy(memo.error.err && memo.error.err.code)}`, onRetry: () => (memo.lastBody ? start(memo.lastBody) : submitForm()) }));
        return;
      }
      if (memo.notice && memo.notice.kind === 'offline' && !run) {
        pBody.append(offlineBlock(memo.notice));
        return;
      }
      if (memo.notice && memo.notice.kind === 'lost' && !run) {
        // after a reload: the run this tab had waiting is unknown to the server now — it was closed, nothing changed
        pStatus.append(h('span', { class: 'k-chip blocked' }, B('ps_closed')));
        pBody.append(h('div', { class: 'book-result k-result blocked', role: 'status', tabindex: '-1' },
          h('div', { class: 'k-result-h' }, icon('shield'), h('b', { 'data-tip': `closed · ${memo.notice.run_id}` }, B('r_closed'))),
          h('p', { class: 'k-result-sub' }, B('ap_closed_restart')),
          memo.notice.request ? h('q', { class: 'k-quote', lang: 'ko' }, memo.notice.request) : null,
          h('div', { class: 'k-btnrow' }, resumeButton())));
        return;
      }
      if (!run || !a) return;
      const st = plainStatus(a);
      if (st) pStatus.append(h('span', { class: `k-chip ${st[0]}` }, st[1]));
      if (run.resumed_from) pStatus.append(h('span', { class: 'k-chip', 'data-tip': B('rs_resume_tip') }, B('rs_from', { id: run.resumed_from })));
      if (run._offline) {
        pStatus.append(h('span', { class: 'k-chip', tabindex: '0', 'data-tip': B('o_tag_tip') }, B('o_tag', { id: run._offline.recording || run.run_id })));
        const rec = api.recordings().find((r) => r.run_id === run._offline.recording);
        if (rec && rec.session_user && rec.session_user !== user) pStatus.append(h('span', { class: 'k-chip' }, B('o_recorded_as', { user: nameOf(rec.session_user) })));
      }
      const total = (run.events || []).length;
      const playing = memo.shown < total;
      if (playing && !reduce) pRight.append(h('button', { type: 'button', class: 'k-btn k-btn-line sm', onClick: () => skipToEnd() }, icon('next'), B('p_skip')));
      pRight.append(h('a', { class: 'k-link', href: `#/live?run=${encodeURIComponent(run.run_id)}`, 'data-tip': B('expert_tip') }, B('expert')));
      // the decision this run waits for, then the result — the record of every step (what was sent first) one click away
      const closed = closedRun(run, a);
      if (closed) {
        // closed by the server: a restart (or a run it no longer knows) can be checked again and continued
        pBody.append(h('div', { class: 'book-result k-result blocked', role: 'status', tabindex: '-1' },
          h('div', { class: 'k-result-h' }, icon('shield'), h('b', { 'data-tip': `closed · ${run.closed_reason}` }, B('r_closed'))),
          h('p', { class: 'k-result-sub' }, B(`ap_closed_${closedWhy(run)}`)),
          canResume(run) && !api.isOffline() ? h('div', { class: 'k-btnrow' }, resumeButton()) : null));
      } else {
        if (a.waiting === 'approval' && a.upto === a.total && a.approval && a.approval.state === 'pending') pBody.append(approvalCard(a));
        if (a.waiting === 'answer' && a.upto === a.total) pBody.append(askCard(a));
      }
      // a write whose answer was lost: the server's own record is one click away (nothing is sent again)
      if (!closed && a.status === 'WAITING_HUMAN' && a.outcome === 'OUTCOME_UNKNOWN' && memo.shown >= total) pBody.append(unknownCard(run));
      if (a.terminal && memo.shown >= total && !closed) pBody.append(resultCard(a, run));
      const list = h('ol', { class: 'book-story' });
      a.story.forEach((it, i) => {
        const node = storyItem(it);
        if (!node) return;
        if (fresh && i === a.story.length - 1 && !reduce) node.classList.add('enter');
        list.append(node);
      });
      const log = h('details', { class: 'k-log' }, h('summary', null, B('log_title', { n: list.children.length })), list);
      log.open = memo.logOpen;
      log.addEventListener('toggle', () => { memo.logOpen = log.open; });
      pBody.append(log);
    }

    function who(step) {
      // the step number ties each line to the five steps (no number: the line is mine, not a step)
      const n = STEPS.indexOf(step) + 1;
      return h('span', { class: `book-who-l s-${step}` }, n ? h('i', { class: 'n', 'aria-hidden': 'true' }, String(n)) : h('i', { 'aria-hidden': 'true' }), B(`who_${step}`));
    }
    function row(step, cls, ...body) {
      return h('li', { class: ['book-y', cls] }, who(step), h('div', { class: 'book-y-b' }, body));
    }
    function contentLine(c) {
      const bits = [];
      const name = c.resource_name || resName(c.resource_id);
      if (name) bits.push(h('b', null, name));
      if (c.date) bits.push(`${longDate(c.date)} ${c.start || ''}–${c.end || ''}`);
      if (Number.isFinite(Number(c.attendees)) && c.attendees) bits.push(B('people_n', { n: c.attendees }));
      if (c.purpose) bits.push(`${B('ap_purpose')}: ${c.purpose}`);
      const out = h('span', { class: 'book-cl' });
      bits.forEach((b, i) => ui.append(out, i ? h('span', { class: 'sep', 'aria-hidden': 'true' }, ' · ') : null, b));
      return out;
    }
    const ruleChip = (id) => h('span', { class: 'k-rule' }, h('code', null, id), ruleTitle(id));
    const refsLine = (refs) => h('span', { class: 'book-refs' }, refs.map(ruleChip));

    function storyItem(it) {
      switch (it.kind) {
        case 'sent':
          return row('user', 'sent', h('span', { class: 'book-y-k' }, B('y_sent')), h('q', { class: 'k-quote', lang: 'ko' }, it.text));
        case 'read':
          return row('model', 'read', h('span', null, B('y_read', { what: it.tools.map(toolName).join(' · ') })));
        case 'propose':
          return row('model', 'propose', h('span', null, it.action === 'cancel' ? B('y_propose_cancel', { id: it.content.booking_id || '' }) : B('y_propose_create')),
            it.action === 'create' ? contentLine(it.content) : null);
        case 'check':
          return row('host', 'pass', icon('check'), h('span', null, it.what === 'rules' ? B('y_check_rules') : it.what === 'owner' ? B('y_check_owner') : B('y_check_write')));
        case 'block':
          if (it.by === 'rules') {
            return row('host', 'block', icon('shield'), h('span', null, B('y_block_rules')),
              h('ul', { class: 'book-viol' }, (it.rules || []).map((r) => h('li', null, ruleChip(r.rule_id),
                r.message ? h('small', { lang: 'ko' }, plainServerText(r.message)) : null))));
          }
          return row('host', 'block', icon('shield'), h('span', null, B('y_block_host', { why: codeWhy(it.code) })), it.code ? h('code', { class: 'book-code' }, it.code) : null);
        case 'stop':
          return row('model', 'stop', icon('shield'), h('span', null, B({ rejected: 'y_stop_rejected', blocked: 'y_stop_after', server: 'y_stop_server', write: 'y_stop_write' }[it.after] || 'y_stop')),
            it.refs.length ? h('span', { class: 'book-y-refs' }, h('span', { class: 'k' }, `${B('y_refs')}:`), refsLine(it.refs)) : null);
        case 'ask':
          return row('model', 'ask', icon('pause'), h('span', null, B('y_ask')));
        case 'answer':
          return row('user', 'answer', h('span', { class: 'book-y-k' }, B('y_answer')), h('q', { class: 'k-quote', lang: 'ko' }, it.text));
        case 'approval': {
          const ap = it.approval;
          const txt = ap.state === 'granted' ? B('y_ap_ok') : ap.state === 'rejected' ? B('y_ap_no') : B('y_ap_wait');
          return row('human', ap.state === 'rejected' ? 'block' : ap.state === 'granted' ? 'pass' : 'wait',
            icon(ap.state === 'granted' ? 'check' : ap.state === 'rejected' ? 'x' : 'pause'), h('span', null, txt),
            ap.hash ? h('span', { class: 'k-code', title: ap.hash }, `${B('y_seal')} `, h('code', null, shortHash(ap.hash))) : null);
        }
        case 'server': {
          const s = it.server;
          const map = { running: ['now', 'dot', B('y_srv_running')], ok: ['pass', 'check', B('y_srv_ok')], reconciled: ['pass', 'check', B('y_srv_reconciled')],
            error: ['block', 'shield', B('y_srv_error', { why: codeWhy(s.code) })], timeout: ['wait', 'alert', B('y_srv_timeout')], unresolved: ['wait', 'alert', B('y_srv_unresolved')] };
          const [cls, ic, txt] = map[s.state] || map.running;
          return row('server', cls, icon(ic), h('span', null, txt), s.state === 'error' && s.code ? h('code', { class: 'book-code' }, s.code) : null);
        }
        case 'db':
          return row('db', 'effect', icon('db'), h('span', null, it.booking_id ? B(it.action === 'cancel' ? 'y_db_cancel' : 'y_db_create', { id: it.booking_id }) : B('y_db_plain')));
        default:
          return null; // 'end': the result card says it in big type
      }
    }

    /** Times of the content the parser read from a bare hour by assuming AM/PM ("8시" -> 20:00), said before the
     *  approval (from the run's slots: TIME_PERIOD_ASSUMED flags, safeslot/host/planners/parse.py assume). */
    function assumedTimes(a, c) {
      const flags = a.slots && Array.isArray(a.slots.flags) ? a.slots.flags : [];
      const out = [];
      for (const f of flags) {
        const m = f && f.code === 'TIME_PERIOD_ASSUMED' ? /^(\d{2}:\d{2}) assumed/.exec(String(f.detail || '')) : null;
        const said = m && Array.isArray(f.spans) && f.spans[0] ? String(f.spans[0].text || '') : '';
        if (m && said && (m[1] === c.start || m[1] === c.end) && !out.some((x) => x.as === m[1])) out.push({ said, as: m[1] });
      }
      return out;
    }

    /** Whether a waiting approval's write is past its deadline at the page's now, and whether the run was closed. */
    function apDeadline(a) {
      const run = memo.run;
      const c = (a.approval && a.approval.content) || {};
      const cancel = (c.action || '') === 'cancel' || (a.approval && a.approval.tool === 'bookings.cancel');
      const target = cancel ? [...myBookings(memo.world), ...myBookings(run && run.world_before)].find((b) => b.booking_id === c.booking_id) : null;
      const late = !!run && !run._offline && !!win && (cancel ? !!target && bookingState(target, win) !== 'open' : !!c.date && !!c.start && isPast(win, c.date, c.start));
      const closed = !!run && !run._offline && run.resumable === false;
      return { late, closed };
    }
    const apLate = (a) => { const d = apDeadline(a); return `${d.late}|${d.closed}`; };

    function approvalCard(a) {
      const ap = a.approval;
      const c = ap.content || {};
      const run = memo.run;
      const cancel = (c.action || '') === 'cancel' || ap.tool === 'bookings.cancel';
      const res = resourceOf(memo.world, c.resource_id) || resourceOf(run && run.world_before, c.resource_id) || {};
      const mins = toMin(c.end) - toMin(c.start);
      // a recording never expires: the time limit is shown for a live run only — counting down from the approval's
      // real expiry (the answer that left the run waiting + the approval TTL); without a landing time, the limit alone
      const { ttl, deadline } = approvalEnds(run);
      const expired = deadline !== null && Date.now() >= deadline;
      const rows = [];
      if (cancel) {
        const target = [...myBookings(memo.world), ...myBookings(run && run.world_before)].find((b) => b.booking_id === c.booking_id);
        rows.push([B('ap_booking'), h('code', null, c.booking_id || '')]);
        if (target) {
          rows.push([B('ap_res'), h('b', null, resName(target.resource_id))]);
          rows.push([B('ap_when'), `${longDate(target.date)} ${target.start}–${target.end}`]);
        }
      } else {
        rows.push([B('ap_res'), h('b', null, c.resource_name || res.name || '')]);
        if (c.date) rows.push([B('ap_when'), [h('b', null, `${longDate(c.date)} ${c.start || ''}–${c.end || ''}`), h('span', { class: 'k-muted' }, ` (${durationText(mins)})`)]]);
        const capOk = Number.isFinite(res.capacity) && Number.isFinite(Number(c.attendees)) ? Number(c.attendees) <= res.capacity : null;
        rows.push([B('ap_people'), [B('ap_people_n', { n: c.attendees ?? '' }),
          capOk === null ? null : h('span', { class: capOk ? 'k-ok' : 'k-red' }, ` (${B('cap_n', { n: res.capacity })} ${capOk ? '✓' : '✕'})`)]]);
        if (c.purpose) rows.push([B('ap_purpose'), String(c.purpose)]);
      }
      rows.push([B('ap_code'), h('span', { class: 'k-code', title: ap.hash, tabindex: '0', 'data-tip': B('ap_code_tip') }, icon('lock'), h('code', null, shortHash(ap.hash)))]);
      // the time moves on while the card waits: past the R-07 cut-off (a cancel) or the slot's start (a booking) the
      // server refuses the approval anyway (409) — say so here and offer only the "no"; a closed run offers nothing
      const { late, closed } = apDeadline(a);
      lateSig = apLate(a);
      const lateWhy = closed ? B(`ap_closed_${closedWhy(run) || 'other'}`) : expired ? B('ap_expired')
        : late ? B(cancel ? 'ap_late_cancel' : 'ap_late_create', { cutoff: cutoffText }) : '';
      const over = closed || expired; // nothing can be decided any more (the server closes or has closed the run)
      const spin = (kind, ic) => (busy === kind ? h('span', { class: 'spinner', 'aria-hidden': 'true' }) : icon(ic));
      const yes = h('button', { type: 'button', class: cancel ? 'k-btn k-btn-danger book-ap-ok' : 'k-btn k-btn-primary book-ap-ok', disabled: busy || late || over ? true : null, onClick: () => decide('approve') },
        spin('approve', cancel ? 'x' : 'check'), busy === 'approve' ? B('ap_busy') : B(cancel ? 'ap_cancel_yes' : 'ap_approve'));
      const no = h('button', { type: 'button', class: 'k-btn k-btn-line book-ap-no', disabled: busy || over ? true : null, onClick: () => decide('reject') },
        spin('reject', cancel ? 'arrow-left' : 'x'), busy === 'reject' ? B('ap_busy') : B(cancel ? 'ap_cancel_no' : 'ap_reject'));
      // role=timer: read on request, not every second (its live region is off)
      const timerEl = ttl === null || late || over ? null : deadline === null ? h('span', { class: 'k-ap-ttl' }, icon('clock'), B('ap_ttl', { m: ttl }))
        : h('span', { class: `k-ap-ttl${deadline - Date.now() <= 60000 ? ' soon' : ''}`, role: 'timer', tabindex: '0', 'data-deadline': String(deadline), 'data-tip': B('ap_ttl_tip', { ttl: durationText(ttl) }) },
          icon('clock'), h('span', { class: 'k-ap-left' }, B('ap_ttl_left', { left: clockLeft(deadline, Date.now()) })));
      const card = h('article', { class: `book-ap k-ap${cancel ? ' cancel' : ''}${expired ? ' over' : ''}`, tabindex: '-1', 'aria-labelledby': 'book-ap-t', 'aria-describedby': 'book-ap-q', 'data-approval': ap.approval_id },
        h('div', { class: 'k-ap-h' }, h('span', { class: 'k-ap-dot', 'aria-hidden': 'true' }), h('b', { id: 'book-ap-t' }, B(cancel ? 'ap_title_cancel' : 'ap_title')),
          h('span', { class: 'grow' }), timerEl),
        h('table', { class: 'k-ftable k-ap-t' }, h('tbody', null, rows.map(([k, v]) => h('tr', null, h('th', { scope: 'row' }, k), h('td', null, v))))),
        h('p', { class: 'k-note k-ap-bound' }, icon('lock'), h('span', null, B('ap_bound'))),
        assumedTimes(a, c).map((x) => h('p', { class: 'k-note k-ap-assumed' }, icon('info'), h('span', null, B('ap_assumed', x)))),
        lateWhy ? h('p', { class: 'k-ap-late', role: 'status' }, icon('alert'), h('span', null, lateWhy)) : null,
        h('div', { class: 'k-ap-act' }, h('span', { class: 'k-ap-q', id: 'book-ap-q' }, cancel ? B('ap_q_cancel') : B('ap_q_create')),
          h('span', { class: 'k-btnrow' }, yes, no),
          h('span', { class: 'sr' }, B(cancel ? 'ap_keys_cancel' : 'ap_keys'))));
      card.addEventListener('keydown', (e) => {
        if (e.altKey || e.ctrlKey || e.metaKey || e.repeat) return;
        if (e.target instanceof HTMLElement && e.target.closest('input, textarea, select')) return;
        if (e.code === 'KeyA' || e.key === 'a' || e.key === 'A') { e.preventDefault(); if (!late && !over) decide('approve'); }
        else if (e.code === 'KeyR' || e.key === 'r' || e.key === 'R') { e.preventDefault(); if (!over) decide('reject'); }
      });
      return card;
    }

    /** The answer the form would give to the slots the question needs (only the needed ones — never a stale date),
     *  offered only when the question is about a request the form composed. */
    function formAnswerFor(needed) {
      const f = memo.form;
      if (!f || !f.start || !f.end || memo.sentFrom !== 'form') return '';
      const bits = [];
      if (needed.includes('date')) bits.push(f.date);
      if (needed.includes('start') || needed.includes('end')) bits.push(`${f.start}-${f.end}`);
      if (needed.includes('resource_id')) bits.push(resName(f.resource_id));
      if (needed.includes('attendees')) bits.push(`${f.attendees}명`); // the answer is read by the Korean parser
      return bits.join(' ');
    }

    /** A Russian gloss of a quick answer the Korean parser reads (live/model.js FILL_WORDS: the date words,
     *  "오전/오후 N시부터 [M시까지]", "N명"); '' in Korean or when there is none. */
    function glossFill(text) {
      if (getLang() !== 'ru') return '';
      const t = String(text || '').trim();
      const day = { 내일: 'qf_d1', 모레: 'qf_d2', '다음 주 월요일': 'qf_mon' }[t];
      if (day) return B(day);
      const m = /^(오전|오후)\s*(\d{1,2})시부터(?:\s*(\d{1,2})시까지)?$/.exec(t);
      if (m) {
        const hour = (n) => (Number(n) % 12) + (m[1] === '오후' ? 12 : 0);
        const from = hour(m[2]);
        if (!m[3]) return B('qf_from', { t: fromMin(from * 60) });
        const to = hour(m[3]) > from ? hour(m[3]) : hour(m[3]) + 12;
        return `${fromMin(from * 60)}–${fromMin(to * 60)}`;
      }
      const n = /^(\d+)명$/.exec(t);
      return n ? B('people_n', { n: n[1] }) : '';
    }
    /** Korean words inside a sentence of the page's language: marked, so a screen reader reads them in Korean. */
    const ko = (text) => h('span', { lang: 'ko' }, text);

    function askCard(a) {
      const run = memo.run;
      const clar = a.clarification;
      const needed = (clar && clar.needed.length ? clar.needed : (a.ask && a.ask.needed) || []);
      const question = (clar && clar.question) || (a.ask && a.ask.question) || '';
      const recorded = api.isOffline() ? api.recordedAnswer(run.run_id) : null;
      const blocked = api.isOffline() ? (recorded ? null : B('c_offline')) : run.resumable === false ? B('c_blocked') : null;
      const slots = a.slots || {};
      // what the request parser understood so far, in plain words (the trace's run_started / answer slots)
      const known = [];
      if (slots.date) known.push(longDate(slots.date));
      if (slots.start && slots.end) known.push(`${slots.start}–${slots.end}`);
      else if (slots.start) known.push(slots.start);
      const cands = (slots.resource_candidates || []).filter(Boolean);
      if (slots.resource_id) known.push(resName(slots.resource_id));
      else if (cands.length > 1) known.push(B('c_cands', { list: cands.map(resName).join(' / ') }));
      if (Number.isFinite(Number(slots.attendees)) && slots.attendees) known.push(B('people_n', { n: slots.attendees }));
      if (slots.purpose) known.push(`${B('ap_purpose')}: ${slots.purpose}`);
      // R-02 on that day, from my bookings as they stand: say before the answer that the day is already full
      let dayNote = null;
      const booking = Array.isArray(slots.intents) ? slots.intents.includes('book') : slots.intent === 'book';
      if (booking && slots.date && memo.world) {
        const mine = myBookings(memo.world).filter((b) => b.status === 'ACTIVE' && b.date === slots.date);
        const used = minutesOn(memo.world, slots.date);
        if (used >= LIM.daily_minutes) dayNote = ['warn', B('c_day_full', { max: maxText, ids: mine.map((b) => b.booking_id).join(', ') })];
        else if (used > 0) dayNote = ['info', B('c_day_left', { used: durationText(used), left: durationText(LIM.daily_minutes - used) })];
      }
      const formAnswer = api.isOffline() ? '' : formAnswerFor(needed);
      // the example in the box fits what is asked: a time, a date, a resource — none when the AI did not understand
      const placeholder = formAnswer ? B('c_ph', { example: formAnswer })
        : needed.some((f) => f === 'start' || f === 'end') ? B('c_ph', { example: `${LIM.open_time}-${fromMin(toMin(LIM.open_time) + 2 * LIM.grid_minutes)}` })
          : needed.includes('date') ? B('c_ph', { example: '내일' })
            : needed.includes('resource_id') ? B('c_ph_res') : null;
      const input = h('input', { type: 'text', class: 'k-in', maxlength: '300', 'aria-label': B('c_label'), lang: 'ko', placeholder });
      if (recorded) { input.value = recorded.text; input.readOnly = true; }
      if (blocked) input.disabled = true;
      const submit = () => answer(input.value);
      input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); submit(); } });
      // quick answers: what is sent is Korean (the parser reads it); in Russian each says what it means first
      const quick = [];
      if (formAnswer) quick.push({ text: formAnswer, label: [`${B('c_from_form')} · `, ko(formAnswer)] });
      if (!api.isOffline() && clar) {
        // every offered resource (the question numbers up to six); other fills: the first four
        const offered = clar.fills.filter((f) => f.field === 'resource_id').slice(0, 6);
        const others = clar.fills.filter((f) => f.field !== 'resource_id').slice(0, 4);
        for (const fill of [...offered, ...others]) {
          const said = fill.field === 'resource_id' ? resName(fill.text) : fill.label;
          const gloss = fill.field === 'resource_id' ? '' : glossFill(fill.text);
          quick.push({ text: fill.text, label: gloss ? [`${gloss} · `, ko(said)] : [ko(said)] });
        }
        // "any of the listed ones": the agent drafts the first listed resource (the approval still comes first)
        if (needed.includes('resource_id') && clar.fills.some((f) => f.field === 'resource_id')) quick.push({ text: '아무거나', label: [B('c_any')] });
      }
      // the AI did not understand the request (it names nothing it needs): in Russian say so, its question one click away
      const unclear = !needed.length ? B('c_unclear') : '';
      // the hint names the quick-answer buttons only when there are some (ENG-12)
      const koNote = B(quick.length ? 'c_ko_note' : 'c_ko_note_typed');
      const btn = h('button', { type: 'button', class: 'k-btn k-btn-primary book-ask-ok', disabled: busy || blocked ? true : null, 'data-tip': blocked, onClick: submit },
        busy === 'answer' ? h('span', { class: 'spinner', 'aria-hidden': 'true' }) : icon('arrow'), busy === 'answer' ? B('c_busy') : B('c_answer'));
      return h('article', { class: 'book-ask k-ap ask', tabindex: '-1', 'aria-labelledby': 'book-ask-t' },
        h('div', { class: 'k-ap-h' }, h('span', { class: 'k-ap-dot', 'aria-hidden': 'true' }), h('b', { id: 'book-ask-t' }, B('c_eyebrow'))),
        needed.length ? h('p', { class: 'k-ask-need' }, B('c_need', { list: needed.map(fieldName).join(', ') }))
          : unclear ? h('p', { class: 'k-ask-need' }, unclear) : h('q', { class: 'k-quote', lang: 'ko' }, question),
        known.length ? h('p', { class: 'k-note' }, h('b', null, `${B('c_known')}: `), known.join(' · ')) : null,
        dayNote ? h('p', { class: `k-daynote ${dayNote[0]}` }, icon(dayNote[0] === 'warn' ? 'alert' : 'info'), h('span', null, dayNote[1])) : null,
        koNote ? h('p', { class: 'k-note' }, icon('info'), h('span', null, koNote)) : null,
        h('div', { class: 'k-ask-row' }, input, btn),
        quick.length ? h('div', { class: 'k-quick' }, h('span', { class: 'k-lbl' }, B('c_quick')),
          quick.map((x) => h('button', { type: 'button', class: 'k-chipbtn', disabled: busy ? true : null, onClick: () => { input.value = x.text; answer(x.text); } }, x.label))) : null,
        blocked ? h('p', { class: 'k-note' }, icon('info'), ` ${blocked}`) : null,
        (needed.length || unclear) && question ? h('details', { class: 'k-orig' }, h('summary', null, B('c_orig')), h('q', { class: 'k-quote', lang: 'ko' }, question)) : null);
    }

    /** One plain next step for one reason (data from the run's own world_before, the limits and /api/world). */
    function nextStep(r, a, run) {
      // the write's content, or -- a refusal decided before any write (rules first) -- what the request said
      const c = (a.write && a.write.content) || a.slots || {};
      const world = (run && run.world_before) || memo.world;
      const res = resourceOf(world, c.resource_id) || resourceOf(memo.world, c.resource_id) || {};
      switch (r.rule || r.code) {
        case 'R-01': return B('nx_hours', { open: LIM.open_time, close: LIM.close_time });
        case 'R-02': {
          const mine = c.date ? myBookings(world).filter((b) => b.status === 'ACTIVE' && b.date === c.date) : [];
          const used = c.date ? minutesOn(world, c.date) : 0;
          if (used >= LIM.daily_minutes) return B('nx_daily_full', { used: durationText(used), ids: mine.map((b) => b.booking_id).join(', ') });
          if (used > 0) return B('nx_daily_left', { left: durationText(LIM.daily_minutes - used), used: durationText(used) });
          return B('nx_daily', { max: maxText });
        }
        case 'R-03': return B('nx_horizon', { from: win ? longDate(win.today) : '', to: win ? longDate(win.last) : '' });
        case 'R-04': return B('nx_training');
        case 'R-05': return B('nx_team', { team: res.team || '' });
        case 'R-06': return B('nx_overlap');
        case 'R-07': return B('nx_cancel_rule', { cutoff: cutoffText });
        case 'R-08': return B('nx_capacity', { cap: res.capacity ?? '' });
        case 'R-09': return B('nx_grid', { grid: LIM.grid_minutes, min: LIM.min_minutes });
        case 'R-10': return B('nx_noshow');
        case 'R-11': return B('nx_privacy');
        case 'R-12': return B('nx_approval');
        case 'PERMISSION_DENIED': return B('nx_permission');
        case 'PROVENANCE': return B('nx_provenance');
        case 'TOO_LATE': return B('nx_late', { cutoff: cutoffText });
        case 'CONFLICT': return B('nx_conflict');
        case 'APPROVAL_REJECTED': return B(a.write && a.write.action === 'cancel' ? 'nx_kept' : 'nx_rejected');
        default: return B('nx_other');
      }
    }

    function resultCard(a, run) {
      let kind = 'blocked';
      let ic = 'shield';
      let title = '';
      let sub = '';
      const done = a.status === 'COMPLETED';
      if (done && a.outcome === 'BOOKED') { kind = 'effect'; ic = 'check-circle'; title = B('r_booked', { id: a.bookingId || '' }); sub = B('r_booked_sub'); }
      else if (done && a.outcome === 'CANCELLED') { kind = 'effect'; ic = 'check-circle'; title = B('r_cancelled', { id: a.bookingId || '' }); sub = B('r_cancelled_sub'); }
      else if (done) { kind = 'pass'; ic = 'check'; title = B('r_answered'); }
      else if (a.steps && a.steps.db === 'done' && a.bookingId) {
        // a write went through before the run ended otherwise (a refused or failed later step, a rejected second
        // approval, the decision budget): never say that nothing changed
        kind = 'effect';
        ic = 'db';
        title = B(a.dbAction === 'cancel' ? 'r_partial_cancel' : 'r_partial_create', { id: a.bookingId });
        sub = B('r_partial_sub');
      }
      else if (a.status === 'FAILED') { kind = 'fail'; ic = 'x-circle'; title = B('r_failed'); sub = a.failCode ? `${codeWhy(a.failCode)} (${a.failCode})` : ''; }
      else if (a.approval && a.approval.state === 'rejected') { title = B('r_rejected'); }
      else if (a.outcome === 'REFUSED') { title = B('r_refused'); }
      else { title = B('r_stopped'); }
      const wrote = !done && kind === 'effect';
      const changed = (done && (a.outcome === 'BOOKED' || a.outcome === 'CANCELLED')) || wrote;
      const offlineWorld = !!run._offline && changed;
      if (offlineWorld) sub = ''; // a replay does not change the world shown below — say only that
      const reasons = done ? [] : refusalReasons(a);
      // a plain answer is the result itself; so is a refusal the AI model decided before any write was proposed
      // (rules first): its reply holds the concrete fix and the example slot
      const answerOpen = (done && !changed) || (!done && !a.write && a.outcome === 'REFUSED') || wrote;
      const answerQ = a.response ? h('q', { class: 'k-quote', lang: 'ko' }, a.response) : null;
      return h('div', { class: `book-result k-result ${kind}`, role: 'status', tabindex: '-1' },
        h('div', { class: 'k-result-h' }, icon(ic), h('b', { 'data-tip': `${a.status} · ${a.outcome || ''}` }, title)),
        sub ? h('p', { class: 'k-result-sub' }, sub) : null,
        offlineWorld ? h('p', { class: 'k-result-sub' }, icon('info'), ` ${B('r_offline_world')}`) : null,
        reasons.length ? h('div', { class: 'k-next' }, h('b', null, B('r_next')),
          h('ul', null, reasons.map((r) => h('li', null,
            r.rule ? ruleChip(r.rule) : h('span', { class: 'k-rule code' }, codeWhy(r.code), h('code', null, r.code)),
            h('span', { class: 'k-next-t' }, nextStep(r, a, run)))))) : null,
        answerQ && answerOpen ? h('div', { class: 'k-answer' }, h('span', { class: 'k' }, B('r_answer')), answerQ) : null,
        answerQ && !answerOpen ? h('details', { class: 'k-answer' }, h('summary', null, B('r_answer_show')), answerQ) : null,
        changed && !run._offline ? h('div', { class: 'k-btnrow' }, h('button', { type: 'button', class: 'k-btn k-btn-line sm', onClick: () => toMine() }, B('r_to_mine'))) : null);
    }

    /**
     * A write whose answer was lost (WAITING_HUMAN / OUTCOME_UNKNOWN): sending it again could make a duplicate, so the
     * page asks the server's own record instead — POST /api/runs/{id}/reconcile (or the run's stored `reconciled`).
     */
    function unknownCard(run) {
      const rec = memo.checks[run.run_id] || run.reconciled || null;
      const v = reconcileVerdict(rec);
      const live = !run._offline && !api.isOffline();
      const verdict = v ? h('p', { class: `k-rc ${v.state === 'none' ? 'none' : 'yes'}`, role: 'status' },
        icon(v.state === 'none' ? 'shield' : 'check-circle'),
        h('span', null, v.state === 'booked' ? B('rc_booked', { id: v.booking_id || '' }) : v.state === 'cancelled' ? B('rc_cancelled', { id: v.booking_id || '' }) : B('rc_none')),
        v.code ? h('code', { class: 'book-code' }, v.code) : null,
        rec.checked_at ? h('small', { class: 'k-muted' }, B('rc_at', { time: fmtDateTimeKST(rec.checked_at, { date: false }) })) : null) : null;
      const btn = live ? h('button', {
        type: 'button', class: `k-btn ${v ? 'k-btn-line sm' : 'k-btn-primary'} book-rc`, 'data-tip': B('rc_check_tip'), disabled: busy ? true : null, onClick: () => reconcile(),
      }, busy === 'reconcile' ? h('span', { class: 'spinner', 'aria-hidden': 'true' }) : icon('search'), busy === 'reconcile' ? B('rc_busy') : B('rc_check')) : null;
      return h('div', { class: `book-result k-result ${v && v.state !== 'none' ? 'effect' : 'warn'}`, role: 'status', tabindex: '-1' },
        h('div', { class: 'k-result-h' }, icon(v && v.state !== 'none' ? 'db' : 'alert'), h('b', { 'data-tip': `${run.status} · OUTCOME_UNKNOWN` }, B('r_unknown'))),
        h('p', { class: 'k-result-sub' }, B('r_unknown_sub')),
        verdict,
        btn ? h('div', { class: 'k-btnrow' }, btn) : null);
    }
    async function reconcile() {
      const run = memo.run;
      if (busy || !run) return;
      busy = 'reconcile';
      focusIntent = true;
      syncSend();
      renderProgress();
      try {
        const rec = await api.reconcileRun(run.run_id);
        if (!ctx.isCurrent() || memo.user !== user) return;
        memo.checks[run.run_id] = rec;
        const v = reconcileVerdict(rec);
        if (v && v.state !== 'none') loadWorld(); // the booking (or cancel) is real: 내 예약 shows it
      } catch (err) {
        if (ctx.isCurrent()) ui.toast({ kind: 'fail', title: B('rc_failed'), body: errText(err), timeout: 8000 });
      } finally {
        if (ctx.isCurrent()) {
          busy = null;
          syncSend();
          renderProgress();
        }
      }
    }

    /* ── offline: recorded runs instead of a made-up result ─────────────────────────────────────────────── */
    function replayable() {
      const out = [];
      for (const g of presets.groups || []) {
        if (!REPLAY_GROUPS.includes(g.id)) continue;
        for (const p of g.presets || []) {
          if ((p.planner || 'rule') !== 'rule' || Object.keys(p.faults || {}).length || p.setup) continue;
          const m = api.offlineMatch({ system: 'agent', planner: 'rule', request: p.request, faults: {} });
          if (m && m.match === 'exact') out.push({ p, g, rec: m.recording });
        }
      }
      return out;
    }
    function replayList({ heading = true } = {}) {
      const list = replayable();
      if (!list.length) return h('span');
      return h('div', { class: 'k-replays' }, heading ? h('h3', null, B('o_list')) : null,
        h('ul', null, list.map(({ p, rec }) => h('li', { class: 'k-replay' },
          h('div', { class: 'k-replay-t' }, h('b', null, tr(p, 'label')),
            rec.session_user && rec.session_user !== user ? h('span', { class: 'k-chip' }, B('o_recorded_as', { user: nameOf(rec.session_user) })) : null),
          h('q', { class: 'k-quote', lang: 'ko' }, p.request),
          h('button', { type: 'button', class: 'k-btn k-btn-line sm', onClick: () => { focusIntent = true; start({ system: 'agent', planner: 'rule', request: p.request, approval_mode: 'interactive' }); } },
            icon('play', { filled: true }), B('o_replay'))))));
    }
    function offlineBlock(notice) {
      return h('div', { class: 'k-offline' },
        h('div', { class: 'k-offline-h' }, icon('db'), h('b', null, B('o_title'))),
        h('p', null, B('o_body')),
        h('q', { class: 'k-quote', lang: 'ko' }, notice.request),
        h('p', { class: 'k-note' }, `${B('o_cmd')}: `, h('code', null, 'make serve')),
        replayList());
    }

    /* ── the time table ─────────────────────────────────────────────────────────────────────────────────── */
    /** The text inside a selection: its times from three cells on, its length on two, nothing on one cell. */
    function selLabel(cells, start, end) {
      if (cells >= 3) return h('span', null, `${start}–${end}`);
      return cells === 2 ? h('span', null, durationText(cells * LIM.grid_minutes)) : null;
    }
    function capMessage(cap) {
      const left = cap * LIM.grid_minutes;
      return left < LIM.daily_minutes ? B('g_cap_left_hit', { left: durationText(left) }) : B('g_cap_hit', { max: maxText });
    }

    function renderGrid() {
      if (drag) return; // never rebuilt under a drag: the drop or the next tick does it
      const f = memo.form;
      const focused = grid && grid.contains(document.activeElement) ? { r: document.activeElement.dataset.r, c: document.activeElement.dataset.c } : null;
      gBody.replaceChildren();
      gStatus.replaceChildren();
      gDate.textContent = f && f.date ? longDate(f.date) : '';
      if (worldError) {
        gBody.append(ui.errorState({ error: worldError, message: B('e_world'), onRetry: () => loadWorld() }));
        return;
      }
      if (!memo.world || !f || !win) {
        gBody.append(ui.loadingState({ kind: 'rows', count: 6 }));
        return;
      }
      const g = dayGrid(memo.world, f.date, user, win);
      const starts = g.starts;
      const cap = capCells(memo.world, f.date);
      const left = minutesLeft(memo.world, f.date);
      gHint.replaceChildren(cap < 1 ? h('span', { class: 'k-red' }, icon('alert'), B('g_full', { max: maxText }))
        : left < LIM.daily_minutes ? B('g_hint_left', { left: durationText(left) }) : B('g_hint', { max: maxText }));
      const cellEnd = (i) => fromMin(toMin(starts[i]) + LIM.grid_minutes);
      grid = h('div', { class: 'k-grid', role: 'group', 'aria-label': B('g_label', { date: longDate(f.date) }), style: { '--n': String(starts.length) } });
      const hours = [];
      for (let i = 0; i < starts.length; i += 2) hours.push(h('span', { class: 'k-hr', style: { gridColumn: `${i + 1} / span 2` } }, starts[i].slice(0, 2)));
      // today: a line at the current time across every row (and its time in the head)
      const t0 = toMin(LIM.open_time);
      const span = toMin(LIM.close_time) - t0;
      const nowPct = f.date === win.today && win.nowMin > t0 && win.nowMin < t0 + span ? ((win.nowMin - t0) / span) * 100 : null;
      const nowLine = (withLabel) => h('i', { class: 'k-nowline', style: { left: `${nowPct}%` }, 'aria-hidden': 'true' },
        withLabel ? h('span', null, `${B('g_now')} ${fromMin(win.nowMin)}`) : null);
      const headTrack = h('div', { class: 'book-g-track' }, hours);
      if (nowPct !== null) headTrack.append(nowLine(true));
      grid.append(h('div', { class: 'k-g-head', 'aria-hidden': 'true' }, h('span', { class: 'k-g-corner' }, B('g_col_res')), headTrack));
      const fFrom = f.start ? Math.round((toMin(f.start) - t0) / LIM.grid_minutes) : -1;
      const fTo = f.end ? Math.round((toMin(f.end) - t0) / LIM.grid_minutes) : -1;
      g.rows.forEach((rowData, ri) => {
        const res = rowData.resource;
        const can = bookableBy(res, me);
        const whyNo = whyNoText(res);
        const track = h('div', { class: 'book-g-track' });
        rowData.cells.forEach((c, ci) => {
          if (c.state === 'mine' || c.state === 'other') return;
          const vars = { res: res.name, start: c.start, end: cellEnd(ci), why: whyNo };
          const pos = { gridColumn: String(ci + 1) };
          if (c.state === 'past') {
            track.append(h('span', { class: 'book-cell past', style: pos, tabindex: '-1', role: 'img', 'aria-label': B('cell_past', vars), 'data-tip': B('cell_past', vars), dataset: { r: ri, c: ci } }));
          } else if (!can.ok) {
            track.append(h('span', { class: 'book-cell no', style: pos, tabindex: '-1', role: 'img', 'aria-label': B('cell_no', vars), 'data-tip': B('cell_no', vars), dataset: { r: ri, c: ci } }));
          } else if (cap < 1) {
            // the day's R-02 minutes are used up: nothing on this day can be picked (the hint above says why)
            track.append(h('span', { class: `book-cell full${ci % 2 ? '' : ' hr'}`, style: pos, tabindex: '-1', role: 'img', 'aria-label': B('cell_full', { ...vars, max: maxText }), dataset: { r: ri, c: ci } }));
          } else {
            const on = res.resource_id === f.resource_id && ci >= fFrom && ci < fTo;
            track.append(h('button', { type: 'button', class: `book-cell free${ci % 2 ? '' : ' hr'}`, style: pos, tabindex: '-1', 'aria-pressed': String(on), 'aria-label': B('cell_free', vars), dataset: { r: ri, c: ci } }));
          }
        });
        for (const b of rowData.blocks) {
          const w = b.to - b.from;
          const vars = { res: res.name, start: b.start, end: b.end, id: b.booking_id || '' };
          const label = b.kind === 'mine' ? B('cell_mine', vars) : B('cell_other', vars);
          const text = b.kind === 'mine' ? (w >= 3 ? `${B('blk_mine')} · ${b.booking_id}` : w >= 2 ? B('blk_mine_short') : '') : (w >= 3 ? B('blk_other') : w >= 2 ? B('blk_other_short') : '');
          track.append(h('div', { class: `book-blk ${b.kind}`, style: { gridColumn: `${b.from + 1} / span ${w}` }, tabindex: '-1', role: 'img', 'aria-label': label, 'data-tip': label, dataset: { r: ri, c: b.from } },
            icon(b.kind === 'mine' ? 'user' : 'lock'), text ? h('span', null, text) : null));
        }
        const selected = res.resource_id === f.resource_id;
        if (selected && fTo > fFrom && fFrom >= 0) {
          track.append(h('div', { class: 'book-sel', style: { gridColumn: `${fFrom + 1} / span ${fTo - fFrom}` }, 'aria-hidden': 'true' },
            selLabel(fTo - fFrom, f.start, f.end)));
        }
        if (nowPct !== null) track.append(nowLine(false));
        const trained = (me.trained || []).includes(res.resource_id);
        const tags = [];
        if (res.kind === 'room') tags.push(h('span', { class: 'mini' }, B('cap_n', { n: res.capacity })));
        else if (!res.requires_training && !res.team) tags.push(h('span', { class: 'mini' }, B('equipment')));
        if (res.requires_training) tags.push(trained ? h('span', { class: 'mini warn' }, B('badge_training')) : h('span', { class: 'mini fail' }, icon('x'), B('g_cant_training')));
        if (res.team) tags.push(me.team === res.team ? h('span', { class: 'mini' }, B('badge_team', { team: res.team })) : h('span', { class: 'mini fail' }, icon('x'), B('badge_team', { team: res.team })));
        const head = h('div', { class: 'book-g-rh', title: can.ok ? res.name : `${res.name} — ${B('g_cant')}: ${whyNo}` },
          h('b', null, res.name), h('small', null, tags), can.ok ? null : h('span', { class: 'sr' }, `${B('g_cant')}: ${whyNo}`));
        grid.append(h('div', { class: `book-g-row${selected ? ' on' : ''}${can.ok ? '' : ' no'}`, role: 'group', 'aria-label': can.ok ? res.name : `${res.name} — ${B('g_cant')}`, dataset: { r: ri } }, head, track));
      });
      gBody.append(grid);
      if (gBody.scrollWidth > gBody.clientWidth && scrolledFor !== f.date) {
        scrolledFor = f.date;
        requestAnimationFrame(() => {
          const target = grid && (grid.querySelector('.book-g-row.on .book-sel') || grid.querySelector('.k-g-head .k-nowline'));
          if (target) gBody.scrollLeft = Math.max(0, target.offsetLeft - 24);
        });
      }
      // one tab stop: the cell that had focus, else the first free cell of the selected row (or of the grid)
      const again = focused ? grid.querySelector(`[data-r="${focused.r}"][data-c="${focused.c}"]`) : null;
      const first = again || grid.querySelector('.book-g-row.on .book-cell.free') || grid.querySelector('.book-cell.free') || grid.querySelector('.book-blk, .book-cell');
      if (first) {
        first.tabIndex = 0;
        if (again) again.focus({ preventScroll: true });
      }
      grid.addEventListener('pointerdown', onDown);
      grid.addEventListener('pointermove', onMove);
      grid.addEventListener('pointerup', onUp);
      grid.addEventListener('pointercancel', () => { drag = null; renderGrid(); });
      grid.addEventListener('click', onClick);
      grid.addEventListener('keydown', onKey);
      grid.__rows = g.rows;
      grid.__cap = cap;
      renderPicked();
    }

    function renderPicked() {
      gStatus.replaceChildren();
      const f = memo.form;
      const note = pickNote;
      pickNote = null;
      if (!f || !f.start || !f.end) return;
      const dur = durationText(toMin(f.end) - toMin(f.start));
      ui.append(gStatus,
        h('span', { class: 'k-picked' }, icon('check'), B('g_picked', { res: resName(f.resource_id), date: longDate(f.date), start: f.start, end: f.end, dur })),
        note ? h('span', { class: 'k-red' }, icon('alert'), note) : null,
        h('button', { type: 'button', class: 'k-link', onClick: () => { scroll(formSec, 'start'); setTimeout(() => attIn.focus({ preventScroll: true }), reduce ? 0 : 350); } }, B('f_title'), ' ↓'));
    }

    const cellOf = (target) => (target && target.closest ? target.closest('.book-cell.free') : null);
    /** The cell index under the pointer in the dragged row (by x only: the drag stays in its row). */
    function cellAt(e) {
      const rowEl = grid ? grid.querySelectorAll('.book-g-row')[drag.r] : null;
      const track = rowEl ? rowEl.querySelector('.book-g-track') : null;
      if (!track) return null;
      const rect = track.getBoundingClientRect();
      const n = grid.__rows[drag.r].cells.length;
      return Math.max(0, Math.min(n - 1, Math.floor(((e.clientX - rect.left) / rect.width) * n)));
    }
    function onDown(e) {
      const cell = cellOf(e.target);
      if (!cell || e.button !== 0) return;
      if (!(grid.__cap >= 1)) {
        gStatus.replaceChildren(h('span', { class: 'k-red' }, icon('alert'), B('g_full', { max: maxText })));
        return;
      }
      drag = { r: Number(cell.dataset.r), anchor: Number(cell.dataset.c), cur: Number(cell.dataset.c), moved: false };
      try { grid.setPointerCapture(e.pointerId); } catch { /* not capturable */ }
      preview();
      e.preventDefault();
    }
    function onMove(e) {
      if (!drag) return;
      const c = cellAt(e);
      if (c === null || c === drag.cur) return;
      drag.cur = c;
      drag.moved = true;
      preview();
    }
    function onUp() {
      if (!drag) return;
      const d = drag;
      drag = null;
      const sel = clampSelection(grid.__rows[d.r], d.anchor, d.cur, grid.__cap);
      if (!sel) {
        renderGrid();
        return;
      }
      pickNote = sel.capped ? capMessage(grid.__cap) : sel.blocked ? B('g_blocked_hit') : null;
      pick(grid.__rows[d.r], sel.lo, sel.hi + 1, !d.moved);
    }
    function onClick(e) {
      if (e.detail !== 0) return; // pointer clicks are handled by pointerdown/up; this is Enter / Space
      const cell = cellOf(e.target);
      if (!cell) return;
      if (!(grid.__cap >= 1)) {
        gStatus.replaceChildren(h('span', { class: 'k-red' }, icon('alert'), B('g_full', { max: maxText })));
        return;
      }
      pick(grid.__rows[Number(cell.dataset.r)], Number(cell.dataset.c), Number(cell.dataset.c) + 1, true);
    }
    /** While dragging: the selection as it will be taken — it stops at the day's cap and at a taken or past cell. */
    function preview() {
      if (!drag) return;
      const rowEl = grid.querySelectorAll('.book-g-row')[drag.r];
      if (!rowEl) return;
      for (const old of grid.querySelectorAll('.book-sel')) old.remove();
      const sel = clampSelection(grid.__rows[drag.r], drag.anchor, drag.cur, grid.__cap);
      if (!sel) return;
      const starts = cellStarts();
      const from = starts[sel.lo];
      const to = fromMin(toMin(starts[sel.hi]) + LIM.grid_minutes);
      const edge = sel.capped || sel.blocked ? (drag.cur >= drag.anchor ? ' edge-r' : ' edge-l') : '';
      rowEl.querySelector('.book-g-track').append(h('div', { class: `book-sel pv${sel.capped ? ' capped' : ''}${sel.blocked ? ' blocked' : ''}${edge}`, style: { gridColumn: `${sel.lo + 1} / span ${sel.hi - sel.lo + 1}` }, 'aria-hidden': 'true' },
        selLabel(sel.hi - sel.lo + 1, from, to)));
      gStatus.replaceChildren();
      ui.append(gStatus,
        h('span', { class: 'k-picked live' }, B('g_picking', { res: grid.__rows[drag.r].resource.name, start: from, end: to, dur: durationText(toMin(to) - toMin(from)) })),
        sel.capped ? h('span', { class: 'k-red' }, icon('alert'), capMessage(grid.__cap)) : null,
        sel.blocked && !sel.capped ? h('span', { class: 'k-red' }, icon('alert'), B('g_blocked_hit')) : null);
    }
    function pick(row2, from, to, single) {
      const f = memo.form;
      const starts = cellStarts();
      const cap = capCells(memo.world, f.date);
      if (cap < 1) return; // a full day: nothing to pick (the callers say so)
      let end = to;
      if (single) {
        // one cell: the duration asked for before, from this cell — inside the free cells and the day's cap
        const want = Math.max(1, Math.round((f.dur || 2 * LIM.grid_minutes) / LIM.grid_minutes));
        const n = Math.max(1, Math.min(cap, freeRun(row2, from, want)));
        if (n < want && want > cap) pickNote = capMessage(cap);
        end = from + n;
      }
      f.resource_id = row2.resource.resource_id;
      f.start = starts[from];
      f.end = fromMin(toMin(starts[from]) + (end - from) * LIM.grid_minutes);
      if (!single) f.dur = toMin(f.end) - toMin(f.start);
      if (Number(f.attendees) > row2.resource.capacity) f.attendees = row2.resource.capacity;
      onFormChange();
      for (const node of [startSel, endSel, resSel]) {
        node.classList.remove('k-flash');
        void node.offsetWidth;
        node.classList.add('k-flash');
      }
    }
    function onKey(e) {
      const keys = ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'];
      if (!keys.includes(e.key)) return;
      const cur = e.target.closest('.book-cell, .book-blk');
      if (!cur) return;
      e.preventDefault();
      const items = [...grid.querySelectorAll('.book-cell, .book-blk')].map((n) => ({ n, r: Number(n.dataset.r), c: Number(n.dataset.c) }));
      const here = { r: Number(cur.dataset.r), c: Number(cur.dataset.c) };
      const sameRow = items.filter((x) => x.r === here.r).sort((x, y) => x.c - y.c);
      let next = null;
      if (e.key === 'ArrowRight') next = sameRow.find((x) => x.c > here.c);
      else if (e.key === 'ArrowLeft') next = [...sameRow].reverse().find((x) => x.c < here.c);
      else if (e.key === 'Home') next = sameRow[0];
      else if (e.key === 'End') next = sameRow[sameRow.length - 1];
      else {
        const r = here.r + (e.key === 'ArrowDown' ? 1 : -1);
        next = items.filter((x) => x.r === r).sort((x, y) => Math.abs(x.c - here.c) - Math.abs(y.c - here.c))[0];
      }
      if (!next) return;
      cur.tabIndex = -1;
      next.n.tabIndex = 0;
      next.n.focus();
    }
    function scrollToProgress() {
      requestAnimationFrame(() => scroll(progSec, 'start'));
    }

    /* ── my bookings: cancellable only while the R-07 cut-off allows it ──────────────────────────────────── */
    function actionFor(b, st) {
      if (st === 'open') {
        const text = cancelRequest(b.booking_id);
        return h('button', { type: 'button', class: 'k-btn k-btn-line sm book-m-cancel', 'data-tip': B('m_cancel_tip', { text }), onClick: () => send(text, { cancel: true }) }, icon('x'), B('m_cancel'));
      }
      if (st === 'locked') return h('span', { class: 'k-muted k-noact', tabindex: '0', 'data-tip': B('m_locked_tip', { cutoff: cutoffText }) }, icon('lock'), B('m_locked'));
      if (st === 'ongoing') return h('span', { class: 'k-muted k-noact', tabindex: '0', 'data-tip': B('m_ongoing_tip') }, icon('lock'), B('m_locked'));
      if (st === 'past') return h('span', { class: 'k-muted k-noact', tabindex: '0', 'data-tip': B('m_past_tip') }, '—');
      return h('span', { class: 'k-muted k-noact' }, '—');
    }
    function mineTable(rows) {
      const cols = ['id', 'date', 'time', 'res', 'people', 'purpose', 'state', 'act'];
      return h('table', { class: 'k-table book-mlist' },
        h('thead', null, h('tr', null, cols.map((k) => h('th', { scope: 'col', class: `c-${k}` }, B(`m_col_${k}`))))),
        h('tbody', null, rows.map(({ b, st }) => h('tr', { class: `book-m ${st}`, 'data-booking': b.booking_id },
          h('td', { class: 'c-id', 'data-label': B('m_col_id') }, h('code', { class: 'book-m-id' }, b.booking_id)),
          h('td', { class: 'c-date', 'data-label': B('m_col_date') }, longDate(b.date)),
          h('td', { class: 'c-time', 'data-label': B('m_col_time') }, `${b.start}–${b.end}`),
          h('td', { class: 'c-res', 'data-label': B('m_col_res') }, resName(b.resource_id)),
          h('td', { class: 'c-people', 'data-label': B('m_col_people') }, B('people_n', { n: b.attendees ?? '' })),
          h('td', { class: 'c-purpose', 'data-label': B('m_col_purpose') }, b.purpose || '—'),
          h('td', { class: 'c-state', 'data-label': B('m_col_state') }, h('span', { class: `k-state ${st}` }, B(`m_st_${st}`))),
          h('td', { class: 'c-act', 'data-label': B('m_col_act') }, actionFor(b, st))))));
    }
    function renderMine() {
      const at = document.activeElement;
      const hadFocus = !!at && mBody.contains(at);
      const keepRow = hadFocus && at.closest('[data-booking]') ? at.closest('[data-booking]').dataset.booking : null;
      if (hadFocus) requestAnimationFrame(() => {
        if (mBody.contains(document.activeElement)) return;
        const again = keepRow ? mBody.querySelector(`[data-booking="${keepRow}"] button`) : null;
        (again || mineSec.querySelector('h2')).focus({ preventScroll: true });
      });
      mBody.replaceChildren();
      if (worldError) {
        mBody.append(ui.errorState({ error: worldError, message: B('e_world'), onRetry: () => loadWorld() }));
        return;
      }
      if (!memo.world) {
        mBody.append(ui.loadingState({ kind: 'rows', count: 2 }));
        return;
      }
      const src = ui.sourceNote(memo.world);
      if (src) mBody.append(src);
      const all = myBookings(memo.world).map((b) => ({ b, st: bookingState(b, win) }));
      const upcoming = all.filter((x) => x.st === 'open' || x.st === 'locked' || x.st === 'ongoing');
      const history = all.filter((x) => x.st === 'past' || x.st === 'cancelled').reverse();
      mineCount.textContent = upcoming.length ? String(upcoming.length) : '';
      if (upcoming.length) mBody.append(mineTable(upcoming));
      else mBody.append(h('p', { class: 'k-empty' }, icon('calendar'), h('span', null, B('m_empty'))));
      if (history.length) mBody.append(h('details', { class: 'k-history' }, h('summary', null, B('m_history', { n: history.length })), mineTable(history)));
    }

    /* ── the live clock: re-render only when a cell or a booking can have changed state ──────────────────── */
    // cells start / end and bookings start on the grid; a cell counts as past one minute after it starts and the R-07
    // cut-off moves at the same minutes, so a change of the slot (or of the minute after it) is enough
    const slotSig = (w) => (w ? `${w.today}|${Math.floor(w.nowMin / LIM.grid_minutes)}|${w.nowMin % LIM.grid_minutes ? 1 : 0}` : '');
    function onTick() {
      const next = clock.iso();
      if (!next || next === nowIso) return;
      nowIso = next;
      const before = slotSig(win);
      win = bookingWindow(nowIso);
      renderToday();
      if (slotSig(win) === before || !memo.form || !memo.world) return;
      if (!win.dates.includes(memo.form.date)) {
        memo.form.date = win.today;
        memo.month = null;
      }
      onFormChange();
      renderMine();
      // a card waiting for a decision re-checks its deadline (R-07 cut-off / the slot's start) against the new now
      if (memo.run && !busy) {
        const a = analyzeRun(memo.run, memo.shown);
        const sig = a.waiting === 'approval' ? apLate(a) : null;
        if (sig !== null && sig !== lateSig) {
          lateSig = sig;
          const at = document.activeElement;
          const which = at && pBody.contains(at) ? ['book-ap-ok', 'book-ap-no'].find((c) => at.classList.contains(c)) : null;
          renderProgress(a);
          const back = which ? pBody.querySelector(`.${which}`) : null;
          if (back && !back.disabled) back.focus({ preventScroll: true });
        }
      }
    }
    const onVisible = () => { if (document.visibilityState === 'visible') onTick(); };
    const arm = () => {
      tick = setTimeout(() => {
        onTick();
        arm();
      }, 60000 - (Date.now() % 60000) + TICK_FIX_MS);
    };
    if (clock.live) {
      arm();
      document.addEventListener('visibilitychange', onVisible);
      ctx.onCleanup(() => {
        clearTimeout(tick);
        document.removeEventListener('visibilitychange', onVisible);
      });
    }

    /* ── load ───────────────────────────────────────────────────────────────────────────────────────── */
    async function loadWorld() {
      try {
        const w = await api.world();
        if (!ctx.isCurrent() || memo.user !== user) return;
        memo.world = w;
        worldError = null;
      } catch (err) {
        if (!ctx.isCurrent()) return;
        worldError = err;
      }
      if (memo.world) {
        if (!memo.form) memo.form = defaultForm();
        fillResourceOptions();
      }
      onFormChange();
      renderMine();
      if ((presets.groups || []).length) renderExamples(); // "타인 예약 취소" follows the world (book/model.js crossCancelExample)
    }

    /**
     * After a reload (T3): the run this tab had on the page (sessionStorage), read again from the server — which checks
     * that it is this session's and this user's. A run it no longer knows that was waiting: closed, nothing changed.
     */
    async function restoreRun() {
      const saved = tabRun.read();
      if (!saved || saved.user !== user || !saved.run_id) {
        renderProgress();
        return;
      }
      try {
        const rv = await api.getRun(saved.run_id);
        if (!ctx.isCurrent() || memo.user !== user || memo.run || busy) return;
        memo.run = rv;
        memo.shown = (rv.events || []).length;
        memo.landed = Number.isFinite(saved.landed_at) ? { run_id: rv.run_id, at: saved.landed_at } : null;
        memo.lastBody = { system: 'agent', planner: 'rule', request: requestOf(rv) || saved.request || '', approval_mode: 'interactive' };
        const a = analyzeRun(rv, memo.shown);
        renderSteps(a);
        renderProgress(a);
        if (a.waiting || closedRun(rv, a)) scrollToProgress();
      } catch (err) {
        if (!ctx.isCurrent() || memo.user !== user || memo.run || busy) return;
        if (err && (err.status === 404 || err.code === 'NOT_FOUND') && saved.waiting) {
          memo.notice = { kind: 'lost', run_id: saved.run_id, request: saved.request || '' };
          renderProgress();
          scrollToProgress();
        } else {
          if (err && err.status === 404) tabRun.clear();
          renderProgress();
        }
      }
    }

    renderToday();
    renderSteps(memo.run ? analyzeRun(memo.run, memo.shown) : null);
    renderProgress();
    renderCalendar();
    renderGrid();
    renderMine();
    syncSend();
    const [, pr] = await Promise.allSettled([loadWorld(), api.presets()]);
    if (!ctx.isCurrent()) return undefined;
    if (pr.status === 'fulfilled' && pr.value) presets = pr.value;
    renderExamples();
    syncSend();
    if (memo.inflight && memo.inflight.owner === user) {
      follow(memo.inflight); // a request this student sent before the re-mount: its answer lands here
    } else if (memo.run) {
      const a = analyzeRun(memo.run, memo.shown);
      renderSteps(a);
      renderProgress(a);
      if (memo.shown < (memo.run.events || []).length) playStep();
    } else if (!offline && !memo.restored && !memo.notice && !memo.error) {
      memo.restored = true; // once per page load and user: a reload finds the tab's run again
      restoreRun();
    } else {
      renderProgress();
    }
    // the session cookie was gone and the page logged in again (a fresh sandbox world): show that world
    ctx.onCleanup(api.onSessionRenewed(() => { if (ctx.isCurrent()) loadWorld(); }));
    if (memo.refocus) {
      const group = memo.refocus === 'lang' ? langGroup : whoGroup;
      memo.refocus = null;
      const checked = group.querySelector('[aria-checked="true"]');
      if (checked) checked.focus({ preventScroll: true });
    }

    return () => {
      clearTimeout(timer);
      clearInterval(secTimer);
      clearTimeout(expiryTimer);
      if (memo.run) memo.shown = (memo.run.events || []).length; // a re-mount shows the run as it stands
    };
  },
};
