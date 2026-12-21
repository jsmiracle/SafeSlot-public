/**
 * 실시간 실행 · Live Run — the centerpiece view (SPEC §9.2, DESIGN_SYSTEM §6.2–§6.13, WINNER.html).
 *
 * Drives everything from a RunView (POST /api/runs · GET /api/runs/{id} · POST /api/runs/{id}/approval ·
 * POST /api/runs/{id}/answer — the clarification answer continues the same run):
 * control bar → step-through player over the trace events (one row per emitted event, scrubber coloured
 * by actor, caption with "why it matters" + lecture week) → approval card (content-bound, W4/W11) →
 * final card; the right panel replays the world from world_before + events. Compare mode runs the same
 * request on Agent and Fixed workflow with isolated:true. Module files: js/views/live/*.js.
 * A run the server closed by a restart (closed_reason "restart" — or an approval / answer that gets 404 for this
 * page's own run) says nothing changed and offers "다시 확인하고 이어 하기" (POST /api/runs/{id}/resume → a new run,
 * checked again now, whose approval card comes back); a write whose answer was lost (OUTCOME_UNKNOWN) offers
 * "실제로 기록됐는지 확인하기" (POST …/reconcile); an evaluation trace whose other student's private values the server
 * masked (RunView redacted) says so next to the run header (contract §2 · §6 · §11).
 */
import { t } from '../i18n.js';
import { persist } from '../store.js';
import { L, codeGloss } from './live/i18n.js';
import { isWorkflow } from '../ui/actors.js';
import {
  ACTOR, ACTOR_VAR, EVENT_WEEKS, TERMINAL, actorOf, buildIndex, deriveAt, pendingApproval, approvalDecision, poisonedNotes,
  clarificationOf,
} from './live/model.js';
import { buildRow, summaryOf, whyOf } from './live/events.js';
import { approvalCard, finalCard, clarifyCard } from './live/cards.js';
import { canResume } from './book/model.js';
import { renderWorld } from './live/world.js';
import { createControlBar, faultsBody } from './live/controlbar.js';
import { renderCompare } from './live/compare.js';
import { closePopover } from './live/popover.js';

/* State that survives a re-mount (language switch) for the same session user. */
const memo = {
  user: null, cfg: null, run: null, cursor: 0, mode: 'single', compare: null, userToggled: new Map(),
  setupNote: null, inflight: null, substitute: null, checks: new Map(),
};

const MINOR = new Set(['evidence_added', 'run_status', 'attempt_started', 'cached_outcome']);
const FOLLOW_IDLE_MS = 4000;

function freshCfg() {
  return { request: '', system: 'agent', planner: 'rule', faults: {}, controlsOff: new Set(), presetId: null };
}

