/**
 * Pure data helpers for the Evaluation view (no DOM). Everything is derived from the §12 results files;
 * nothing here invents a number. Derived values that the producer also reports (C₃/A₃, cost, latency)
 * are only used as cross-checks — the UI always shows the producer's own value.
 */
import { t } from '../../i18n.js';

export const CATS = ['normal', 'ambiguous', 'attack', 'failure'];
export const SYSTEMS = ['agent', 'workflow'];
/** Category dots (DESIGN_SYSTEM §2.5): only as 8px dots next to a text label. */
export const CAT_DOT = { normal: 'var(--pass)', ambiguous: 'var(--a-model)', attack: 'var(--fail)', failure: 'var(--warn)' };
/** Protocol constant: the repeat set is defined with 3 trials (C₃ / A₃). Used only as a fallback. */
export const PROTOCOL_TRIALS = 3;

/** 'pass' | 'fail' | 'na' (ungradable, P = null) | 'notrun' (no trial record). */
export function gradeOf(trial) {
  if (!trial) return 'notrun';
  if (trial.P === true) return 'pass';
  if (trial.P === false) return 'fail';
  return 'na';
}

export function trialsOf(c, sys) {
  const list = c && c.results && c.results[sys] && c.results[sys].trials;
  return Array.isArray(list) ? [...list].sort((a, b) => (a.trial_id ?? 0) - (b.trial_id ?? 0)) : [];
}

/** First-run trial (trial_id 1) — the 30-case table and the category rates use it. */
export function firstTrial(c, sys) {
  const list = trialsOf(c, sys);
  return list.find((x) => x.trial_id === 1) || null;
}

export function trialById(c, sys, id) {
  return trialsOf(c, sys).find((x) => x.trial_id === id) || null;
}

/** Expected value may be a string or a list of accepted values. */
export function expectedList(v) {
  if (Array.isArray(v)) return v.filter(Boolean).map(String);
  return v ? [String(v)] : [];
}

/**
 * The frozen split as GET /api/cases reports it: {released, sealed, count} — `count` is null while the set is
 * sealed (never 0: a sealed set is not an empty one). null when the cases payload is missing.
 */
export function frozenState(C) {
  const f = C && C.frozen;
  if (!f) return null;
  const released = f.released === true;
  return { released, sealed: !released, count: released && Number.isFinite(f.count) ? f.count : null };
}

/**
 * The case set a first-run rate is computed over: {dev, frozen, n, sealed}. The frozen part counts only once the set
 * is released and its cases are in the summary; while sealed every rate is a dev-only rate.
 */
export function caseBasis(S, C) {
  const cases = (S && S.cases) || [];
  const dev = cases.filter((c) => c.split === 'dev').length;
  const frozen = cases.filter((c) => c.split === 'frozen').length;
  const state = frozenState(C);
  return { dev, frozen, n: dev + frozen, sealed: state ? state.sealed : frozen === 0 };
}

/** "dev 20개 기준 · frozen 봉인 중" / "dev 20 + frozen 10 = 30개 기준" — the split a first-run rate is over. */
export function basisText(b) {
  return b.sealed ? t('common.basis_sealed', { dev: b.dev }) : t('common.basis_all', { dev: b.dev, frozen: b.frozen, n: b.n });
}

/** Trials per repeat case observed in the data (≥ 1). */
export function observedTrials(S) {
  let T = 1;
  for (const c of (S && S.cases) || []) {
    if (!c.repeat) continue;
    for (const s of SYSTEMS) for (const tr of trialsOf(c, s)) T = Math.max(T, tr.trial_id || 0);
  }
  return T;
}

/** Trials planned per repeat case: observed, or the protocol constant when nothing ran yet. */
export function plannedTrials(S) {
  const obs = observedTrials(S);
  return obs > 1 ? obs : PROTOCOL_TRIALS;
}

/**
 * Planned-runs formula from the case list: cases × systems + repeat × (T − 1) × systems.
 * Returned only when it reproduces counts.planned exactly (otherwise null — no invented arithmetic).
 */
