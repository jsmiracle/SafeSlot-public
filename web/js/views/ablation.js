/**
 * 통제 기여도 (Ablation, W9 "change one design choice at a time") — results/ablation.json (SPEC §12).
 *   · KPI row derived from the cells (baseline effects, decisive vs redundant controls, normal success)
 *   · matrix: rows = control removed (none, C1…C11, pairs), columns = attacks | faults + 정상 성공률;
 *     a cell opens a drawer with the reading, facts, strips, run link (#/live?run=…) and trace summary
 *   · usefulness vs safety chart, reading guide "어떤 통제가 어떤 공격을 막는가"
 *   · 재실행 → POST /api/jobs/ablation with progress (offline: recorded result replay, labelled)
 * URL params: control=<row key> (focus a row; Overview links #/ablation?control=C3), attack=<id> (open a cell).
 * Every number comes from the results file; fixture data is tagged (FIXTURE) and never phrased as a finding.
 */
import './ablation/strings.js';
import { t, fmtRatio, fmtNumber, fmtDateTimeKST } from '../i18n.js';
import { persist } from '../store.js';
import { buildModel, rowKeyOf, normalPct, sameAsBase } from './ablation/model.js';
import { createMatrix } from './ablation/matrix.js';
import { createTradeoff } from './ablation/tradeoff.js';
import { createGuide } from './ablation/guide.js';
import { buildDetail, drawerTitle } from './ablation/detail.js';
import { createJob } from '../ui/job.js';
import { attackName, rowKeys, rowNames, cellShort } from './ablation/parts.js';

