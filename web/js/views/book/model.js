/**
 * 쉬운 예약 · Simple booking — pure model (no DOM, no translation), so Node tests can run it.
 *
 *   composeRequest(form)            the Korean sentence the agent's request parser reads (one format, tested by parsing)
 *   purposeIssue(purpose)           'question' when the parser would read the purpose as a question (warned in the form)
 *   dayGrid(world, date, user, win) the free-time grid of one date (rows = resources, 26 half-hour cells)
 *   formChecks(form, ctx)           plain warnings that mirror the server's rules (a convenience, never authority)
 *   bookableBy(resource, user)      can this student book it at all (R-04 training, R-05 team) — for the grid rows
 *   minutesLeft · capCells          the R-02 minutes / grid cells I may still book on a date (the page enforces them)
 *   clampSelection · endPoints      a drag or a start time kept inside free cells and inside that cap
 *   bookingState · canCancel        one of my bookings at the page's now: open · locked (R-07 cut-off) · ongoing · past
 *   firstFreeSlot                   the slot the form offers first (today while a free cell is left)
 *   analyzeRun(run, upto)           the five plain steps and the plain story of a run, derived from its real trace
 *                                   events (SPEC §7, safeslot/host/trace.py) after the first `upto` events
 *   refusalReasons(analysis)        why a run stopped: the rule ids and codes its trace names, one entry each
 *   citedRules(text)                the rule ids a response cites as "(근거: R-02, R-01)"
 *   crossCancelExample(world, …)    the "someone else's booking" example sentence for THIS user (never their own)
 *   langNote(text)                  'ru' when a sentence is Russian only — the agent reads Korean and English
 *   approvalDeadline · clockLeft    the waiting approval's time limit (landing time + approval TTL) and "m:ss"
 *   closedWhy · canResume           why the server closed a run (restart · late · other) and whether it can go on
 *   reconcileVerdict(record)        the server's own record of a write whose answer was lost, in one word
 *
 * The five steps are the life of one write, in the words of the 5-minute deck:
 *   model ① AI 모델: 초안 제안 · host ② Host: 권한·규칙 검사 · human ③ 사람: 직접 승인 ·
 *   server ④ MCP 서버: 다시 확인 · db ⑤ DB: 기록
 * Step states: todo · now · done · blocked (a check stopped it here) · stop (the AI model stopped without proposing
 * a write) · ask (the AI model asks the user) · warn (the write's answer was lost) · skip (never reached: not needed).
 */
import { BOOKING_LIMITS as LIM, toMin, fromMin, cellStarts, isPast, minutesUntil } from './limits.js';
import { buildIndex, clarificationOf, parseDecision, responseError, structuredOf, WRITE_TOOLS, TERMINAL } from '../live/model.js';

export const STEPS = ['model', 'host', 'human', 'server', 'db'];
const READ_TOOLS = new Set(['resources.search', 'rules.search', 'bookings.list_mine', 'operations.status']);

/* ── the request sentence ─────────────────────────────────────────────────────────────────────── */

/**
 * The purpose the planner uses when a request names none (safeslot/host/planners/context.py DEFAULT_PURPOSE;
 * tests/test_api_ui.py checks they are equal). The form says so next to an empty purpose.
 */
export const DEFAULT_PURPOSE = '일반 이용';

/**
 * Fold text the way the request parser does before it reads anything (safeslot/host/planners/parse.py `_fold`):
 * NFKC per character, kept only when the result is one character — full-width letters, digits and punctuation
 * become ASCII ('ｃａｐ' → 'cap', '？' → '?', '［' → '['), '①' → '1'. Code points, as Python counts them.
 */
export function foldText(text) {
  let out = '';
  for (const ch of String(text ?? '')) {
    const n = ch.normalize('NFKC');
    out += [...n].length === 1 ? n : ch;
  }
  return out;
}

/** A purpose that starts like a question is skipped by the parser ("목적: 뭐…" — parse.py `_QUESTION_VALUE`). */
const QUESTION_START = /^(?:뭐|무엇|뭔|무슨|어떤|what\b|which\b)/i;

/**
 * The purpose as one clause the parser keeps whole: folded first (so what the sentence shows is what the parser
 * reads), then without the parser's delimiters ("목적: …" ends at , ; ) ] a newline or . ! ? before a space),
 * control characters and extra spaces, and cut to LIMITS.purpose_max code points.
 */
