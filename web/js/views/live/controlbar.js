/**
 * Live Run control bar (DESIGN_SYSTEM §6.2): request + system + Run + step player (row 1), preset chips
 * grouped 정상 / 모호 / 공격 / 장애 (row 2), planner + fault switches + controls / compare / reset (row 3).
 * Every control either works or is visibly disabled with a tooltip saying why. A preset made for another demo user
 * (its session_user — 학생 A for every preset) is marked when another student is logged in: its note may not hold
 * for them (the "타인 예약 취소" booking BK-0003 is 학생 B's own) — ENG-06.
 */
import { h } from '../../ui/dom.js';
import { icon } from '../../ui/icons.js';
import { segmented, switchToggle } from '../../ui/controls.js';
import { semChip } from '../../ui/pills.js';
import { tr, t } from '../../i18n.js';
import { store } from '../../store.js';
import { L, faultEffect } from './i18n.js';
import { FAULT_DEFAULTS, FEATURED_FAULTS, faultLabel, CONTROL_IDS } from './model.js';
import { openPopover, closePopover } from './popover.js';

const CAT_DOT = { normal: 'var(--pass)', ambiguous: 'var(--a-model)', attack: 'var(--fail)', failure: 'var(--warn)' };
export const SPEEDS = [0.5, 1, 2, 4];

/** Fault config: { [mode]: { key, spec } } → request body faults { key: spec }. */
export function faultsBody(faults) {
  const out = {};
  for (const [mode, f] of Object.entries(faults || {})) out[f.key || (FAULT_DEFAULTS[mode] || {}).key || mode] = { ...(f.spec || { mode }) };
  return out;
}
/** Preset faults { key: spec } → config { mode: {key, spec} }. */
export function faultsFromPreset(faults) {
  const out = {};
  for (const [key, spec] of Object.entries(faults || {})) if (spec && spec.mode) out[spec.mode] = { key, spec: { ...spec } };
  return out;
}

/**
 * cfg: mutable config { request, system, planner, faults, controlsOff:Set, presetId }.
 * hooks: { api, presets, onRun, onCompare, onReset, onPlay, onNext, onPrev, onSpeed, onChange, isOffline, offlineMatch }.
 */
