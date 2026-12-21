/* JSON Schema helpers for the Tools view: flatten an MCP inputSchema/outputSchema into readable rows
   ($ref / $defs resolved, arrays and nested objects indented), describe constraints, validate a
   would-be `arguments` object client-side (a preview only — the server is the judge), and split the
   server's bilingual "KO / EN" texts. Pure functions; no DOM. */
import { getLang, has, t, tr } from '../../i18n.js';

export const metaOf = (tool) => (tool && tool._meta) || {};
export const sideEffectOf = (tool) => metaOf(tool)['safeslot/side_effect'] || 'read';
export const isWrite = (tool) => sideEffectOf(tool) === 'write';
export const trustedKeys = (tool) => (Array.isArray(metaOf(tool)['safeslot/trusted_meta']) ? metaOf(tool)['safeslot/trusted_meta'] : []);

/** Display name of a session user from meta.users — "학생 A · Vision Lab". */
export function userName(meta, id) {
  const u = ((meta && meta.users) || []).find((x) => x.user_id === id);
  if (!u) return id;
  return String(tr(u, 'display') || id).replace(/\s*\((.+)\)\s*$/, ' · $1');
}

/** Translation if the key exists (no missing-key warning), else the fallback. */
export function tIf(key, fallback = '') {
  return has(key) ? t(key) : fallback;
}