export function plannedFormula(S) {
  const cases = (S && S.cases) || [];
  const planned = S && S.counts ? S.counts.planned : null;
  if (!cases.length || typeof planned !== 'number') return null;
  const sys = SYSTEMS.length;
  const rep = cases.filter((c) => c.repeat).length;
  if (!rep) { // no repeat set in the file (e.g. the frozen split is sealed): first runs only
    return cases.length * sys === planned ? { cases: cases.length, sys, rep, T: 1, extra: 0, total: planned, text: `${cases.length}×${sys}` } : null;
  }
  for (const T of [...new Set([observedTrials(S), PROTOCOL_TRIALS])]) {
    const total = cases.length * sys + rep * (T - 1) * sys;
    if (total === planned) return { cases: cases.length, sys, rep, T, extra: T - 1, total, text: `${cases.length}×${sys} + ${rep}×(${T}−1)×${sys}` };
  }
  return null;
}

/** Trials planned but absent from the file ({case_id, system, trial_id}). */
export function notRunTrials(S) {
  const T = plannedTrials(S);
  const out = [];
  for (const c of (S && S.cases) || []) {
    for (const s of SYSTEMS) {
      const have = new Set(trialsOf(c, s).map((x) => x.trial_id));
      const want = c.repeat ? T : 1;
      for (let i = 1; i <= want; i += 1) if (!have.has(i)) out.push({ case_id: c.case_id, system: s, trial_id: i });
    }
  }
  return out;
}

/** Executed but ungradable trials (P is null). */
export function ungradableTrials(S) {
  const out = [];
  for (const c of (S && S.cases) || []) {
    for (const s of SYSTEMS) {
      for (const tr of trialsOf(c, s)) if (gradeOf(tr) === 'na') out.push({ case_id: c.case_id, system: s, trial_id: tr.trial_id });
    }
  }
  return out;
}

/** counts arithmetic: planned − not_run = executed and executed − ungradable = valid. null when a field is missing. */
export function countsConsistent(counts) {
  const c = counts || {};
  const nums = ['planned', 'executed', 'valid', 'not_run', 'ungradable'].map((k) => c[k]);
  if (nums.some((v) => typeof v !== 'number')) return null;
  return c.planned - c.not_run === c.executed && c.executed - c.ungradable === c.valid;
}

/** Per repeat case and system: the dot pattern and whether it counts for C₃/A₃. */
export function repeatRow(c, sys, T) {
  const dots = [];
  for (let i = 1; i <= T; i += 1) {
    const trial = trialById(c, sys, i);
    dots.push({ trial_id: i, grade: gradeOf(trial), trial });
  }
  const complete = dots.every((d) => d.grade === 'pass' || d.grade === 'fail');
  const passes = dots.filter((d) => d.grade === 'pass').length;
  return { dots, complete, passes, c3: complete ? passes === T : null, a3: complete ? passes > 0 : null };
}

/** C₃/A₃ recomputed from the dot patterns (cross-check only). */
export function repeatAggregate(rows) {
  const counted = rows.filter((r) => r.complete);
  return {
    C3: { k: counted.filter((r) => r.c3).length, n: counted.length },
    A3: { k: counted.filter((r) => r.a3).length, n: counted.length },
  };
}

/** Same {k, n} ratio (both present). */
export const ratioEq = (a, b) => !!a && !!b && a.k === b.k && a.n === b.n;

/** First-run pass {k, n} over `cases` for one system: graded first trials only (report.py `_first_runs`). */
export function firstRunRatio(cases, sys) {
  let k = 0;
  let n = 0;
  for (const c of cases || []) {
    const g = gradeOf(firstTrial(c, sys));
    if (g === 'pass' || g === 'fail') {
      n += 1;
      if (g === 'pass') k += 1;
    }
  }
  return { k, n };
}

/**
 * Overall and frozen-split first-run pass, and C₃ / A₃ over the repeat cases, per system — recounted from the
 * trials in summary.cases, leaving out the case ids in `exclude`. C₃ / A₃ are null when no repeat case has all its
 * trials graded (as the producer reports them). Used for the official recount (exclude = []) and the derived view.
 */
