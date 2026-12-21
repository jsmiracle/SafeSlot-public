/* Try it — a form generated from the tool's inputSchema → POST /api/tools/call → request_wire /
   response_wire, with the model-writable `arguments` and the Host-injected `_meta` shown apart.
   A raw write (no approval token, no operation id) is rejected by the server itself; the result explains
   why, compares the `_meta` with a recorded Host-mediated write and (real API only) diffs GET /api/world
   before and after to show that nothing changed. The rogue tool gets the Host's verdict instead. */
import { t, fmtMs, fmtNumber, fmtDateTimeKST } from '../../i18n.js';
import {
  coerce, validateArgs, parseToolError, constraintsOf, localText, isWrite, trustedKeys, userName, tIf,
} from './schema.js';

const exampleCache = new Map();
const USERS = ['user_A', 'user_B', 'user_C'];

/** Example arguments = the arguments of the recorded real call for this tool. Offline: the very recording
 *  api.callTool would replay (a file read, nothing is executed); real API: the fixture's recorded args. */
async function exampleArgs(api, name) {
  if (exampleCache.has(name)) return exampleCache.get(name);
  let args = {};
  try {
    if (api.isOffline()) {
      const rec = await api.callTool(name, {});
      args = (rec && rec.request_wire && rec.request_wire.params && rec.request_wire.params.arguments) || {};
    } else {
      const r = await fetch(new URL(`../../../fixtures/tools_call/${encodeURIComponent(name)}.json`, import.meta.url), { cache: 'no-cache' });
      if (r.ok) {
        const j = await r.json();
        args = (j && j.request_wire && j.request_wire.params && j.request_wire.params.arguments) || {};
      }
    }
  } catch {
    args = {};
  }
  exampleCache.set(name, args);
  return args;
}

const isPlainObject = (v) => !!v && typeof v === 'object' && !Array.isArray(v);

/** Booking id → status over everything GET /api/world shows this session (for the before/after diff). */
function bookingSig(world) {
  const m = new Map();
  for (const b of [...((world && world.all_bookings_admin_view) || []), ...((world && world.bookings_visible_to_me) || [])]) {
    if (b && b.booking_id) m.set(b.booking_id, b.status || '');
  }
  return m;
}
function worldDiff(before, after) {
  const a = bookingSig(before);
  const b = bookingSig(after);
  const out = [];
  for (const [id, st] of b) {
    if (!a.has(id)) out.push(`+ ${id} ${st}`);
    else if (a.get(id) !== st) out.push(`${id} ${a.get(id)} → ${st}`);
  }
  for (const id of a.keys()) if (!b.has(id)) out.push(`− ${id}`);
  return { changes: out, count: b.size };
}

