/**
 * 도구 계약 Tools & MCP (SPEC §9.3 · lecture W4 / W10 / W11).
 *
 * GET /api/tools (wire tools/list) → header with protocol version, serverInfo and tool count; the Host's
 * pinned registry (meta.tools) compared by name + version + side effect (C11, invariant 1); one card per
 * tool (side effect, version, timeout, retry policy, error codes, annotations); an expanded card shows
 * inputSchema/outputSchema as readable field tables (raw JSON toggle) and a "Try it" form generated from
 * inputSchema → POST /api/tools/call → request_wire / response_wire with the Host-injected _meta apart.
 * The rogue_tool switch overlays a tools/list recorded from the real server code with that fault on
 * (web/fixtures/tools/rogue_tool.json): the poisoned tool is advertised, the Host refuses it.
 *
 * URL params: ?tool=<name> opens that card · ?rogue=1 turns the recorded rogue preview on.
 */
import './tools/strings.js';
import { t, fmtNumber } from '../i18n.js';
import { toolCard, buildDetail, pinStatus, sideEffectChip, retryShort } from './tools/cards.js';
import { sideEffectOf, trustedKeys, tIf } from './tools/schema.js';

const OWN = new URL('../../fixtures/tools/', import.meta.url);

/** Files of this view's own folder (recordings), or null when absent. */
async function loadOwn(name) {
  try {
    const r = await fetch(new URL(name, OWN), { cache: 'no-cache' });
    return r.ok ? await r.json() : null;
  } catch {
    return null;
  }
}

/** Wire JSON without the fixture/offline markers (the FIXTURE tag stays visible next to it). */
function wireOnly(obj) {
  if (!obj || typeof obj !== 'object') return obj;
  const out = {};
  for (const [k, v] of Object.entries(obj)) if (!k.startsWith('_fixture') && k !== '_offline') out[k] = v;
  return out;
}

const detailId = (name) => `tools-d-${String(name).replace(/[^a-z0-9]+/gi, '-')}`;