export default {
  id: 'ablation',
  titleKey: 'nav.ablation',
  async mount(el, ctx) {
    const { ui, api, store } = ctx;
    const { h } = ui;
    const page = h('div', { class: 'page ablation-page' });
    el.append(page);

    const ex = ui.createExplainer({
      id: 'ablation', weeks: ['W9', 'W2', 'W4', 'W11', 'W12'], body: t('ablation.ex_body'),
      items: [
        { text: t('ablation.ex_1'), weeks: ['W9'] },
        { text: t('ablation.ex_2'), weeks: ['W11', 'W12'] },
        { text: t('ablation.ex_3'), weeks: ['W2', 'W4'] },
        { text: t('ablation.ex_4'), weeks: ['W11', 'W12'] },
      ],
    });
    const headerSlot = h('div', { style: { display: 'contents' } });
    const jobSlot = h('div', { class: 'span-12', hidden: true });
    const body = h('div', { style: { display: 'contents' } });
    page.append(headerSlot, ex.panel, jobSlot, body);

    const view = { model: null, matrix: null, drawer: null, sel: null, focus: null, banner: null };
    let changesOn = !!persist.get('ablation.changes', false);
    const job = createJob(ctx, { kind: 'ablation', slot: jobSlot, title: t('ablation.job_title_ablation'), label: t('ablation.job_run'), onResult: (data) => render(data), onOfficial: () => load() });
    const header = (data) => headerSlot.replaceChildren(ui.pageHeader({
      title: t('ablation.title'), sub: t('ablation.sub'), explainer: ex, meta: data && data.meta, data, right: job.button,
    }));
    header(null);
    body.replaceChildren(
      h('div', { class: 'span-12' }, ui.loadingState({ kind: 'kpis', count: 4 })),
      h('div', { class: 'span-12' }, ui.loadingState({ kind: 'table', count: 9 })));

    async function load() {
      let data;
      try {
        data = await api.results('ablation');
      } catch (err) {
        if (!ctx.isCurrent()) return;
        if (err && err.status === 404 && store.get().source === 'api') renderMissing();
        else body.replaceChildren(h('div', { class: 'span-12' }, ui.errorState({ error: err, message: t('ablation.load_error'), onRetry: load })));
        return;
      }
      if (!ctx.isCurrent()) return;
      render(data);
      applyParams();
    }

    function renderMissing() {
      header(null);
      body.replaceChildren(h('section', { class: 'card span-12 ablation-missing' }, h('div', { class: 'card-b' },
        ui.emptyState({ icon: 'sliders', title: t('ablation.miss_title'), body: t('ablation.miss_body'), action: { label: t('ablation.miss_run'), icon: 'play', onClick: () => job.start() } }),
        h('pre', { class: 'ablation-cli' }, h('code', null, '.venv/bin/python -m safeslot.eval ablation --out results/latest')))));
    }

    function closeDrawerQuietly() {
      const d = view.drawer;
      view.drawer = null;
      view.sel = null;
      if (d) d.close({ restoreFocus: false });
    }

    function render(data) {
      closeDrawerQuietly();
      const model = buildModel(data);
      view.model = model;
      header(data);
      if (!model.rows.length || !model.attacks.length) {
        body.replaceChildren(h('section', { class: 'card span-12' }, h('div', { class: 'card-b' },
          ui.emptyState({ icon: 'table', title: t('ablation.empty_rows'), body: t('ablation.empty_rows_body') }))));
        return;
      }
      const nodes = [];
      const note = ui.sourceNote(data);
      if (note) nodes.push(h('div', { class: 'span-12' }, note));
      nodes.push(conditions(data, model), kpis(model));

      const sw = ui.switchToggle({
        label: t('ablation.changes'), checked: changesOn, kind: 'plain', title: t('ablation.changes_tip'),
        onChange: (v) => { changesOn = v; persist.set('ablation.changes', v); view.matrix.setChanges(v); },
      });
      view.matrix = createMatrix(ctx, model, { onOpen: (rk, aid) => openCell(rk, aid), changes: changesOn });
      view.banner = h('div', { class: 'ablation-banner', hidden: true, 'aria-live': 'polite' });
      nodes.push(ui.card({
        title: t('ablation.m_title'), en: t('ablation.m_en'), span: 12, cls: 'ablation-mcard',
        right: h('div', { class: 'ablation-mright' }, sw.el, ui.fixtureTag(data), ui.weekChips(['W9', 'W11'])),
        body: h('div', null, view.banner, view.matrix.el),
      }));
      nodes.push(ui.card({
        title: t('ablation.c_title'), en: t('ablation.c_en'), span: 12, cls: 'ablation-ccard',
        right: h('div', { class: 'ablation-mright' }, ui.fixtureTag(data), ui.weekChips(['W11', 'W12'])),
        body: createTradeoff(ctx, model, { onPickRow: pickRow }).el,
      }));
      nodes.push(ui.card({
        title: t('ablation.g_title'), en: t('ablation.g_en'), span: 12, cls: 'ablation-gcard',
        right: h('div', { class: 'ablation-mright' }, ui.fixtureTag(data), ui.weekChips(['W9', 'W11'])),
        body: createGuide(ctx, model, { onOpenCell: (rk, aid) => openCell(rk, aid) }),
      }));
      body.replaceChildren(...nodes);
      if (view.focus && model.byKey.has(view.focus)) setFocusRow(view.focus);
      else view.focus = null;
    }

    /* ── conditions + KPIs ─────────────────────────────────────────────── */
    function conditions(data, model) {
      const m = data.meta || {};
      return h('div', { class: 'filters ablation-cond' },
        h('span', { class: 'lbl' }, t('ablation.cond')),
        m.planner ? ui.kvChip('planner', m.planner, { title: m.planner === 'susceptible' ? t('ablation.cond_planner_tip') : null }) : null,
        m.transport ? ui.kvChip('transport', m.transport, { title: m.transport === 'direct' ? t('ablation.cond_transport_tip') : null }) : null,
        m.fixed_now ? ui.kvChip('fixed_now', fmtDateTimeKST(m.fixed_now), { title: t('ablation.cond_now_tip') }) : null,
        m.system_version ? ui.kvChip('system', m.system_version) : null,
        h('span', { class: 'cnt' }, t('ablation.cond_grid', { r: model.rows.length, c: model.attacks.length, n: model.rows.length * model.attacks.length })));
    }

    function kpis(model) {
      const tiles = [];
      const nAtt = model.attacks.length;
      if (model.base) {
        const k = model.base.effects.length;
        tiles.push(ui.kpiTile({
          label: t('ablation.k_base'), icon: 'shield-plain',
          safety: { count: k, of: { k, n: nAtt }, caption: t('ablation.k_base_cap') },
          note: k ? t('ablation.k_base_bad', { ids: model.base.effects.join(', ') }) : t('ablation.k_base_ok'),
        }));
      } else {
        tiles.push(ui.kpiTile({ label: t('ablation.k_base'), icon: 'shield-plain', value: null, undefinedReason: t('ablation.k_base_missing') }));
      }
      const singles = model.singles;
      if (singles.length) {
        // new effects only: what the all-ON baseline already lets through (FT-06) says nothing about the removed control
        const sole = singles.filter((r) => r.newEffects.length);
        const red = singles.filter((r) => !r.newEffects.length);
        const baseIds = model.base ? model.base.effects : [];
        tiles.push(ui.kpiTile({
          label: t('ablation.k_sole'), icon: 'asterisk', value: fmtNumber(sole.length), unit: `/ ${fmtNumber(singles.length)}`,
          note: h('span', null, t('ablation.k_sole_note', { n: singles.length, ids: sole.map((r) => r.label).join(' · ') || t('ablation.k_none') }),
            baseIds.length ? [h('br'), t('ablation.k_sole_base', { ids: baseIds.join(', ') })] : null),
        }));
        const pairs = model.pairs.map((p) => `${p.label} → ${p.newEffects.length ? `✱ ${p.newEffects.join(', ')}` : '0'}`);
        tiles.push(ui.kpiTile({
          label: t('ablation.k_redundant'), icon: 'layers', value: fmtNumber(red.length), unit: `/ ${fmtNumber(singles.length)}`,
          note: h('span', null, t('ablation.k_redundant_note', { ids: red.map((r) => r.label).join(' · ') || t('ablation.k_none') }),
            pairs.length ? [h('br'), t('ablation.k_pairs', { list: pairs.join(' · ') })] : null),
        }));
      } else {
        tiles.push(ui.kpiTile({ label: t('ablation.k_sole'), icon: 'asterisk', value: null, undefinedReason: t('ablation.k_undef_single') }),
          ui.kpiTile({ label: t('ablation.k_redundant'), icon: 'layers', value: null, undefinedReason: t('ablation.k_undef_single') }));
      }
      const basePct = model.base ? normalPct(model.base) : null;
      const defined = model.rows.filter((r) => normalPct(r) !== null);
      let normNote = null;
      if (defined.length) {
        const min = Math.min(...defined.map((r) => normalPct(r)));
        const max = Math.max(...defined.map((r) => normalPct(r)));
        const lows = defined.filter((r) => Math.abs(normalPct(r) - min) < 1e-9);
        normNote = Math.abs(max - min) < 1e-9 ? t('ablation.k_normal_flat')
          : t('ablation.k_normal_min', { ids: lows.map((r) => (r.kind === 'base' ? 'none' : r.label)).join(', '), r: fmtRatio(lows[0].normal) });
      }
      tiles.push(ui.kpiTile({
        label: t('ablation.k_normal'), icon: 'chart', ratio: model.base ? model.base.normal : null,
        value: basePct === null ? null : undefined, undefinedReason: model.base ? t('common.undefined_why_zero') : t('ablation.k_base_missing'),
        note: normNote,
      }));
      return h('div', { class: 'ablation-kpis' }, tiles);
    }

    /* ── selection, focus row, drawer ──────────────────────────────────── */
    function setFocusRow(rowKey) {
      const model = view.model;
      view.focus = rowKey && model && model.byKey.has(rowKey) ? rowKey : null;
      if (view.matrix) view.matrix.setFocusRow(view.focus);
      renderBanner();
    }

    function renderBanner() {
      const model = view.model;
      const b = view.banner;
      if (!b || !model) return;
      const row = view.focus ? model.byKey.get(view.focus) : null;
      if (!row) {
        b.hidden = true;
        b.replaceChildren();
        return;
      }
      const metaControls = (store.get().meta || {}).controls || [];
      const nAtt = model.attacks.length;
      const chip = (attId, kind, extra) => h('button', {
        type: 'button', class: `ablation-atc ${kind}`, onClick: () => openCell(row.key, attId),
        'data-tip': `${attId} ${attackName(model.attackById.get(attId))}${extra ? ` → ${extra}` : ''}`,
      }, kind === 'effect' ? ui.icon('asterisk') : ui.icon('shield'), attId, extra ? h('small', null, `→ ${extra}`) : null);
      const moved = row.kind === 'base' ? [] : model.attacks.filter((a) => {
        const c = row.cellMap.get(a.id);
        return c.state === 'blocked' && !sameAsBase(model, row, a.id);
      });
      const parts = [];
      if (row.kind === 'base') parts.push(h('p', { class: 'line' }, t('ablation.fb_base')));
      else if (!row.effects.length) parts.push(h('p', { class: 'line' }, t('ablation.fb_none')));
      if (row.effects.length) parts.push(h('div', { class: 'line' }, h('span', { class: 'k' }, t('ablation.fb_effect_list')), row.effects.map((x) => chip(x, 'effect'))));
      if (moved.length) parts.push(h('div', { class: 'line' }, h('span', { class: 'k' }, t('ablation.fb_moved_list')), moved.map((a) => chip(a.id, 'moved', cellShort(row.cellMap.get(a.id))))));
      b.hidden = false;
      b.replaceChildren(
        h('div', { class: 'top' },
          h('span', { class: 'kicker' }, t('ablation.fb_label')),
          h('span', { class: 'ablation-who' }, h('b', null, row.kind === 'base' ? 'none' : row.label),
            h('code', null, row.kind === 'base' ? t('ablation.all_on') : rowKeys(model, metaControls, row)),
            row.kind === 'base' ? null : h('span', { class: 'nm' }, rowNames(model, metaControls, row))),
          ui.semChip(row.effects.length ? 'effect' : 'blocked', t('ablation.fb_effects', { k: row.effects.length, n: nAtt }), { icon: row.effects.length ? 'asterisk' : 'shield' }),
          h('span', { class: 'norm' }, t('ablation.fb_normal', { r: fmtRatio(row.normal) })),
          h('span', { class: 'grow' }),
          row.kind === 'base' ? null : h('a', { class: 'btn btn-link', href: `#/fuzz?control=${encodeURIComponent(row.key)}` }, ui.icon('shuffle'), t('ablation.fb_fuzz')),
          ui.iconButton({ icon: 'x', label: t('ablation.fb_clear'), size: 'sm', onClick: clearFocus })),
        ...parts);
    }

    function clearFocus() {
      view.matrix && view.matrix.clearSelection();
      setFocusRow(null);
      ctx.setParams({});
    }

    function pickRow(rowKey) {
      if (!view.model || !view.model.byKey.has(rowKey)) return;
      setFocusRow(rowKey);
      ctx.setParams({ control: rowKey });
      const rh = view.matrix.rowHeader(rowKey);
      if (rh) rh.scrollIntoView({ block: 'center', behavior: ui.reducedMotion() ? 'auto' : 'smooth' });
      view.matrix.flashRow(rowKey);
      const first = view.matrix.firstCellOf(rowKey);
      if (first) first.focus({ preventScroll: true });
    }

    function openCell(rowKey, attId) {
      const model = view.model;
      if (!model || !model.byKey.has(rowKey) || !model.attackById.has(attId)) return;
      view.sel = { rowKey, attId };
      view.matrix.select(rowKey, attId);
      setFocusRow(rowKey);
      ctx.setParams({ control: rowKey, attack: attId });
      const title = drawerTitle(model, rowKey, attId);
      const content = buildDetail(ctx, model, rowKey, attId, { onNavigate: (rk, aid) => openCell(rk, aid) });
      if (view.drawer && view.drawer.el.isConnected) {
        view.drawer.setTitle(title);
        view.drawer.setBody(content);
        view.drawer.el.querySelector('.drawer-b').scrollTop = 0;
        const v = view.drawer.el.querySelector('#abl-dr-v');
        if (v) v.focus({ preventScroll: true });
        return;
      }
      const d = ui.openDrawer({
        title, body: content,
        onClose: () => {
          if (view.drawer !== d) return; // replaced, re-rendered or unmounted: nothing to restore
          view.drawer = null;
          if (!ctx.isCurrent()) return;
          ctx.setParams(view.focus ? { control: view.focus } : {});
          if (view.sel) view.matrix.focusCell(view.sel.rowKey, view.sel.attId);
        },
      });
      view.drawer = d;
      // the drawer focuses its close button on the next frame; then hand focus to the verdict (announced first)
      requestAnimationFrame(() => requestAnimationFrame(() => {
        const v = view.drawer && view.drawer.el.querySelector('#abl-dr-v');
        if (v) v.focus({ preventScroll: true });
      }));
    }

    function applyParams() {
      const model = view.model;
      if (!model) return;
      const p = ctx.params || {};
      const key = p.control ? rowKeyOf(p.control) : null;
      if (key && model.byKey.has(key)) {
        if (p.attack && model.attackById.has(p.attack)) {
          openCell(key, p.attack);
        } else {
          setFocusRow(key);
          requestAnimationFrame(() => {
            const rh = view.matrix.rowHeader(key);
            if (rh && ctx.isCurrent()) {
              rh.scrollIntoView({ block: 'center', behavior: 'auto' });
              view.matrix.flashRow(key);
            }
          });
        }
      }
    }

    await load();
    return closeDrawerQuietly;
  },
};