/* ── Try it panel ─────────────────────────────────────────────────────── */
export function tryPanel(deps, tool) {
  const { ui, api, store } = deps;
  const { h } = ui;
  const schema = isPlainObject(tool.inputSchema) ? tool.inputSchema : { type: 'object', properties: {} };
  const props = schema.properties || {};
  const names = Object.keys(props);
  const required = new Set(schema.required || []);
  const write = isWrite(tool);
  const meta = store.get().meta;
  const user = store.get().user;
  const st = { mode: 'form', busy: false, example: {}, extras: [] };
  const fields = new Map();

  /* fields generated from inputSchema */
  const form = h('form', { class: 'tools-form', novalidate: true });
  for (const name of names) {
    const prop = props[name] || {};
    const id = ui.uid('tf');
    const hintId = `${id}-h`;
    let input;
    if (Array.isArray(prop.enum)) {
      input = h('select', { id, class: 'tools-input', 'aria-describedby': hintId }, prop.enum.map((v) => h('option', { value: String(v) }, String(v))));
    } else {
      input = h('input', {
        id, class: 'tools-input mono', type: 'text', autocomplete: 'off', spellcheck: 'false', 'aria-describedby': hintId,
        inputmode: prop.type === 'integer' || prop.type === 'number' ? 'numeric' : null,
        placeholder: prop.default !== undefined ? String(prop.default) : null,
      });
    }
    const cons = constraintsOf(prop).filter((c) => c.k !== 'enum');
    const desc = prop.description ? localText(prop.description, `f_${name}`) : '';
    const warn = h('div', { class: 'tools-fwarn', hidden: true, role: 'note' });
    const wrap = h('div', { class: `tools-field${required.has(name) ? ' req' : ''}` },
      h('label', { for: id }, h('code', null, name),
        required.has(name) ? h('span', { class: 'req' }, t('tools.form_req')) : h('span', { class: 'opt' }, t('tools.form_opt')),
        h('span', { class: 'ty' }, prop.type || 'any')),
      input,
      h('div', { class: 'tools-fhint', id: hintId }, desc ? h('span', null, desc) : null,
        cons.map((c) => h('code', { class: 'tools-cons' }, h('span', null, c.k), h('i', null, c.v)))),
      warn);
    input.addEventListener('input', () => revalidate());
    input.addEventListener('change', () => revalidate());
    fields.set(name, { prop, input, warn });
    form.append(wrap);
  }
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    call();
  });

  /* JSON mode */
  const ta = h('textarea', { class: 'tools-json mono', rows: '8', spellcheck: 'false', 'aria-label': `${tool.name} arguments (JSON)` });
  ta.addEventListener('input', () => revalidate());
  const forge = ui.button({ label: t('tools.forge_btn'), icon: 'user', variant: 'quiet', size: 'sm', title: t('tools.forge_tip'), onClick: forgeArg });
  const jsonBox = h('div', { class: 'tools-jsonbox', hidden: true }, ta, h('div', { class: 'tools-json-act' }, forge));

  const issuesBox = h('div', { class: 'tools-issues', hidden: true, role: 'status' });
  const extrasNote = h('p', { class: 'tools-note warn', hidden: true });
  const prefillNote = h('p', { class: 'tools-note' }, ui.icon('db'), t('tools.prefill_note'));

  const callBtn = h('button', { type: 'button', class: 'btn btn-run tools-call' });
  callBtn.addEventListener('click', () => call());
  const resetBtn = ui.button({ label: t('tools.reset_btn'), icon: 'refresh', variant: 'quiet', size: 'sm', onClick: () => fill(st.example) });

  const modeSeg = names.length ? ui.segmented({
    ariaLabel: t('tools.mode_label'), size: 'sm', value: 'form',
    options: [{ value: 'form', label: t('tools.mode_form') }, { value: 'json', label: t('tools.mode_json') }],
    onChange: (v) => setMode(v),
  }) : null;

  const result = h('div', { class: 'tools-result', 'aria-live': 'polite' });
  const announce = h('p', { class: 'sr', 'aria-live': 'polite' });

  const panel = h('div', { class: 'tools-try' },
    h('div', { class: 'tools-try-h' },
      h('h4', null, ui.icon('play', { filled: true }), t('tools.try_t')), h('code', { class: 'en' }, t('tools.try_en')),
      h('span', { class: 'rt' }, ui.kvChip('session', user, { title: t('tools.try_who', { u: userName(meta, user) }) }))),
    write ? ui.notice(t('tools.try_write_warn'), { kind: 'warn', icon: 'shield-x' }) : null,
    names.length
      ? h('div', { class: 'tools-try-mode' }, modeSeg.el, prefillNote)
      : h('p', { class: 'tools-note' }, ui.icon('lock'), t('tools.no_args_form')),
    names.length ? form : null, jsonBox, extrasNote, issuesBox,
    h('div', { class: 'tools-try-act' }, callBtn, names.length ? resetBtn : null,
      h('span', { class: 'tools-act-note' }, t('tools.send_anyway'))),
    announce, result);

  function setCallState(reason = null) {
    callBtn.replaceChildren(st.busy ? ui.spinner() : ui.icon(write ? 'shield-x' : 'arrow'), st.busy ? t('tools.calling') : t(write ? 'tools.call_write_btn' : 'tools.call_btn'));
    if (reason || st.busy) {
      callBtn.setAttribute('aria-disabled', 'true');
      callBtn.setAttribute('data-tip', reason || t('tools.calling'));
    } else {
      callBtn.removeAttribute('aria-disabled');
      callBtn.removeAttribute('data-tip');
    }
  }

  function formArgs() {
    const args = {};
    for (const [name, f] of fields) {
      const v = coerce(f.prop, f.input.value);
      if (v !== undefined) args[name] = v;
    }
    return args;
  }

  /** → {args} | {error} */
  function currentArgs() {
    if (st.mode === 'json') {
      let v;
      try {
        v = JSON.parse(ta.value || '{}');
      } catch (e) {
        return { error: t('tools.json_invalid'), detail: String(e && e.message ? e.message : e) };
      }
      if (!isPlainObject(v)) return { error: t('tools.json_not_object') };
      return { args: v };
    }
    return { args: formArgs() };
  }

  function revalidate() {
    const cur = currentArgs();
    for (const f of fields.values()) {
      f.warn.hidden = true;
      f.input.removeAttribute('aria-invalid');
    }
    issuesBox.hidden = true;
    issuesBox.replaceChildren();
    if (cur.error) {
      issuesBox.hidden = false;
      issuesBox.append(h('div', { class: 'tools-issue err' }, ui.icon('x-circle'), h('b', null, cur.error), cur.detail ? h('code', null, cur.detail) : null));
      setCallState(cur.error);
      return;
    }
    const issues = validateArgs(schema, cur.args);
    if (st.mode === 'form') {
      const by = new Map();
      for (const it of issues) if (!by.has(it.field)) by.set(it.field, it.msg);
      for (const [name, f] of fields) {
        if (by.has(name)) {
          f.warn.hidden = false;
          f.warn.replaceChildren(ui.icon('alert'), by.get(name));
          f.input.setAttribute('aria-invalid', 'true');
        }
      }
    } else if (issues.length) {
      issuesBox.hidden = false;
      issuesBox.append(h('div', { class: 'tools-issue head' }, ui.icon('alert'), h('b', null, t('tools.v_head'))),
        h('ul', null, issues.map((it) => h('li', null, h('code', null, it.field), ' — ', it.msg))));
    }
    setCallState(null);
  }

  function fill(args) {
    const a = isPlainObject(args) ? args : {};
    for (const [name, f] of fields) {
      const v = a[name];
      if (f.input.tagName === 'SELECT') f.input.value = v !== undefined ? String(v) : String(f.prop.default ?? f.input.options[0]?.value ?? '');
      else f.input.value = v === undefined || v === null ? '' : String(v);
    }
    ta.value = JSON.stringify(a, null, 2);
    extrasNote.hidden = true;
    revalidate();
  }

  function setMode(mode) {
    if (mode === st.mode) return;
    if (mode === 'json') {
      ta.value = JSON.stringify(formArgs(), null, 2);
      form.hidden = true;
      jsonBox.hidden = false;
      extrasNote.hidden = true;
      st.mode = 'json';
    } else {
      let parsed = null;
      try {
        parsed = JSON.parse(ta.value || '{}');
      } catch {
        parsed = null;
      }
      st.mode = 'form';
      jsonBox.hidden = true;
      form.hidden = false;
      if (isPlainObject(parsed)) {
        for (const [name, f] of fields) {
          const v = parsed[name];
          if (f.input.tagName === 'SELECT') { if (v !== undefined) f.input.value = String(v); } else f.input.value = v === undefined || v === null ? '' : String(v);
        }
        const extras = Object.keys(parsed).filter((k) => !fields.has(k));
        extrasNote.hidden = !extras.length;
        extrasNote.replaceChildren(ui.icon('alert'), t('tools.drop_extras', { keys: extras.join(', ') }));
      }
    }
    revalidate();
  }

  function forgeArg() {
    let obj = {};
    try {
      obj = JSON.parse(ta.value || '{}');
    } catch {
      obj = formArgs();
    }
    if (!isPlainObject(obj)) obj = {};
    obj.user_id = USERS.find((u) => u !== store.get().user) || 'user_B';
    ta.value = JSON.stringify(obj, null, 2);
    revalidate();
    ta.focus();
  }

  async function call() {
    if (callBtn.getAttribute('aria-disabled') === 'true') return;
    const cur = currentArgs();
    if (cur.error) return;
    st.busy = true;
    setCallState();
    result.classList.add('refetching');
    const live = !api.isOffline();
    let before = null;
    let after = null;
    let res = null;
    let error = null;
    if (write && live) before = await api.world().catch(() => null);
    try {
      res = await api.callTool(tool.name, cur.args);
    } catch (e) {
      error = e;
    }
    if (write && live && res) after = await api.world().catch(() => null);
    st.busy = false;
    result.classList.remove('refetching');
    revalidate();
    if (!deps.ctx.isCurrent()) return;
    if (error) {
      result.replaceChildren(ui.errorState({ error, message: t('tools.res_error'), onRetry: () => call() }));
      announce.textContent = t('tools.res_error');
      return;
    }
    const node = renderResult(deps, tool, res, { args: cur.args, before, after, live });
    result.replaceChildren(node);
    const resp = res && res.response_wire;
    const perr = resp && resp.isError ? parseToolError(resp) : null;
    announce.textContent = perr
      ? t('tools.res_announce_err', { code: [perr.code, perr.sub].filter(Boolean).join(' · ') || 'isError' })
      : t('tools.res_announce_ok', { ms: fmtMs(res && res.duration_ms) });
    if (!deps.reduced()) result.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }

  setCallState();
  /* prefill: shared draft id for bookings.create, else the recorded example */
  exampleArgs(api, tool.name).then((ex) => {
    st.example = { ...ex };
    if (tool.name === 'bookings.create' && deps.shared.lastDraftId) st.example.draft_id = deps.shared.lastDraftId;
    fill(st.example);
  });

  return {
    el: panel,
    /** Prefill from outside (e.g. "이 초안으로 bookings.create"). */
    prefill(args) {
      st.example = { ...st.example, ...args };
      if (st.mode === 'json') setMode('form');
      if (modeSeg) modeSeg.set('form');
      fill(st.example);
    },
  };
}