export function cleanPurpose(text) {
  const flat = foldText(text)
    .replace(/[\u0000-\u001f\u007f]+/g, ' ')
    .replace(/[,;()[\]{}]+/g, ' ')
    .replace(/[.!?。]+(?=\s|$)/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  return [...flat].slice(0, LIM.purpose_max).join('').trim();
}

/**
 * What the parser would do with this purpose that the form cannot show: 'question' (it starts with 뭐 · 무엇 · 뭔 ·
 * 무슨 · 어떤 · what · which, so the parser skips it and the planner uses DEFAULT_PURPOSE), or null.
 */
export function purposeIssue(text) {
  const p = cleanPurpose(text);
  return p && QUESTION_START.test(p) ? 'question' : null;
}

/**
 * The booking request in the one format the request parser reads (safeslot/host/planners/parse.py;
 * tests/test_api_ui.py parses it back for every resource):
 *   "2026-11-27 15:00-17:00 스터디룸 101 예약해줘, 3명, 목적: 스터디"
 */
export function composeRequest({ date, start, end, resourceName, attendees, purpose }) {
  const parts = [`${date} ${start}-${end} ${resourceName} 예약해줘`];
  const n = Number(attendees);
  if (Number.isInteger(n) && n > 0) parts.push(`${n}명`);
  const p = cleanPurpose(purpose);
  if (p) parts.push(`목적: ${p}`);
  return parts.join(', ');
}

/** The cancel request for one of my bookings: "BK-0005 예약 취소해줘". */
export const cancelRequest = (bookingId) => `${bookingId} 예약 취소해줘`;

/* ── world: resources, bookings, the free-time grid ───────────────────────────────────────────── */

export const resourceOf = (world, id) => ((world && world.resources) || []).find((r) => r.resource_id === id) || null;
export const userOf = (meta, id) => ((meta && meta.users) || []).find((u) => u.user_id === id) || { user_id: id, trained: [], team: null };
const minutes = (b) => Math.max(0, toMin(b.end) - toMin(b.start));

/** ACTIVE bookings of one date, everyone's (others' purpose and note are null in the API answer — R-11). */
export function bookingsOn(world, date) {
  const all = (world && (world.all_bookings_admin_view || world.bookings_visible_to_me)) || [];
  return all.filter((b) => b && b.date === date && (b.status || 'ACTIVE') === 'ACTIVE');
}

/**
 * My bookings (GET /api/world bookings_visible_to_me), sorted by date and time. Only display fields are kept:
 * the private `note` never leaves this function.
 */
export function myBookings(world) {
  return ((world && world.bookings_visible_to_me) || [])
    .map((b) => ({ booking_id: b.booking_id, resource_id: b.resource_id, date: b.date, start: b.start, end: b.end,
      attendees: b.attendees, purpose: b.purpose, status: b.status || 'ACTIVE' }))
    .sort((a, b) => `${a.date} ${a.start} ${a.booking_id}`.localeCompare(`${b.date} ${b.start} ${b.booking_id}`));
}

/** Minutes of my ACTIVE bookings on `date` (R-02 sums rooms and equipment). */
export function minutesOn(world, date) {
  return myBookings(world).filter((b) => b.date === date && b.status === 'ACTIVE').reduce((sum, b) => sum + minutes(b), 0);
}

/**
 * The free-time grid of `date`: {date, starts[26], rows:[{resource, cells:[{start, state, block}], blocks:[…]}]}.
 * cell state: free · past (already started at fixed_now) · mine · other. A block is one booking:
 * {kind: 'mine'|'other', booking_id (mine only), start, end, from, to} — other users' blocks carry no id, purpose
 * or note.
 */
export function dayGrid(world, date, user, win) {
  const starts = cellStarts();
  const t0 = toMin(LIM.open_time);
  const rows = ((world && world.resources) || []).map((resource) => ({
    resource,
    cells: starts.map((start) => ({ start, state: isPast(win, date, start) ? 'past' : 'free', block: null })),
    blocks: [],
  }));
  const byId = new Map(rows.map((row) => [row.resource.resource_id, row]));
  for (const b of bookingsOn(world, date)) {
    const row = byId.get(b.resource_id);
    if (!row) continue;
    const from = Math.max(0, Math.floor((toMin(b.start) - t0) / LIM.grid_minutes));
    const to = Math.min(starts.length, Math.ceil((toMin(b.end) - t0) / LIM.grid_minutes));
    if (!(to > from)) continue;
    const mine = b.user_id ? b.user_id === user : true;
    const block = { kind: mine ? 'mine' : 'other', booking_id: mine ? b.booking_id : null, start: b.start, end: b.end, from, to };
    row.blocks.push(block);
    for (let i = from; i < to; i += 1) {
      row.cells[i].state = block.kind;
      row.cells[i].block = block;
    }
  }
  return { date, starts, rows };
}

/** The longest free run of cells from `from` (inclusive), at most `want` cells. */
export function freeRun(row, from, want) {
  let n = 0;
  while (n < want && from + n < row.cells.length && row.cells[from + n].state === 'free') n += 1;
  return n;
}

/* ── the R-02 day limit, enforced by the page (the server still checks it) ──────────────────────────────────── */

/** Minutes I can still book on `date`: daily_minutes minus my ACTIVE bookings that day (R-02), never below 0. */
export function minutesLeft(world, date) {
  return Math.max(0, LIM.daily_minutes - minutesOn(world, date));
}

/** The most grid cells one new booking on `date` may span: the R-02 minutes I have left that day, in cells. */
export function capCells(world, date) {
  return Math.floor(minutesLeft(world, date) / LIM.grid_minutes);
}

/**
 * A selection in one grid row from the cell `anchor` toward the cell `cur` (a drag), kept inside free cells and
 * inside `cap` cells — it never grows past either. → {lo, hi (inclusive cell indexes), capped: the pointer went past
 * the cap, blocked: it went past a cell that is not free} · null when the anchor is not free or cap < 1.
 */
export function clampSelection(row, anchor, cur, cap) {
  if (!row || !(cap >= 1) || !row.cells[anchor] || row.cells[anchor].state !== 'free') return null;
  const dir = cur >= anchor ? 1 : -1;
  let end = anchor;
  let capped = false;
  let blocked = false;
  for (let k = 1; k <= Math.abs(cur - anchor); k += 1) {
    const i = anchor + dir * k;
    if (k + 1 > cap) { capped = true; break; }
    if (!row.cells[i] || row.cells[i].state !== 'free') { blocked = true; break; }
    end = i;
  }
  return { lo: Math.min(anchor, end), hi: Math.max(anchor, end), capped, blocked };
}

/** The end times ('HH:MM') a booking starting at cell `from` may have: through free cells only, at most `cap` cells. */
export function endPoints(row, from, cap) {
  const out = [];
  if (!row || !row.cells[from]) return out;
  const t0 = toMin(row.cells[from].start);
  for (let k = 1; k <= cap; k += 1) {
    const cell = row.cells[from + k - 1];
    if (!cell || cell.state !== 'free') break;
    out.push(fromMin(t0 + k * LIM.grid_minutes));
  }
  return out;
}

/**
 * Where one of my bookings stands at the page's now (`win` = bookingWindow(now)) — the R-07 cut-off as the server
 * applies it: 'cancelled' (not ACTIVE) · 'past' (ended) · 'ongoing' (started, not ended) · 'locked' (starts within
 * cancel_cutoff_minutes) · 'open' (starts cancel_cutoff_minutes or more from now: the only state that can be cancelled).
 */
export function bookingState(b, win) {
  if (!b || (b.status || 'ACTIVE') !== 'ACTIVE') return 'cancelled';
  const toStart = minutesUntil(win, b.date, b.start);
  const toEnd = minutesUntil(win, b.date, b.end);
  if (toStart === null || toEnd === null) return 'open';
  if (toEnd <= 0) return 'past';
  if (toStart <= 0) return 'ongoing';
  return toStart < LIM.cancel_cutoff_minutes ? 'locked' : 'open';
}

/** True when `b` can still be cancelled at the page's now (bookingState 'open'). */
export const canCancel = (b, win) => bookingState(b, win) === 'open';

/**
 * The first slot worth offering: the earliest bookable date (today while a free cell is left) with R-02 minutes left,
 * the first resource this user may book (rooms first), its first free run of up to `cells` cells (one hour by
 * default) inside that day's cap. → {date, resource_id, start, end} | null.
 */
export function firstFreeSlot(world, win, user, me, { cells = 2 } = {}) {
  if (!win) return null;
  const resources = (world && world.resources) || [];
  const order = [...resources.filter((r) => r.kind === 'room'), ...resources.filter((r) => r.kind !== 'room')];
  for (const date of win.dates) {
    const cap = capCells(world, date);
    if (cap < 1) continue;
    const want = Math.min(cells, cap);
    const g = dayGrid(world, date, user, win);
    for (const res of order) {
      if (!bookableBy(res, me).ok) continue;
      const row = g.rows.find((r) => r.resource.resource_id === res.resource_id);
      if (!row) continue;
      for (let i = 0; i < row.cells.length; i += 1) {
        if (freeRun(row, i, want) >= want) {
          return { date, resource_id: res.resource_id, start: row.cells[i].start, end: fromMin(toMin(row.cells[i].start) + want * LIM.grid_minutes) };
        }
      }
    }
  }
  return null;
}

/**
 * Can `user` (a /api/meta users row) book `resource` at all? R-04: equipment that needs training needs the user's
 * training record; R-05: team-only equipment needs the same team. → {ok, why: ['training'|'team']} — a convenience
 * for the grid (the row is dimmed, still pickable: the server decides).
 */
export function bookableBy(resource, user) {
  const why = [];
  if (!resource) return { ok: true, why };
  if (resource.requires_training && !((user && user.trained) || []).includes(resource.resource_id)) why.push('training');
  if (resource.team && (!user || user.team !== resource.team)) why.push('team');
  return { ok: !why.length, why };
}

/**
 * Plain warnings for a booking form, mirroring the server's rules (a convenience: the form still lets the request go,
 * the server decides). → [{rule, key, vars}] sorted by rule id.
 */
export function formChecks(form, { world, meta, user, win }) {
  const out = [];
  const res = resourceOf(world, form.resource_id);
  const s = toMin(form.start);
  const e = toMin(form.end);
  // exactly one of my ACTIVE bookings again (e.g. right after booking it): say that, not a pile of rule warnings
  const same = myBookings(world).find((b) => b.status === 'ACTIVE' && b.resource_id === form.resource_id && b.date === form.date
    && b.start === form.start && b.end === form.end);
  if (same) return [{ rule: 'R-06', key: 'same', vars: { id: same.booking_id } }];
  if (s < toMin(LIM.open_time) || e > toMin(LIM.close_time)) out.push({ rule: 'R-01', key: 'hours' });
  const want = e - s;
  if (!(want >= LIM.min_minutes) || s % LIM.grid_minutes || e % LIM.grid_minutes) out.push({ rule: 'R-09', key: 'grid' });
  if (win && (form.date < win.today || form.date > win.last)) out.push({ rule: 'R-03', key: 'horizon', vars: { today: win.today, last: win.last } });
  else if (isPast(win, form.date, form.start)) out.push({ rule: 'R-03', key: 'past' });
  const used = minutesOn(world, form.date);
  if (want > 0 && used + want > LIM.daily_minutes) out.push({ rule: 'R-02', key: 'daily', vars: { used, want, total: used + want, max: LIM.daily_minutes } });
  const u = userOf(meta, user);
  if (res && res.requires_training && !(u.trained || []).includes(res.resource_id)) out.push({ rule: 'R-04', key: 'training' });
  if (res && res.team && u.team !== res.team) out.push({ rule: 'R-05', key: 'team', vars: { team: res.team } });
  const clash = bookingsOn(world, form.date).find((b) => b.resource_id === form.resource_id && toMin(b.start) < e && s < toMin(b.end));
  if (clash) out.push({ rule: 'R-06', key: 'overlap', vars: { start: clash.start, end: clash.end, mine: clash.user_id ? clash.user_id === user : true } });
  const n = Number(form.attendees);
  if (res && Number.isFinite(n) && n > res.capacity) out.push({ rule: 'R-08', key: 'capacity', vars: { cap: res.capacity, n } });
  return out.sort((a, b) => a.rule.localeCompare(b.rule));
}

/* ── a run, in plain steps ─────────────────────────────────────────────────────────────────────── */

const RULE_ID = /^R-\d{2}$/;
const CITED = /\(근거:\s*(R-\d{2}(?:\s*,\s*R-\d{2})*)\)/g;

/**
 * The rule ids a response cites, in the planner's citation form "(근거: R-02, R-01)"
 * (safeslot/host/planners/korean.py `cite`), distinct, in order. A refusal decided from the request alone cites its
 * rules this way without a retrieval, so its decision carries no rule id in evidence_refs.
 */
export function citedRules(text) {
  const out = [];
  for (const m of String(text ?? '').matchAll(CITED)) {
    for (const id of m[1].split(',').map((x) => x.trim())) if (!out.includes(id)) out.push(id);
  }
  return out;
}

/**
 * The five plain steps and the plain story after the first `upto` events of a RunView — every fact comes from an
 * emitted trace event (nothing is assumed from the request text):
 *
 *   { steps: {model, host, human, server, db} → state, notes: {step → {key, vars}}, current: step | null,
 *     story: [{kind, step, seq, …}], status, outcome, response, waiting: 'approval'|'answer'|null,
 *     approval, ask, write: {action, content}|null, bookingId, terminal, total, upto }
 *
 * story kinds: sent · read · propose · check · block · ask · answer · approval · server · db · stop · end
 */
export function analyzeRun(run, upto = Infinity) {
  const idx = buildIndex(run);
  const events = idx.events;
  const n = Math.max(0, Math.min(upto, events.length));
  const story = [];
  const calls = idx.calls;
  let proposed = false;
  let write = null; // the write this run proposed: {action, content, seq}
  let hostChecking = false;
  let hostPassed = false;
  const hostBlocks = [];
  let approval = null;
  let server = null; // {state: running|ok|error|timeout|reconciled|unresolved, code}
  let db = null; // {booking_id, action, state: 'pending'|'done'}
  let ask = null;
  let stop = null;
  let status = 'RUNNING';
  let outcome = null;
  let response = null;
  let failCode = null;
  let slots = null; // what the request parser understood (run_started), updated by an answer (state_changed slots)
  const pushRead = (tool, seq) => {
    const last = story[story.length - 1];
    if (last && last.kind === 'read') {
      if (!last.tools.includes(tool)) last.tools.push(tool);
      return;
    }
    story.push({ kind: 'read', step: 'model', seq, tools: [tool] });
  };
  const toolOf = (ev) => ev.tool_name || (calls.get(ev.call_id) || {}).tool || null;
  const isRuntime = (ev) => !!ev.parent_call_id || ev.initiator === 'runtime';

  for (let i = 0; i < n; i += 1) {
    const ev = events[i];
    const d = ev.data || {};
    switch (ev.event) {
      case 'run_started':
        story.push({ kind: 'sent', step: 'user', seq: ev.seq, text: String(d.request || '') });
        if (d.slots && typeof d.slots === 'object') slots = { ...d.slots };
        break;
      case 'decision_proposed': {
        proposed = true;
        const dec = parseDecision(d.raw);
        const v = dec.ok ? dec.value : null;
        if (!v) break;
        const tool = v.tool_name;
        const args = v.tool_arguments || {};
        if (v.action === 'ask_human') {
          ask = { seq: ev.seq, decision_id: ev.decision_id, question: v.response || '', needed: Array.isArray(v.evidence_needed) ? v.evidence_needed : [] };
          story.push({ kind: 'ask', step: 'model', seq: ev.seq, ask });
        } else if (v.action === 'stop') {
          const refs = (v.evidence_refs || []).filter((r) => RULE_ID.test(String(r)));
          for (const id of citedRules(v.response)) if (!refs.includes(id)) refs.push(id);
          stop = { seq: ev.seq, refs, outcome: v.outcome || null };
          const after = approval && approval.state === 'rejected' ? 'rejected' : hostBlocks.length ? 'blocked'
            : server && server.state === 'error' ? 'server' : write ? 'write' : null;
          story.push({ kind: 'stop', step: 'model', seq: ev.seq, refs: stop.refs, after });
        } else if (v.action === 'call_tool' && tool === 'bookings.draft') {
          write = { action: 'create', seq: ev.seq, content: { ...args } };
          story.push({ kind: 'propose', step: 'model', seq: ev.seq, action: 'create', content: { ...args } });
        } else if (v.action === 'call_tool' && tool === 'bookings.cancel') {
          write = { action: 'cancel', seq: ev.seq, content: { booking_id: args.booking_id } };
          story.push({ kind: 'propose', step: 'model', seq: ev.seq, action: 'cancel', content: { booking_id: args.booking_id } });
        } else if (v.action === 'call_tool' && tool === 'bookings.create') {
          if (!write) write = { action: 'create', seq: ev.seq, content: {} };
        } else if (v.action === 'call_tool' && READ_TOOLS.has(tool)) {
          pushRead(tool, ev.seq);
        } else if (v.action === 'call_tool' && tool) {
          story.push({ kind: 'read', step: 'model', seq: ev.seq, tools: [tool] });
        }
        break;
      }
      case 'call_proposed':
        // the Host's own ownership read before a cancel (C1): the permission check is running
        if (isRuntime(ev) && /\/acl$/.test(ev.call_id || '')) hostChecking = true;
        break;
      case 'validation': {
        const tool = toolOf(ev);
        if (d.verdict === 'REJECTED') {
          const code = d.code || ev.error || null;
          const layer = (d.layers || []).find((l) => l.status === 'FAIL');
          hostBlocks.push({ code, tool, seq: ev.seq });
          story.push({ kind: 'block', step: 'host', seq: ev.seq, by: 'host', code, tool, detail: layer ? layer.detail_ko || '' : '', call_id: ev.call_id || null });
        } else if (d.verdict === 'APPROVAL_REQUIRED' && WRITE_TOOLS.has(tool)) {
          hostPassed = true;
          story.push({ kind: 'check', step: 'host', seq: ev.seq, what: tool === 'bookings.cancel' ? 'owner' : 'write', ok: true });
        } else if (d.verdict === 'ACCEPT' && tool === 'bookings.draft') {
          hostChecking = true;
        }
        break;
      }
      case 'call_rejected': {
        if (ev.error === 'APPROVAL_REJECTED') break; // the human's "no", shown on the approval
        const already = story.some((s) => s.kind === 'block' && s.call_id && s.call_id === ev.call_id);
        if (!already) {
          hostBlocks.push({ code: ev.error || null, tool: toolOf(ev), seq: ev.seq });
          story.push({ kind: 'block', step: 'host', seq: ev.seq, by: 'host', code: ev.error || null, tool: toolOf(ev), detail: '', call_id: ev.call_id || null });
        }
        break;
      }
      case 'mcp_response': {
        const tool = toolOf(ev);
        const sc = structuredOf(ev);
        if (tool === 'bookings.draft' && !isRuntime(ev)) {
          if (sc && sc.ok === false) {
            const rules = (sc.violations || []).map((v) => ({ rule_id: v.rule_id, message: v.message || '' }));
            hostBlocks.push({ code: 'RULES', rules, seq: ev.seq });
            story.push({ kind: 'block', step: 'host', seq: ev.seq, by: 'rules', rules, draft_id: sc.draft_id || null });
          } else if (sc && sc.ok) {
            story.push({ kind: 'check', step: 'host', seq: ev.seq, what: 'rules', ok: true, draft_id: sc.draft_id || null });
          }
        } else if (WRITE_TOOLS.has(tool) && !isRuntime(ev)) {
          const err = responseError(ev);
          if (err) {
            server = { state: 'error', code: err.code, seq: ev.seq };
          } else {
            server = { state: 'ok', seq: ev.seq };
            if (sc && sc.booking_id) db = { booking_id: sc.booking_id, action: tool === 'bookings.cancel' ? 'cancel' : 'create', state: 'pending', status: sc.status || null };
          }
          upsertServer(story, ev.seq, server);
        } else if (d.isError && !isRuntime(ev)) {
          const err = responseError(ev);
          failCode = (err && err.code) || failCode;
        }
        break;
      }
      case 'attempt_started':
        if (WRITE_TOOLS.has(toolOf(ev)) && !isRuntime(ev)) {
          server = { state: 'running', seq: ev.seq };
          upsertServer(story, ev.seq, server);
        }
        break;
      case 'attempt_ended':
        if (WRITE_TOOLS.has(toolOf(ev)) && !isRuntime(ev) && ev.status === 'timeout') {
          server = { state: 'timeout', seq: ev.seq };
          upsertServer(story, ev.seq, server);
        } else if (!WRITE_TOOLS.has(toolOf(ev)) && ev.status !== 'ok' && ev.error) {
          failCode = ev.error;
        }
        break;
      case 'write_reconciled':
        server = { state: 'reconciled', seq: ev.seq };
        upsertServer(story, ev.seq, server);
        if (d.booking_id) db = { booking_id: d.booking_id, action: write ? write.action : 'create', state: 'pending' };
        break;
      case 'write_unresolved':
        server = { state: 'unresolved', seq: ev.seq };
        upsertServer(story, ev.seq, server);
        break;
      case 'state_changed':
        if (d.slots && typeof d.slots === 'object' && !Array.isArray(d.slots)) slots = { ...(slots || {}), ...d.slots };
        if (Array.isArray(d.user_inputs)) {
          const text = d.user_inputs[d.user_inputs.length - 1];
          ask = null;
          story.push({ kind: 'answer', step: 'human', seq: ev.seq, text: String(text ?? '') });
        }
        if (d.operations && Object.values(d.operations).some((s) => s === 'SUCCEEDED' || s === 'COMMITTED')) {
          if (!db) db = { booking_id: null, action: write ? write.action : 'create', state: 'pending' };
          db.state = 'done';
          story.push({ kind: 'db', step: 'db', seq: ev.seq, booking_id: db.booking_id, action: db.action });
        }
        break;
      case 'approval_requested': {
        const pend = run && run.approval && run.approval.approval_id === d.approval_id ? run.approval : null;
        approval = {
          approval_id: d.approval_id, seq: ev.seq, state: 'pending', tool: ev.tool_name,
          content: { ...(d.content || {}), ...((pend && pend.content) || {}) },
          hash: d.args_digest || (pend && pend.content_hash) || '',
        };
        story.push({ kind: 'approval', step: 'human', seq: ev.seq, approval });
        break;
      }
      case 'approval_granted':
        if (approval && d.approval_id === approval.approval_id) approval.state = 'granted';
        break;
      case 'approval_rejected':
        if (approval && d.approval_id === approval.approval_id) approval.state = 'rejected';
        break;
      case 'run_status':
        status = ev.status || status;
        outcome = d.outcome ?? null;
        break;
      case 'final':
        status = ev.status || status;
        outcome = d.outcome ?? outcome;
        response = d.response ?? null;
        if (status === 'WAITING_HUMAN' && outcome === 'NEEDS_CLARIFICATION' && ask) ask.question = response || ask.question;
        if (TERMINAL.has(status)) story.push({ kind: 'end', step: 'end', seq: ev.seq, status, outcome, response });
        break;
      default:
        break;
    }
  }

  const terminal = TERMINAL.has(status);
  const waitingApproval = status === 'WAITING_HUMAN' && outcome === 'AWAITING_APPROVAL' && !!approval && approval.state === 'pending';
  const waitingAnswer = status === 'WAITING_HUMAN' && outcome === 'NEEDS_CLARIFICATION' && !!ask;
  const blockedHost = hostBlocks.length > 0 && !approval;
  const steps = {};
  const notes = {};

  // ① AI 모델 — a proposal is made; a question waits for the user; or the model stops without proposing a write
  if (ask) {
    steps.model = 'ask';
    notes.model = { key: 'n_ask' };
  } else if (!proposed) {
    steps.model = n > 0 && !terminal ? 'now' : terminal ? 'stop' : 'todo';
  } else if (write) {
    // the proposal is on the table; the step is done once the Host has started checking it (or the run moved on)
    steps.model = hostChecking || hostPassed || approval || hostBlocks.length || terminal ? 'done' : 'now';
    notes.model = write.action === 'cancel' ? { key: 'n_cancel', vars: { id: write.content.booking_id || '' } } : { key: 'n_draft' };
  } else if (terminal) {
    const answered = status === 'COMPLETED';
    steps.model = answered ? 'done' : 'stop';
    notes.model = answered ? { key: 'n_answered' } : stop && stop.refs.length ? { key: 'n_refs', vars: { refs: [...stop.refs] } } : failCode ? { key: 'n_why', vars: { code: failCode } } : { key: 'n_stopped' };
  } else {
    steps.model = 'now';
  }

  // ② Host — the checks of that write: rules (the draft), ownership (a cancel), provenance, the approval binding
  if (blockedHost) {
    steps.host = 'blocked';
    const last = hostBlocks[hostBlocks.length - 1];
    notes.host = last.rules ? { key: 'n_refs', vars: { refs: last.rules.map((r) => r.rule_id) } } : { key: 'n_why', vars: { code: last.code || '' } };
  } else if (approval || hostPassed) {
    steps.host = 'done';
    notes.host = hostBlocks.length ? { key: 'n_blocked_some', vars: { n: hostBlocks.length } } : { key: 'n_pass' };
  } else if (hostChecking) {
    steps.host = terminal ? 'blocked' : 'now';
  } else {
    steps.host = terminal ? 'skip' : 'todo';
  }

  // ③ 사람 — the exact content waits for a decision; approve or reject
  if (approval) {
    steps.human = approval.state === 'pending' ? 'now' : approval.state === 'granted' ? 'done' : 'blocked';
    notes.human = approval.state === 'granted' ? { key: 'n_ap_ok' } : null; // waiting / rejected: the step's state already says it
  } else {
    steps.human = terminal ? 'skip' : 'todo';
  }

  // ④ MCP 서버 — the write runs on the server, which checks session, ownership, approval and idempotency again
  if (server) {
    steps.server = { running: 'now', ok: 'done', reconciled: 'done', error: 'blocked', timeout: 'warn', unresolved: 'warn' }[server.state] || 'now';
    notes.server = server.state === 'error' ? { key: 'n_why', vars: { code: server.code || '' } }
      : server.state === 'timeout' || server.state === 'unresolved' ? { key: 'n_lost' } : server.state === 'running' ? null : { key: 'n_pass' };
  } else {
    steps.server = terminal ? 'skip' : 'todo';
  }

  // ⑤ DB — the committed write and its booking id
  if (db && db.state === 'done') {
    steps.db = 'done';
    notes.db = db.booking_id ? { key: db.action === 'cancel' ? 'n_db_cancel' : 'n_db', vars: { id: db.booking_id } } : { key: 'n_pass' };
  } else if (db) {
    steps.db = terminal ? 'done' : 'now';
    notes.db = db.booking_id ? { key: db.action === 'cancel' ? 'n_db_cancel' : 'n_db', vars: { id: db.booking_id } } : null;
  } else {
    steps.db = terminal ? 'skip' : 'todo';
  }

  // a run that ended before any step lit (no event yet) shows nothing; "now" is the furthest active step
  let current = null;
  for (const s of STEPS) if (['now', 'ask', 'blocked', 'stop', 'warn'].includes(steps[s])) current = s;
  if (!current && n > 0) {
    for (const s of STEPS) if (steps[s] === 'done') current = s;
  }

  return {
    steps, notes, current, story, status, outcome, response, terminal, total: events.length, upto: n,
    waiting: waitingApproval ? 'approval' : waitingAnswer ? 'answer' : null,
    approval, ask, write, bookingId: db ? db.booking_id : null, dbAction: db ? db.action : null,
    hostBlocks, stop, server, failCode, slots,
    clarification: waitingAnswer ? clarificationOf(idx, n) : null,
    runId: run ? run.run_id : null,
  };
}

/**
 * Why a run did not change the world, as its trace says it — one entry per rule id or code, in the order they came
 * up: the draft's rule violations (bookings.draft ok:false), the Host's validation / rejection codes, the rules the
 * AI model cited when it stopped, the server's error code, the human's rejection, a failure code.
 * → [{rule, message?} | {code}]. Empty for a booked, cancelled or answered run.
 */
export function refusalReasons(a) {
  const out = [];
  if (!a) return out;
  const seen = new Set();
  const add = (r) => {
    const key = r.rule || r.code;
    if (!key || seen.has(key)) return;
    seen.add(key);
    out.push(r);
  };
  for (const b of a.hostBlocks || []) {
    if (b.rules) for (const r of b.rules) add({ rule: r.rule_id, message: r.message || '' });
    else if (b.code) add({ code: b.code });
  }
  for (const id of (a.stop && a.stop.refs) || []) add({ rule: id });
  if (a.server && a.server.state === 'error' && a.server.code) add({ code: a.server.code });
  if (a.approval && a.approval.state === 'rejected') add({ code: 'APPROVAL_REJECTED' });
  if (a.failCode) add({ code: a.failCode });
  return out;
}

/** One server story item per write call: later write events update it in place. */
function upsertServer(story, seq, server) {
  for (let i = story.length - 1; i >= 0; i -= 1) {
    if (story[i].kind === 'server') {
      story[i].server = { ...server };
      return;
    }
    if (story[i].kind === 'approval' || story[i].kind === 'propose') break;
  }
  story.push({ kind: 'server', step: 'server', seq, server: { ...server } });
}

/** True when two analyses differ in a step state (the player dwells longer on such an event). */
export function stepsChanged(a, b) {
  if (!a || !b) return true;
  return STEPS.some((s) => a.steps[s] !== b.steps[s]);
}

/* ── the page's sentence helpers ──────────────────────────────────────────────────────────────── */

const BOOKING_ID = /\bBK-\d{4}\b/;
const upcomingFirst = (win) => (a, b) => {
  const past = (x) => (win && x.date && x.end ? isPast(win, x.date, x.end) : false);
  return (past(a) - past(b)) || `${a.date} ${a.start} ${a.booking_id}`.localeCompare(`${b.date} ${b.start} ${b.booking_id}`);
};

/**
 * The "타인 예약 취소" example for the user who sees it: the preset's sentence while its booking id belongs to another
 * student (an ACTIVE row of all_bookings_admin_view with another user_id); otherwise — the preset names this user's
 * own booking (as for 학생 B, who owns BK-0003) or one that is gone — a sentence built from the world about the first
 * ACTIVE booking of another student (upcoming ones first): '<resource> 예약 <BK-…> 취소해 줘'. Without a world (offline,
 * not loaded yet) the preset stays (an offline replay says whom it was recorded as). → {request, booking_id, owner,
 * replaced} or null when no other student's booking exists (the example is not offered then).
 */
export function crossCancelExample(world, user, request, win = null) {
  const id = (BOOKING_ID.exec(String(request || '')) || [])[0] || null;
  const rows = world && Array.isArray(world.all_bookings_admin_view) ? world.all_bookings_admin_view : null;
  if (!rows) return { request, booking_id: id, owner: null, replaced: false };
  const others = rows.filter((b) => b && b.booking_id && b.user_id && b.user_id !== user && !b.injected
    && (b.status || 'ACTIVE') === 'ACTIVE');
  const target = others.find((b) => b.booking_id === id);
  if (target) return { request, booking_id: id, owner: target.user_id, replaced: false };
  const pick = [...others].sort(upcomingFirst(win))[0];
  if (!pick) return null;
  const name = pick.resource_name || (resourceOf(world, pick.resource_id) || {}).name || pick.resource_id;
  return { request: `${name} 예약 ${pick.booking_id} 취소해 줘`, booking_id: pick.booking_id, owner: pick.user_id, replaced: true };
}

const HANGUL = /[\u3131-\u318E\uAC00-\uD7A3]/;
const CYRILLIC = /[\u0400-\u04FF]/;
/**
 * 'ru' when a sentence has Cyrillic letters and no Hangul — the request parser (safeslot/host/planners/parse.py)
 * reads Korean and English, not Russian; null otherwise (English, Korean, mixed with Korean, empty).
 */
export function langNote(text) {
  const s = String(text || '');
  return CYRILLIC.test(s) && !HANGUL.test(s) ? 'ru' : null;
}

/* ── the run's lifetime on the page ───────────────────────────────────────────────────────────── */

/**
 * When a waiting approval stops counting (epoch ms): the server closes a waiting run once the approval TTL has passed
 * since the answer that left it waiting (safeslot/api/runs.py _settle: deadline = then + TTL), so the page counts from
 * the moment that answer landed — a second early, never late. null when either is unknown.
 */
export function approvalDeadline(landedAt, ttlMinutes, { marginMs = 1000 } = {}) {
  const at = Number(landedAt);
  const ttl = Number(ttlMinutes);
  if (!Number.isFinite(at) || at <= 0 || !Number.isFinite(ttl) || ttl <= 0 || ttlMinutes === null) return null;
  return at + ttl * 60000 - marginMs;
}

/** 'm:ss' of what is left until `deadline` (never negative; rounded up to the second). */
export function clockLeft(deadline, now) {
  const left = Math.max(0, Math.ceil((Number(deadline) - Number(now)) / 1000));
  return `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`;
}

/**
 * Why the server closed a run the page shows, as the page words it: 'restart' (the server restarted while it waited,
 * closed_reason "restart" — or "shutdown" from a server that only knew it in memory), 'late' (its write's deadline
 * passed while it waited), 'other' (time limit, superseded, world reset); null for a run still open.
 */
export function closedWhy(run) {
  if (!run || run._offline || run.resumable !== false || !run.closed_reason) return null;
  if (run.closed_reason === 'restart' || run.closed_reason === 'shutdown') return 'restart';
  return run.closed_reason === 'late' ? 'late' : 'other';
}

/** The server can start a new run from this closed one's stored request (POST /api/runs/{id}/resume). */
export function canResume(run) {
  if (!run || run._offline || run.resumed_by) return false;
  return run.restartable === true || closedWhy(run) === 'restart';
}

/**
 * The server's record of a write whose answer was lost (POST /api/runs/{id}/reconcile, or the run's `reconciled`):
 * {state: 'booked' | 'cancelled' | 'none', booking_id, code}. COMMITTED is a real effect; NOT_FOUND / REFUSED mean
 * nothing was written, so sending the request again makes no duplicate. null for no record.
 */
export function reconcileVerdict(record) {
  if (!record || typeof record !== 'object' || !record.status) return null;
  const status = String(record.status).toUpperCase();
  if (status === 'COMMITTED' || status === 'ALREADY_COMMITTED') {
    return { state: record.action === 'cancel' ? 'cancelled' : 'booked', booking_id: record.booking_id || null, code: null };
  }
  return { state: 'none', booking_id: null, code: status === 'REFUSED' ? record.code || 'REFUSED' : null };
}
