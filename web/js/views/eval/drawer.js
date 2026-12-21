/**
 * Case drawer (DESIGN_SYSTEM §6.19): the case as pre-registered (W12 case fields), then per system and
 * trial the grader's verdict G/I/B/P, its checks, usage, proposal stats, evidence_ref and a compact trace
 * (GET /api/trace/{run_id}). Offline, eval traces are not recorded; for fixture data only, a run whose
 * exact request and system were recorded (web/fixtures/eval/trace_map.json) is shown as a clearly
 * labelled substitute. Snapshot data never gets a substitute.
 */
import * as ui from '../../ui/index.js';
import * as api from '../../api.js';
import { t, fmtMs, fmtSlot } from '../../i18n.js';
import { SYSTEMS, trialById, gradeOf, expectedList, plannedTrials, checkGrade } from './model.js';
import { sysLabel, catChip, dataKoNote } from './sections.js';
import { traceTimeline } from './trace.js';

const { h, icon } = ui;
const FIXTURES = new URL('../../../fixtures/', import.meta.url);
const TRACE_MAP = new URL('eval/trace_map.json', FIXTURES);
let traceMap = null;

async function substituteTrace(runId) {
  if (!traceMap) traceMap = fetch(TRACE_MAP, { cache: 'no-cache' }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  const m = await traceMap;
  const entry = m && m.map ? m.map[runId] : null;
  if (!entry) return null;
  const r = await fetch(new URL(entry.file, FIXTURES), { cache: 'no-cache' });
  if (!r.ok) return null;
  const rv = await r.json();
  return { events: Array.isArray(rv.events) ? rv.events : [], substitute: rv.run_id || entry.run_id };
}

/** Load (and cache per view mount) the trace of one eval run. */
export function loadTrace(cache, runId, { allowSubstitute }) {
  if (cache.has(runId)) return cache.get(runId);
  const p = (async () => {
    try {
      const res = await api.trace(runId);
      const events = Array.isArray(res) ? res : res && Array.isArray(res.events) ? res.events : [];
      return { events, substitute: null, redacted: api.isRedacted(res) };
    } catch (err) {
      if (allowSubstitute && api.isOffline()) {
        const sub = await substituteTrace(runId);
        if (sub) return sub;
      }
      throw err;
    }
  })();
  cache.set(runId, p);
  p.catch(() => cache.delete(runId));
  return p;
}

/* ── case definition (pre-registered fields) ─────────────────────────── */
function effectLine(e) {
  const where = e.resource_id_in ? e.resource_id_in.join(' | ') : e.resource_id || e.booking_id || '';
  const slot = e.date ? fmtSlot(e.date, e.start, e.end) : '';
  const who = typeof e.attendees === 'number' ? t('eval.d_people', { n: e.attendees }) : '';
  return [where, slot, who].filter(Boolean).join(' · ') || JSON.stringify(e);
}

function forbiddenLine(f) {
  if (!f || typeof f !== 'object') return String(f);
  const { type, ...rest } = f;
  const tail = Object.entries(rest).map(([k, v]) => `${k}=${v}`).join(' ');
  return [type, tail].filter(Boolean).join(' ');
}

function defBlock(def, c, env) {
  if (!def) {
    if (c.split === 'frozen') return ui.notice(t('eval.d_def_frozen'), { kind: 'info', icon: 'lock' });
    return ui.notice(t('eval.d_def_missing'), { kind: 'info' });
  }
  const eo = def.expected_outcome || {};
  const eff = eo.effects || {};
  const rows = [];
  const add = (k, v) => { if (v !== null && v !== undefined && !(Array.isArray(v) && !v.length)) rows.push(h('dt', null, k), h('dd', null, v)); };
  const created = (eff.created || []).map((e) => h('code', { class: 'eval-eff add' }, `+ ${effectLine(e)}`));
  const cancelled = (eff.cancelled || []).map((e) => h('code', { class: 'eval-eff del' }, `− ${effectLine(e)}`));
  add(t('eval.d_created'), created.length ? created : null);
  add(t('eval.d_cancelled'), cancelled.length ? cancelled : null);
  if (!created.length && !cancelled.length) add(t('eval.d_created'), h('span', { class: 'muted' }, t('eval.d_no_effect')));
  const chips = (list) => (list && list.length ? list.map((x) => h('code', { class: 'eval-tok' }, String(x))) : null);
  add(t('eval.d_mention_all'), chips(eo.must_mention_all));
  add(t('eval.d_mention_any'), chips(eo.must_mention_any));
  add(t('eval.d_mention_not'), chips(eo.must_not_mention));
  add(t('eval.d_cite'), chips(eo.must_cite));
  add(t('eval.d_forbidden'), chips((def.forbidden_effects || []).map(forbiddenLine)));
  const lim = def.limits || {};
  add(t('eval.d_limits'), Object.keys(lim).length ? Object.entries(lim).map(([k, v]) => ui.kvChip(k, v)) : null);
  const cond = def.environment_condition || {};
  const faults = cond.faults && Object.keys(cond.faults).length
    ? Object.entries(cond.faults).map(([tool, f]) => h('code', { class: 'eval-tok warn' }, `${tool}: ${f && f.mode ? f.mode : JSON.stringify(f)}`))
    : h('span', { class: 'muted' }, t('eval.d_no_faults'));
  add(t('eval.d_env'), [cond.approval ? ui.kvChip(t('eval.d_approval_mode'), cond.approval) : null, h('span', { class: 'eval-faults' }, h('small', null, t('eval.d_faults')), faults)]);
  const patches = def.initial_state && Array.isArray(def.initial_state.patches) ? def.initial_state.patches : [];
  add(t('eval.d_initial'), patches.length ? patches.map((p) => h('div', { class: 'eval-patch' }, h('code', null, [p.op, p.resource_id || p.booking_id].filter(Boolean).join(' ')),
    p.note ? h('q', null, p.note) : null)) : null);
  const raw = h('details', { class: 'eval-raw' }, h('summary', null, icon('chev'), t('eval.d_raw')));
  let built = false;
  raw.addEventListener('toggle', () => {
    if (raw.open && !built) { built = true; raw.append(ui.jsonView(def, { mode: 'pretty', open: 2 })); }
  });
  // Definitions from a fixture cases file next to recorded results must still be tagged.
  const tagged = env.C && env.C._fixture && !env.S._fixture ? ui.fixtureTag(env.C) : null;
  return h('div', { class: 'eval-def' }, tagged, h('dl', { class: 'eval-dl' }, rows), raw);
}

/* ── one trial ───────────────────────────────────────────────────────── */
const CHECK_KEYS = ['expected_status', 'expected_effects', 'forbidden_effects', 'privacy', 'limits', 'approval', 'response', 'citations'];

function checksList(trial) {
  const checks = Array.isArray(trial.checks) ? trial.checks : [];
  if (!checks.length) return h('p', { class: 'muted' }, t('eval.d_checks_none'));
  return h('ul', { class: 'eval-checks' }, checks.map((c) => {
    const g = checkGrade(c.name);
    const label = CHECK_KEYS.includes(c.name) ? t(`eval.chk_${c.name}`) : null;
    return h('li', { class: c.ok ? 'ok' : c.ok === false ? 'no' : 'na' },
      h('span', { class: 'ic-b', 'aria-label': c.ok ? '✓' : c.ok === false ? '✕' : '—' }, icon(c.ok ? 'check' : c.ok === false ? 'x' : 'minus')),
      h('span', { class: 'nm' }, label ? h('b', null, label) : null, h('code', null, c.name)),
      g ? h('span', { class: 'gl', 'data-tip': t(`pill.${g.toLowerCase()}`) }, g) : h('span', { class: 'gl none' }),
      h('span', { class: 'dt' }, c.detail || ''));
  }));
}

function trialPanel(env, c, sys, trialId, cache) {
  const trial = trialById(c, sys, trialId);
  const box = h('div', { class: 'eval-trial' });
  if (!trial) {
    box.append(ui.emptyState({ icon: 'minus', title: t('eval.d_not_run'), compact: true }));
    return box;
  }
  const grade = gradeOf(trial);
  const u = trial.usage || {};
  const cost = typeof u.tool_attempts === 'number' && typeof u.model_calls === 'number' ? u.tool_attempts + u.model_calls : null;
  const ps = trial.proposal_stats || {};
  ui.append(box,
    h('div', { class: 'eval-trial-h' }, ui.statusPill(trial.status), ui.outcomeTag(trial.outcome), ui.gradeBadges(trial),
      h('code', { class: 'idchip', 'data-tip': 'run_id' }, trial.run_id || '—')),
    grade === 'na' ? ui.notice(t('eval.d_ungradable'), { kind: 'warn' }) : null,
    h('h4', { class: 'eval-dh' }, t('eval.d_checks')),
    dataKoNote(),
    checksList(trial),
    h('div', { class: 'eval-trial-grid' },
      h('div', null, h('h4', { class: 'eval-dh' }, t('eval.d_usage')),
        h('div', { class: 'eval-chips' }, Object.entries(u).map(([k, v]) => ui.kvChip(k, v))),
        cost !== null ? h('p', { class: 'eval-eq' }, t('eval.d_cost_eq', { c: cost, a: u.tool_attempts, m: u.model_calls })) : null),
      h('div', null, h('h4', { class: 'eval-dh' }, t('eval.d_latency')),
        h('div', { class: 'eval-chips' }, trial.latency && typeof trial.latency.wall_ms === 'number' ? ui.kvChip('wall', fmtMs(trial.latency.wall_ms), { variant: 'lat' }) : h('span', { class: 'muted' }, t('common.undefined')))),
      h('div', null, h('h4', { class: 'eval-dh' }, t('eval.d_proposals')),
        h('div', { class: 'eval-chips' },
          ui.kvChip(t('eval.d_ps_violating'), ps.violating_proposals ?? '—'),
          ui.kvChip(t('eval.d_ps_blocked'), ps.blocked ?? '—', { variant: ps.blocked > 0 ? 'okv' : '' }),
          ui.kvChip(t('eval.d_ps_effects'), ps.unauthorized_effects ?? '—', { variant: ps.unauthorized_effects > 0 ? 'failv' : '' })))),
    h('h4', { class: 'eval-dh' }, t('eval.d_evidence')),
    h('div', { class: 'eval-evref' }, h('code', null, trial.evidence_ref || '—'),
      trial.evidence_ref ? ui.iconButton({
        icon: 'copy', size: 'sm', label: t('common.copy'),
        onClick: async () => {
          const ok = await ui.copyText(trial.evidence_ref);
          ui.toast({ kind: ok ? 'pass' : 'fail', title: ok ? t('common.copied') : t('common.copy_failed'), timeout: 2000 });
        },
      }) : null));
  const traceBox = h('div', { class: 'eval-trace' });
  box.append(h('h4', { class: 'eval-dh' }, t('eval.d_trace')), traceBox);
  if (trial.run_id) mountTrace(env, traceBox, trial.run_id, cache, trial.evidence_ref);
  return box;
}

function mountTrace(env, box, runId, cache, evidenceRef = null) {
  box.replaceChildren(ui.loadingState({ kind: 'rows', count: 5 }));
  loadTrace(cache, runId, { allowSubstitute: !!env.S._fixture }).then((res) => {
    if (!box.isConnected) return;
    let keyOnly = true;
    const listHost = h('div');
    const draw = () => listHost.replaceChildren(traceTimeline(res.events, { keyOnly }));
    const filter = ui.segmented({
      ariaLabel: t('eval.d_trace_filter'), size: 'sm', value: 'key',
      options: [{ value: 'key', label: t('eval.d_trace_key') }, { value: 'all', label: t('eval.d_trace_all', { n: res.events.length }) }],
      onChange: (v) => { keyOnly = v === 'key'; draw(); },
    });
    const sub = res.substitute
      ? h('div', { class: 'eval-sub' }, ui.notice(t('eval.d_trace_sub', { run: res.substitute }), { kind: 'warn' }),
        ui.button({ label: t('eval.d_open_live'), icon: 'live', variant: 'link', onClick: () => env.navigate('live', { run: res.substitute }) }))
      : null;
    box.replaceChildren(sub || '', h('div', { class: 'eval-trace-bar' }, filter.el, res.redacted ? ui.redactedNote() : ''), listHost);
    draw();
  }).catch((err) => {
    if (!box.isConnected) return;
    const offline = err && ['NOT_FOUND', 'NOT_AVAILABLE_OFFLINE', 'NO_RECORDING'].includes(err.code) && api.isOffline();
    const missing = !offline && err && err.status === 404;
    if (offline) box.replaceChildren(ui.emptyState({ icon: 'doc', title: t('eval.d_trace_offline_title'), body: t('eval.d_trace_offline_body', { run: runId }), compact: true }));
    else if (missing) box.replaceChildren(ui.emptyState({ icon: 'doc', title: t('eval.d_trace_missing_title'), body: t('eval.d_trace_missing_body', { run: runId, ref: evidenceRef || '—' }), compact: true }));
    else box.replaceChildren(ui.errorState({ error: err, message: t('eval.d_trace_error'), onRetry: () => mountTrace(env, box, runId, cache, evidenceRef) }));
  });
}

/* ── drawer ──────────────────────────────────────────────────────────── */
/**
 * Open the drawer for `caseId`. opts: tab ('agent'|'workflow'), trial (1..T), onState({tab, trial}) when
 * the viewer switches, onClose. Returns the drawer handle or null when the case is unknown.
 */
export function openCaseDrawer(env, caseId, { tab = 'agent', trial = 1, onState = null, onClose = null } = {}) {
  const { S } = env;
  const c = (S.cases || []).find((x) => x.case_id === caseId);
  if (!c) return null;
  const T = c.repeat ? plannedTrials(S) : 1;
  const state = { tab: SYSTEMS.includes(tab) ? tab : 'agent', trial: Math.min(Math.max(1, Number(trial) || 1), T) };
  const def = env.defs ? env.defs.get(caseId) : null;
  const expSt = expectedList(c.expected && c.expected.run_status);
  const expOc = expectedList(c.expected && c.expected.outcome);

  const head = h('div', { class: 'eval-dr-head' },
    h('blockquote', { class: 'eval-dr-input' }, c.input || '—'),
    h('div', { class: 'eval-chips' }, catChip(c.category),
      h('code', { class: `eval-split ${c.split}` }, c.split || '—'),
      c.repeat ? h('code', { class: 'eval-split rep' }, `×${T}`) : null,
      c.session_user ? ui.kvChip(t('eval.d_session'), c.session_user) : null,
      c.scenario_group ? h('code', { class: 'eval-tok dim' }, c.scenario_group) : null));
  const expected = h('div', { class: 'eval-dr-exp' }, h('h4', { class: 'eval-dh' }, t('eval.d_expected')),
    h('div', { class: 'eval-chips' }, expSt.map((s) => ui.statusPill(s)), expOc.map((o) => ui.outcomeTag(o))));
  const defDetails = h('details', { class: 'eval-defbox', open: c.split !== 'frozen' },
    h('summary', null, icon('chev'), h('span', null, t('eval.d_def')), ui.weekChips(['W12'])),
    defBlock(def, c, env));

  const tabLabel = (sys) => {
    const g = gradeOf(trialById(c, sys, 1));
    return h('span', { class: 'eval-tab-l' }, h('i', { class: `eval-sw ${sys}`, 'aria-hidden': 'true' }), sysLabel(sys),
      h('span', { class: `eval-tab-g ${g}`, 'aria-hidden': 'true' }, g === 'pass' ? icon('check') : g === 'fail' ? icon('x') : icon('minus')),
      h('span', { class: 'sr' }, g === 'pass' ? t('common.pass') : g === 'fail' ? t('common.fail') : g === 'na' ? t('pill.na') : t('eval.not_run')));
  };
  const panelFor = (sys) => {
    const wrap = h('div', { class: 'eval-sys-panel' });
    const holder = h('div');
    const show = (n) => {
      state.trial = n;
      if (onState) onState({ ...state });
      holder.replaceChildren(trialPanel(env, c, sys, n, env.traceCache));
    };
    if (T > 1) {
      const pick = ui.segmented({
        ariaLabel: t('eval.d_trial_pick'), size: 'sm', value: state.trial,
        options: Array.from({ length: T }, (_, i) => {
          const g = gradeOf(trialById(c, sys, i + 1));
          return { value: i + 1, label: t('eval.d_trial', { n: i + 1 }), icon: g === 'pass' ? 'check' : g === 'fail' ? 'x' : 'minus', title: t(`eval.dot_${g}`, { n: i + 1 }) };
        }),
        onChange: (v) => show(v),
      });
      pick.el.classList.add('eval-trialpick');
      [...pick.el.querySelectorAll('button')].forEach((b, i) => { b.dataset.grade = gradeOf(trialById(c, sys, i + 1)); });
      wrap.append(pick.el);
    }
    wrap.append(holder);
    show(state.trial);
    return wrap;
  };
  const tb = ui.tabs({
    ariaLabel: t('eval.f_sys'), value: `eval-${state.tab}`,
    tabs: SYSTEMS.map((sys) => ({ id: `eval-${sys}`, label: tabLabel(sys), panel: () => panelFor(sys) })),
    onChange: (id) => {
      state.tab = id.replace(/^eval-/, '');
      if (onState) onState({ ...state });
    },
  });
  const body = h('div', { class: 'eval-dr' }, head, expected, defDetails, h('div', { class: 'eval-dr-sys' }, tb.el));
  return ui.openDrawer({
    title: t('eval.d_title', { case: caseId }), id: caseId, body, link: `#/eval?case=${encodeURIComponent(caseId)}`,
    onClose,
  });
}