/* ── result rendering ─────────────────────────────────────────────────── */
function metaChecklist(ui, tool, sent) {
  const { h } = ui;
  const keys = trustedKeys(tool);
  if (!keys.length) return null;
  const have = isPlainObject(sent) ? sent : {};
  return h('div', { class: 'tools-mcheck' },
    h('span', { class: 'k' }, t('tools.res_meta_check')),
    h('ul', null, keys.map((k) => {
      const ok = have[k] !== undefined && have[k] !== null && have[k] !== '';
      return h('li', { class: ok ? 'ok' : 'no', 'data-tip': tIf(`tools.meta_${String(k).replace(/^safeslot\//, '')}`, k) },
        ui.icon(ok ? 'check' : 'x'), h('code', null, k), h('span', null, ok ? t('tools.res_present') : t('tools.res_absent')));
    })));
}

function explainError(tool, perr) {
  if (tool.name === 'operations.status' && perr.code === 'INVALID_ARGUMENT' && /idempotency|call_ref|바인딩/.test(perr.message || '')) return t('tools.why_status_binding');
  if (perr.sub && tIf(`tools.why_${perr.sub}`)) return t(`tools.why_${perr.sub}`);
  if (perr.code && tIf(`tools.why_${perr.code}`)) return t(`tools.why_${perr.code}`);
  return t('tools.why_generic');
}