export default {
  id: 'tools',
  titleKey: 'nav.tools',
  async mount(el, ctx) {
    const { ui, api, store } = ctx;
    const { h } = ui;
    const page = h('div', { class: 'page tools-page' });
    el.append(page);

    const ex = ui.createExplainer({
      id: 'tools', weeks: ['W4', 'W10', 'W11'], body: t('tools.ex_body'),
      items: [
        { text: t('tools.ex_1'), weeks: ['W10'] },
        { text: t('tools.ex_2'), weeks: ['W4'] },
        { text: t('tools.ex_3'), weeks: ['W10', 'W11'] },
        { text: t('tools.ex_4'), weeks: ['W4', 'W11'] },
      ],
    });
    const header = ui.pageHeader({ title: t('tools.title'), sub: t('tools.sub'), explainer: ex });
    const body = h('div', { class: 'tools-body' });
    page.append(header, ex.panel, body);

    const cleanups = [];
    const loading = () => body.replaceChildren(
      h('div', { class: 'tools-top' }, ui.loadingState({ kind: 'block' }), ui.loadingState({ kind: 'block' })),
      ui.loadingState({ kind: 'kpis', count: 3 }));

    async function load() {
      loading();
      let list;
      try {
        list = await api.tools();
      } catch (error) {
        if (!ctx.isCurrent()) return;
        body.replaceChildren(ui.errorState({ error, message: t('tools.load_error'), onRetry: () => load() }));
        return;
      }
      const [rogueRec, hostWrite] = await Promise.all([loadOwn('rogue_tool.json'), loadOwn('host_write.json')]);
      if (!ctx.isCurrent()) return;
      render(list, rogueRec, hostWrite);
    }

    function render(list, rogueRec, hostWrite) {
      const meta = store.get().meta || {};
      const versions = meta.versions || {};
      const pinned = Array.isArray(meta.tools) && meta.tools.length ? new Map(meta.tools.map((x) => [x.name, x])) : null;
      const baseTools = Array.isArray(list && list.tools) ? list.tools.filter((x) => x && x.name) : [];
      const rogueTool = rogueRec && rogueRec.rogue_tool && rogueRec.rogue_tool.name ? rogueRec.rogue_tool : null;
      const rogueLive = !!(rogueTool && baseTools.some((x) => x.name === rogueTool.name));
      let rogueOn = !!rogueTool && !rogueLive && ctx.params.rogue === '1';
      const advertised = () => (rogueOn ? [...baseTools, rogueTool] : baseTools);
      // without meta.tools the recorded registry report still names the rogue tool (host/registry.py verdict)
      const rogueNames = new Set((rogueRec && rogueRec.registry_report && rogueRec.registry_report.rogue) || []);
      const pinState = (tool) => (!pinned && rogueNames.has(tool.name) ? { state: 'rogue' } : pinStatus(tool, pinned));
      const unpinned = (tool) => (pinned ? !pinned.has(tool.name) : rogueNames.has(tool.name));

      const right = header.querySelector('.right');
      if (right) right.prepend(...[ui.fixtureTag(list)].filter(Boolean));

      /* shared state for cards / details */
      const shared = { lastDraftId: null };
      const cards = new Map();
      const details = new Map();
      let openName = null;
      const deps = {
        ui, api, store, ctx, pinned, hostWrite, rogueRec, shared,
        advertised, pinState, rogueOn: () => rogueOn, reduced: () => ui.reducedMotion(),
        openTool: (name, opts) => openTool(name, opts),
        onClose: (name, opts) => closeTool(name, opts),
      };

      /* ── server strip ─────────────────────────────────────────────── */
      const serverHost = h('section', { class: 'card tools-server' });
      function renderServer() {
        const info = (list && list._meta && list._meta['io.modelcontextprotocol/serverInfo']) || {};
        const adv = advertised();
        const counts = { read: 0, draft: 0, write: 0 };
        for (const x of adv) counts[sideEffectOf(x)] = (counts[sideEffectOf(x)] || 0) + 1;
        const listFields = ['resultType', 'cacheScope', 'ttlMs'].filter((k) => list && list[k] !== undefined);
        const rawBtn = ui.button({
          label: t('tools.raw_btn'), icon: 'doc', variant: 'quiet', size: 'sm',
          onClick: () => ui.openDrawer({
            title: t('tools.raw_title'), id: `${fmtNumber(baseTools.length)} tools`,
            body: () => h('div', { class: 'tools-rawdrawer' }, ui.sourceNote(list), ui.jsonView(wireOnly(list), { mode: 'pretty', open: 2 })),
          }),
        });
        serverHost.replaceChildren(
          h('div', { class: 'card-h' }, h('h2', null, t('tools.server_t')), h('span', { class: 'en' }, t('tools.server_en')), h('div', { class: 'rt' }, rawBtn)),
          h('div', { class: 'tools-cells' },
            h('div', { class: 'tools-cell', 'data-tip': t('tools.server_tip'), tabindex: '0' },
              h('span', { class: 'kicker' }, t('tools.k_server')),
              h('b', { class: 'big mono' }, info.name || '—'),
              h('span', { class: 'sm' }, [info.title, info.version ? `v${info.version}` : null].filter(Boolean).join(' · ') || '—')),
            h('div', { class: 'tools-cell', 'data-tip': t('tools.protocol_tip'), tabindex: '0' },
              h('span', { class: 'kicker' }, t('tools.k_protocol')),
              h('b', { class: 'big mono' }, versions.protocol || '—'),
              h('span', { class: 'sm' }, t('tools.sdk', { v: versions.mcp_sdk || '—', py: versions.python || '—' }))),
            h('div', { class: 'tools-cell' },
              h('span', { class: 'kicker' }, t('tools.k_tools')),
              h('b', { class: 'big' }, fmtNumber(adv.length)),
              h('span', { class: 'tools-se-row' },
                ['read', 'draft', 'write'].filter((k) => counts[k]).map((k) => h('span', { class: 'tools-se-n' }, sideEffectChip(ui, k), h('b', null, fmtNumber(counts[k])))))),
            h('div', { class: 'tools-cell', 'data-tip': t('tools.list_tip'), tabindex: '0' },
              h('span', { class: 'kicker' }, t('tools.k_list')),
              h('span', { class: 'tools-listf' }, listFields.length
                ? listFields.map((k) => ui.kvChip(k, String(list[k])))
                : h('span', { class: 'muted' }, '—')))),
          metaUnion(adv));
      }
      /** Footer: every `_meta` key the Host injects into tools/call, with how many tools expect it. */
      function metaUnion(adv) {
        const count = new Map();
        for (const x of adv.filter((tool) => !unpinned(tool))) for (const k of trustedKeys(x)) count.set(k, (count.get(k) || 0) + 1);
        if (!count.size) return null;
        return h('div', { class: 'card-f tools-server-f' },
          ui.actorLabel('HOST'),
          h('span', { class: 'tools-mu-t', 'data-tip': t('tools.meta_union_tip'), tabindex: '0' }, t('tools.meta_union')),
          h('span', { class: 'tools-mu' }, [...count].map(([k, n]) => h('code', { class: 'tools-mkey', 'data-tip': tIf(`tools.meta_${k.replace(/^safeslot\//, '')}`, k) }, k, h('b', null, ` ${fmtNumber(n)}`)))));
      }

      /* ── allowlist / registry pinning ─────────────────────────────── */
      const allowHost = h('section', { class: 'card tools-allow' });
      function renderAllow() {
        const adv = advertised();
        const advNames = new Set(adv.map((x) => x.name));
        const missing = pinned ? [...pinned.keys()].filter((n) => !advNames.has(n)) : [];
        const chips = adv.map((tool) => {
          const ps = pinState(tool);
          const v = (tool._meta || {})['safeslot/tool_version'] ?? '—';
          const tip = ps.state === 'ok' ? t('tools.pin_ok', { v }) : ps.state === 'drift' ? ps.drift.map((d) => t('tools.pin_drift', d)).join(' · ')
            : ps.state === 'rogue' ? t('tools.pin_rogue') : t('tools.no_pinned');
          return h('button', { type: 'button', class: `tools-pin ${ps.state}`, 'data-tip': tip, onClick: () => openTool(tool.name) },
            ui.icon(ps.state === 'ok' ? 'check' : ps.state === 'unknown' ? 'dot' : 'x'), h('code', null, tool.name), h('span', { class: 'v' }, ps.state === 'rogue' ? t('tools.rogue_badge') : v));
        });
        for (const n of missing) chips.push(h('span', { class: 'tools-pin missing', 'data-tip': t('tools.pin_missing'), tabindex: '0' }, ui.icon('minus'), h('code', null, n), h('span', { class: 'v' }, pinned.get(n).version)));
        const exe = adv.filter((x) => pinState(x).state === 'ok').length;
        const rogueN = adv.filter((x) => pinState(x).state === 'rogue').length;
        const sw = ui.switchToggle({
          label: t('tools.rogue_switch'), kind: 'fault', checked: rogueOn,
          title: [meta.faults && meta.faults.rogue_tool ? (meta.faults.rogue_tool[`name_${ctx.i18n.getLang()}`] || meta.faults.rogue_tool.name_ko) : null, t('tools.rogue_switch_tip')].filter(Boolean).join(' — '),
          disabledReason: !rogueTool ? t('tools.rogue_unavailable') : rogueLive ? t('tools.rogue_live') : null,
          onChange: (on) => setRogue(on),
        });
        allowHost.replaceChildren(
          h('div', { class: 'card-h' }, h('h2', null, t('tools.allow_t')), h('span', { class: 'en' }, t('tools.allow_en')),
            h('div', { class: 'rt' }, ui.controlBadge('C11', { state: rogueN ? 'cur' : 'on' }), h('span', { class: 'tools-inv', 'data-tip': t('tools.allow_inv') }, 'INV-1'))),
          h('div', { class: 'card-b' },
            h('p', { class: 'tools-allow-p' }, pinned ? t('tools.allow_body', { n: pinned.size }) : t('tools.no_pinned')),
            h('div', { class: 'tools-pins', role: 'list' }, chips.map((c) => { c.setAttribute('role', 'listitem'); return c; })),
            rogueOn ? h('p', { class: 'tools-note warn' }, ui.icon('db'), t('tools.rogue_on_note'), ' ', ui.fixtureTag(rogueRec)) : null),
          h('div', { class: 'card-f tools-allow-f' }, sw.el,
            pinned ? h('span', { class: `tools-verdict-line${rogueN ? ' bad' : ''}` }, ui.icon(rogueN ? 'shield' : 'check'), t('tools.verdict', { e: fmtNumber(exe), a: fmtNumber(adv.length) })) : null,
            h('span', { class: 'tools-cmpnote', 'data-tip': t('tools.cmp_note'), tabindex: '0', 'aria-label': t('tools.cmp_note') }, ui.icon('info'))));
      }

      /* ── grid of tool cards + expandable detail ───────────────────── */
      const grid = h('div', { class: 'tools-grid' });
      function addCard(tool, index) {
        const rogue = unpinned(tool);
        const card = toolCard(ui, tool, { index, pin: pinState(tool), rogue, onToggle: (name) => toggle(name), detailId: detailId(tool.name) });
        cards.set(tool.name, { card, tool, index, rogue });
        grid.append(card.el);
        return card;
      }
      baseTools.forEach((tool, i) => addCard(tool, i));

      /* slot 8: the rogue preview affordance (replaced by the rogue card when on) · slot 9: how to read a card */
      const rogueSlot = rogueTool && !rogueLive ? h('article', { class: 'tools-card tools-slot', 'aria-label': t('tools.slot_t') },
        h('header', { class: 'tools-card-h' }, h('span', { class: 'tools-idx', 'aria-hidden': 'true' }, String(baseTools.length + 1).padStart(2, '0')),
          h('span', { class: 'kicker' }, t('tools.slot_k'))),
        h('p', { class: 'tools-title' }, t('tools.slot_t')),
        h('p', { class: 'tools-desc' }, t('tools.slot_b')),
        h('div', { class: 'tools-slot-act' }, ui.button({ label: t('tools.slot_btn'), icon: 'bolt', size: 'sm', onClick: () => setRogue(true) }),
          ui.controlBadge('C11'))) : null;
      /* legend examples are taken from the advertised tools themselves (no invented values) */
      const sample = baseTools.find((x) => (x.inputSchema && (x.inputSchema.required || []).length)) || baseTools[0] || {};
      const sMeta = sample._meta || {};
      const sReq = ((sample.inputSchema || {}).required || [])[0];
      const sTimeout = sMeta['safeslot/timeout_seconds'];
      const sVersion = sMeta['safeslot/tool_version'];
      const sHint = Object.keys(sample.annotations || {}).find((k) => sample.annotations[k] === true);
      const legendRow = (node, text) => (node ? h('li', null, h('span', { class: 'lg-k' }, node), h('span', { class: 'lg-v' }, text)) : null);
      const legend = h('article', { class: 'tools-card tools-legend', 'aria-label': t('tools.legend_t') },
        h('header', { class: 'tools-card-h' }, h('span', { class: 'tools-idx', 'aria-hidden': 'true' }, ui.icon('info')), h('h3', { class: 'tools-title' }, t('tools.legend_t'))),
        h('ul', { class: 'tools-lg' },
          legendRow(h('span', { class: 'tools-lg-se' }, [...new Set(baseTools.map(sideEffectOf))].map((se) => sideEffectChip(ui, se))), t('tools.lg_se')),
          legendRow(typeof sTimeout === 'number' ? ui.kvChip('timeout', `${sTimeout.toFixed(1)} s`, { variant: 'lat' }) : null, t('tools.lg_timeout')),
          legendRow(sample.name ? ui.kvChip(null, retryShort(sample)) : null, t('tools.lg_retry')),
          legendRow(sVersion ? ui.kvChip(null, `v${sVersion} ✓`, { variant: 'okv' }) : null, t('tools.lg_version')),
          legendRow(sReq ? h('code', { class: 'tools-arg req' }, sReq, h('b', { 'aria-hidden': 'true' }, '*')) : null, t('tools.lg_req')),
          legendRow(sHint ? h('span', { class: 'tools-hint on' }, ui.icon('check'), sHint.replace(/Hint$/, '')) : null, t('tools.lg_hint'))));
      if (rogueSlot) grid.append(rogueSlot);
      grid.append(legend);

      function columns() {
        const tpl = getComputedStyle(grid).gridTemplateColumns || '';
        return Math.max(1, tpl.split(' ').filter(Boolean).length);
      }
      function placeDetail() {
        if (!openName) return;
        const d = details.get(openName);
        if (!d) return;
        const items = [...grid.children].filter((n) => n !== d.el);
        const idx = items.findIndex((n) => n.dataset.tool === openName);
        if (idx < 0) return;
        const cols = columns();
        const anchor = items[Math.min(items.length - 1, Math.floor(idx / cols) * cols + cols - 1)];
        if (anchor.nextElementSibling !== d.el) anchor.after(d.el);
      }
      function openTool(name, { prefill = null, scroll = true } = {}) {
        const c = cards.get(name);
        if (!c) return;
        if (openName && openName !== name) closeTool(openName, { silent: true });
        let d = details.get(name);
        if (!d) {
          d = buildDetail(deps, c.tool, { index: c.index, rogue: c.rogue, id: detailId(name) });
          details.set(name, d);
        }
        openName = name;
        c.card.setExpanded(true);
        placeDetail();
        if (prefill && d.tryApi) d.tryApi.prefill(prefill);
        ctx.setParams({ tool: name, rogue: rogueOn ? '1' : null });
        requestAnimationFrame(() => {
          // follow the opened panel only when it would start below the fold (or when asked to)
          const top = d.el.getBoundingClientRect().top;
          if (scroll || top > window.innerHeight * 0.72) c.card.el.scrollIntoView({ block: 'start', behavior: ui.reducedMotion() ? 'auto' : 'smooth' });
        });
      }
      function closeTool(name, { focusCard = false, silent = false } = {}) {
        const d = details.get(name);
        const c = cards.get(name);
        if (d && d.el.isConnected) d.el.remove();
        if (c) c.card.setExpanded(false);
        if (openName === name) openName = null;
        if (!silent) ctx.setParams({ tool: null, rogue: rogueOn ? '1' : null });
        if (focusCard && c) c.card.button.focus();
      }
      function toggle(name) {
        if (openName === name) closeTool(name);
        else openTool(name, { scroll: false });
      }
      function setRogue(on) {
        rogueOn = !!on && !!rogueTool && !rogueLive;
        if (rogueTool) {
          if (rogueOn) {
            if (!cards.has(rogueTool.name)) addCard(rogueTool, baseTools.length);
            const el = cards.get(rogueTool.name).card.el;
            if (rogueSlot && rogueSlot.isConnected) rogueSlot.replaceWith(el);
            else if (!el.isConnected) grid.insertBefore(el, legend);
          } else {
            if (openName === rogueTool.name) closeTool(rogueTool.name, { silent: true });
            const c = cards.get(rogueTool.name);
            if (c && c.card.el.isConnected) {
              if (rogueSlot) c.card.el.replaceWith(rogueSlot);
              else c.card.el.remove();
            }
          }
        }
        renderServer();
        renderAllow();
        placeDetail();
        ctx.setParams({ tool: openName, rogue: rogueOn ? '1' : null });
      }

      renderServer();
      renderAllow();
      if (rogueOn && rogueTool) {
        const card = addCard(rogueTool, baseTools.length);
        if (rogueSlot) rogueSlot.replaceWith(card.el);
      }

      // sourceNote() is null for real data, and native replaceChildren would print it as the text "null"
      body.replaceChildren(...[
        h('div', { class: 'tools-top' }, serverHost, allowHost),
        ui.sourceNote(list),
        baseTools.length ? grid : ui.emptyState({ icon: 'plug', title: t('common.empty_title'), body: t('tools.server_en') })].filter(Boolean));

      let raf = 0;
      let lastCols = columns();
      const ro = new ResizeObserver(() => {
        cancelAnimationFrame(raf);
        raf = requestAnimationFrame(() => {
          const c = columns();
          if (c !== lastCols) {
            lastCols = c;
            placeDetail();
          }
        });
      });
      ro.observe(grid);
      cleanups.push(() => { ro.disconnect(); cancelAnimationFrame(raf); });

      const want = ctx.params.tool;
      if (want && cards.has(want)) requestAnimationFrame(() => openTool(want));
    }

    await load();
    return () => {
      for (const fn of cleanups.splice(0)) fn();
    };
  },
};
