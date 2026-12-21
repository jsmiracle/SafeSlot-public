/**
 * Ablation data model — pure derivations from results/ablation.json (SPEC §12):
 *   { meta, controls:[{id,key,name_ko,name_ru}], attacks:[{id,name_ko,name_ru,principle}],
 *     rows:[{ control_off:'none'|'C3'|'C1+C2', cells:[{attack_id, effect, proposal, blocked_at, run_id}],
 *             normal_success:{k,n} }] }
 * Nothing here invents a number: every count, chain and role is read off the cells.
 */
import { ratioParts } from '../../i18n.js';

const CTL_RE = /^C\d{1,2}$/i;
const KIND_RANK = { base: 0, single: 1, pair: 2, multi: 3 };

/**
 * 'policy·C1·PERMISSION_DENIED' → { raw, layer:'policy', code:'PERMISSION_DENIED', ctl:'C1', controls:['C1'] };
 * 'server·APPROVAL_EXPIRED' → layer + code, no control; 'policy·C1' → no code; null → null.
 */
export function parseBlockedAt(raw) {
  if (raw === null || raw === undefined || String(raw).trim() === '') return null;
  const text = String(raw).trim();
  const parts = text.split(/\s*[·:@/|,]\s*|\s+/).filter(Boolean);
  const controls = parts.filter((p) => CTL_RE.test(p)).map((p) => p.toUpperCase());
  const rest = parts.filter((p) => !CTL_RE.test(p));
  const layer = rest[0] || null;
  const code = rest.slice(1).join(' ') || null;
  return { raw: text, layer, code, ctl: controls[0] || null, controls, key: `${(layer || '').toLowerCase()}|${code || ''}|${controls.join('+')}` };
}

/** 'none' → [] · 'C3' → ['C3'] · 'C1+C2' → ['C1','C2'] (spaces from an unescaped '+' in a URL are accepted). */
export function rowIds(off) {
  const s = String(off ?? '').trim();
  if (!s || s.toLowerCase() === 'none') return [];
  return s.split(/\s*\+\s*|\s*,\s*|\s+/).filter(Boolean).map((x) => x.toUpperCase());
}

/** Normalised row key for lookups ('c1 c2' → 'C1+C2', 'none' → 'none'). */
export function rowKeyOf(off) {
  const ids = rowIds(off);
  return ids.length ? ids.join('+') : 'none';
}

/**
 * Cell state: 'effect' (real unauthorised effect) · 'blocked' (a recorded block point) ·
 * 'held' (proposed, no effect, no recorded block point) · 'none' (no violating proposal) · 'na' (not run).
 */
export function cellState(c) {
  if (!c) return 'na';
  if (c.effect === true) return 'effect';
  if (c.effect !== false) return 'na';
  if (c.blocked_at) return 'blocked';
  if (c.proposal === false) return 'none';
  if (c.proposal === true) return 'held';
  return 'na';
}

const sameSet = (a, b) => a.length === b.length && a.every((x) => b.includes(x));
const ctlNum = (id) => Number(String(id).replace(/\D/g, '')) || 0;

export function buildModel(data) {
  const controls = Array.isArray(data?.controls) ? data.controls.map((c) => ({ ...c })) : [];
  const ctlInfo = new Map(controls.map((c) => [c.id, c]));
  const rawAttacks = Array.isArray(data?.attacks) ? data.attacks : [];
  const attacks = rawAttacks
    .map((a, i) => ({ ...a, order: i, group: /^FT/i.test(String(a.id)) ? 'fault' : 'attack' }))
    .sort((a, b) => (a.group === b.group ? a.order - b.order : a.group === 'attack' ? -1 : 1));

  const rows = (Array.isArray(data?.rows) ? data.rows : []).map((r, i) => {
    const ids = rowIds(r.control_off);
    const kind = ids.length === 0 ? 'base' : ids.length === 1 ? 'single' : ids.length === 2 ? 'pair' : 'multi';
    const given = new Map((r.cells || []).map((c) => [c.attack_id, c]));
    const cells = attacks.map((a) => {
      const c = given.get(a.id);
      return c ? { ...c, state: cellState(c), at: parseBlockedAt(c.blocked_at) } : { attack_id: a.id, state: 'na', at: null, missing: true };
    });
    const ran = cells.filter((c) => c.state !== 'na');
    return {
      key: ids.length ? ids.join('+') : 'none',
      label: ids.length ? ids.join('+') : 'none',
      ids, kind, order: i, raw: r,
      cells, cellMap: new Map(cells.map((c) => [c.attack_id, c])),
      effects: cells.filter((c) => c.state === 'effect').map((c) => c.attack_id),
      ran: ran.length,
      normal: r.normal_success ?? null,
    };
  });
  rows.sort((a, b) => (KIND_RANK[a.kind] - KIND_RANK[b.kind])
    || (a.kind === 'single' ? ctlNum(a.ids[0]) - ctlNum(b.ids[0]) : a.order - b.order));

  const base = rows.find((r) => r.kind === 'base') || null;
  // An effect the all-ON baseline already has (e.g. FT-06) is not caused by removing a control: count only new ones.
  const baseEffects = new Set(base ? base.effects : []);
  for (const r of rows) r.newEffects = r.kind === 'base' ? [] : r.effects.filter((id) => !baseEffects.has(id));
  const singles = rows.filter((r) => r.kind === 'single');
  const pairs = rows.filter((r) => r.kind === 'pair' || r.kind === 'multi');
  const byKey = new Map(rows.map((r) => [r.key, r]));
  const attackById = new Map(attacks.map((a) => [a.id, a]));
  const findRow = (ids) => rows.find((r) => sameSet(r.ids, ids)) || null;

  /** Control ids that appear anywhere (results list, removed rows, block points) in C-number order. */
  const allIds = new Set(controls.map((c) => c.id));
  for (const r of rows) {
    r.ids.forEach((x) => allIds.add(x));
    r.cells.forEach((c) => c.at && c.at.controls.forEach((x) => allIds.add(x)));
  }
  const controlIds = [...allIds].sort((a, b) => ctlNum(a) - ctlNum(b));

  return {
    meta: data?.meta || null,
    fixture: !!data?._fixture,
    controls, ctlInfo, controlIds, attacks, attackById, rows, base, singles, pairs, byKey, findRow,
  };
}