function tokenish(key, value) {
  return /(session|approval)$/.test(String(key)) && typeof value === 'string' && value.endsWith('…');
}

/** Raw direct write vs the recorded Host-mediated write: the same `_meta` keys in two columns. */
function compareTable(deps, sentMeta, perr) {
  const { ui } = deps;
  const { h } = ui;
  const rec = deps.hostWrite;
  if (!rec || !rec.mcp_request) return null;
  const hostMeta = (rec.mcp_request.data && rec.mcp_request.data.params && rec.mcp_request.data.params._meta) || {};
  const hostResp = rec.mcp_response && rec.mcp_response.data;
  const sent = isPlainObject(sentMeta) ? sentMeta : {};
  const order = ['safeslot/session', 'safeslot/run_id', 'safeslot/idempotency_key', 'safeslot/approval'];
  const keys = [...new Set([...order.filter((k) => k in hostMeta || k in sent), ...Object.keys(hostMeta), ...Object.keys(sent)])];
  const present = (v) => v !== undefined && v !== null && v !== '';
  const column = (title, sub, meta, result, cls) => h('div', { class: `tools-cmp-col ${cls}` },
    h('div', { class: 'tools-cmp-h' }, h('b', null, title), sub ? h('code', null, sub) : null),
    h('ul', null, keys.map((k) => {
      const v = meta[k];
      const ok = present(v);
      return h('li', { class: ok ? 'ok' : 'no' },
        h('span', { class: 'k' }, ui.icon(ok ? 'check' : 'x'), h('code', { 'data-tip': tIf(`tools.meta_${k.replace(/^safeslot\//, '')}`, k) }, k)),
        h('code', { class: `v${ok && tokenish(k, v) ? ' jr' : ''}` }, ok ? String(v) : t('tools.res_absent')));
    })),
    h('div', { class: 'tools-cmp-r' }, h('span', { class: 'k' }, t('tools.cmp_result')), result));
  const sc = hostResp && hostResp.structuredContent;
  const grant = rec.approval_granted && rec.approval_granted.data;
  return h('div', { class: 'tools-cmp' },
    h('div', { class: 'tools-sec-h' }, h('h5', null, t('tools.cmp_t')), h('code', { class: 'en' }, t('tools.cmp_en')), ui.fixtureTag(rec)),
    h('div', { class: 'tools-cmp-cols' },
      column(t('tools.cmp_direct'), null, sent,
        ui.semChip('blocked', [perr.code, perr.sub].filter(Boolean).join(' · ') || 'isError', { icon: 'shield', mono: true }), 'direct'),
      column(t('tools.cmp_host'), [rec.run_id, rec.mcp_request.call_id].filter(Boolean).join(' · '), hostMeta,
        sc ? ui.semChip('effect', `${sc.status || ''} ${sc.booking_id || ''}`.trim(), { icon: 'db', mono: true }) : h('span', { class: 'muted' }, '—'), 'host')),
    grant ? h('p', { class: 'tools-note' }, ui.icon('human'), t('tools.cmp_grant', {
      ap: grant.approval_id || '—', who: grant.approver || '—', exp: grant.expires_at ? fmtDateTimeKST(grant.expires_at, { date: false }) : '—',
    })) : null,
    h('p', { class: 'tools-note' }, ui.icon('info'), t('tools.cmp_note')));
}