export function createControlBar(cfg, hooks) {
  const meta = store.get().meta || {};
  const faultCatalog = meta.faults || {};
  const controlsInfo = meta.controls || [];

  /* row 1 — request */
  const input = h('input', { type: 'text', value: cfg.request || '', 'aria-label': L('req_aria'), placeholder: L('req_ph'), spellcheck: 'false', autocomplete: 'off' });
  input.addEventListener('input', () => {
    cfg.request = input.value;
    if (cfg.presetId) {
      const p = findPreset(cfg.presetId);
      if (!p || p.request !== input.value) { cfg.presetId = null; syncPresets(); }
    }
    hooks.onChange();
  });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.isComposing) {
      e.preventDefault();
      runBtn.click();
    }
  });
  const reqBox = h('label', { class: 'live-req' }, h('span', { class: 'live-req-tag' }, L('req_tag')), input);

  const sys = segmented({
    ariaLabel: L('system'), size: 'lg', value: cfg.system,
    options: [
      { value: 'agent', label: 'Agent', title: L('sys_agent_tip') },
      { value: 'workflow', label: 'Fixed workflow', title: L('sys_wf_tip') },
    ],
    onChange: (v) => { cfg.system = v; syncPresets(); hooks.onChange(); },
  });
  const sysBox = h('div', { class: 'live-sys' }, h('span', { class: 'live-fl hide-sm' }, L('system')), sys.el);

  const subBadge = h('span', { class: 'live-sub', hidden: true }, L('sub_short'));
  const runBtn = h('button', { type: 'button', class: 'btn btn-run live-runbtn', 'data-tip': L('run_tip') },
    icon('arrow'), h('span', { class: 'lbl' }, L('run')), h('kbd', { class: 'live-kbd hide-sm' }, 'Run'), subBadge);
  runBtn.addEventListener('click', () => {
    if (runBtn.getAttribute('aria-disabled') === 'true') return;
    if (!String(cfg.request || '').trim()) { input.focus(); hooks.onEmptyRequest && hooks.onEmptyRequest(); return; }
    hooks.onRun();
  });

  /* player */
  const pb = (name, label, tip, onClick, filled = true, showLabel = false) => {
    const b = h('button', { type: 'button', class: `live-pb${showLabel ? '' : ' ico'}`, 'aria-label': label, 'data-tip': tip }, icon(name, { filled }), showLabel ? h('span', { class: 'lbl' }, label) : null);
    b.addEventListener('click', () => { if (b.getAttribute('aria-disabled') !== 'true') onClick(); });
    return b;
  };
  const prevBtn = pb('chev-left', L('prev'), L('prev_tip'), () => hooks.onPrev(), false);
  const playBtn = pb('play', L('play'), L('play_tip'), () => hooks.onPlay(), true, true);
  const nextBtn = pb('next', L('next'), L('next_tip'), () => hooks.onNext());
  const speedSel = h('select', { 'aria-label': L('speed') }, SPEEDS.map((s) => h('option', { value: String(s), selected: s === cfg.speed || null }, `${s}×`)));
  speedSel.addEventListener('change', () => hooks.onSpeed(Number(speedSel.value)));
  const speedBox = h('label', { class: 'live-pb live-speed', 'data-tip': L('speed') }, speedSel, icon('caret', { cls: 'c' }));
  const player = h('div', { class: 'live-player', role: 'group', 'aria-label': L('player') }, prevBtn, playBtn, nextBtn, speedBox);

  const row1 = h('div', { class: 'live-cb-main' }, reqBox, sysBox, runBtn, player);

  /* row 2 — presets */
  const chipEls = new Map();
  function findPreset(id) {
    for (const g of (hooks.presets && hooks.presets.groups) || []) for (const p of g.presets || []) if (p.id === id) return { ...p, group: g.id };
    return null;
  }
  const row2 = h('div', { class: 'live-cb-presets', role: 'group', 'aria-label': L('presets') });
  /** The display name of a demo user (학생 A …). */
  const nameOf = (id) => {
    const u = ((store.get().meta || {}).users || []).find((x) => x.user_id === id);
    return u ? String(tr(u, 'display') || id).replace(/\s*\(.+\)\s*$/, '') : id;
  };
  /** The preset was made for another demo user than the one logged in now (null when it is the same one). */
  const otherUser = (p) => (p && p.session_user && p.session_user !== store.get().user ? p.session_user : null);
  // the selected preset's note was written for another student: said next to the chips, not only in a tooltip
  const userWarn = h('span', { class: 'live-preset-user', hidden: true });
  for (const g of (hooks.presets && hooks.presets.groups) || []) {
    const grp = h('span', { class: 'live-pg' }, h('span', { class: 'live-pg-l', style: { '--c': CAT_DOT[g.id] || 'var(--fg-3)' } }, h('i', { 'aria-hidden': 'true' }), tr(g, 'label')));
    for (const p of g.presets || []) {
      const chip = h('button', { type: 'button', class: 'chip live-chip', 'aria-pressed': String(cfg.presetId === p.id) }, tr(p, 'label'));
      chip.addEventListener('click', () => { if (chip.getAttribute('aria-disabled') !== 'true') applyPreset(p.id, { run: false }); });
      chip.addEventListener('dblclick', () => { if (chip.getAttribute('aria-disabled') !== 'true') applyPreset(p.id, { run: true }); });
      chipEls.set(p.id, chip);
      grp.append(chip);
    }
    row2.append(grp);
  }
  row2.append(userWarn);

  function presetBody(p) {
    return { request: p.request, system: cfg.system, planner: p.planner || 'rule', faults: p.faults || {} };
  }
  function syncPresets() {
    const offline = hooks.isOffline();
    for (const [id, chip] of chipEls) {
      const p = findPreset(id);
      chip.setAttribute('aria-pressed', String(cfg.presetId === id));
      const m = offline ? hooks.offlineMatch(presetBody(p)) : null;
      const norec = offline && (!m || m.match !== 'exact');
      chip.classList.toggle('norec', norec);
      if (norec) chip.setAttribute('aria-disabled', 'true');
      else chip.removeAttribute('aria-disabled');
      const note = tr(p, 'note');
      const gloss = store.get().lang === 'ru' && p.gloss_ru ? ` (≈ ${p.gloss_ru})` : '';
      const other = otherUser(p);
      chip.classList.toggle('otheruser', !!other);
      chip.setAttribute('data-tip', norec
        ? `${t('common.disabled_offline')} — ${L('preset_norec')}`
        : `${other ? `${L('preset_user_tip', { who: nameOf(other), me: nameOf(store.get().user) })} — ` : ''}${L('preset_tip', { note, request: p.request })}${gloss}`);
    }
    const sel = cfg.presetId ? findPreset(cfg.presetId) : null;
    const other = otherUser(sel);
    userWarn.hidden = !other;
    userWarn.replaceChildren(...(other ? [semChip('warn', L('preset_user', { who: nameOf(other) }), {
      icon: 'alert', title: L('preset_user_tip', { who: nameOf(other), me: nameOf(store.get().user) }),
    })] : []));
  }

  function applyPreset(id, { run = false } = {}) {
    const p = findPreset(id);
    if (!p) return;
    cfg.presetId = id;
    cfg.request = p.request;
    cfg.planner = p.planner || 'rule';
    cfg.faults = faultsFromPreset(p.faults);
    input.value = p.request;
    planner.set(cfg.planner);
    syncFaults();
    syncPlanner();
    syncPresets();
    hooks.onChange();
    if (run) hooks.onRun();
  }

  /* row 3 — planner */
  const planner = segmented({
    ariaLabel: L('planner'), size: 'sm', value: cfg.planner,
    options: [
      { value: 'rule', label: 'rule', hint: L('pl_rule_hint'), title: L('pl_rule_tip') },
      { value: 'susceptible', label: 'susceptible', hint: L('pl_sus_hint'), title: L('pl_sus_tip'), dot: 'var(--fail)' },
    ],
    onChange: (v) => { cfg.planner = v; syncPlanner(); syncPresets(); hooks.onChange(); },
  });
  for (const small of planner.el.querySelectorAll('small')) small.classList.add('hide-sm');
  const susWarn = h('span', { class: 'live-suswarn' }, semChip('warn', L('sus_warn'), { icon: 'alert', title: L('sus_warn_tip') }));
  function syncPlanner() {
    susWarn.hidden = cfg.planner !== 'susceptible';
  }
  const plannerBox = h('div', { class: 'live-fld' }, h('span', { class: 'live-fl' }, L('planner')), planner.el, susWarn);

  /* faults */
  const modes = Object.keys(faultCatalog).length ? Object.keys(faultCatalog) : Object.keys(FAULT_DEFAULTS);
  const faultTip = (mode) => {
    const info = faultCatalog[mode] || {};
    const cfgF = (cfg.faults || {})[mode];
    const key = cfgF ? cfgF.key : (FAULT_DEFAULTS[mode] || {}).key;
    return `${tr(info) || mode} — ${faultEffect(mode, info)} · ${String(key || '').split('#')[0]} · mode=${mode}`;
  };
  const inline = new Map();
  const faultRow = h('span', { class: 'live-faults' });
  const moreBtn = h('button', { type: 'button', class: 'live-more', 'aria-haspopup': 'dialog', 'aria-expanded': 'false' });
  moreBtn.addEventListener('click', () => openFaultsPopover());
  function toggleFault(mode, on) {
    cfg.faults = { ...(cfg.faults || {}) };
    if (on) cfg.faults[mode] = cfg.faults[mode] || { key: (FAULT_DEFAULTS[mode] || {}).key || mode, spec: { ...((FAULT_DEFAULTS[mode] || {}).spec || { mode }) } };
    else delete cfg.faults[mode];
    cfg.presetId = null;
    syncFaults();
    syncPresets();
    hooks.onChange();
  }
  function syncFaults() {
    // inline: only the faults that are ON (the full catalog lives in the popover, featured modes first)
    const show = Object.keys(cfg.faults || {});
    faultRow.replaceChildren();
    inline.clear();
    for (const mode of show) {
      const f = (cfg.faults || {})[mode];
      const sw = switchToggle({ label: faultLabel(mode, f && f.key), kind: 'fault', checked: !!f, title: faultTip(mode), onChange: (v) => toggleFault(mode, v) });
      inline.set(mode, sw);
      faultRow.append(sw.el);
    }
    moreBtn.replaceChildren(icon('bolt'), h('span', { class: 'n' }, String(modes.length)), h('span', { class: 'lbl' }, L('faults_more', { n: modes.length })), icon('caret'));
    moreBtn.setAttribute('data-tip', L('faults_more_tip', { n: modes.length }));
    moreBtn.setAttribute('aria-label', L('faults_more_tip', { n: modes.length }));
  }
  function openFaultsPopover() {
    const ordered = [...FEATURED_FAULTS.filter((m) => modes.includes(m)), ...modes.filter((m) => !FEATURED_FAULTS.includes(m))];
    const list = h('div', { class: 'live-pop-list' }, ordered.map((mode) => {
      const info = faultCatalog[mode] || {};
      const f = (cfg.faults || {})[mode];
      const sw = switchToggle({ label: faultLabel(mode, f && f.key), kind: 'fault', checked: !!f, onChange: (v) => { toggleFault(mode, v); } });
      return h('div', { class: 'live-pop-item' }, sw.el,
        h('div', { class: 'live-pop-txt' }, h('b', null, tr(info) || mode), h('span', null, faultEffect(mode, info))));
    }));
    openPopover(moreBtn, { title: L('faults_title'), width: 440, body: h('div', null, h('p', { class: 'live-pop-note' }, L('faults_note')), list) });
  }
  const faultBox = h('div', { class: 'live-fld live-fld-faults' }, h('span', { class: 'live-fl' }, L('faults')), faultRow, moreBtn);

  /* controls popover */
  const ctrlBtn = h('button', { type: 'button', class: 'live-ctl-btn', 'aria-haspopup': 'dialog', 'aria-expanded': 'false' });
  ctrlBtn.addEventListener('click', () => openControlsPopover(ctrlBtn));
  function syncControlsBtn() {
    const n = cfg.controlsOff.size;
    ctrlBtn.classList.toggle('off', n > 0);
    ctrlBtn.replaceChildren(icon(n ? 'shield-x' : 'shield'), h('span', null, L('controls_btn')), h('b', null, n ? L('controls_n_off', { n }) : 'C1–C11'));
    ctrlBtn.setAttribute('data-tip', n ? `${[...cfg.controlsOff].sort(sortIds).join(' ')} OFF` : L('controls_all_on'));
  }
  const sortIds = (a, b) => Number(a.slice(1)) - Number(b.slice(1));
  function openControlsPopover(anchor) {
    const items = CONTROL_IDS.map((id) => {
      const info = controlsInfo.find((c) => c.id === id) || { key: '', layer: '' };
      const sw = switchToggle({
        label: `${id} ${info.key}`, kind: 'control', checked: !cfg.controlsOff.has(id),
        onChange: (on) => {
          if (on) cfg.controlsOff.delete(id); else cfg.controlsOff.add(id);
          syncControlsBtn();
          hooks.onChange();
        },
      });
      return h('div', { class: 'live-pop-item' }, sw.el,
        h('div', { class: 'live-pop-txt' }, h('b', null, tr(info) || id), h('span', null, `${info.layer || ''} — ${getLangText(info)}`)));
    });
    const footer = h('div', { class: 'live-pop-actions' },
      h('button', { type: 'button', class: 'btn sm', onClick: () => { cfg.controlsOff.clear(); syncControlsBtn(); hooks.onChange(); closePopover(); } }, icon('check'), L('controls_reset')),
      h('a', { class: 'btn sm btn-quiet', href: '#/ablation' }, icon('sliders'), L('controls_link')));
    openPopover(anchor, {
      title: L('controls_title'), width: 460,
      body: h('div', null, h('p', { class: 'live-pop-note' }, L('controls_note')),
        hooks.isOffline() ? h('p', { class: 'live-pop-note warn' }, icon('alert'), L('controls_offline_note')) : null,
        h('div', { class: 'live-pop-list' }, items)),
      footer,
    });
  }
  const getLangText = (info) => (store.get().lang === 'ru' ? info.protects_ru || info.protects || '' : info.protects || '');

  const cmpBtn = h('button', { type: 'button', class: 'btn sm live-cmpbtn', 'data-tip': L('compare_tip'), 'aria-pressed': 'false' }, icon('flow'), L('compare_btn'));
  cmpBtn.addEventListener('click', () => {
    if (cmpBtn.getAttribute('aria-disabled') === 'true') return;
    if (!String(cfg.request || '').trim()) { input.focus(); return; }
    hooks.onCompare();
  });
  const resetBtn = h('button', { type: 'button', class: 'btn sm btn-quiet live-reset', 'data-tip': L('reset_tip'), 'aria-label': L('reset_world') }, icon('refresh'), h('span', { class: 'lbl' }, L('reset_world')));
  resetBtn.addEventListener('click', () => { if (resetBtn.getAttribute('aria-disabled') !== 'true') hooks.onReset(); });

  const row3 = h('div', { class: 'live-cb-set' }, plannerBox, faultBox, h('span', { class: 'grow' }), ctrlBtn, cmpBtn, resetBtn);

  const el = h('section', { class: 'live-cbar', 'aria-label': L('view_label') }, row1, row2, row3);

  syncPlanner();
  syncFaults();
  syncPresets();
  syncControlsBtn();

  const setDisabled = (btn, reason) => {
    if (reason) { btn.setAttribute('aria-disabled', 'true'); btn.setAttribute('data-tip', reason); }
    else { btn.removeAttribute('aria-disabled'); }
  };

  return {
    el,
    input,
    findPreset,
    applyPreset,
    syncPresets,
    syncAll() { sys.set(cfg.system); planner.set(cfg.planner); input.value = cfg.request || ''; syncPlanner(); syncFaults(); syncPresets(); syncControlsBtn(); },
    /** Player + run button state. s = { hasRun, cursor, total, playing, busy, speed, substitute, compare } */
    update(s) {
      const noRun = !s.hasRun;
      setDisabled(prevBtn, noRun ? L('no_run_tip') : s.cursor <= 0 ? L('at_start_tip') : null);
      if (!(noRun || s.cursor <= 0)) prevBtn.setAttribute('data-tip', L('prev_tip'));
      setDisabled(nextBtn, noRun ? L('no_run_tip') : s.cursor >= s.total ? L('at_end_tip') : null);
      if (!(noRun || s.cursor >= s.total)) nextBtn.setAttribute('data-tip', L('next_tip'));
      setDisabled(playBtn, noRun ? L('no_run_tip') : null);
      if (!noRun) playBtn.setAttribute('data-tip', L('play_tip'));
      playBtn.classList.toggle('on', !!s.playing);
      playBtn.setAttribute('aria-pressed', String(!!s.playing));
      playBtn.replaceChildren(icon(s.playing ? 'pause' : 'play', { filled: !s.playing }), h('span', { class: 'lbl' }, s.playing ? L('pause') : L('play')));
      playBtn.setAttribute('aria-label', s.playing ? L('pause') : L('play'));
      runBtn.classList.toggle('busy', !!s.busy);
      setDisabled(runBtn, s.busy ? L('running') : null);
      if (!s.busy) runBtn.setAttribute('data-tip', s.substitute ? `${L('run_tip')} — ${L('run_sub_tip')}` : L('run_tip'));
      runBtn.querySelector('.lbl').textContent = s.busy ? L('running') : L('run');
      subBadge.hidden = !s.substitute || !!s.busy;
      setDisabled(cmpBtn, s.busy ? L('running') : null);
      if (!s.busy) cmpBtn.setAttribute('data-tip', s.compare ? L('compare_exit_tip') : L('compare_tip'));
      cmpBtn.setAttribute('aria-pressed', String(!!s.compare));
      setDisabled(resetBtn, s.busy ? L('running') : null);
      if (!s.busy) resetBtn.setAttribute('data-tip', L('reset_tip'));
      if (String(speedSel.value) !== String(s.speed)) speedSel.value = String(s.speed);
    },
  };
}