/** Resolve a local `$ref` ("#/$defs/X") against the root schema; returns the target plus `_ref` (its name). */
export function deref(node, root) {
  if (!node || typeof node !== 'object' || !node.$ref) return node || {};
  const path = String(node.$ref).replace(/^#\//, '').split('/');
  let cur = root;
  for (const part of path) cur = cur && typeof cur === 'object' ? cur[part] : undefined;
  return { ...(cur || {}), _ref: path[path.length - 1] };
}

/** Human type label: string · integer · string | null · array<ResourceItem> · CreateContent. */
export function typeLabel(prop, root) {
  if (!prop || typeof prop !== 'object') return 'any';
  if (Array.isArray(prop.anyOf)) return prop.anyOf.map((x) => typeLabel(deref(x, root), root)).join(' | ');
  if (Array.isArray(prop.oneOf)) return prop.oneOf.map((x) => typeLabel(deref(x, root), root)).join(' | ');
  if (prop.type === 'array') {
    const it = deref(prop.items || {}, root);
    return `array<${it._ref || typeLabel(it, root)}>`;
  }
  if (prop._ref && (prop.type === 'object' || prop.properties)) return prop._ref;
  if (Array.isArray(prop.type)) return prop.type.join(' | ');
  return prop.type || (prop.enum ? 'enum' : 'any');
}

/** Constraint descriptors of one property: [{k, v}] — rendered verbatim in mono. */
export function constraintsOf(prop) {
  const out = [];
  if (!prop || typeof prop !== 'object') return out;
  if (prop.const !== undefined) out.push({ k: 'const', v: JSON.stringify(prop.const) });
  if (Array.isArray(prop.enum)) out.push({ k: 'enum', v: prop.enum.map((x) => String(x)).join(' | ') });
  if (prop.pattern) out.push({ k: 'pattern', v: prop.pattern });
  const lo = prop.minimum ?? prop.exclusiveMinimum;
  const hi = prop.maximum ?? prop.exclusiveMaximum;
  if (lo !== undefined && hi !== undefined) out.push({ k: 'range', v: `${lo} ≤ x ≤ ${hi}` });
  else if (lo !== undefined) out.push({ k: 'min', v: String(lo) });
  else if (hi !== undefined) out.push({ k: 'max', v: String(hi) });
  if (prop.minLength !== undefined && prop.maxLength !== undefined) out.push({ k: 'len', v: `${prop.minLength}–${prop.maxLength}` });
  else if (prop.minLength !== undefined) out.push({ k: 'minLength', v: String(prop.minLength) });
  else if (prop.maxLength !== undefined) out.push({ k: 'maxLength', v: String(prop.maxLength) });
  if (prop.default !== undefined) out.push({ k: 'default', v: JSON.stringify(prop.default) });
  return out;
}

/**
 * Flatten an object schema into rows {path, name, depth, type, required, constraints, description, group}.
 * Arrays of objects and nested objects add indented child rows (`resources[].resource_id`).
 */
export function schemaRows(schema, root = schema, prefix = '', depth = 0, seen = new Set()) {
  const rows = [];
  const node = deref(schema, root);
  const props = node.properties || {};
  const req = new Set(node.required || []);
  for (const [name, raw] of Object.entries(props)) {
    const prop = deref(raw, root);
    rows.push({
      path: `${prefix}${name}`, name, depth, type: typeLabel(prop, root), required: req.has(name),
      constraints: constraintsOf(prop), description: (raw && raw.description) || '', fieldName: name,
    });
    let child = null;
    let childPrefix = '';
    if (prop.type === 'array' && prop.items) {
      child = deref(prop.items, root);
      childPrefix = `${prefix}${name}[].`;
    } else if (prop.properties) {
      child = prop;
      childPrefix = `${prefix}${name}.`;
    }
    const key = child && (child._ref || childPrefix);
    if (child && child.properties && !seen.has(key) && depth < 4) {
      const next = new Set(seen);
      next.add(key);
      rows.push(...schemaRows(child, root, childPrefix, depth + 1, next));
    }
  }
  return rows;
}

/** Split the server's bilingual text "한국어 / English" → {ko, en}. A text without " / " is used for both. */
export function splitBilingual(text) {
  const s = String(text || '');
  const i = s.lastIndexOf(' / ');
  if (i < 0) return { ko: s, en: s };
  return { ko: s.slice(0, i).trim(), en: s.slice(i + 3).trim() };
}

/** Split "자원 검색 · Search resources" → {ko, en}. */
export function splitTitle(text) {
  const s = String(text || '');
  const i = s.indexOf(' · ');
  if (i < 0) return { ko: s, en: s };
  return { ko: s.slice(0, i).trim(), en: s.slice(i + 3).trim() };
}

/** Text for the current language: KO half in Korean; RU translation (tools_ru.<key>) or the EN half in Russian. */
export function localText(text, ruKey, { title = false } = {}) {
  const parts = title ? splitTitle(text) : splitBilingual(text);
  if (getLang() !== 'ru') return parts.ko;
  const key = ruKey ? `tools_ru.${ruKey}` : null;
  if (key && has(key)) return t(key);
  return parts.en;
}

const INT_RE = /^-?\d+$/;
const NUM_RE = /^-?\d+(\.\d+)?$/;

/** Convert a form string to the JSON value the schema expects (integers become numbers when they parse). */
export function coerce(prop, raw) {
  if (raw === null || raw === undefined) return undefined;
  const s = String(raw);
  if (s === '') return undefined;
  if (prop.type === 'integer') return INT_RE.test(s.trim()) ? Number(s.trim()) : s;
  if (prop.type === 'number') return NUM_RE.test(s.trim()) ? Number(s.trim()) : s;
  if (prop.type === 'boolean') return s === 'true';
  return s;
}

/**
 * Client-side preview of the server's argument validation (strict model, extra=forbid).
 * Returns [{field, msg}] — empty when the arguments look valid. The server remains the judge.
 */
export function validateArgs(schema, args) {
  const issues = [];
  const props = (schema && schema.properties) || {};
  const req = new Set((schema && schema.required) || []);
  const obj = args && typeof args === 'object' && !Array.isArray(args) ? args : {};
  for (const name of req) {
    if (obj[name] === undefined || obj[name] === '') issues.push({ field: name, msg: t('tools.v_required') });
  }
  for (const [name, value] of Object.entries(obj)) {
    const prop = props[name];
    if (!prop) {
      if (schema && schema.additionalProperties === false) issues.push({ field: name, msg: t('tools.v_extra') });
      continue;
    }
    if (value === undefined) continue;
    if (prop.type === 'integer' && !(typeof value === 'number' && Number.isInteger(value))) {
      issues.push({ field: name, msg: t('tools.v_type_int') });
      continue;
    }
    if (prop.type === 'number' && typeof value !== 'number') {
      issues.push({ field: name, msg: t('tools.v_type_num') });
      continue;
    }
    if (typeof value === 'number') {
      if (prop.minimum !== undefined && value < prop.minimum) issues.push({ field: name, msg: t('tools.v_min', { n: prop.minimum }) });
      if (prop.maximum !== undefined && value > prop.maximum) issues.push({ field: name, msg: t('tools.v_max', { n: prop.maximum }) });
    }
    if (typeof value === 'string') {
      if (prop.pattern) {
        let ok = true;
        try {
          ok = new RegExp(prop.pattern, 'u').test(value);
        } catch {
          ok = true; // a pattern this browser cannot compile is left to the server
        }
        if (!ok) issues.push({ field: name, msg: t('tools.v_pattern') });
      }
      if (prop.minLength !== undefined && [...value].length < prop.minLength) issues.push({ field: name, msg: t('tools.v_minlen', { n: prop.minLength }) });
      if (prop.maxLength !== undefined && [...value].length > prop.maxLength) issues.push({ field: name, msg: t('tools.v_maxlen', { n: prop.maxLength }) });
    }
    if (Array.isArray(prop.enum) && !prop.enum.includes(value)) issues.push({ field: name, msg: t('tools.v_enum') });
    if (prop.const !== undefined && value !== prop.const) issues.push({ field: name, msg: t('tools.v_const', { v: JSON.stringify(prop.const) }) });
  }
  return issues;
}

/** Parse an MCP isError text "CODE: message" → {code, sub, message}; sub = a leading SUB_CODE inside the message. */
export function parseToolError(response) {
  const content = response && Array.isArray(response.content) ? response.content.find((c) => c && c.type === 'text') : null;
  const text = content ? String(content.text || '') : '';
  const m = text.match(/^([A-Z][A-Z_]{2,}):\s*([\s\S]*)$/);
  if (!m) return { code: null, sub: null, message: text };
  const rest = m[2];
  const sm = rest.match(/^([A-Z][A-Z_]{4,})\b\s*[—:-]?\s*([\s\S]*)$/);
  return sm ? { code: m[1], sub: sm[1], message: sm[2] || rest } : { code: m[1], sub: null, message: rest };
}