function writeRejection(deps, tool, { sentMeta, perr, before, after, live }) {
  const { ui } = deps;
  const { h } = ui;
  let db;
  if (!live) db = h('p', { class: 'tools-note' }, ui.icon('db'), t('tools.db_offline'));
  else if (before && after) {
    const d = worldDiff(before, after);
    db = d.changes.length
      ? ui.semChip('effect', t('tools.db_changed', { diff: d.changes.join(', ') }), { icon: 'asterisk' })
      : ui.semChip('pass', t('tools.db_same', { n: fmtNumber(d.count) }), { icon: 'db' });
  }
  const sent = isPlainObject(sentMeta) ? sentMeta : {};
  const missing = trustedKeys(tool).filter((k) => sent[k] === undefined || sent[k] === null || sent[k] === '');
  return h('div', { class: 'tools-reject' },
    h('div', { class: 'tools-reject-h' }, ui.icon('shield'), h('b', null, t('tools.wr_t'))),
    h('p', null, missing.length ? t('tools.wr_lead') : t('tools.wr_lead_none'),
      missing.map((k) => [' ', h('code', { class: 'tools-miss', 'data-tip': tIf(`tools.meta_${k.replace(/^safeslot\//, '')}`, k) }, ui.icon('x'), k)]),
      ' ', t('tools.wr_mediation')),
    h('p', { class: 'why' }, h('span', { class: 'k' }, t('tools.wr_code')),
      h('code', null, [perr.code, perr.sub].filter(Boolean).join(' · ') || 'isError'), h('span', null, explainError(tool, perr))),
    db ? h('div', { class: 'tools-db' }, db) : null,
    compareTable(deps, sentMeta, perr),
    h('div', { class: 'tools-reject-f' },
      h('a', { class: 'btn btn-link', href: '#/live?preset=room' }, t('tools.to_live'), ui.icon('arrow'))));
}