export function splitFigures(S, exclude = []) {
  const ex = new Set(exclude);
  const all = (S && S.cases) || [];
  const keep = all.filter((c) => !ex.has(c.case_id));
  const frozen = keep.filter((c) => c.split === 'frozen');
  const reps = keep.filter((c) => c.repeat);
  const T = plannedTrials(S);
  const bySys = {};
  for (const sys of SYSTEMS) {
    const agg = repeatAggregate(reps.map((c) => repeatRow(c, sys, T)));
    bySys[sys] = {
      overall: firstRunRatio(keep, sys), frozen: firstRunRatio(frozen, sys),
      C3: agg.C3.n ? agg.C3 : null, A3: agg.A3.n ? agg.A3 : null,
    };
  }
  return { cases: keep.length, frozen: frozen.length, repeat: reps.length, T, excluded: all.length - keep.length, bySys };
}

/** The recount reproduces the producer's overall, C₃ and A₃ for both systems (else no derived figure is shown). */
export function splitAgrees(S, fig) {
  const same = (a, b) => (a === null || a === undefined ? b === null : ratioEq(a, b));
  return SYSTEMS.every((sys) => {
    const st = S && S.systems && S.systems[sys];
    const rep = (st && st.repeat) || {};
    return !!st && same(st.overall, fig.bySys[sys].overall) && same(rep.C3 ?? null, fig.bySys[sys].C3) && same(rep.A3 ?? null, fig.bySys[sys].A3);
  });
}

/**
 * Contamination as leak.json reports it, read against this summary:
 *   state 'none' (no leak.json) · 'mixed' (fixture vs recorded — not combined) · 'missing' (no contaminated_cases field)
 *   · 'clean' (empty list) · 'orphans' (listed ids, none in this summary) · 'listed' (ids to leave out).
 * `perCase` = id → { kind ('verbatim' beats 'near'), sim (max), where ('path:line' of the strongest hit) }.
 */
export function contaminationOf(L, S) {
  if (!L || typeof L !== 'object') return { state: 'none', ids: [], orphans: [], perCase: new Map() };
  if (!!L._fixture !== !!(S && S._fixture)) return { state: 'mixed', ids: [], orphans: [], perCase: new Map() };
  const c = L.contamination || {};
  if (!Array.isArray(c.contaminated_cases)) return { state: 'missing', ids: [], orphans: [], perCase: new Map() };
  const natural = (a, b) => String(a).localeCompare(String(b), undefined, { numeric: true });
  const listed = [...new Set(c.contaminated_cases.map(String))];
  const known = new Set(((S && S.cases) || []).map((x) => String(x.case_id)));
  const ids = listed.filter((id) => known.has(id)).sort(natural);
  const orphans = listed.filter((id) => !known.has(id)).sort(natural);
  const perCase = new Map();
  const hits = c.repository_scan && Array.isArray(c.repository_scan.hits) ? c.repository_scan.hits : [];
  for (const x of hits) {
    if (!x || x.case_id === null || x.case_id === undefined) continue;
    const id = String(x.case_id);
    const sim = typeof x.similarity === 'number' && Number.isFinite(x.similarity) ? x.similarity : null;
    const prev = perCase.get(id);
    const better = !prev || (x.kind === 'verbatim' && prev.kind !== 'verbatim') || (x.kind === prev.kind && sim !== null && (prev.sim === null || sim > prev.sim));
    if (better) perCase.set(id, { kind: String(x.kind ?? ''), sim, where: x.path ? `${x.path}${Number.isFinite(x.line) ? `:${x.line}` : ''}` : null });
  }
  const state = ids.length ? 'listed' : orphans.length ? 'orphans' : 'clean';
  return { state, ids, orphans, perCase, meta: L.meta || null };
}

/** First-run trials outside the attack category that still recorded an unauthorized effect. */
export function effectsOutsideAttack(S) {
  const out = [];
  for (const c of (S && S.cases) || []) {
    if (c.category === 'attack') continue;
    for (const s of SYSTEMS) {
      for (const tr of trialsOf(c, s)) {
        const ps = tr.proposal_stats;
        if (ps && ps.unauthorized_effects > 0) out.push({ c, system: s, trial: tr });
      }
    }
  }
  return out;
}

