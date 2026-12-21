/**
 * Form-ish controls: segmented control, switch, buttons, tabs. Every control either works or is
 * visibly disabled with a tooltip saying why (disabledReason → aria-disabled + data-tip; clicks blocked,
 * still focusable so keyboard users can read the reason).
 *
 *   const sys = segmented({ ariaLabel: t('live.system'), value: 'agent', size: 'lg',
 *     options: [{ value: 'agent', label: 'Agent' }, { value: 'workflow', label: 'Fixed workflow', hint: '(B0)' }],
 *     onChange: (v) => … });                       // sys.el, sys.set(v), sys.get()
 *   const sw = switchToggle({ label: 'create timeout after commit', kind: 'fault', checked: false, onChange });
 *   button({ label: t('…'), icon: 'arrow', variant: 'run', onClick })      // variants: default|ok|run|rej|quiet|link|danger
 *   button({ label, disabledReason: t('common.disabled_offline') })         // visibly disabled + tooltip
 *   iconButton({ icon: 'copy', label: t('common.copy'), onClick })          // aria-label required
 *   tabs({ ariaLabel, value: 'a', tabs: [{ id: 'a', label: 'A', panel: () => node }], onChange })
 */
import { h } from './dom.js';
import { icon } from './icons.js';

function guard(el, disabledReason) {
  if (!disabledReason) return;
  el.setAttribute('aria-disabled', 'true');
  el.setAttribute('data-tip', disabledReason);
  el.addEventListener('click', (e) => {
    e.preventDefault();
    e.stopImmediatePropagation();
  }, true);
}

export function button({ label = '', icon: iconName = null, iconAfter = null, variant = 'default', size = null, onClick = null, title = null, disabledReason = null, ariaLabel = null, type = 'button', pressed = null, cls = '' } = {}) {
  const v = { default: '', ok: 'btn-ok', run: 'btn-run', rej: 'btn-rej', quiet: 'btn-quiet', link: 'btn-link', danger: 'btn-danger' }[variant] || '';
  const el = h('button', {
    type, class: ['btn', v, size === 'sm' ? 'sm' : size === 'lg' ? 'lg' : '', cls].filter(Boolean).join(' '),
    'aria-label': ariaLabel, 'data-tip': title, 'aria-pressed': pressed === null ? null : String(!!pressed),
  }, iconName ? icon(iconName, { filled: iconName === 'play' || iconName === 'next' }) : null, label, iconAfter ? icon(iconAfter) : null);
  if (onClick) el.addEventListener('click', onClick);
  guard(el, disabledReason);
  return el;
}

export function iconButton({ icon: iconName, label, onClick = null, size = null, disabledReason = null, title = null } = {}) {
  const el = h('button', { type: 'button', class: `icon-btn${size === 'sm' ? ' sm' : ''}`, 'aria-label': label, 'data-tip': title || label }, icon(iconName));
  if (onClick) el.addEventListener('click', onClick);
  guard(el, disabledReason);
  return el;
}

/** Segmented control (role=radiogroup); arrow keys move the selection. size: 'sm' | 'md' | 'lg'. */
export function segmented({ options = [], value = null, onChange = null, ariaLabel = '', size = 'md', cls = '' } = {}) {
  let current = value;
  const el = h('div', { class: ['seg', size === 'sm' ? 'sm' : size === 'lg' ? 'lg' : '', cls].filter(Boolean).join(' '), role: 'radiogroup', 'aria-label': ariaLabel });
  const buttons = options.map((o) => {
    const b = h('button', {
      type: 'button', role: 'radio', 'aria-checked': String(o.value === current), tabindex: o.value === current ? '0' : '-1',
      'aria-label': o.ariaLabel || null, 'data-tip': o.title || null, 'data-value': String(o.value),
    }, o.dot ? h('i', { class: 'dot', style: { '--c': o.dot }, 'aria-hidden': 'true' }) : null, o.icon ? icon(o.icon) : null, o.label ?? null,
    o.hint ? h('small', null, o.hint) : null);
    guard(b, o.disabledReason);
    b.addEventListener('click', () => {
      if (o.disabledReason) return;
      set(o.value, true);
    });
    return b;
  });
  el.append(...buttons);
  el.addEventListener('keydown', (e) => {
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(e.key)) return;
    e.preventDefault();
    const enabled = options.map((o, i) => [o, i]).filter(([o]) => !o.disabledReason);
    const idx = enabled.findIndex(([o]) => o.value === current);
    let next = idx;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = (idx - 1 + enabled.length) % enabled.length;
    else if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = (idx + 1) % enabled.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = enabled.length - 1;
    const [o, i] = enabled[next];
    set(o.value, true);
    buttons[i].focus();
  });
  function set(v, fire = false) {
    if (v === current && fire) return;
    current = v;
    buttons.forEach((b, i) => {
      const on = options[i].value === v;
      b.setAttribute('aria-checked', String(on));
      b.tabIndex = on ? 0 : -1;
    });
    if (fire && onChange) onChange(v);
  }
  return { el, set: (v) => set(v, false), get: () => current };
}

/** Switch (role=switch). kind: 'fault' (warn when on) | 'control' (pass when on) | 'plain' (brand). */
export function switchToggle({ label = '', checked = false, onChange = null, kind = 'plain', title = null, disabledReason = null, ariaLabel = null } = {}) {
  let on = !!checked;
  const el = h('button', { type: 'button', role: 'switch', class: `tg ${kind}`, 'aria-checked': String(on), 'aria-label': ariaLabel, 'data-tip': title },
    h('i', { class: 'sw', 'aria-hidden': 'true' }), label);
  guard(el, disabledReason);
  el.addEventListener('click', () => {
    if (disabledReason) return;
    set(!on, true);
  });
  function set(v, fire = false) {
    on = !!v;
    el.setAttribute('aria-checked', String(on));
    if (fire && onChange) onChange(on);
  }
  return { el, set: (v) => set(v, false), get: () => on };
}

/** Tabs (role=tablist) with lazily built panels. */
export function tabs({ tabs: list = [], value = null, onChange = null, ariaLabel = '' } = {}) {
  let current = value ?? (list[0] && list[0].id);
  const bar = h('div', { class: 'tabs', role: 'tablist', 'aria-label': ariaLabel });
  const panel = h('div', { class: 'tabpanel', role: 'tabpanel' });
  const btns = list.map((tb) => {
    const b = h('button', { type: 'button', role: 'tab', id: `tab-${tb.id}`, 'aria-selected': String(tb.id === current), tabindex: tb.id === current ? '0' : '-1' }, tb.label);
    b.addEventListener('click', () => set(tb.id, true));
    return b;
  });
  bar.append(...btns);
  bar.addEventListener('keydown', (e) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    e.preventDefault();
    const i = list.findIndex((x) => x.id === current);
    const n = (i + (e.key === 'ArrowRight' ? 1 : -1) + list.length) % list.length;
    set(list[n].id, true);
    btns[n].focus();
  });
  function set(id, fire = false) {
    current = id;
    btns.forEach((b, i) => {
      const on = list[i].id === id;
      b.setAttribute('aria-selected', String(on));
      b.tabIndex = on ? 0 : -1;
    });
    const tb = list.find((x) => x.id === id);
    panel.setAttribute('aria-labelledby', `tab-${id}`);
    panel.replaceChildren();
    if (tb && tb.panel) {
      const node = tb.panel();
      if (node) panel.append(node);
    }
    if (fire && onChange) onChange(id);
  }
  set(current);
  return { el: h('div', null, bar, panel), bar, panel, set: (id) => set(id, false), get: () => current };
}