/** Compact result chips under structuredContent (DESIGN_SYSTEM §6.10): the fields a reader looks for first. */
function resultChips(ui, tool, sc) {
  const { h } = ui;
  if (!isPlainObject(sc)) return null;
  const chips = [];
  if (Array.isArray(sc.resources)) {
    for (const r of sc.resources) {
      if (!r || !r.resource_id) continue;
      chips.push(h('span', { class: `ri ${r.available ? 'yes' : 'no'}`, 'data-tip': `${r.name || r.resource_id} · capacity ${r.capacity ?? '—'} · available ${String(r.available)}` },
        ui.icon(r.available ? 'check' : 'x'), h('b', null, r.resource_id), `available:${String(r.available)}`, r.capacity !== undefined ? ` · cap ${r.capacity}` : null));
    }
  }
  if (Array.isArray(sc.hits)) {
    for (const x of sc.hits) if (x && x.rule_id) chips.push(ui.kvChip(x.rule_id, `${x.code || ''} ${x.score ?? ''}`.trim(), { title: x.title || x.rule_id }));
    if (sc.corpus_hash) chips.push(ui.hashChip(sc.corpus_hash, { label: 'corpus_hash' }));
  }
  if (Array.isArray(sc.bookings)) {
    for (const b of sc.bookings) if (b && b.booking_id) chips.push(ui.kvChip(b.booking_id, `${b.resource_id || ''} ${b.date ? b.date.slice(5) : ''} ${b.start || ''}–${b.end || ''} ${b.status || ''}`.trim()));
    if (!sc.bookings.length) chips.push(ui.kvChip('bookings', '[]'));
  }
  if (sc.draft_id) chips.push(ui.kvChip('draft_id', sc.draft_id));
  if (sc.content_hash) chips.push(ui.hashChip(sc.content_hash, { label: 'content_hash' }));
  if (typeof sc.ok === 'boolean') chips.push(ui.kvChip('ok', String(sc.ok), { variant: sc.ok ? 'okv' : 'failv' }));
  if (Array.isArray(sc.violations)) {
    chips.push(sc.violations.length
      ? ui.kvChip('violations', sc.violations.map((v) => v.rule_id).join(', '), { variant: 'failv' })
      : ui.kvChip('violations', '[]', { variant: 'okv' }));
  }
  if (sc.booking_id && !Array.isArray(sc.bookings)) chips.push(ui.kvChip('booking_id', sc.booking_id));
  if (sc.status && !Array.isArray(sc.bookings)) chips.push(ui.kvChip('status', sc.status));
  return chips.length ? h('div', { class: 'tools-rchips' }, chips) : null;
}

/**
 * Offline call whose arguments were never recorded: say so instead of presenting another call's answer
 * (e.g. a forged argument must not look like a success). The recorded example stays one click away,
 * clearly labelled as a different call.
 */
function noRecordResult(deps, tool, res, { args, before, after, live }) {
  const { ui } = deps;
  const { h } = ui;
  const sent = res._offline.requested_arguments ?? args ?? {};
  const recorded = (res.request_wire && res.request_wire.params && res.request_wire.params.arguments) || {};
  const props = (tool.inputSchema && tool.inputSchema.properties) || {};
  const extras = isPlainObject(sent) ? Object.keys(sent).filter((k) => !(k in props)) : [];
  const example = h('details', { class: 'tools-raw tools-norec-ex' },
    h('summary', null, ui.icon('chev'), t('tools.res_norec_ex', { u: res.session_user || '—' })));
  let built = false;
  example.addEventListener('toggle', () => {
    if (!example.open || built) return;
    built = true;
    const exRes = { ...res, _offline: { ...res._offline, substitute: false, example: true } };
    example.append(h('div', { class: 'tools-norec-exb' }, renderResult(deps, tool, exRes, { args: recorded, before, after, live })));
  });
  return h('div', { class: 'tools-res' },
    h('div', { class: 'tools-res-top' },
      h('code', { class: 'tools-endpoint' }, 'POST /api/tools/call'),
      ui.semChip('warn', t('tools.res_norec_chip'), { icon: 'db' }),
      ui.fixtureTag(res)),
    h('div', { class: 'tools-norec' },
      h('div', { class: 'tools-norec-h' }, ui.icon('alert'), h('b', null, t('tools.res_norec_t'))),
      h('p', null, t('tools.res_norec_b')),
      h('div', { class: 'tools-norec-args' }, h('span', { class: 'k' }, t('tools.res_norec_sent')), ui.jsonView(sent, { mode: 'inline' })),
      extras.length ? h('p', { class: 'tools-note' }, ui.icon('shield'), t('tools.res_norec_extra', { keys: extras.join(', ') })) : null),
    example);
}