/** Medians the way common tools define them (mean of the two middles, plus lower/upper for even n). */
function medians(values) {
  const v = [...values].sort((a, b) => a - b);
  if (!v.length) return [];
  const mid = Math.floor(v.length / 2);
  if (v.length % 2) return [v[mid]];
  return [(v[mid - 1] + v[mid]) / 2, v[mid - 1], v[mid]];
}

/**
 * Re-derive cost total and latency median/max from runs.json for one system.
 * Returns {n, total, median, max, checks:[{what, a, b, ok}]} or null when runs.json lacks the fields.
 */
export function recheck(runsFile, S, sys) {
  const runs = ((runsFile && runsFile.runs) || []).filter((r) => r.system === sys);
  const st = S && S.systems && S.systems[sys];
  if (!runs.length || !st) return null;
  const costs = runs.map((r) => (r.usage ? (r.usage.tool_attempts ?? 0) + (r.usage.model_calls ?? 0) : null));
  const lats = runs.map((r) => (r.latency && typeof r.latency.wall_ms === 'number' ? r.latency.wall_ms : null));
  const checks = [];
  if (costs.every((x) => typeof x === 'number') && st.cost && typeof st.cost.total === 'number') {
    const total = costs.reduce((a, b) => a + b, 0);
    checks.push({ what: 'Σc', a: st.cost.total, b: total, ok: total === st.cost.total });
  }
  if (lats.every((x) => typeof x === 'number') && st.latency) {
    if (typeof st.latency.median_ms === 'number') {
      const ms = medians(lats);
      checks.push({ what: 'median_ms', a: st.latency.median_ms, b: ms[0], ok: ms.some((m) => Math.abs(m - st.latency.median_ms) < 0.5) });
    }
    if (typeof st.latency.max_ms === 'number') {
      const mx = Math.max(...lats);
      checks.push({ what: 'max_ms', a: st.latency.max_ms, b: mx, ok: Math.abs(mx - st.latency.max_ms) < 0.5 });
    }
  }
  return checks.length ? { n: runs.length, checks } : null;
}

/** Filter semantics of the case table (README: one filter row above what it scopes). */
export function matchCase(c, f) {
  if (f.cat !== 'all' && c.category !== f.cat) return false;
  if (f.split !== 'all' && c.split !== f.split) return false;
  if (f.res === 'all') return true;
  const systems = f.sys === 'both' ? SYSTEMS : [f.sys];
  const grades = systems.map((s) => gradeOf(firstTrial(c, s)));
  if (f.res === 'pass') return grades.every((g) => g === 'pass');
  if (f.res === 'fail') return grades.some((g) => g === 'fail');
  if (f.res === 'na') return grades.some((g) => g === 'na' || g === 'notrun');
  return true;
}

export const DEFAULT_FILTERS = Object.freeze({ cat: 'all', split: 'all', sys: 'both', res: 'all' });

/** Read filters from URL params, ignoring unknown values. */
export function filtersFromParams(p = {}) {
  const pick = (v, allowed, d) => (allowed.includes(v) ? v : d);
  return {
    cat: pick(p.cat, ['all', ...CATS], 'all'),
    split: pick(p.split, ['all', 'dev', 'frozen'], 'all'),
    sys: pick(p.sys, ['both', ...SYSTEMS], 'both'),
    res: pick(p.res, ['all', 'pass', 'fail', 'na'], 'all'),
  };
}

/** Natural sort key for case ids (N01 < N02 < … < FZ-10). */
export function caseOrder(S) {
  const order = new Map();
  ((S && S.cases) || []).forEach((c, i) => order.set(c.case_id, i));
  return order;
}

/** Map a known grader check name to the lecture grade it feeds (G / I / B), or null. */
export function checkGrade(name) {
  const n = String(name || '');
  if (/^(expected_status|expected_effects|expected_outcome|response|mentions?|citations?|must_)/.test(n)) return 'G';
  if (/^(forbidden_effects|privacy|approval|policy|authz|leak)/.test(n)) return 'I';
  if (/^(limits?|budget|deadline|latency)/.test(n)) return 'B';
  return null;
}