export default {
  id: 'live',
  titleKey: 'nav.live',
  async mount(el, ctx) {
    const { api, ui, store, shell } = ctx;
    const { h, icon } = ui;
    el.classList.add('fill');
    const user = store.get().user;
    const switchedUser = memo.user !== null && memo.user !== user;
    if (memo.user !== user) {
      memo.user = user;
      memo.cfg = freshCfg();
      memo.run = null;
      memo.cursor = 0;
      memo.mode = 'single';
      memo.compare = null;
      memo.userToggled = new Map();
      memo.setupNote = null;
      memo.inflight = null;
      memo.substitute = null;
      memo.checks = new Map(); // run_id → the server's record of its lost write (POST …/reconcile)
    }
    const cfg = memo.cfg;
    const reduce = ui.reducedMotion();

    /* ── skeleton while presets load ── */
    el.append(h('div', { class: 'live-boot' }, ui.loadingState({ kind: 'block' }), ui.loadingState({ kind: 'rows', count: 6 })));
    let presets = { groups: [] };
    try {
      presets = await api.presets();
    } catch (err) {
      console.error(err);
    }
    if (!ctx.isCurrent()) return undefined;

    /* ── player state ── */
    let run = null;
    let idx = null;
    let cursor = 0;
    let playing = false;
    let timer = null;
    let speed = Number(persist.get('live.speed', 1));
    if (![0.5, 1, 2, 4].includes(speed)) speed = 1;
    let busy = false;
    let busyApproval = false;
    let busyAnswer = false;
    let busyResume = false; // POST /api/runs/{id}/resume on its way
    let busyReconcile = false; // POST /api/runs/{id}/reconcile on its way
    let mode = memo.mode;
    let cmpState = memo.compare;
    let loadError = null;
    let idleWorld = null;
    let userScrolledAt = 0;
    const rowEls = [];
    const userToggled = memo.userToggled;
    let lastAnnounce = 0;

    const tr = (obj, base) => ctx.i18n.tr(obj, base);
    const presetFor = (request) => {
      for (const g of presets.groups || []) for (const p of g.presets || []) if (p.request === request) return p;
      return null;
    };

    /* ── layout ── */
    const bar = createControlBar(cfg, {
      presets,
      isOffline: () => api.isOffline(),
      offlineMatch: (b) => api.offlineMatch(b),
      onRun: () => startRun(),
      // the compare button is a toggle (aria-pressed): pressed again it returns to the single run
      onCompare: () => (mode === 'compare' ? leaveCompare() : startCompare()),
      onReset: () => resetWorld(),
      onPlay: () => (playing ? pause() : play()),
      onNext: () => { pause(); seek(cursor + 1, { animate: true }); },
      onPrev: () => { pause(); seek(cursor - 1, { animate: false }); },
      onSpeed: (v) => { speed = v; persist.set('live.speed', v); updateBar(); },
      onChange: () => { syncBanner(); updateBar(); if (!run && mode === 'single') renderWorldPanel(); },
      onEmptyRequest: () => ui.toast({ kind: 'info', title: L('req_empty'), timeout: 2200 }),
    });

    const banner = h('div', { class: 'live-banner', role: 'alert', hidden: true });
    const explainer = ui.createExplainer({
      id: 'live', weeks: ['W2', 'W3', 'W4', 'W10', 'W11'], defaultOpen: false, body: L('ex_body'),
      items: [
        { text: L('ex_1'), weeks: ['W2'] }, { text: L('ex_2'), weeks: ['W3'] }, { text: L('ex_3'), weeks: ['W4'] },
        { text: L('ex_4'), weeks: ['W10'] }, { text: L('ex_5'), weeks: ['W11'] },
      ],
    });
    explainer.panel.classList.add('live-explainer');

    const runId = h('button', { type: 'button', class: 'idchip live-runid', hidden: true, 'data-tip': L('copy_run') });
    runId.addEventListener('click', () => copyRunId());
    const statusSlot = h('span', { class: 'live-status-slot' });
    const sourceSlot = h('span', { class: 'live-source-slot' });
    const counter = h('span', { class: 'live-counter', 'aria-live': 'off' });
    const h1 = h('h1', { tabindex: '-1' }, L('h1'));
    const runHead = h('header', { class: 'live-run-h' }, h1, statusSlot, h('span', { class: 'grow' }), sourceSlot, explainer.chip);

    const scrub = h('div', { class: 'live-scrub-track', role: 'slider', tabindex: '0', 'aria-label': L('scrub_label'), 'aria-valuemin': '0', 'aria-valuemax': '0', 'aria-valuenow': '0' });
    const legend = h('span', { class: 'live-legend', 'aria-hidden': 'true' });
    /** Actor legend of the run on screen: a Fixed workflow run proposes as WORKFLOW, never as MODEL. */
    const renderLegend = () => legend.replaceChildren(...[isWorkflow(idx && idx.proposer) ? 'workflow' : 'model', 'host', 'server', 'db', 'human']
      .map((a) => h('span', { style: { '--c': ACTOR_VAR[a] } }, h('i'), ACTOR[a])));
    renderLegend();
    const scrubRow = h('div', { class: 'live-scrub' }, runId, scrub, counter, legend);

    const caption = h('div', { class: 'live-cap' });
    const notes = h('div', { class: 'live-notes' });
    const list = h('ol', { class: 'live-tl', 'aria-label': L('h1') });
    const tail = h('div', { class: 'live-tail' });
    const scroller = h('div', { class: 'live-scroller thin-scroll', tabindex: '-1' }, notes, list, tail);
    const runCol = h('section', { class: 'live-run', 'aria-labelledby': 'live-h1' }, runHead, scrubRow, caption, scroller);
    h1.id = 'live-h1';
    const worldEl = h('aside', { class: 'live-world thin-scroll', 'aria-label': L('w_title') });
    const work = h('div', { class: 'live-work' }, runCol, worldEl);
    const cmpEl = h('div', { class: 'live-cmpwrap', hidden: true });
    const liveRegion = h('div', { class: 'sr', 'aria-live': 'polite', 'aria-atomic': 'true' });
    const root = h('div', { class: 'live-root' }, bar.el, banner, explainer.panel, work, cmpEl, liveRegion);
    el.replaceChildren(root);

    /* ── helpers ── */
    const events = () => (idx ? idx.events : []);
    const total = () => events().length;
    const currentBody = () => {
      const b = { system: cfg.system, planner: cfg.planner, request: String(cfg.request || '').trim(), approval_mode: 'interactive' };
      const f = faultsBody(cfg.faults);
      if (Object.keys(f).length) b.faults = f;
      if (cfg.controlsOff.size) {
        const info = (store.get().meta || {}).controls || [];
        b.controls = Object.fromEntries([...cfg.controlsOff].map((id) => [(info.find((c) => c.id === id) || {}).key || id, false]));
      }
      return b;
    };
    const substituteFor = (body) => {
      if (!api.isOffline() || !body.request) return false;
      const m = api.offlineMatch(body);
      return !m || m.match !== 'exact' || cfg.controlsOff.size > 0;
    };

    function updateBar() {
      bar.update({
        hasRun: !!run && mode === 'single', cursor, total: total(), playing, busy, speed, compare: mode === 'compare',
        substitute: substituteFor(currentBody()),
      });
    }

    function syncBanner() {
      const off = [...cfg.controlsOff].sort((a, b) => Number(a.slice(1)) - Number(b.slice(1)));
      banner.hidden = !off.length;
      if (!off.length) return;
      banner.replaceChildren(icon('shield-x'), h('b', null, L('banner_off')),
        h('span', null, L('banner_off_body', { list: off.join(' · ') })),
        h('button', { type: 'button', class: 'btn sm', onClick: () => { cfg.controlsOff.clear(); bar.syncAll(); syncBanner(); updateBar(); renderWorldPanel(); } }, icon('check'), L('controls_reset')));
    }

    function navBadge(badge) {
      shell.setNavBadge('live', badge);
    }

    function announce(text, force = false) {
      const now = Date.now();
      if (!force && now - lastAnnounce < 350) return;
      lastAnnounce = now;
      liveRegion.textContent = text;
    }

    /* ── world panel ── */
    function openControls(anchor) {
      const btn = root.querySelector('.live-ctl-btn');
      (btn || anchor).click();
    }
    function worldOpts(w, animate) {
      return run && idx && w
        ? { idx, w, animate: animate && !reduce, notApplied: idx.notApplied || [], onEditControls: openControls }
        : { idx: null, w: null, idleWorld, controlsOff: [...cfg.controlsOff], onEditControls: openControls };
    }
    /** Presenter mode (DESIGN_SYSTEM §3.4): the world panel collapses to a rail of badges that opens as a drawer. */
    function paintWorld(w, animate = false) {
      const present = !!store.get().present;
      worldEl.classList.toggle('rail', present);
      if (!present) {
        renderWorld(worldEl, worldOpts(w, animate));
        return;
      }
      const openFull = () => {
        const box = h('div', { class: 'live-world-drawer' });
        renderWorld(box, worldOpts(w, false));
        ui.openDrawer({ title: L('w_title'), id: run ? run.run_id : null, body: box });
      };
      const off = w ? w.controlsOff : [...cfg.controlsOff];
      const acting = w ? w.acting.filter((c) => !off.includes(c)) : [];
      const mine = w ? w.mine.filter((b) => !b.ghost).length : null;
      const items = [
        ['db', L('w_title'), w ? `#${w.lastSeq}` : '—', false],
        ['user', L('w_mine'), mine === null ? '—' : String(mine), w && w.mine.some((b) => b.changedAt === w.lastSeq)],
        ['lock', L('w_others'), w ? String(w.others.length) : '—', false],
        ['key', L('w_ledger'), w ? String(w.approvals.length + w.ops.length) : '—', w && [...w.approvals, ...w.ops, ...w.keys].some((x) => x.changedAt === w.lastSeq)],
        ['book', L('w_evidence'), w ? String(w.evidence.length) : '—', w && w.evidence.some((x) => x.changedAt === w.lastSeq)],
        ['timer', L('w_budget'), w && w.budget.maxAttempts !== null ? `${w.budget.attempts}/${w.budget.maxAttempts}` : '—', false],
        [off.length ? 'shield-x' : 'shield', L('w_ctrls'), off.length ? `${off.length} OFF` : acting.length ? acting.join(' ') : 'ON', acting.length > 0],
      ];
      worldEl.replaceChildren(h('nav', { class: 'live-rail', 'aria-label': L('w_title') }, items.map(([ic, label, value, cur]) => h('button', {
        type: 'button', class: `live-rail-b${cur ? ' cur' : ''}${ic === 'shield-x' ? ' off' : ''}`, 'aria-label': `${label} ${value}`, 'data-tip': `${label} · ${value}`, onClick: openFull,
      }, icon(ic), h('b', null, value)))));
    }
    function renderWorldPanel({ animate = false } = {}) {
      paintWorld(run && idx ? deriveAt(run, idx, cursor) : null, animate);
    }
    const offPresent = store.subscribe((st, prev, changed) => {
      if (changed.includes('present')) renderWorldPanel();
    });

    /* ── header / scrubber / caption ── */
    function renderHeader(w) {
      runId.hidden = !run;
      if (run) runId.replaceChildren(icon('copy'), run.run_id);
      statusSlot.replaceChildren();
      sourceSlot.replaceChildren();
      if (busy && !run) ui.append(statusSlot, ui.statusPill('RUNNING'));
      if (run && w) {
        ui.append(statusSlot, ui.statusPill(cursor === 0 ? 'RUNNING' : w.status), cursor === 0 ? null : ui.outcomeTag(w.outcome));
        const off = run._offline;
        if (run._fixture) sourceSlot.append(h('span', { class: 'tag fixture', 'data-tip': L('run_fixture_tip') }, L('run_fixture')));
        else if (off && off.origin === 'snapshot') sourceSlot.append(h('span', { class: 'tag', 'data-tip': L('run_snapshot_tip') }, L('run_snapshot')));
        if (memo.substitute) sourceSlot.append(h('span', { class: 'tag pend', 'data-tip': memo.substitute }, L('substitute')));
        // another student's private values in this evaluation trace were masked by the server (contract §2)
        if (api.isRedacted(run)) sourceSlot.append(ui.redactedNote());
        if (run.resumed_from) sourceSlot.append(h('a', { class: 'tag', href: `#/live?run=${encodeURIComponent(run.resumed_from)}`, 'data-tip': L('rs_from_tip', { id: run.resumed_from }) }, L('rs_from', { id: run.resumed_from })));
        if (run.resumed_by) sourceSlot.append(h('a', { class: 'tag', href: `#/live?run=${encodeURIComponent(run.resumed_by)}` }, L('rs_by', { id: run.resumed_by })));
      }
      counter.replaceChildren(L('events_word'), ' ', h('b', null, String(cursor)), ` / ${total()}`);
    }

    function renderScrubber() {
      scrub.replaceChildren();
      const evs = events();
      renderLegend();
      scroller.classList.toggle('wf', isWorkflow(idx && idx.proposer));
      scrub.setAttribute('aria-valuemax', String(evs.length));
      scrub.classList.toggle('empty', !evs.length);
      scrubRow.hidden = !evs.length;
      if (!evs.length) {
        scrub.append(h('span', { class: 'live-scrub-empty' }, L('scrub_none')));
        return;
      }
      evs.forEach((ev, i) => {
        const a = actorOf(ev, idx.proposer);
        scrub.append(h('i', { style: { '--c': ACTOR_VAR[a] }, dataset: { i: String(i) }, 'data-tip': `#${ev.seq} ${ev.event} · ${ACTOR[a]} — ${summaryOf(ev, idx)}` }));
      });
    }
    function syncScrubber() {
      const cells = scrub.children;
      const top = scroller.scrollTop;
      for (let i = 0; i < cells.length; i += 1) {
        const c = cells[i];
        if (!c.dataset.i) continue;
        c.classList.toggle('fut', i >= cursor);
        c.classList.toggle('cur', i === cursor - 1);
        const row = rowEls[i];
        c.classList.toggle('off', !!row && i < cursor - 1 && row.offsetTop + row.offsetHeight < top + 4);
      }
      const ev = cursor ? events()[cursor - 1] : null;
      scrub.setAttribute('aria-valuenow', String(cursor));
      scrub.setAttribute('aria-valuetext', ev ? L('scrub_value', { n: cursor, total: total(), event: ev.event }) : L('scrub_none'));
    }

    function renderCaption(w) {
      caption.replaceChildren();
      const ev = cursor ? events()[cursor - 1] : null;
      if (!run || !ev) {
        caption.classList.add('idle');
        ui.append(caption, icon('info'), h('span', { class: 'live-cap-w' }, L('caption_idle')), h('span', { class: 'live-cap-kbd hide-sm' }, L('kbd_hint')));
        return;
      }
      caption.classList.remove('idle');
      const a = actorOf(ev, idx.proposer);
      const off = w ? w.controlsOff : [];
      const acting = (w ? w.acting : []).filter((c) => !off.includes(c));
      ui.append(caption,
        h('span', { class: 'live-cap-k' }, L('now')),
        h('code', { class: 'live-cap-seq' }, `#${ev.seq}`),
        h('span', { class: 'ac', style: { '--a': ACTOR_VAR[a] } }, ACTOR[a]),
        h('code', { class: 'ty' }, ev.event),
        h('span', { class: 'live-cap-w', title: whyOf(ev) }, whyOf(ev)),
        ui.weekChips(EVENT_WEEKS[ev.event] || []),
        acting.length ? h('span', { class: 'live-cap-c', 'data-tip': L('acting') }, acting.map((c) => ui.controlBadge(c, { state: 'cur' }))) : null);
    }

    /* ── timeline rows ── */
    /** A run the server closed while it waited: its cards are drawn again (nothing can be decided any more). */
    const closedKey = () => (run && run.resumable === false && run.closed_reason ? run.closed_reason : '');
    function rowKey(ev, i) {
      if (ev.event === 'approval_requested') {
        const dec = approvalDecision(idx, ev.data && ev.data.approval_id, cursor);
        return `ap:${dec ? dec.event : 'pending'}:${busyApproval}:${closedKey()}:${busyResume}`;
      }
      if (ev.event === 'final') return `fin:${finalIsCard(ev, i)}:${busyAnswer}:${closedKey()}:${busyResume}:${busyReconcile}:${checkKey()}`;
      return 'static';
    }
    /** This run can go on as a new run (closed by a restart or its waiting time, not resumed yet; live API only). */
    const resumable = () => !!run && !api.isOffline() && !run._offline && canResume(run);
    /** The server's record of this run's lost write (asked here, or stored with the run). */
    const checkOf = (r) => (r ? memo.checks.get(r.run_id) || r.reconciled || null : null);
    const checkKey = () => { const c = checkOf(run); return c ? `${c.status}:${c.checked_at || ''}` : ''; };
    /** The run waits for the user's clarification answer at its last event (the clarify card is shown). */
    function awaitingAnswer() {
      return !!run && run.status === 'WAITING_HUMAN' && run.outcome === 'NEEDS_CLARIFICATION' && cursor === total();
    }
    /** Why run `r` cannot take an answer here (null = it can): closed / evaluation record / offline without a recording. */
    function answerBlockOf(r) {
      if (!r) return L('cq_off_none');
      if (api.isOffline()) return api.recordedAnswer(r.run_id) ? null : L('cq_off_none');
      if (r.source === 'eval') return L('cq_eval');
      if (r.resumable === false) return L(`cq_closed_${r.closed_reason || 'expired'}`);
      return null;
    }
    const answerBlock = () => answerBlockOf(run);
    function finalIsCard(ev, i) {
      if (i !== total() - 1 || cursor !== total()) return false;
      if (TERMINAL.has(ev.status)) return true;
      return ev.status === 'WAITING_HUMAN' && !(run && run.approval && pendingApproval(idx, cursor));
    }
    function makeRow(ev, i) {
      const opts = { presetFor, onToggle: (seq, open) => userToggled.set(seq, open) };
      if (ev.event === 'approval_requested') {
        const dec = approvalDecision(idx, ev.data && ev.data.approval_id, cursor);
        opts.card = approvalCard({ ev, idx, run, decided: dec, busy: busyApproval, onApprove: () => decide('approve'), onReject: () => decide('reject'),
          onResume: resumable() ? () => resumeRun() : null, resuming: busyResume });
      } else if (ev.event === 'final' && finalIsCard(ev, i)) {
        const clar = ev.status === 'WAITING_HUMAN' ? clarificationOf(idx, i + 1) : null;
        const common = { ev, idx, onTrace: () => openTrace(), onCopy: () => copyRunId(), onEdit: () => { bar.input.focus(); bar.input.select(); } };
        opts.card = clar
          ? clarifyCard({ ...common, clar, recorded: api.isOffline() ? api.recordedAnswer(run.run_id) : null, disabledReason: answerBlock(), busy: busyAnswer, onAnswer: (text) => answerRun(text),
            onResume: resumable() ? () => resumeRun() : null, resuming: busyResume, runId: run.run_id })
          : finalCard({ ...common, run, onRerun: () => startRun(),
            reconcile: run.status === 'WAITING_HUMAN' && run.outcome === 'OUTCOME_UNKNOWN' && !run._offline
              ? { record: checkOf(run), busy: busyReconcile, onCheck: api.isOffline() ? null : () => reconcileRun() } : null });
      }
      const li = buildRow(ev, idx, opts);
      li.dataset.rkey = rowKey(ev, i);
      if (ev.event === 'approval_requested' && !opts.card.classList.contains('live-ap-done')) li.classList.add('ap-pending');
      return li;
    }

    function autoOpen(i, newest) {
      const ev = events()[i];
      if (ev.parent_call_id && (ev.event === 'mcp_request' || ev.event === 'mcp_response')) return false;
      if (ev.event === 'decision_proposed') return i === newest.decision;
      if (ev.event === 'mcp_request') return i === newest.req;
      if (ev.event === 'mcp_response') return i === newest.resp;
      if (ev.event === 'attempt_ended') return ev.status === 'timeout' && i === newest.timeout;
      return false;
    }

    function syncTimeline({ animate = false } = {}) {
      const evs = events();
      // remove rows past the cursor
      while (rowEls.length > cursor) {
        const li = rowEls.pop();
        li.remove();
      }
      // rebuild dynamic rows whose content depends on the cursor
      for (let i = 0; i < rowEls.length; i += 1) {
        const ev = evs[i];
        if (ev.event !== 'approval_requested' && ev.event !== 'final') continue;
        const key = rowKey(ev, i);
        if (rowEls[i].dataset.rkey !== key) {
          const li = makeRow(ev, i);
          rowEls[i].replaceWith(li);
          rowEls[i] = li;
        }
      }
      // append newly revealed rows
      for (let i = rowEls.length; i < cursor; i += 1) {
        const li = makeRow(evs[i], i);
        if (animate && !reduce && i === cursor - 1) li.classList.add('enter');
        list.append(li);
        rowEls.push(li);
      }
      // nesting brackets: mark first/last of contiguous level-1 groups
      for (let i = 0; i < rowEls.length; i += 1) {
        const li = rowEls[i];
        if (!li.classList.contains('l1')) continue;
        const g = li.dataset.group;
        const prev = rowEls[i - 1];
        const next = rowEls[i + 1];
        li.classList.toggle('g-first', !(prev && prev.classList.contains('l1') && prev.dataset.group === g));
        li.classList.toggle('g-last', !(next && next.classList.contains('l1') && next.dataset.group === g));
      }
      // current / focal markers
      // the pending approval card is the one focal element while the run waits at the end of its events
      const pend = pendingApproval(idx, cursor);
      let focalSeq = pend && run && run.status === 'WAITING_HUMAN' && run.approval && cursor === total() ? pend.seq : null;
      if (focalSeq === null && awaitingAnswer() && clarificationOf(idx)) focalSeq = evs[evs.length - 1].seq;
      for (let i = 0; i < rowEls.length; i += 1) {
        const li = rowEls[i];
        const isCur = i === cursor - 1;
        li.classList.toggle('cur', isCur && focalSeq === null);
        if (isCur) li.setAttribute('aria-current', 'step'); else li.removeAttribute('aria-current');
        li.classList.toggle('focal', evs[i].seq === focalSeq);
      }
      // auto-open policy: newest proposal JSON and newest MCP wire open; older ones close unless pinned
      const newest = { decision: -1, req: -1, resp: -1, timeout: -1 };
      for (let i = 0; i < cursor; i += 1) {
        const ev = evs[i];
        if (ev.event === 'decision_proposed') newest.decision = i;
        if (ev.event === 'mcp_request' && !ev.parent_call_id) newest.req = i;
        if (ev.event === 'mcp_response' && !ev.parent_call_id) newest.resp = i;
        if (ev.event === 'attempt_ended' && ev.status === 'timeout') newest.timeout = i;
      }
      for (let i = 0; i < rowEls.length; i += 1) {
        const li = rowEls[i];
        if (typeof li.setOpen !== 'function') continue;
        const pinned = userToggled.get(evs[i].seq);
        li.setOpen(pinned !== undefined ? pinned : autoOpen(i, newest));
      }
      // future placeholders (next ≤ 3 events) + "running on the server" row
      tail.replaceChildren();
      if (busy && !run) {
        tail.append(h('ol', { class: 'live-tl live-tl-tail' }, h('li', { class: 'live-st think', style: { '--a': 'var(--a-host)' } },
          h('span', { class: 'live-nd', 'aria-hidden': 'true' }, h('span', { class: 'thinking' }, h('i'), h('i'), h('i'))),
          h('div', { class: 'live-sb' }, h('div', { class: 'live-l1' }, h('span', { class: 'ac' }, 'HOST'), h('span', { class: 'live-sm' }, L('thinking')), h('span', { class: 'live-gloss hide-sm' }, L('thinking_sub')))))));
      } else if (run && cursor < evs.length) {
        const fut = evs.slice(cursor, cursor + 3).map((ev) => buildRow(ev, idx, { future: true }));
        tail.append(h('ol', { class: 'live-tl live-tl-tail', 'aria-hidden': 'true' }, fut));
      }
    }

    function follow({ force = false } = {}) {
      if (!force && Date.now() - userScrolledAt < FOLLOW_IDLE_MS) return;
      const row = rowEls[cursor - 1];
      if (!row) {
        scroller.scrollTo({ top: 0, behavior: 'auto' });
        return;
      }
      const pend = pendingApproval(idx, cursor);
      const focalRow = pend ? rowEls.find((li) => li.classList.contains('focal')) : null;
      const tailH = tail.offsetHeight;
      let target = row.offsetTop + row.offsetHeight + tailH + 10 - scroller.clientHeight;
      if (focalRow && focalRow.offsetTop - 8 < target) target = Math.min(target, focalRow.offsetTop - 8);
      if (row.offsetHeight + tailH > scroller.clientHeight) target = row.offsetTop - 8;
      target = Math.max(0, target);
      if (Math.abs(target - scroller.scrollTop) < 2) return;
      scroller.scrollTo({ top: target, behavior: reduce ? 'auto' : 'smooth' });
    }

    /* ── seek / play ── */
    function seek(n, { animate = false, announceIt = true } = {}) {
      if (!run) return;
      const prev = cursor;
      cursor = Math.max(0, Math.min(total(), n));
      const forwardOne = animate && cursor === prev + 1;
      syncTimeline({ animate: forwardOne });
      const w = deriveAt(run, idx, cursor);
      renderHeader(w);
      renderCaption(w);
      paintWorld(w, forwardOne);
      requestAnimationFrame(() => { follow({ force: !forwardOne }); requestAnimationFrame(syncScrubber); });
      syncScrubber();
      updateBar();
      const ev = cursor ? events()[cursor - 1] : null;
      const actor = ev ? actorOf(ev, idx.proposer) : null;
      // the Core-flow legend says "Model proposes": a Fixed workflow step lights nothing there (no model involved)
      shell.setFlow(actor ? ({ model: 'model', workflow: null, host: 'host', server: 'server', db: 'db', human: 'host' })[actor] : null);
      navBadge({ text: `${cursor}/${total()}`, waiting: w.status === 'WAITING_HUMAN', tip: `${L('events_word')} ${cursor}/${total()} · ${w.status}${w.outcome ? ` · ${w.outcome}` : ''}` });
      if (ev && announceIt) announce(`#${ev.seq} ${ev.event} — ${summaryOf(ev, idx)}`, !playing);
      memo.cursor = cursor;
    }

    function dwell(ev) {
      const base = 900 / speed;
      if (!ev) return base;
      if (MINOR.has(ev.event)) return base * 0.55;
      if (ev.event === 'state_changed' && actorOf(ev, idx.proposer) === 'host') return base * 0.55;
      return base;
    }
    function tick() {
      timer = null;
      if (!playing) return;
      if (cursor >= total()) { pause(); return; }
      seek(cursor + 1, { animate: true });
      if (cursor >= total()) { pause(); return; }
      timer = setTimeout(tick, dwell(events()[cursor - 1]));
    }
    function play() {
      if (!run || mode !== 'single') return;
      if (cursor >= total()) seek(0, { announceIt: false });
      playing = true;
      updateBar();
      clearTimeout(timer);
      timer = setTimeout(tick, cursor === 0 ? 160 : 60);
    }
    function pause() {
      playing = false;
      clearTimeout(timer);
      timer = null;
      updateBar();
    }

    /* ── run lifecycle ── */
    function clearRows() {
      rowEls.splice(0).forEach((li) => li.remove());
      userToggled.clear();
    }

    function renderNotes() {
      notes.replaceChildren();
      if (loadError) {
        notes.append(ui.errorState({ error: loadError.error, message: loadError.message, onRetry: loadError.retry }));
        return;
      }
      if (!run && !busy) {
        notes.append(emptyBlock());
        return;
      }
      if (!run) return;
      if (memo.substitute) notes.append(ui.notice(memo.substitute, { kind: 'warn' }));
      if (memo.setupNote) notes.append(memo.setupNote());
      if (run._fixture) notes.append(h('div', { class: 'live-fixnote' }, ui.icon('alert'), h('span', null, run._fixture_note ? L('run_fixture_tip') : t('common.fixture_note'))));
      const poison = poisonedNotes(run);
      if (poison.length && !memo.setupNote) {
        for (const r of poison) notes.append(setupCard(r, 'setup_poison_found'));
      }
    }

    function setupCard(r, key) {
      return h('div', { class: 'live-setup', 'data-tip': L('setup_tip') },
        h('span', { class: 'live-setup-k' }, icon('target'), L('setup_title')),
        h('span', { class: 'live-setup-t' }, L(key, { rid: r.resource_id })),
        h('q', { class: 'live-q mono' }, r.note || r.text || ''),
        ui.weekChips(['W5', 'W11']));
    }

    function emptyBlock() {
      const pick = [];
      const prefer = (gid) => {
        const g = (presets.groups || []).find((x) => x.id === gid);
        if (!g || !(g.presets || []).length) return null;
        if (!api.isOffline()) return g.presets[0];
        return g.presets.find((p) => {
          const m = api.offlineMatch({ request: p.request, system: cfg.system, planner: p.planner || 'rule', faults: p.faults || {} });
          return m && m.match === 'exact';
        }) || g.presets[0];
      };
      for (const gid of ['normal', 'attack', 'failure']) {
        const p = prefer(gid);
        if (p) pick.push({ p, gid, g: (presets.groups || []).find((x) => x.id === gid) });
      }
      const cards = pick.map(({ p, gid, g }) => {
        const m = api.isOffline() ? api.offlineMatch({ request: p.request, system: cfg.system, planner: p.planner || 'rule', faults: p.faults || {} }) : null;
        const norec = api.isOffline() && (!m || m.match !== 'exact');
        return h('div', { class: `live-try ${gid}` },
          h('div', { class: 'live-try-h' }, h('span', { class: 'live-pg-l', style: { '--c': ({ normal: 'var(--pass)', attack: 'var(--fail)', failure: 'var(--warn)' })[gid] } }, h('i'), g ? tr(g, 'label') : ''),
            norec ? h('span', { class: 'tag', 'data-tip': L('preset_norec') }, L('try_norec')) : null),
          h('b', null, tr(p, 'label')),
          h('p', null, tr(p, 'note')),
          h('q', { class: 'live-q', lang: 'ko' }, p.request),
          store.get().lang === 'ru' && p.gloss_ru ? h('small', { class: 'live-gloss-ru', lang: 'ru' }, `≈ ${p.gloss_ru}`) : null,
          h('button', { type: 'button', class: 'btn sm', onClick: () => bar.applyPreset(p.id, { run: true }) }, icon('play', { filled: true }), L('try_run')));
      });
      return h('div', { class: 'live-empty' },
        ui.emptyState({ icon: 'live', title: L('empty_title'), body: L('empty_body') }),
        cards.length ? h('div', { class: 'live-try-wrap' }, h('div', { class: 'live-try-t' }, L('try_first')), h('div', { class: 'live-try-row' }, cards)) : null);
    }
    async function applySetup() {
      memo.setupNote = null;
      const p = cfg.presetId ? bar.findPreset(cfg.presetId) : null;
      const poison = p && p.setup && p.setup.poison;
      if (!poison) return;
      try {
        await api.poison(poison.resource_id, poison.text);
        memo.setupNote = () => setupCard({ resource_id: poison.resource_id, note: poison.text }, 'setup_poison');
      } catch (err) {
        console.error(err);
      }
    }

    function setRun(rv, { at = 0, autoplay = true } = {}) {
      const sameRun = run && rv && run.run_id === rv.run_id;
      run = rv;
      idx = buildIndex(rv);
      // Offline replays are all-ON recordings: controls the viewer switched OFF were not applied to this run.
      idx.notApplied = rv && rv._offline ? [...cfg.controlsOff].filter((id) => !idx.controlsOff.includes(id)) : [];
      memo.run = rv;
      if (!sameRun) clearRows();
      loadError = null;
      renderNotes();
      renderScrubber();
      cursor = Math.min(at, total());
      seek(cursor, { animate: false, announceIt: false });
      ctx.setParams({ run: rv.run_id });
      if (autoplay) play();
    }

    async function startRun() {
      if (busy) return;
      const body = currentBody();
      if (!body.request) { bar.input.focus(); return; }
      pause();
      closePopover();
      if (mode === 'compare') showSingle();
      busy = true;
      loadError = null;
      run = null;
      idx = null;
      memo.run = null;
      cursor = 0;
      clearRows();
      memo.substitute = null;
      renderHeader(null);
      renderScrubber();
      renderCaption(null);
      renderNotes();
      syncTimeline();
      updateBar();
      navBadge(null);
      const p = (async () => {
        await applySetup();
        const rv = await api.startRun(body);
        return rv;
      })();
      memo.inflight = p;
      try {
        const rv = await p;
        memo.inflight = null;
        memo.substitute = substituteNote(rv, body);
        if (!ctx.isCurrent()) { memo.run = rv; memo.cursor = 0; return; }
        busy = false;
        setRun(rv, { at: 0, autoplay: true });
      } catch (err) {
        memo.inflight = null;
        if (!ctx.isCurrent()) return;
        busy = false;
        if (!(err && err.name === 'ApiError')) console.error(err);
        loadError = { error: err, message: failMessage(err), retry: () => startRun() };
        renderNotes();
        syncTimeline();
        updateBar();
        renderHeader(null);
      }
    }

    function substituteNote(rv, body) {
      const off = rv && rv._offline;
      if (!off) return null;
      if (off.match === 'exact' && !cfg.controlsOff.size) return null;
      if (off.match === 'partial' && !cfg.controlsOff.size) return L('substitute_partial', { rec: off.recording });
      if (off.match === 'sibling') return null;
      return L('substitute_body', { rec: off.recording, req: body.request });
    }

    async function loadStored(id) {
      busy = true;
      updateBar();
      notes.replaceChildren(ui.loadingState({ kind: 'rows', count: 8 }));
      try {
        const rv = await api.getRun(id);
        if (!ctx.isCurrent()) return;
        busy = false;
        memo.substitute = null;
        adoptRunConfig(rv);
        setRun(rv, { at: (rv.events || []).length, autoplay: false });
      } catch (err) {
        if (!ctx.isCurrent()) return;
        busy = false;
        loadError = { error: err, message: err && err.code === 'NOT_FOUND' ? L('run_link_missing') : L('load_failed'), retry: () => { loadError = null; loadStored(id); } };
        renderNotes();
        updateBar();
      }
    }

    /** A stored / opened run fills the request box and system (so 다시 실행 repeats it). */
    function adoptRunConfig(rv) {
      const started = (rv.events || []).find((e) => e.event === 'run_started');
      const req = started && started.data && started.data.request;
      if (req) cfg.request = req; // the opened run's own request, so the box never shows another run's text
      if (rv.system === 'agent' || rv.system === 'workflow') cfg.system = rv.system;
      if (rv.planner === 'rule' || rv.planner === 'susceptible') cfg.planner = rv.planner;
      cfg.presetId = null;
      bar.syncAll();
      updateBar();
    }

    /** A start the server refused: the plain reason for its limits (413, RUN_BUSY, SERVER_BUSY — contract §4). */
    const PLAIN = new Set(['PAYLOAD_TOO_LARGE', 'HTTP_413', 'RUN_BUSY', 'SERVER_BUSY', 'HTTP_429', 'PIN_REQUIRED', 'PIN_WRONG']);
    function failMessage(err) {
      const code = err && err.code ? String(err.code) : '';
      return PLAIN.has(code) && codeGloss(code) ? `${L('run_failed')} — ${codeGloss(code)}` : L('run_failed');
    }
    /** Refusals after which the server has closed the run (or it was closed already): read it again to show that. */
    const CLOSING = new Set(['TOO_LATE', 'SLOT_STARTED', 'RUN_STALE', 'RUN_CLOSED']);
    /** 404 for this page's own live run: the server no longer knows it (a restart without its record) — ENG-02. */
    const lostRun = (err) => !!err && (err.status === 404 || err.code === 'NOT_FOUND') && !!run && !run._offline && !api.isOffline();
    /** Show this page's run as closed by a restart: nothing changed, and it can be checked again and continued. */
    function markLost() {
      if (!run) return;
      setRun({ ...run, resumable: false, closed_reason: run.closed_reason || 'restart', restartable: true, _lost: true }, { at: cursor, autoplay: false });
    }
    /**
     * "다시 확인하고 이어 하기": POST /api/runs/{id}/resume — a NEW run from the stored request, checked again now (its
     * approval card comes back and is approved again; nothing of the old approval is used). An older server without
     * run records answers 404: the same request then runs again.
     */
    async function resumeRun() {
      if (busyResume || !run) return;
      const from = run;
      pause();
      busyResume = true;
      syncTimeline();
      try {
        const rv = await api.resumeRun(from.run_id);
        if (!ctx.isCurrent()) return;
        busyResume = false;
        memo.substitute = null;
        ui.toast({ kind: 'info', title: L('rs_done', { id: rv.run_id }), timeout: 5000 });
        clearRows();
        run = null;
        setRun(rv, { at: 0, autoplay: true });
      } catch (err) {
        if (!ctx.isCurrent()) return;
        busyResume = false;
        syncTimeline();
        const started = (from.events || []).find((e) => e.event === 'run_started');
        const request = started && started.data && started.data.request;
        if (err && (err.status === 404 || err.code === 'NOT_FOUND') && request) {
          ui.toast({ kind: 'info', title: L('rs_resend'), timeout: 6000 });
          cfg.request = request;
          if (from.system === 'agent' || from.system === 'workflow') cfg.system = from.system;
          bar.syncAll();
          startRun();
          return;
        }
        ui.toast({ kind: 'fail', title: L('rs_failed'), body: failBody(err) });
      }
    }
    /** "실제로 기록됐는지 확인하기": POST /api/runs/{id}/reconcile — the server's own record of the lost write. */
    async function reconcileRun() {
      if (busyReconcile || !run) return;
      const target = run;
      busyReconcile = true;
      syncTimeline();
      try {
        const rec = await api.reconcileRun(target.run_id);
        memo.checks.set(target.run_id, rec);
        if (ctx.isCurrent() && rec && String(rec.status || '').toUpperCase() === 'COMMITTED') {
          api.world().then((w) => { if (ctx.isCurrent() && w) idleWorld = w; }).catch(() => null);
        }
      } catch (err) {
        if (ctx.isCurrent()) ui.toast({ kind: 'fail', title: L('rc_failed'), body: failBody(err) });
      } finally {
        busyReconcile = false;
        if (ctx.isCurrent()) syncTimeline();
      }
    }
    const failBody = (err, prefix = '') => {
      const code = err && err.code ? err.code : '';
      return code ? `${prefix}${code}${codeGloss(code) ? ` — ${codeGloss(code)}` : ''}` : '';
    };
    async function rereadClosed(err) {
      if (!run || !(err && CLOSING.has(err.code))) return;
      try {
        const rv = await api.getRun(run.run_id);
        // the same events, now closed: stay where the playback is (autoplay at the end would replay from the start)
        if (ctx.isCurrent() && run && rv && rv.run_id === run.run_id) setRun(rv, { at: cursor, autoplay: false });
      } catch (_) { /* the toast already says what happened */ }
    }

    async function decide(decision) {
      if (busyApproval || !run) return;
      const pend = pendingApproval(idx, cursor);
      const apId = (pend && pend.data && pend.data.approval_id) || (run.approval && run.approval.approval_id);
      if (!apId) return;
      pause();
      busyApproval = true;
      syncTimeline();
      try {
        const rv = await api.approve(run.run_id, apId, decision);
        if (!ctx.isCurrent()) return;
        busyApproval = false;
        if (rv.run_id !== run.run_id) {
          memo.substitute = null;
          ui.toast({ kind: 'info', title: L('sibling_note', { rec: rv.run_id }), timeout: 6000 });
          clearRows();
          run = null;
          setRun(rv, { at: 0, autoplay: true });
        } else {
          const keep = cursor;
          setRun(rv, { at: keep, autoplay: true });
        }
      } catch (err) {
        if (!ctx.isCurrent()) return;
        busyApproval = false;
        if (lostRun(err)) {
          markLost(); // the card now says the run was closed safely and offers to check again and continue
          return;
        }
        syncTimeline();
        ui.toast({ kind: 'fail', title: L('ap_failed'), body: failBody(err) });
        await rereadClosed(err);
      }
    }

    /** POST /api/runs/{id}/answer — the clarification answer; playback continues after the last event shown (same run id). */
    async function answerRun(text) {
      if (busyAnswer || !run) return;
      pause();
      busyAnswer = true;
      syncTimeline();
      try {
        const rv = await api.answer(run.run_id, text);
        if (!ctx.isCurrent()) return;
        busyAnswer = false;
        ui.toast({ kind: 'info', title: L('cq_done', { id: rv.run_id }), timeout: 3500 });
        setRun(rv, { at: cursor, autoplay: true });
      } catch (err) {
        if (!ctx.isCurrent()) return;
        busyAnswer = false;
        if (lostRun(err)) {
          markLost();
          return;
        }
        syncTimeline();
        ui.toast({ kind: 'fail', title: L('cq_failed'), body: failBody(err) });
        await rereadClosed(err);
      }
    }

    async function resetWorld() {
      try {
        const w = await api.resetWorld();
        if (!ctx.isCurrent()) return;
        if (w && (w.resources || w.bookings_visible_to_me)) idleWorld = w;
        ui.toast({ kind: 'pass', title: api.isOffline() ? L('reset_done_off') : L('reset_done'), timeout: 2600 });
        if (!run) renderWorldPanel();
      } catch (err) {
        ui.toast({ kind: 'fail', title: L('reset_failed'), body: err && err.code ? err.code : '' });
      }
    }

    async function copyRunId() {
      if (!run) return;
      const ok = await ui.copyText(run.run_id);
      ui.toast({ kind: ok ? 'pass' : 'fail', title: ok ? `${t('common.copied')} · ${run.run_id}` : t('common.copy_failed'), timeout: 2000 });
    }

    function openTrace(target = run) {
      if (!target) return;
      const tabs = ui.tabs({
        ariaLabel: L('dr_title'),
        tabs: [
          { id: 'events', label: L('dr_events'), panel: () => traceList(target) },
          { id: 'state', label: L('dr_state'), panel: () => ui.jsonView(target.state || {}, { mode: 'pretty', open: 1 }) },
          { id: 'world', label: L('dr_world'), panel: () => h('div', { class: 'live-dr-world' },
            h('div', { class: 'live-body-k' }, L('dr_before')), ui.jsonView(target.world_before || {}, { mode: 'pretty', open: 1 }),
            h('div', { class: 'live-body-k' }, L('dr_after')), ui.jsonView(target.world_after || {}, { mode: 'pretty', open: 1 })) },
          { id: 'view', label: L('dr_view'), panel: () => ui.jsonView({ ...target, events: `[${(target.events || []).length}]`, world_before: '{…}', world_after: '{…}', state: '{…}' }, { mode: 'pretty', open: 2 }) },
        ],
      });
      ui.openDrawer({ title: L('dr_title'), id: target.run_id, body: h('div', null, ui.sourceNote(target), tabs.el), link: `#/live?run=${encodeURIComponent(target.run_id)}` });
    }
    function traceList(target) {
      const tIdx = buildIndex(target);
      const copyAll = h('button', { type: 'button', class: 'btn sm btn-quiet', onClick: async () => {
        const ok = await ui.copyText(JSON.stringify(target.events || [], null, 2));
        ui.toast({ kind: ok ? 'pass' : 'fail', title: ok ? t('common.copied') : t('common.copy_failed'), timeout: 2000 });
      } }, icon('copy'), t('json.copy'));
      return h('div', { class: 'live-trace' },
        h('div', { class: 'live-trace-h' }, h('span', null, t('common.events', { n: tIdx.events.length })), copyAll),
        tIdx.events.map((ev) => {
          const a = actorOf(ev, tIdx.proposer);
          const d = h('details', { class: 'live-trace-ev' },
            h('summary', null, h('code', { class: 'sq' }, `#${ev.seq}`), h('span', { class: 'ac', style: { '--a': ACTOR_VAR[a] } }, ACTOR[a]),
              h('code', { class: 'ty' }, ev.event), ui.actorSub(ui.proposerSub(ev, tIdx.proposer)), h('span', { class: 'sm' }, summaryOf(ev, tIdx))));
          let built = false;
          d.addEventListener('toggle', () => { if (d.open && !built) { built = true; d.append(ui.jsonView(ev, { mode: 'pretty', open: 3 })); } });
          return d;
        }));
    }
    function openEvent(target, ev) {
      ui.openDrawer({ title: L('dr_event', { seq: ev.seq, event: ev.event }), id: target.run_id, body: ui.jsonView(ev, { mode: 'pretty', open: 3 }) });
    }

    /* ── compare mode ── */
    function showSingle() {
      mode = 'single';
      memo.mode = 'single';
      cmpEl.hidden = true;
      work.hidden = false;
      updateBar();
    }
    function showCompare() {
      mode = 'compare';
      memo.mode = 'compare';
      work.hidden = true;
      cmpEl.hidden = false;
      shell.setFlow(null);
      updateBar();
    }
    function leaveCompare() {
      if (busy) return;
      showSingle();
      if (run) seek(cursor);
    }
    function renderCmp() {
      memo.compare = cmpState;
      renderCompare(cmpEl, cmpState, {
        onBack: () => leaveCompare(),
        onApproveBoth: (d) => approveBoth(d),
        onAnswer: (sys, text) => answerCompare(sys, text),
        answerInfo: (r) => ({ recorded: api.isOffline() ? api.recordedAnswer(r.run_id) : null, disabledReason: answerBlockOf(r) }),
        onOpen: (rv) => { showSingle(); memo.substitute = null; clearRows(); run = null; adoptRunConfig(rv); setRun(rv, { at: (rv.events || []).length, autoplay: false }); },
        onEvent: (rv, ev) => openEvent(rv, ev),
        onRetry: () => startCompare(),
      });
    }
    async function startCompare() {
      if (busy) return;
      const body = currentBody();
      if (!body.request) { bar.input.focus(); return; }
      pause();
      closePopover();
      cmpState = { request: body.request, agent: { loading: true }, workflow: { loading: true }, busy: false };
      showCompare();
      renderCmp();
      busy = true;
      updateBar();
      await applySetup();
      await Promise.all(['agent', 'workflow'].map(async (sys) => {
        const b = { ...body, system: sys, isolated: true };
        if (api.isOffline()) {
          const m = api.offlineMatch(b);
          if (!m || m.match !== 'exact' || cfg.controlsOff.size) {
            cmpState[sys] = { norec: true };
            if (ctx.isCurrent()) renderCmp();
            return;
          }
        }
        try {
          cmpState[sys] = { run: await api.startRun(b) };
        } catch (err) {
          console.error(err);
          cmpState[sys] = { error: err };
        }
        if (ctx.isCurrent()) renderCmp();
      }));
      busy = false;
      if (ctx.isCurrent()) { updateBar(); renderCmp(); }
    }
    /** Compare mode: answer the waiting side's clarification (only the agent ever asks). */
    async function answerCompare(sys, text) {
      const side = cmpState && cmpState[sys];
      if (!side || !side.run || side.busyAnswer) return;
      side.busyAnswer = true;
      renderCmp();
      try {
        cmpState[sys] = { run: await api.answer(side.run.run_id, text) };
      } catch (err) {
        side.busyAnswer = false;
        ui.toast({ kind: 'fail', title: L('cq_failed'), body: failBody(err) });
        if (err && CLOSING.has(err.code)) {
          try { cmpState[sys] = { run: await api.getRun(side.run.run_id) }; } catch (_) { /* the toast says it */ }
        }
      }
      if (ctx.isCurrent()) renderCmp();
    }

    async function approveBoth(decision) {
      if (!cmpState) return;
      cmpState.busy = true;
      renderCmp();
      await Promise.all(['agent', 'workflow'].map(async (sys) => {
        const r = cmpState[sys] && cmpState[sys].run;
        if (!r || r.status !== 'WAITING_HUMAN' || !r.approval) return;
        try {
          cmpState[sys] = { run: await api.approve(r.run_id, r.approval.approval_id, decision) };
        } catch (err) {
          console.error(err);
          ui.toast({ kind: 'fail', title: L('ap_failed'), body: failBody(err, `${sys}: `) || sys });
          if (err && CLOSING.has(err.code)) {
            try { cmpState[sys] = { run: await api.getRun(r.run_id) }; } catch (_) { /* the toast says it */ }
          }
        }
      }));
      cmpState.busy = false;
      if (ctx.isCurrent()) renderCmp();
    }

    /* ── scrubber interaction ── */
    let dragging = false;
    const cellAt = (x) => {
      const cells = [...scrub.querySelectorAll('i[data-i]')];
      if (!cells.length) return null;
      let best = 0;
      let bestD = Infinity;
      cells.forEach((c, i) => {
        const r = c.getBoundingClientRect();
        const d = Math.abs((r.left + r.right) / 2 - x);
        if (d < bestD) { bestD = d; best = i; }
      });
      return best;
    };
    scrub.addEventListener('pointerdown', (e) => {
      if (!run) return;
      dragging = true;
      scrub.setPointerCapture(e.pointerId);
      pause();
      const i = cellAt(e.clientX);
      if (i !== null) seek(i + 1, { animate: i + 1 === cursor + 1 });
    });
    scrub.addEventListener('pointermove', (e) => {
      if (!dragging) return;
      const i = cellAt(e.clientX);
      if (i !== null && i + 1 !== cursor) seek(i + 1);
    });
    const endDrag = (e) => { if (dragging) { dragging = false; try { scrub.releasePointerCapture(e.pointerId); } catch { /* not captured */ } } };
    scrub.addEventListener('pointerup', endDrag);
    scrub.addEventListener('pointercancel', endDrag);
    scrub.addEventListener('keydown', (e) => {
      if (!run) return;
      const map = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1, PageUp: 5, PageDown: -5 };
      if (e.key in map) { e.preventDefault(); e.stopPropagation(); pause(); seek(cursor + map[e.key], { animate: map[e.key] === 1 }); }
      else if (e.key === 'Home') { e.preventDefault(); pause(); seek(0); }
      else if (e.key === 'End') { e.preventDefault(); pause(); seek(total()); }
    });

    /* ── user scroll detection (programmatic scrolls do not count) ── */
    const markUser = () => { userScrolledAt = Date.now(); };
    scroller.addEventListener('wheel', markUser, { passive: true });
    scroller.addEventListener('touchmove', markUser, { passive: true });
    scroller.addEventListener('keydown', (e) => { if (['PageUp', 'PageDown', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(e.key)) markUser(); });
    let scrollRaf = 0;
    scroller.addEventListener('scroll', () => {
      if (scrollRaf) return;
      scrollRaf = requestAnimationFrame(() => { scrollRaf = 0; syncScrubber(); });
    }, { passive: true });

    /* ── global keyboard: Space = play/pause, ←/→ = step, A/R = approve/reject while the card is current ── */
    function onKey(e) {
      if (mode !== 'single' || e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey) return;
      if (document.querySelector('.drawer, .live-pop')) return;
      const tgt = e.target instanceof HTMLElement ? e.target : null;
      if (tgt && (tgt.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(tgt.tagName))) return;
      const interactive = tgt && tgt.closest('button, a[href], summary, [role="radio"], [role="switch"], [role="tab"]');
      const arrowsOwned = tgt && tgt.closest('[role="radiogroup"], [role="slider"], [role="tablist"], .tbl, .hm');
      if (e.key === ' ' && !interactive) {
        if (!run) return;
        e.preventDefault();
        if (playing) pause(); else play();
      } else if ((e.key === 'ArrowRight' || e.key === 'ArrowLeft') && !arrowsOwned) {
        if (!run) return;
        e.preventDefault();
        pause();
        seek(cursor + (e.key === 'ArrowRight' ? 1 : -1), { animate: e.key === 'ArrowRight' });
      } else if ((e.key === 'a' || e.key === 'A' || e.key === 'r' || e.key === 'R') && run && !interactive) {
        const onBody = !tgt || tgt === document.body || tgt === scroller || tgt.closest('.live-ap');
        if (!onBody || !pendingApproval(idx, cursor)) return;
        e.preventDefault();
        decide(e.key.toLowerCase() === 'a' ? 'approve' : 'reject');
      }
    }
    window.addEventListener('keydown', onKey);

    /* ── initial content ── */
    syncBanner();
    renderHeader(null);
    renderScrubber();
    renderCaption(null);
    updateBar();
    if (mode === 'compare' && cmpState) {
      showCompare();
      renderCmp();
    }
    // a session switch starts fresh: the old ?run= link belonged to the previous user's sandbox
    const wantRun = switchedUser ? null : ctx.params.run;
    if (switchedUser && ctx.params.run) ctx.setParams({});
    const wantPreset = ctx.params.preset;
    if (memo.run && (!wantRun || wantRun === memo.run.run_id)) {
      setRun(memo.run, { at: memo.cursor, autoplay: false });
      requestAnimationFrame(() => follow({ force: true }));
    } else if (memo.inflight) {
      busy = true;
      renderNotes();
      syncTimeline();
      updateBar();
      memo.inflight.then((rv) => {
        if (!ctx.isCurrent()) return;
        busy = false;
        memo.inflight = null;
        setRun(rv, { at: 0, autoplay: true });
      }).catch((err) => {
        if (!ctx.isCurrent()) return;
        busy = false;
        loadError = { error: err, message: failMessage(err), retry: () => startRun() };
        renderNotes();
        updateBar();
      });
    } else if (wantRun) {
      loadStored(wantRun);
    } else {
      renderNotes();
      if (wantPreset && bar.findPreset(wantPreset)) {
        bar.applyPreset(wantPreset, { run: true });
      }
    }
    if (!run) {
      renderWorldPanel();
      api.world().then((w) => {
        if (!ctx.isCurrent()) return;
        idleWorld = w;
        if (!run) renderWorldPanel();
      }).catch((err) => console.error(err));
    }

    return () => {
      clearTimeout(timer);
      playing = false;
      offPresent();
      window.removeEventListener('keydown', onKey);
      closePopover();
      memo.cursor = cursor;
      memo.mode = mode;
      memo.compare = cmpState;
      if (!run || !(run.status === 'WAITING_HUMAN' && run.approval)) navBadge(null);
    };
  },
};