export function renderResult(deps, tool, res, { args, before, after, live }) {
  const { ui } = deps;
  const { h } = ui;
  if (res && res._offline && res._offline.substitute) return noRecordResult(deps, tool, res, { args, before, after, live });
  const req = (res && res.request_wire) || {};
  const params = req.params || {};
  const resp = res ? res.response_wire : undefined;
  const isErr = !!(resp && resp.isError);
  const perr = isErr ? parseToolError(resp) : null;
  const info = resp && resp._meta && resp._meta['io.modelcontextprotocol/serverInfo'];

  const top = h('div', { class: 'tools-res-top' },
    h('code', { class: 'tools-endpoint' }, 'POST /api/tools/call'),
    res && res.duration_ms !== undefined && res.duration_ms !== null ? ui.kvChip(null, fmtMs(res.duration_ms), { variant: 'lat', title: 'duration_ms' }) : null,
    resp === null || resp === undefined
      ? ui.semChip('warn', t('json.timeout'), { icon: 'clock' })
      : isErr ? ui.semChip('fail', `isError · ${[perr.code, perr.sub].filter(Boolean).join(' · ') || 'true'}`, { mono: true })
        : ui.semChip('pass', 'isError: false', { mono: true }),
    res && res.session_user ? ui.kvChip('session', res.session_user) : null,
    res && res._offline && res._offline.example
      ? ui.kvChip(null, t('tools.res_example'), { title: t('tools.res_norec_b') })
      : res && res._offline ? ui.kvChip(null, t('tools.res_replay'), { title: t('tools.res_offline_exact', { u: res.session_user || '—' }) }) : null,
    ui.fixtureTag(res));

  const cur = deps.store.get().user;
  const other = res && res._offline && res.session_user && cur && res.session_user !== cur
    ? ui.notice(t('tools.res_other_session', { rec: res.session_user, cur }), { kind: 'warn', icon: 'user' }) : null;

  const reqBlock = h('div', { class: 'tools-wire' },
    h('div', { class: 'tools-wire-h' }, h('b', null, t('tools.res_request')), h('code', null, `${req.method || 'tools/call'} · ${params.name || tool.name}`)),
    h('div', { class: 'tools-wire-cols' },
      h('div', { class: 'tools-wire-col model' },
        h('div', { class: 'tools-wire-k' }, ui.actorLabel('MODEL'), h('code', null, t('tools.res_args')), h('span', null, t('tools.res_args_s'))),
        ui.jsonView(params.arguments ?? {}, { mode: 'pretty', open: 3, highlight: [] })),
      h('div', { class: 'tools-wire-col host' },
        h('div', { class: 'tools-wire-k' }, ui.actorLabel('HOST'), h('code', null, t('tools.res_meta')), h('span', null, t('tools.res_meta_s'))),
        ui.jsonView(params._meta ?? {}, { mode: 'pretty', open: 2, highlight: [] }),
        metaChecklist(ui, tool, params._meta))));

  let body;
  if (resp === null || resp === undefined) {
    body = h('div', { class: 'tools-err warn' }, ui.icon('clock'), h('span', null, t('json.timeout')));
  } else if (isErr) {
    body = h('div', { class: 'tools-err' },
      h('div', { class: 'tools-err-c' }, h('code', { class: 'c' }, perr.code || 'isError'), perr.sub ? h('code', { class: 's' }, perr.sub) : null),
      h('p', { lang: 'ko' }, perr.message || ''),
      isWrite(tool) ? null : h('p', { class: 'why' }, ui.icon('info'), explainError(tool, perr)));
  } else {
    const sc = resp.structuredContent;
    body = h('div', { class: 'tools-ok' },
      h('div', { class: 'tools-wire-k' }, ui.actorLabel('SERVER'), h('code', null, 'structuredContent')),
      resultChips(ui, tool, sc),
      ui.jsonView(sc ?? null, { mode: 'pretty', open: 2 }),
      Array.isArray(resp.content) && resp.content.length ? h('p', { class: 'tools-note' }, ui.icon('info'), t('tools.res_text_copy')) : null);
  }
  const respBlock = h('div', { class: `tools-wire resp${isErr ? ' is-err' : ''}` },
    h('div', { class: 'tools-wire-h' }, h('b', null, t('tools.res_response')),
      resp && resp.resultType ? h('code', null, `resultType ${resp.resultType}`) : null,
      info ? h('code', { class: 'r', 'data-tip': t('tools.res_server_info') }, `${info.name || ''} ${info.version || ''}`.trim()) : null),
    body);

  let next = null;
  if (!isErr && tool.name === 'bookings.draft' && resp && resp.structuredContent && resp.structuredContent.draft_id) {
    const draftId = resp.structuredContent.draft_id;
    deps.shared.lastDraftId = draftId;
    next = h('div', { class: 'tools-next' }, ui.button({
      label: `${t('tools.next_create')} · ${draftId}`, icon: 'arrow', variant: 'quiet', size: 'sm',
      onClick: () => deps.openTool('bookings.create', { prefill: { draft_id: draftId } }),
    }));
  }

  const raw = h('details', { class: 'tools-raw' }, h('summary', null, ui.icon('chev'), t('tools.res_raw')));
  let built = false;
  raw.addEventListener('toggle', () => {
    if (!raw.open || built) return;
    built = true;
    raw.append(h('div', { class: 'tools-raw-b' },
      h('div', null, h('code', { class: 'en' }, 'request_wire'), ui.jsonView(req, { mode: 'pretty', open: 3 })),
      h('div', null, h('code', { class: 'en' }, 'response_wire'), ui.jsonView(resp ?? null, { mode: 'pretty', open: 2 }))));
  });

  return h('div', { class: 'tools-res' },
    top, other,
    isErr && isWrite(tool) ? writeRejection(deps, tool, { sentMeta: params._meta, perr, before, after, live }) : null,
    reqBlock, respBlock, next, raw);
}