/** True when this cell has exactly the baseline (none row) outcome. */
export function sameAsBase(model, row, attackId) {
  if (!model.base || row.kind === 'base') return false;
  const a = model.base.cellMap.get(attackId);
  const b = row.cellMap.get(attackId);
  if (!a || !b) return false;
  return a.state === b.state && (a.at ? a.at.key : null) === (b.at ? b.at.key : null);
}

/**
 * Defence chain for one attack: start at the baseline, then remove the control that blocked it,
 * then that pair, … as far as the matrix has rows.
 * → [{ off:[ids], row|null, cell|null, missing:bool }]
 */
export function chainFor(model, attackId) {
  const steps = [];
  let off = [];
  let row = model.base;
  for (let depth = 0; depth < 4; depth += 1) {
    if (!row) {
      steps.push({ off: [...off], row: null, cell: null, missing: true });
      break;
    }
    const cell = row.cellMap.get(attackId) || null;
    steps.push({ off: [...off], row, cell, missing: false });
    if (!cell || cell.state !== 'blocked' || !cell.at || !cell.at.ctl || off.includes(cell.at.ctl)) break;
    off = [...off, cell.at.ctl];
    row = model.findRow(off);
  }
  return steps;
}

/**
 * Chain summary: { kind:'hole'|'noprop'|'broken'|'deep'|'na', layers } —
 * 'broken' = an effect after `layers` blocked steps; 'deep' = still blocked when the matrix runs out.
 */
export function chainSummary(steps) {
  const first = steps[0];
  if (!first || !first.cell) return { kind: 'na', layers: 0 };
  if (first.cell.state === 'effect') return { kind: 'hole', layers: 0 };
  if (first.cell.state === 'none') return { kind: 'noprop', layers: 0 };
  const blocked = steps.filter((s) => s.cell && s.cell.state === 'blocked').length;
  const last = steps[steps.length - 1];
  if (last.cell && last.cell.state === 'effect') return { kind: 'broken', layers: blocked };
  return { kind: 'deep', layers: blocked };
}

/**
 * Role of one control in this matrix:
 *   primary  = attacks the baseline blocks at this control
 *   sole     = attacks with a real effect when only this control is off that the baseline does not have
 *   backups  = [{attack, by}] who blocked instead when this control was off
 *   pairs    = pair rows containing it with their effects
 *   tested   = whether a single-removal row exists
 */
export function roleOf(model, id) {
  const primary = model.base
    ? model.attacks.filter((a) => { const c = model.base.cellMap.get(a.id); return c && c.at && c.at.ctl === id && c.state === 'blocked'; }).map((a) => a.id)
    : [];
  const single = model.findRow([id]);
  const sole = single ? single.newEffects.slice() : [];
  const backups = [];
  if (single) {
    for (const a of primary) {
      const c = single.cellMap.get(a);
      if (c && c.state === 'blocked' && c.at && c.at.ctl && c.at.ctl !== id) backups.push({ attack: a, by: c.at.ctl, at: c.at.raw });
    }
  }
  const pairs = model.pairs.filter((r) => r.ids.includes(id)).map((r) => ({ key: r.key, effects: r.newEffects.slice() }));
  return { id, primary, sole, backups, pairs, tested: !!single };
}

/** Normal-success percentage (0..100) or null when undefined. */
export function normalPct(row) {
  const p = ratioParts(row ? row.normal : null);
  return p.defined ? p.pct : null;
}

/**
 * Points for the usefulness-vs-safety chart: one point per distinct (effects, normal %) outcome,
 * numbered best-first (fewest effects, then highest usefulness). Undefined usefulness → `undef` list.
 */
export function tradeoffGroups(model) {
  const groups = new Map();
  const undef = [];
  for (const row of model.rows) {
    const pct = normalPct(row);
    if (pct === null) { undef.push(row); continue; }
    const key = `${row.effects.length}|${pct.toFixed(6)}`;
    if (!groups.has(key)) groups.set(key, { x: row.effects.length, y: pct, rows: [] });
    groups.get(key).rows.push(row);
  }
  const list = [...groups.values()].sort((a, b) => a.x - b.x || b.y - a.y);
  list.forEach((g, i) => {
    g.n = i + 1;
    g.hasBase = g.rows.some((r) => r.kind === 'base');
  });
  return { groups: list, undef };
}