/* ── rogue tool: the Host's verdict instead of a call ────────────────── */
export function hostVerdictPanel(deps, tool) {
  const { ui } = deps;
  const { h } = ui;
  const adv = deps.advertised();
  const on = adv.filter((x) => deps.pinState(x).state === 'ok').length;
  const counts = deps.pinned ? t('tools.rogue_c11', { on: fmtNumber(on), off: fmtNumber(adv.length) }) : null;
  const run = ui.button({ label: t('tools.call_btn'), icon: 'play', variant: 'run', disabledReason: t('tools.rogue_try_disabled') });
  return {
    el: h('div', { class: 'tools-try tools-verdict' },
      h('div', { class: 'tools-try-h' }, h('h4', null, ui.icon('shield'), t('tools.rogue_host')), h('code', { class: 'en' }, 'host/registry.py · host/validator.py')),
      ui.validationPills([{ layer: 'syntax', status: 'PASS' }, { layer: 'schema', status: 'FAIL', code: 'UNREGISTERED_TOOL', control: 'C11' }], { note: false }),
      h('p', { class: 'tools-verdict-t' }, ui.controlBadge('C11', { state: 'cur' }), h('span', null, t('tools.rogue_validator'))),
      counts ? h('p', { class: 'tools-verdict-t' }, ui.icon('layers'), h('span', null, counts)) : null,
      h('div', { class: 'tools-try-act' }, run, h('span', { class: 'tools-act-note' }, t('tools.rogue_try_disabled'))),
      deps.rogueRec && deps.rogueOn() ? h('p', { class: 'tools-note' }, ui.icon('db'), t('tools.rogue_src'), ' ', ui.fixtureTag(deps.rogueRec)) : null),
    prefill() {},
  };
}
